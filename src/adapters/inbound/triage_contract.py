"""Contrato de transporte compartido por REST, CLI y MCP para el triaje (H006).

Los tres adaptadores de entrada publican este único documento: ninguno usa
`asdict(TriageResult)`, que convertiría el `dataclass` del dominio en contrato de
facto y no normalizaría la tupla de contexto en una lista JSON. La estrategia se
tipa con los dos únicos literales publicables, de modo que el transporte
rechaza `"heuristic"` en lugar de publicar una degradación falsa (FR-002,
SC-010). Ningún DTO aplica reglas de negocio.
"""

from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict

from src.domain.triage_rules import TriageResult

TriageStrategy = Literal["langgraph_agent", "heuristic_fallback"]


class TriageResponse(BaseModel):
    """Documento canónico de `contracts/triage.schema.json`."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str
    severity: str
    component: str
    recommended_team: str
    rationale: str
    duplicate_group_key: Optional[str]
    strategy: TriageStrategy
    similar_incident_ids: List[str]


def to_triage_response(result: TriageResult) -> TriageResponse:
    """Mapea el resultado del dominio al documento de transporte del triaje."""
    return TriageResponse(
        incident_id=result.incident_id,
        severity=result.severity,
        component=result.component,
        recommended_team=result.recommended_team,
        rationale=result.rationale,
        duplicate_group_key=result.duplicate_group_key,
        strategy=result.strategy,
        similar_incident_ids=list(result.similar_incident_ids),
    )
