"""Informe legible de las corridas de evaluación (Semana 4).

Lee el experimento de MLflow, selecciona la corrida más reciente de cada
`tags.mlflow.runName` y publica un Markdown con la comparativa de métricas
`*/mean` y el detalle caso por caso: entrada, veredicto y rationale del sistema,
expectativas del golden y feedback de cada scorer.

Sirve tanto a los duplicados como al triaje. El detalle detecta el tipo de
corrida por las claves de su salida: `severity`/`recommended_team` para triaje y
`is_duplicate`/`duplicate_of` para duplicados, de modo que la salida histórica
de los duplicados no cambia.

Uso (con `mlflow` arriba: `docker compose --profile eval up -d --wait`):

    uv run python -m evals.inspect_eval
    uv run python -m evals.inspect_eval --run-name dedup_langgraph_agent --output informe.md
    uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-triage-evals --output evals/triage_report.md

Sólo lee: no escribe en MLflow, no toca PostgreSQL y no modifica `src/`.
`render_experiment_markdown` es pura (diccionarios y cadenas) y se puede probar
sin servidor; `mlflow` se importa de forma perezosa dentro de los lectores.

En las corridas del agente, MLflow 3.18 no persiste la traza `predict_fn`: las
expectativas y el feedback quedan colgados de la traza de la llamada al modelo,
junto a la del embedding del mismo caso. Por eso los casos se agrupan por la
etiqueta `mlflow.eval.requestId`; cuando el grupo no tiene traza de evaluación se
avisa en el informe y el identificador se recupera del prompt del detector.
"""

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

__all__ = [
    "DEFAULT_EXPERIMENT",
    "DEFAULT_TRACKING_URI",
    "load_cases",
    "load_runs",
    "main",
    "render_experiment_markdown",
    "resolve_tracking_uri",
]

DEFAULT_EXPERIMENT = "incidentops-dedup-evals"
DEFAULT_TRACKING_URI = "http://localhost:5000"
REQUEST_ID_TAG = "mlflow.eval.requestId"
TRIAGE_GOLDEN_PATH = (
    Path(__file__).resolve().parent / "datasets" / "triage_golden.json"
)

_CLAVES_ESPERADO = ("is_duplicate", "duplicate_of", "expected_agent_strategy")
_CLAVES_ESPERADO_TRIAJE = ("severity", "recommended_team", "expected_agent_strategy")
_CLAVES_TRIAJE = ("severity", "recommended_team")
_PATRON_INCIDENTE = re.compile(r"-\s*incident_id:\s*([A-Za-z0-9_.-]+)")
_PATRON_TITULO = re.compile(r"-\s*title:\s*(.+?)(?:\\n|\n|$)")
_PATRON_REPORTE = re.compile(r"<<<REPORTE>>>(.*?)<<<FIN>>>", re.DOTALL)
_GOLDEN_TRIAJE: Optional[Dict[str, str]] = None


def resolve_tracking_uri(valor: Optional[str] = None) -> str:
    """Prioriza el argumento, después `MLFLOW_TRACKING_URI` y por último localhost."""
    for candidato in (valor, os.getenv("MLFLOW_TRACKING_URI")):
        limpio = (candidato or "").strip()
        if limpio:
            return limpio
    return DEFAULT_TRACKING_URI


# ---------------------------------------------------------------------------
# Lectura del servidor de tracking
# ---------------------------------------------------------------------------


def _leer_json(valor: Any) -> Any:
    """Parsea `trace.data.request`/`response`, que llegan como cadena JSON."""
    if isinstance(valor, str):
        texto = valor.strip()
        if not texto:
            return None
        try:
            return json.loads(texto)
        except json.JSONDecodeError:
            return valor
    return valor


def _desempaquetar(valor: Any, envoltura: str) -> Any:
    """Desenvuelve `{"inputs": ...}` / `{"outputs": ...}` si MLflow los envuelve."""
    if (
        isinstance(valor, dict)
        and len(valor) == 1
        and envoltura in valor
        and isinstance(valor[envoltura], (dict, list))
    ):
        return valor[envoltura]
    return valor


def _como_dict(valor: Any) -> Dict[str, Any]:
    return valor if isinstance(valor, dict) else {}


def _instante(valor: Any) -> str:
    """Convierte el `start_time` de pandas en ISO 8601 legible."""
    if valor is None:
        return ""
    isoformat = getattr(valor, "isoformat", None)
    if callable(isoformat):
        try:
            return str(isoformat())
        except (TypeError, ValueError):
            pass
    return str(valor)


def _metricas_mean(fila: Any) -> Dict[str, float]:
    """Extrae las columnas `metrics.*/mean` de una fila de `search_runs`."""
    metricas: Dict[str, float] = {}
    for clave, valor in fila.items():
        if not isinstance(clave, str):
            continue
        if not clave.startswith("metrics.") or not clave.endswith("/mean"):
            continue
        try:
            numero = float(valor)
        except (TypeError, ValueError):
            continue
        if math.isnan(numero):
            continue
        metricas[clave[len("metrics."):]] = numero
    return metricas


def load_runs(
    experiment_id: str, run_name: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Selecciona la corrida más reciente de cada `tags.mlflow.runName`.

    Recorre el resultado ya ordenado por `attributes.start_time DESC`, así que la
    primera aparición de un nombre es la más reciente. Devuelve diccionarios
    normalizados (sin tipos de pandas) en ese mismo orden.
    """
    import mlflow

    df = mlflow.search_runs(
        experiment_ids=[experiment_id],
        order_by=["attributes.start_time DESC"],
    )
    if df.empty:
        return []

    seleccionadas: Dict[str, Dict[str, Any]] = {}
    for _, fila in df.iterrows():
        nombre = fila.get("tags.mlflow.runName")
        nombre = nombre.strip() if isinstance(nombre, str) else ""
        if run_name is not None and nombre != run_name:
            continue
        clave = nombre or str(fila["run_id"])
        if clave in seleccionadas:
            continue
        seleccionadas[clave] = {
            "run_name": clave,
            "run_id": str(fila["run_id"]),
            "status": str(fila.get("status") or ""),
            "start_time": _instante(fila.get("start_time")),
            "metrics": _metricas_mean(fila),
        }
    return list(seleccionadas.values())


def _texto_identificable(traza: Any) -> str:
    """Devuelve la petición de la traza como texto plano para buscar el caso."""
    crudo = _leer_json(traza.data.request)
    if isinstance(crudo, str):
        return crudo
    if isinstance(crudo, dict):
        return json.dumps(crudo, ensure_ascii=False)
    return ""


def _identidad_desde_prompt(grupo: Sequence[Any]) -> Tuple[str, str]:
    """Recupera `incident_id`/`title` del prompt del detector (mejor esfuerzo)."""
    for traza in grupo:
        texto = _texto_identificable(traza)
        incidente = _PATRON_INCIDENTE.search(texto)
        if incidente is None:
            continue
        titulo = _PATRON_TITULO.search(texto)
        return incidente.group(1), (titulo.group(1).strip() if titulo else "")
    return "", ""


def _normalizar_texto(texto: str) -> str:
    """Colapsa espacios y deshace los `\\n` escapados de un prompt JSON."""
    return " ".join(texto.replace("\\n", "\n").split())


def _textos_golden_triaje() -> Dict[str, str]:
    """Carga una vez el golden de triaje como `raw_text` → `case_id`."""
    global _GOLDEN_TRIAJE
    if _GOLDEN_TRIAJE is None:
        try:
            crudo = json.loads(TRIAGE_GOLDEN_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            _GOLDEN_TRIAJE = {}
        else:
            _GOLDEN_TRIAJE = {
                _normalizar_texto(caso["inputs"]["raw_text"]): str(caso["case_id"])
                for caso in crudo
                if isinstance(caso, dict)
                and isinstance(caso.get("inputs"), dict)
                and caso["inputs"].get("raw_text")
            }
    return _GOLDEN_TRIAJE


def _identidad_triaje(grupo: Sequence[Any]) -> Tuple[str, str]:
    """Recupera el caso evaluado comparando el bloque de reporte con el golden.

    MLflow 3.18 no persiste la traza de `predict_fn` en la corrida agéntica: el
    prompt del modelo incluye el reporte evaluado, pero también los incidentes
    recuperados. Buscar el primer `incident_id` del prompt devolvería un similar;
    por eso se aísla el bloque del reporte y se compara con el golden.
    """
    textos = _textos_golden_triaje()
    if not textos:
        return "", ""
    for traza in grupo:
        coincidencia = _PATRON_REPORTE.search(_texto_identificable(traza))
        if coincidencia is None:
            continue
        case_id = textos.get(_normalizar_texto(coincidencia.group(1)))
        if case_id:
            return case_id, ""
    return "", ""


def _caso_desde_grupo(request_id: str, grupo: Sequence[Any]) -> Dict[str, Any]:
    """Funde las trazas de un mismo caso en un diccionario normalizado."""
    traza_caso = None
    entradas: Dict[str, Any] = {}
    salidas: Any = {}
    for traza in grupo:
        candidato = _como_dict(_desempaquetar(_leer_json(traza.data.request), "inputs"))
        if "incident_id" in candidato:
            traza_caso = traza
            entradas = candidato
            salidas = _desempaquetar(_leer_json(traza.data.response), "outputs")
            break

    expectativas: Dict[str, Any] = {}
    feedback: List[Dict[str, Any]] = []
    vistos = set()
    for traza in grupo:
        for evaluacion in traza.search_assessments(type="expectation"):
            expectativas.setdefault(evaluacion.name, evaluacion.value)
        for evaluacion in traza.search_assessments(type="feedback"):
            if evaluacion.name in vistos:
                continue
            vistos.add(evaluacion.name)
            feedback.append(
                {
                    "name": evaluacion.name,
                    "value": evaluacion.value,
                    "rationale": evaluacion.rationale,
                    "error": evaluacion.error_message,
                }
            )

    incident_id = str(entradas.get("incident_id") or "")
    titulo = str(entradas.get("title") or "")
    if traza_caso is None:
        incident_id, titulo = _identidad_triaje(grupo)
        if not incident_id:
            incident_id, titulo = _identidad_desde_prompt(grupo)

    return {
        "request_id": request_id,
        "trace_id": str(traza_caso.info.trace_id) if traza_caso is not None else "",
        "trace_ids": [str(traza.info.trace_id) for traza in grupo],
        "incident_id": incident_id,
        "title": titulo,
        "inputs": entradas,
        "outputs": salidas,
        "has_case_trace": traza_caso is not None,
        "expectations": expectativas,
        "feedback": feedback,
    }


def load_cases(experiment_id: str, run_id: str) -> List[Dict[str, Any]]:
    """Devuelve un caso por petición evaluada, con expectativas y feedback.

    Agrupa por `mlflow.eval.requestId` para no publicar dos casos (embedding y
    LLM) donde hubo uno y para unir la salida del sistema con sus evaluaciones
    aunque cuelguen de trazas distintas. Las trazas del grupo se ordenan por
    `request_time` para que la traza de evaluación, si existe, se elija primero.
    """
    import mlflow

    trazas = mlflow.search_traces(
        locations=[experiment_id],
        run_id=run_id,
        return_type="list",
    )
    grupos: Dict[str, List[Any]] = {}
    for traza in trazas:
        etiquetas = getattr(traza.info, "tags", None) or {}
        clave = str(etiquetas.get(REQUEST_ID_TAG) or traza.info.trace_id)
        grupos.setdefault(clave, []).append(traza)

    casos: List[Dict[str, Any]] = []
    for request_id, grupo in grupos.items():
        grupo.sort(key=lambda traza: int(getattr(traza.info, "request_time", 0) or 0))
        casos.append(_caso_desde_grupo(request_id, grupo))
    return casos


# ---------------------------------------------------------------------------
# Render Markdown (función pura)
# ---------------------------------------------------------------------------


def _texto(valor: Any) -> str:
    """Normaliza a una sola línea legible; `None` es cadena vacía."""
    if valor is None:
        return ""
    if isinstance(valor, bool):
        return "true" if valor else "false"
    texto = (
        valor
        if isinstance(valor, str)
        else json.dumps(valor, ensure_ascii=False, sort_keys=True)
    )
    return " ".join(texto.split())


def _celda(valor: Any) -> str:
    """Texto seguro dentro de una celda de tabla."""
    return _texto(valor).replace("|", "\\|")


def _ids(valor: Any) -> str:
    if isinstance(valor, (list, tuple, set)):
        return "[" + ", ".join(_texto(item) for item in valor) + "]"
    if valor in (None, ""):
        return "[]"
    return f"[{_texto(valor)}]"


def _casos_ordenados(
    casos: Sequence[Mapping[str, Any]]
) -> List[Mapping[str, Any]]:
    """Ordena por `incident_id`; los casos sin identificador van al final."""
    return sorted(
        casos,
        key=lambda caso: (
            0 if caso.get("incident_id") else 1,
            _texto(caso.get("incident_id") or ""),
            _texto(caso.get("trace_id") or caso.get("request_id") or ""),
        ),
    )


def _tabla_metricas(runs: Sequence[Mapping[str, Any]]) -> List[str]:
    claves = sorted({clave for run in runs for clave in (run.get("metrics") or {})})
    if not claves:
        return [
            "## Comparativa de métricas (`*/mean`)",
            "",
            "_Sin métricas `*/mean` registradas._",
        ]
    nombres = [_texto(run.get("run_name") or run.get("run_id") or "") for run in runs]
    lineas = [
        "## Comparativa de métricas (`*/mean`)",
        "",
        "| Métrica | " + " | ".join(_celda(nombre) for nombre in nombres) + " |",
        "| --- | " + " | ".join("---" for _ in nombres) + " |",
    ]
    for clave in claves:
        celdas = []
        for run in runs:
            valor = (run.get("metrics") or {}).get(clave)
            celdas.append(f"{valor:.3f}" if isinstance(valor, (int, float)) else "--")
        lineas.append(f"| `{clave}` | " + " | ".join(celdas) + " |")
    return lineas


def _es_triaje(
    salidas: Mapping[str, Any], expectativas: Mapping[str, Any]
) -> bool:
    """Distingue una corrida de triaje por las claves de su contrato.

    Los duplicados nunca publican `severity`/`recommended_team` y el triaje
    nunca publica `is_duplicate`/`duplicate_of`, así que la detección no depende
    del nombre del experimento y mantiene intacta la salida histórica.
    """
    return any(clave in salidas for clave in _CLAVES_TRIAJE) or any(
        clave in expectativas for clave in _CLAVES_TRIAJE
    )


def _linea_sistema(salidas: Mapping[str, Any]) -> str:
    if not salidas:
        return "salida no registrada."
    if any(clave in salidas for clave in _CLAVES_TRIAJE):
        partes = [
            f"`severity={_texto(salidas.get('severity'))}`",
            f"`recommended_team={_texto(salidas.get('recommended_team'))}`",
            f"`component={_texto(salidas.get('component'))}`",
        ]
        if salidas.get("strategy") is not None:
            partes.append(f"estrategia `{_texto(salidas.get('strategy'))}`")
        partes.append(
            f"similares {_ids(salidas.get('similar_incident_ids'))}"
        )
        return "; ".join(partes)
    partes = [
        f"`is_duplicate={_texto(salidas.get('is_duplicate'))}`",
        f"`duplicate_of={_ids(salidas.get('duplicate_of'))}`",
    ]
    if salidas.get("strategy") is not None:
        partes.append(f"estrategia `{_texto(salidas.get('strategy'))}`")
    if salidas.get("candidate_ids"):
        partes.append(f"candidatos {_ids(salidas.get('candidate_ids'))}")
    return "; ".join(partes)


def _linea_expectativas(expectativas: Mapping[str, Any]) -> str:
    if not expectativas:
        return "sin expectativas registradas."
    if any(clave in expectativas for clave in _CLAVES_TRIAJE):
        partes = []
        if "severity" in expectativas:
            partes.append(f"`severity={_texto(expectativas['severity'])}`")
        if "recommended_team" in expectativas:
            partes.append(
                f"`recommended_team={_texto(expectativas['recommended_team'])}`"
            )
        if "expected_agent_strategy" in expectativas:
            partes.append(
                "estrategia esperada "
                f"`{_texto(expectativas['expected_agent_strategy'])}`"
            )
        return "; ".join(partes) if partes else "sin expectativas registradas."
    partes = []
    if "is_duplicate" in expectativas:
        partes.append(f"`is_duplicate={_texto(expectativas['is_duplicate'])}`")
    if "duplicate_of" in expectativas:
        partes.append(f"`duplicate_of={_ids(expectativas['duplicate_of'])}`")
    if "expected_agent_strategy" in expectativas:
        partes.append(
            f"estrategia esperada `{_texto(expectativas['expected_agent_strategy'])}`"
        )
    return "; ".join(partes) if partes else "sin expectativas registradas."


def _linea_feedback(item: Mapping[str, Any]) -> str:
    nombre = _texto(item.get("name") or "feedback")
    error = _texto(item.get("error") or "")
    if error:
        return f"`{nombre}` = _error_ — {error}"
    if item.get("value") is None:
        return f"`{nombre}` = _sin valor_"
    linea = f"`{nombre}` = `{_texto(item.get('value'))}`"
    rationale = _texto(item.get("rationale") or "")
    if rationale:
        linea += f" — {rationale}"
    return linea


def _detalle_caso(caso: Mapping[str, Any]) -> List[str]:
    incident_id = _texto(caso.get("incident_id") or "")
    titulo = _texto(caso.get("title") or "")
    encabezado = (
        f"#### `{incident_id}`" if incident_id else "#### Caso sin `incident_id`"
    )
    if titulo:
        encabezado += f" — {titulo}"

    lineas = [encabezado, ""]
    if not caso.get("has_case_trace", True):
        recuperado = (
            " (el identificador se recuperó del prompt del detector)"
            if incident_id
            else ""
        )
        lineas.append(
            "- **Traza de evaluación**: no registrada en este run; la salida del "
            f"sistema no está disponible{recuperado}."
        )

    salidas = _como_dict(caso.get("outputs"))
    lineas.append(f"- **Sistema**: {_linea_sistema(salidas)}")
    rationale = _texto(salidas.get("rationale") or "")
    if rationale:
        lineas.append(f"- **Rationale del sistema**: {rationale}")

    expectativas = _como_dict(caso.get("expectations"))
    lineas.append(f"- **Esperado**: {_linea_expectativas(expectativas)}")
    claves_reservadas = (
        _CLAVES_ESPERADO_TRIAJE if _es_triaje(salidas, expectativas) else _CLAVES_ESPERADO
    )
    for nombre, valor in sorted(expectativas.items()):
        if nombre in claves_reservadas:
            continue
        lineas.append(f"- **Expectativa `{_texto(nombre)}`**: {_texto(valor)}")

    lineas.append("- **Feedback**:")
    feedback = list(caso.get("feedback") or [])
    if not feedback:
        lineas.append("  - _Sin feedback registrado._")
    for item in feedback:
        lineas.append("  - " + _linea_feedback(item))

    if caso.get("has_case_trace", True):
        lineas.append(f"- **Traza**: `{_texto(caso.get('trace_id') or '--')}`")
    else:
        trazas = ", ".join(f"`{_texto(t)}`" for t in (caso.get("trace_ids") or []))
        lineas.append(f"- **Trazas del caso**: {trazas} (sin traza `predict_fn`)")
    lineas.append("")
    return lineas


def _detalle_corrida(
    run: Mapping[str, Any], casos: Sequence[Mapping[str, Any]]
) -> List[str]:
    nombre = _texto(run.get("run_name") or run.get("run_id") or "")
    sin_traza = sum(1 for caso in casos if not caso.get("has_case_trace", True))
    resumen = f"{len(casos)} caso" + ("" if len(casos) == 1 else "s")
    if sin_traza:
        resumen += f" ({sin_traza} sin traza de evaluación)"
    lineas = [
        f"### `{nombre}`",
        "",
        f"Corrida `{_texto(run.get('run_id') or '')}` · inicio "
        f"{_texto(run.get('start_time') or '--')} · estado "
        f"{_texto(run.get('status') or '--')} · {resumen}.",
        "",
    ]
    if not casos:
        return [*lineas, "_Sin trazas registradas para esta corrida._", ""]
    for caso in _casos_ordenados(casos):
        lineas += _detalle_caso(caso)
    return lineas


def render_experiment_markdown(
    experiment_name: str,
    runs: Sequence[Mapping[str, Any]],
    cases_by_run: Mapping[str, Sequence[Mapping[str, Any]]],
) -> str:
    """Compone el informe Markdown desde datos ya normalizados (función pura).

    No importa MLflow ni consulta el servidor: recibe los diccionarios que
    producen `load_runs` y `load_cases`, de modo que se puede probar offline.
    Respeta el orden de `runs` e indexa `cases_by_run` por `run_id`; devuelve el
    texto sin salto final para que `print` añada el único que hace falta.
    """
    lineas: List[str] = [f"# Experimento `{_texto(experiment_name)}`", ""]
    if not runs:
        return "\n".join([*lineas, "_Sin corridas seleccionadas._"])

    lineas += [
        "Corrida más reciente de cada `tags.mlflow.runName`.",
        "",
        "| Corrida | run_id | Inicio | Estado |",
        "| --- | --- | --- | --- |",
    ]
    for run in runs:
        lineas.append(
            f"| `{_celda(run.get('run_name') or '')}` | "
            f"`{_celda(run.get('run_id') or '')}` | "
            f"{_celda(run.get('start_time') or '--')} | "
            f"{_celda(run.get('status') or '--')} |"
        )
    lineas.append("")
    lineas += _tabla_metricas(runs)
    lineas += ["", "## Detalle por caso", ""]
    for run in runs:
        clave = str(run.get("run_id") or "")
        lineas += _detalle_corrida(run, cases_by_run.get(clave, ()))
    return "\n".join(lineas).rstrip()


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Lee el experimento y publica el informe; exit 0/1/2.

    Exit 0 si el informe se compone, 2 si el experimento o la corrida pedida no
    existen (configuración) y 1 ante un fallo del servidor de tracking o de
    escritura. El diagnóstico va a `stderr`; el Markdown, a `stdout`.
    """
    parser = argparse.ArgumentParser(
        prog="python -m evals.inspect_eval",
        description=(
            "Publica un informe Markdown con la comparativa de métricas y el "
            "detalle caso por caso de las corridas de evaluación de duplicados "
            "o de triaje."
        ),
    )
    parser.add_argument(
        "--experiment",
        default=DEFAULT_EXPERIMENT,
        help=f"Experimento de MLflow (por defecto {DEFAULT_EXPERIMENT}).",
    )
    parser.add_argument(
        "--run-name",
        default=None,
        help=(
            "Filtra por tags.mlflow.runName; sin él se toma el más reciente "
            "de cada uno."
        ),
    )
    parser.add_argument(
        "--tracking-uri",
        default=None,
        help=(
            "Servidor de tracking; por defecto MLFLOW_TRACKING_URI o "
            f"{DEFAULT_TRACKING_URI}."
        ),
    )
    parser.add_argument(
        "--output",
        default=None,
        type=Path,
        help="Ruta del Markdown; si se omite, el informe sólo se imprime.",
    )
    args = parser.parse_args(argv)

    tracking_uri = resolve_tracking_uri(args.tracking_uri)
    import mlflow

    mlflow.set_tracking_uri(tracking_uri)
    try:
        experimento = mlflow.get_experiment_by_name(args.experiment)
    except Exception as exc:  # noqa: BLE001 - servidor de tracking inaccesible
        print(
            f"No se pudo consultar el experimento '{args.experiment}' en "
            f"{tracking_uri}: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    if experimento is None:
        print(
            f"El experimento '{args.experiment}' no existe en {tracking_uri}.",
            file=sys.stderr,
        )
        return 2

    try:
        runs = load_runs(experimento.experiment_id, args.run_name)
    except Exception as exc:  # noqa: BLE001 - servidor de tracking inaccesible
        print(
            f"No se pudieron leer las corridas: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    if not runs:
        detalle = f" para la corrida '{args.run_name}'" if args.run_name else ""
        print(
            f"El experimento '{args.experiment}' no tiene corridas{detalle}.",
            file=sys.stderr,
        )
        return 2

    casos: Dict[str, List[Dict[str, Any]]] = {}
    try:
        for run in runs:
            casos[run["run_id"]] = load_cases(experimento.experiment_id, run["run_id"])
    except Exception as exc:  # noqa: BLE001 - trazas ilegibles
        print(
            f"No se pudieron leer las trazas: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1

    markdown = render_experiment_markdown(args.experiment, runs, casos)
    if args.output is not None:
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(markdown + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"No se pudo escribir {args.output}: {exc}", file=sys.stderr)
            return 1
        print(f"Informe escrito en {args.output}", file=sys.stderr)

    try:
        print(markdown)
    except UnicodeEncodeError:
        print(
            "La consola no admite UTF-8; define PYTHONIOENCODING=utf-8 para "
            "ver el informe completo.",
            file=sys.stderr,
        )
        return 1
    print(
        f"MLflow: {tracking_uri} · experimento: {args.experiment}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
