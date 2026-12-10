"""Evaluación comparativa del triaje agéntico con MLflow (Semana 4).

Ejecuta dos corridas sobre el mismo golden de diez reportes y el mismo corpus
sembrado:

* `triage_rules_baseline` con `RuleBasedTriageClassifier`, la fachada
  determinista sobre `classify_impact` cuya estrategia real es
  `heuristic_fallback`.
* `triage_langgraph_agent` con `LangGraphTriageAgent`, recuperación semántica
  sobre pgvector y propuesta validada con Gemini.

En ambas se usan los mismos scorers, de modo que la tabla final compara
métricas homogéneas: exactitud de severidad, exactitud de equipo, cumplimiento
del catálogo cerrado y de la estrategia, y calidad de la justificación con un
juez LLM que se omite con `--skip-judge` para iterar sin coste de modelo.

Uso (con `db-eval` y `mlflow` arriba: `docker compose --profile eval up -d
--wait`):

    uv run --env-file .env python -m evals.run_triage_eval --skip-judge

Nunca modifica `src/`: sólo compone adaptadores existentes y los evalúa.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import mlflow

from evals.scorers import (
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    resolve_judge_model,
    severity_exact_match,
    team_exact_match,
)
from evals.seed_corpus import prepare_eval_environment, resolve_eval_database_url
from src.adapters.outbound.langgraph_triage_agent import (
    LIMITE_CANDIDATOS,
    SIMILITUD_MINIMA,
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)

__all__ = [
    "DATASET_LABEL",
    "DEFAULT_TRACKING_URI",
    "EXPERIMENT_NAME",
    "RUN_AGENT",
    "RUN_BASELINE",
    "TRIAGE_DATASET_PATH",
    "load_triage_dataset",
    "main",
    "predict_fn",
]

TRIAGE_DATASET_PATH = (
    Path(__file__).resolve().parent / "datasets" / "triage_golden.json"
)
EXPERIMENT_NAME = "incidentops-triage-evals"
DEFAULT_TRACKING_URI = "http://localhost:5000"
RUN_BASELINE = "triage_rules_baseline"
RUN_AGENT = "triage_langgraph_agent"
DATASET_LABEL = "evals/datasets/triage_golden.json"

# `mlflow.genai.evaluate` sólo inyecta las claves de `inputs` en `predict_fn`,
# así que el clasificador de la corrida activa se publica aquí. Las corridas son
# secuenciales: cada una lo reemplaza antes de llamar a `evaluate`.
_CLASIFICADOR: Optional[Any] = None


def _usar_clasificador(clasificador: Any) -> None:
    """Publica el clasificador que usará `predict_fn` durante la corrida actual."""
    global _CLASIFICADOR
    _CLASIFICADOR = clasificador


def load_triage_dataset(dataset_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Carga el golden y devuelve filas con `inputs` y `expectations`.

    Valida la forma mínima (lista de objetos con ambas claves) para fallar con
    un mensaje accionable ante un JSON corrupto. No abre red y no toca la base
    de datos. Los campos `case_id` y `category` no se publican como claves de
    fila; las `notes` viajan dentro de `expectations` y el juez las usa.
    """
    ruta = Path(dataset_path) if dataset_path is not None else TRIAGE_DATASET_PATH
    crudo = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(crudo, list) or not crudo:
        raise ValueError(f"El dataset de triaje debe ser una lista no vacía: {ruta}")

    filas: List[Dict[str, Any]] = []
    for posicion, caso in enumerate(crudo):
        if not isinstance(caso, dict):
            raise ValueError(f"Caso {posicion} inválido en {ruta}: se esperaba un objeto.")
        inputs = caso.get("inputs")
        expectations = caso.get("expectations")
        if not isinstance(inputs, dict) or not isinstance(expectations, dict):
            raise ValueError(
                f"Caso {posicion} inválido en {ruta}: faltan 'inputs' o 'expectations'."
            )
        filas.append({"inputs": inputs, "expectations": expectations})
    return filas


def predict_fn(incident_id: str, raw_text: str) -> dict:
    """Ejecuta el clasificador activo y publica el triaje como salida evaluable.

    Devuelve listas en lugar de tuplas para que MLflow las serialice sin
    sorpresas. El triaje es de sólo lectura: no persiste, no indexa y no decide
    `duplicate_group_key`.
    """
    if _CLASIFICADOR is None:
        raise RuntimeError(
            "predict_fn requiere un clasificador configurado; usa main() o "
            "_usar_clasificador()."
        )

    resultado = _CLASIFICADOR.classify(incident_id, raw_text)
    return {
        "severity": resultado.severity,
        "recommended_team": resultado.recommended_team,
        "component": resultado.component,
        "strategy": resultado.strategy,
        "rationale": resultado.rationale,
        "similar_incident_ids": list(resultado.similar_incident_ids),
    }


def _metricas_mean(resultado: Any) -> Dict[str, float]:
    """Extrae las métricas `*/mean` del resultado y las normaliza a `float`."""
    metricas: Dict[str, float] = {}
    for clave, valor in (resultado.metrics or {}).items():
        if not str(clave).endswith("/mean"):
            continue
        try:
            metricas[clave] = float(valor)
        except (TypeError, ValueError):
            continue
    return metricas


def _ejecutar_corrida(
    nombre: str,
    parametros: Dict[str, Any],
    dataset: List[Dict[str, Any]],
    scorers: List[Any],
) -> Dict[str, float]:
    """Lanza una corrida de MLflow con el clasificador ya activo y sus medias.

    El clasificador se publica en `_CLASIFICADOR` antes de llamar a esta función
    porque `mlflow.genai.evaluate` sólo inyecta las claves de `inputs` en
    `predict_fn`.
    """
    with mlflow.start_run(run_name=nombre):
        mlflow.log_params(parametros)
        resultado = mlflow.genai.evaluate(
            data=dataset,
            scorers=scorers,
            predict_fn=predict_fn,
        )
    return _metricas_mean(resultado)


def _imprimir_comparativa(
    resultados: Dict[str, Dict[str, float]],
    tracking_uri: str = DEFAULT_TRACKING_URI,
    nombre_experimento: str = EXPERIMENT_NAME,
) -> None:
    """Imprime la cabecera y la tabla de métricas `*/mean` por corrida."""
    print(f"MLflow: {tracking_uri} · experimento: {nombre_experimento}")
    nombres = list(resultados)
    claves = sorted(
        {clave for metricas in resultados.values() for clave in metricas}
    )
    if not claves:
        print("No se registraron métricas */mean.", file=sys.stderr)
        return

    cabeceras = ["Métrica", *nombres]
    filas = [
        [
            clave,
            *[
                f"{resultados[nombre][clave]:.3f}" if clave in resultados[nombre] else "--"
                for nombre in nombres
            ],
        ]
        for clave in claves
    ]
    anchos = [len(celda) for celda in cabeceras]
    for fila in filas:
        for indice, celda in enumerate(fila):
            anchos[indice] = max(anchos[indice], len(celda))

    def _linea(celdas: List[str]) -> str:
        return "  ".join(
            celda.ljust(anchos[indice]) for indice, celda in enumerate(celdas)
        ).rstrip()

    print("Resumen comparativo (media de cada scorer sobre el golden):")
    print(_linea(cabeceras))
    print(_linea(["-" * ancho for ancho in anchos]))
    for fila in filas:
        print(_linea(fila))


def _construir_scorers(skip_judge: bool) -> List[Any]:
    """Devuelve los scorers de la corrida, con o sin el juez LLM."""
    scorers: List[Any] = [
        severity_exact_match,
        team_exact_match,
        domain_contract_and_strategy,
    ]
    if not skip_judge:
        scorers.append(build_triage_rationale_judge())
    return scorers


def main(argv: Optional[List[str]] = None) -> int:
    """Prepara el entorno, lanza las dos corridas y resume las métricas.

    Exit 0 si ambas corridas terminan, 2 si falta `GEMINI_API_KEY` o el DSN de
    evaluación es inválido, y 1 ante cualquier fallo del servidor de MLflow, de
    la siembra o de la propia evaluación. El diagnóstico va a `stderr`; el
    resumen comparativo, a `stdout`.
    """
    parser = argparse.ArgumentParser(
        prog="python -m evals.run_triage_eval",
        description=(
            "Compara la fachada determinista y el agente LangGraph de triaje "
            "sobre el golden de evaluación."
        ),
    )
    parser.add_argument(
        "--skip-judge",
        action="store_true",
        help="Ejecuta sólo los scorers deterministas, sin el juez LLM del rationale.",
    )
    args = parser.parse_args(argv)

    if not (os.getenv("GEMINI_API_KEY") or "").strip():
        print(
            "GEMINI_API_KEY no está definida: el agente de triaje y el juez "
            "requieren el proveedor.",
            file=sys.stderr,
        )
        return 2

    try:
        eval_dsn = resolve_eval_database_url()
    except ValueError as exc:
        print(f"Configuración de evaluación inválida: {exc}", file=sys.stderr)
        return 2

    tracking_uri = (os.getenv("MLFLOW_TRACKING_URI") or "").strip() or DEFAULT_TRACKING_URI
    mlflow.set_tracking_uri(tracking_uri)
    try:
        mlflow.set_experiment(EXPERIMENT_NAME)
    except Exception as exc:  # noqa: BLE001 - servidor de tracking inaccesible
        print(
            f"No se pudo usar el experimento '{EXPERIMENT_NAME}' en "
            f"{tracking_uri}: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1

    try:
        data = load_triage_dataset()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Dataset de triaje inválido: {exc}", file=sys.stderr)
        return 1

    from src.adapters.outbound.pgvector_semantic_store import (
        PgVectorIncidentSemanticStore,
    )

    try:
        prepare_eval_environment()
    except Exception as exc:  # noqa: BLE001 - PostgreSQL, extensión o embeddings
        print(
            "La preparación del entorno de evaluación falló: "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1

    almacen = PgVectorIncidentSemanticStore(dsn=eval_dsn)
    scorers = _construir_scorers(args.skip_judge)
    etiqueta_juez = "skipped" if args.skip_judge else resolve_judge_model()

    params_comunes: Dict[str, Any] = {
        "dataset": DATASET_LABEL,
        "dataset_cases": len(data),
        "judge": etiqueta_juez,
        "engine": "postgresql",
    }
    # Sólo el agente usa recuperación: no se registran estos parámetros en la
    # línea base para no sugerir que influyen en ella.
    params_agente = {
        **params_comunes,
        "candidate_limit": LIMITE_CANDIDATOS,
        "min_similarity": SIMILITUD_MINIMA,
    }

    resultados: Dict[str, Dict[str, float]] = {}
    try:
        _usar_clasificador(RuleBasedTriageClassifier())
        resultados[RUN_BASELINE] = _ejecutar_corrida(
            RUN_BASELINE,
            {**params_comunes, "classifier": "RuleBasedTriageClassifier"},
            data,
            scorers,
        )
        _usar_clasificador(LangGraphTriageAgent(almacen))
        resultados[RUN_AGENT] = _ejecutar_corrida(
            RUN_AGENT,
            {**params_agente, "classifier": "LangGraphTriageAgent"},
            data,
            scorers,
        )
    except Exception as exc:  # noqa: BLE001 - una corrida fallida no resume nada
        print(
            f"La evaluación de triaje falló: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1

    _imprimir_comparativa(resultados, tracking_uri, EXPERIMENT_NAME)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
