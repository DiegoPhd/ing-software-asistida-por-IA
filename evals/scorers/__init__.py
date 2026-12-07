"""Scorers del arnés de evaluación de IncidentOps (Semana 4).

Reexporta los tres símbolos que consume `evals.run_dedup_eval`: los dos
scorers deterministas y la fábrica del juez. Importar este paquete importa
MLflow, pero no abre red ni exige credenciales; el proveedor sólo se invoca
cuando MLflow ejecuta el juez.
"""

from evals.scorers.dedup_scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    resolve_judge_model,
    short_circuit_strategy,
)

__all__ = [
    "build_dedup_rationale_judge",
    "duplicate_decision_exact",
    "resolve_judge_model",
    "short_circuit_strategy",
]
