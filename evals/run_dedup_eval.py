"""Evaluación comparativa del detector de duplicados con MLflow (Semana 4).

Ejecuta dos corridas sobre el mismo golden y el mismo corpus sembrado:

* `dedup_heuristic_baseline` con `HeuristicDuplicateDetector`, la regla
  estructural determinista de H003.
* `dedup_langgraph_agent` con `LangGraphDuplicateDetector`, recuperación
  semántica sobre pgvector y verificación con Gemini.

En ambas se usan los mismos scorers, de modo que la tabla final compara
métricas homogéneas. Los scorers son deterministas salvo el juez de anclaje,
que se omite con `--skip-judge` para iterar sin coste de modelo.

Uso (con `db-eval` y `mlflow` arriba: `docker compose --profile eval up -d
--wait` y el corpus sembrado con `python -m evals.seed_corpus`):

    uv run --env-file .env python -m evals.run_dedup_eval --skip-judge

Nunca modifica `src/`: sólo compone adaptadores existentes y los evalúa.
"""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import mlflow

from evals.scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    resolve_judge_model,
    short_circuit_strategy,
)
from evals.seed_corpus import prepare_eval_environment, resolve_eval_database_url
from src.domain.models import Incident
from src.domain.triage_rules import classify_impact

__all__ = [
    "DEDUP_DATASET_PATH",
    "DEFAULT_TRACKING_URI",
    "EXPERIMENT_NAME",
    "REFERENCE_CREATED_AT",
    "RUN_AGENT",
    "RUN_BASELINE",
    "load_dedup_dataset",
    "main",
    "predict_fn",
]

DEDUP_DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "dedup_golden.json"
EXPERIMENT_NAME = "incidentops-dedup-evals"
DEFAULT_TRACKING_URI = "http://localhost:5000"
REFERENCE_CREATED_AT = datetime(2026, 11, 5, 18, 0, 0)
RUN_BASELINE = "dedup_heuristic_baseline"
RUN_AGENT = "dedup_langgraph_agent"
DATASET_LABEL = "evals/datasets/dedup_golden.json"

# `mlflow.genai.evaluate` sólo inyecta las claves de `inputs` en `predict_fn`,
# así que el detector de la corrida activa se publica aquí. Las corridas son
# secuenciales: cada una lo reemplaza antes de llamar a `evaluate`.
_DETECTOR: Optional[Any] = None


def _usar_detector(detector: Any) -> None:
    """Publica el detector que usará `predict_fn` durante la corrida actual."""
    global _DETECTOR
    _DETECTOR = detector


def load_dedup_dataset(dataset_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Carga el golden y devuelve filas con `inputs` y `expectations`.

    Valida la forma mínima (lista de objetos con ambas claves) para fallar con
    un mensaje accionable ante un JSON corrupto. No abre red y no toca la base
    de datos. Los campos `case_id` y `category` no se publican como claves de
    fila; las `notes` viajan dentro de `expectations` y el juez las usa.
    """
    ruta = Path(dataset_path) if dataset_path is not None else DEDUP_DATASET_PATH
    crudo = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(crudo, list) or not crudo:
        raise ValueError(f"El dataset de duplicados debe ser una lista no vacía: {ruta}")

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


def predict_fn(
    incident_id: str,
    title: str,
    raw_text: str,
    duplicate_group_key: str,
) -> dict:
    """Ejecuta el detector activo y publica el veredicto como salida evaluable.

    Construye el `Incident` de contexto con `classify_impact` y un `created_at`
    fijo posterior al corpus sembrado (2026-11-05T18:00:00), de modo que la
    regla estructural pueda considerar previos a los ocho incidentes. El
    resultado se devuelve con listas, no tuplas, para que MLflow lo serialice.
    """
    if _DETECTOR is None:
        raise RuntimeError(
            "predict_fn requiere un detector configurado; usa main() o _usar_detector()."
        )

    triaje = classify_impact(incident_id, raw_text)
    contexto = Incident(
        incident_id=incident_id,
        title=title,
        component=triaje.component,
        severity=triaje.severity,
        status="OPEN",
        created_at=REFERENCE_CREATED_AT,
        resolved_at=None,
        raw_text=raw_text,
        recommended_team=triaje.recommended_team,
        duplicate_group_key=duplicate_group_key or None,
    )
    resultado = _DETECTOR.detect_open_duplicates(
        incident_id,
        title,
        raw_text,
        duplicate_group_key,
        incident=contexto,
    )
    return {
        "is_duplicate": resultado.is_duplicate,
        "duplicate_of": list(resultado.duplicate_of),
        "strategy": resultado.strategy,
        "rationale": resultado.rationale,
        "candidate_ids": list(resultado.candidate_ids),
    }


def _metricas_mean(resultado: Any) -> Dict[str, float]:
    """Extrae las métricas `*/mean` del resultado y las normaliza a `float`."""
    return {
        clave: float(valor)
        for clave, valor in (resultado.metrics or {}).items()
        if clave.endswith("/mean")
    }


def _ejecutar_corrida(
    nombre: str,
    detector: Any,
    data: List[Dict[str, Any]],
    scorers: List[Any],
    params: Dict[str, Any],
) -> Dict[str, float]:
    """Lanza una corrida de MLflow con su detector y devuelve sus medias."""
    _usar_detector(detector)
    with mlflow.start_run(run_name=nombre):
        mlflow.log_params(params)
        resultado = mlflow.genai.evaluate(
            data=data,
            scorers=scorers,
            predict_fn=predict_fn,
        )
    return _metricas_mean(resultado)


def _imprimir_comparativa(resultados: Dict[str, Dict[str, float]]) -> None:
    """Imprime la tabla de métricas `*/mean` con una columna por corrida."""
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
    scorers: List[Any] = [duplicate_decision_exact, short_circuit_strategy]
    if not skip_judge:
        scorers.append(build_dedup_rationale_judge())
    return scorers


def main(argv: Optional[List[str]] = None) -> int:
    """Prepara el entorno, lanza las dos corridas y resume las métricas.

    Exit 0 si ambas corridas terminan, 2 si falta `GEMINI_API_KEY` o el DSN de
    evaluación es inválido, y 1 ante cualquier fallo del servidor de MLflow, de
    la siembra o de la propia evaluación. El diagnóstico va a `stderr`; el
    resumen comparativo, a `stdout`.
    """
    parser = argparse.ArgumentParser(
        prog="python -m evals.run_dedup_eval",
        description=(
            "Compara la reserva heurística y el detector LangGraph de "
            "duplicados sobre el golden de evaluación."
        ),
    )
    parser.add_argument(
        "--skip-judge",
        action="store_true",
        help="Ejecuta sólo los scorers deterministas, sin el juez LLM de anclaje.",
    )
    args = parser.parse_args(argv)

    if not (os.getenv("GEMINI_API_KEY") or "").strip():
        print(
            "GEMINI_API_KEY no está definida: el detector LangGraph y el juez "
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
        data = load_dedup_dataset()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Dataset de duplicados inválido: {exc}", file=sys.stderr)
        return 1

    from src.adapters.outbound.factory import create_repository
    from src.adapters.outbound.langgraph_duplicate_detector import (
        LIMITE_CANDIDATOS,
        SIMILITUD_MINIMA,
        HeuristicDuplicateDetector,
        LangGraphDuplicateDetector,
    )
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

    repositorio = create_repository(eval_dsn)
    almacen = PgVectorIncidentSemanticStore(dsn=eval_dsn)
    scorers = _construir_scorers(args.skip_judge)
    etiqueta_juez = "skipped" if args.skip_judge else resolve_judge_model()

    params_comunes: Dict[str, Any] = {
        "dataset": DATASET_LABEL,
        "dataset_cases": len(data),
        "reference_created_at": REFERENCE_CREATED_AT.isoformat(timespec="seconds"),
        "judge": etiqueta_juez,
        "engine": "postgresql",
    }
    # Sólo el detector semántico usa recuperación: no se registran estos
    # parámetros en la línea base para no sugerir que influyen en ella.
    params_agente = {
        **params_comunes,
        "candidate_limit": LIMITE_CANDIDATOS,
        "min_similarity": SIMILITUD_MINIMA,
    }

    resultados: Dict[str, Dict[str, float]] = {}
    try:
        resultados[RUN_BASELINE] = _ejecutar_corrida(
            RUN_BASELINE,
            HeuristicDuplicateDetector(repositorio),
            data,
            scorers,
            {**params_comunes, "detector": "HeuristicDuplicateDetector"},
        )
        resultados[RUN_AGENT] = _ejecutar_corrida(
            RUN_AGENT,
            LangGraphDuplicateDetector(almacen, repositorio),
            data,
            scorers,
            {**params_agente, "detector": "LangGraphDuplicateDetector"},
        )
    except Exception as exc:  # noqa: BLE001 - una corrida fallida no resume nada
        print(
            f"La evaluación de duplicados falló: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1

    print(f"MLflow: {tracking_uri} · experimento: {EXPERIMENT_NAME}")
    _imprimir_comparativa(resultados)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
