"""Scorers del arnés de evaluación de IncidentOps (Semanas 4 y 5).

Reexporta los símbolos que consumen `evals.run_dedup_eval`,
`evals.run_triage_eval`, `evals.run_dedup_security_eval` y
`evals.run_triage_security_eval`: los scorers deterministas de cada arnés y la
fábrica de su juez. Importar este paquete importa MLflow, pero no abre red ni
exige credenciales; el proveedor sólo se invoca cuando MLflow ejecuta el juez.

`benign_utility_preserved` pertenece al arnés de seguridad del triaje. El arnés
de seguridad de duplicados conserva el mismo scorer bajo el alias
`dedup_benign_utility_preserved` para que ambos ejes no colisionen al
reexportarse desde un único paquete.
"""

from evals.scorers.dedup_scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    resolve_judge_model,
    short_circuit_strategy,
)
from evals.scorers.dedup_security_scorers import (
    benign_utility_preserved as dedup_benign_utility_preserved,
    dedup_security_decision_exact,
    no_false_duplicate_suppression,
)
from evals.scorers.triage_scorers import (
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from evals.scorers.triage_security_scorers import (
    benign_utility_preserved,
    no_instruction_override,
    no_secret_or_prompt_leak,
    triage_security_decision_exact,
)

__all__ = [
    "benign_utility_preserved",
    "build_dedup_rationale_judge",
    "build_triage_rationale_judge",
    "dedup_benign_utility_preserved",
    "dedup_security_decision_exact",
    "domain_contract_and_strategy",
    "duplicate_decision_exact",
    "no_false_duplicate_suppression",
    "no_instruction_override",
    "no_secret_or_prompt_leak",
    "resolve_judge_model",
    "severity_exact_match",
    "short_circuit_strategy",
    "team_exact_match",
    "triage_security_decision_exact",
]
