"""DTOs de transporte del adaptador REST.

Los esquemas se mapean explícitamente desde y hacia el dominio; no contienen
reglas de negocio ni reutilizan los tipos del núcleo como contrato HTTP. El
documento de respuesta del triaje vive en `src.adapters.inbound.triage_contract`
porque lo comparten REST, CLI y MCP.
"""

from pydantic import BaseModel, ConfigDict


class TriageRequest(BaseModel):
    """Cuerpo de la petición de triaje de un reporte.

    No admite campos adicionales: un cuerpo fuera del contrato se rechaza con
    `422 TRIAGE_SOLICITUD_INVALIDA` en lugar de ignorarse en silencio (FR-020).
    """

    model_config = ConfigDict(extra="forbid")

    incident_id: str
    raw_text: str
