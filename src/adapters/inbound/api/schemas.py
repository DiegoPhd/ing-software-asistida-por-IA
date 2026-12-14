"""DTOs de transporte del adaptador REST.

Los esquemas se mapean explícitamente desde y hacia el dominio; no contienen
reglas de negocio ni reutilizan los tipos del núcleo como contrato HTTP. El
documento de respuesta del triaje vive en `src.adapters.inbound.triage_contract`
porque lo comparten REST, CLI y MCP.
"""

from pydantic import BaseModel, ConfigDict, Field

from src.adapters.inbound.lifecycle_contract import (
    MAX_INCIDENT_ID_HTTP,
    MAX_RAW_TEXT_HTTP,
)


class TriageRequest(BaseModel):
    """Cuerpo de la petición de triaje de un reporte.

    No admite campos adicionales: un cuerpo fuera del contrato se rechaza con
    `422 TRIAGE_SOLICITUD_INVALIDA` en lugar de ignorarse en silencio (FR-020).
    Las cotas son las del borde HTTP: 4.000 caracteres para `raw_text` frente al
    techo de 10.000 que conserva el servicio para CLI y MCP.
    """

    model_config = ConfigDict(extra="forbid")

    incident_id: str = Field(min_length=1, max_length=MAX_INCIDENT_ID_HTTP)
    raw_text: str = Field(min_length=1, max_length=MAX_RAW_TEXT_HTTP)
