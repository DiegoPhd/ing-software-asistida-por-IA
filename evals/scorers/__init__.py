"""Scorers del arnés de evaluación de IncidentOps (Semana 4).

Reexporta los símbolos que consumen `evals.run_dedup_eval` y
`evals.run_triage_eval`: los scorers deterministas de cada arnés y la fábrica
de su juez. Importar este paquete importa MLflow, pero no abre red ni exige
credenciales; el proveedor sólo se invoca cuando MLflow ejecuta el juez.
"""

from evals.scorers.dedup_scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    resolve_judge_model,
    short_circuit_strategy,
)
from evals.scorers.triage_scorers import (
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)

__all__ = [
    "build_dedup_rationale_judge",
    "build_triage_rationale_judge",
    "domain_contract_and_strategy",
    "duplicate_decision_exact",
    "resolve_judge_model",
    "severity_exact_match",
    "short_circuit_strategy",
    "team_exact_match",
]
