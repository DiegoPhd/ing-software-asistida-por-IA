"""Puertos de salida de la capa de aplicación (Constitución §IV).

`IncidentRepositoryPort` conserva la firma de H002 y precisa la semántica de
escritura; `ClockPort` incorpora el reloj como puerto secundario cuando el caso
de uso debe resolver el instante actual (H003). `IncidentSemanticSearchPort` y
`DuplicateDetectorPort` añaden la recuperación semántica y el veredicto de
duplicados sin acoplar la aplicación a pgvector ni a un proveedor de LLM.
`TriageClassifierPort` (H006) declara la clasificación como puerto, de modo que
la vía agéntica y el respaldo determinista son intercambiables sin que la
aplicación conozca LangGraph, Gemini ni el entorno.
"""

from datetime import datetime
from typing import Optional, Protocol, Sequence, runtime_checkable

from src.domain.models import (
    DuplicateDetectionResult,
    Incident,
    IncidentStatus,
    SimilarIncidentMatch,
)
from src.domain.triage_rules import TriageResult


@runtime_checkable
class IncidentRepositoryPort(Protocol):
    """Contrato persistido que debe cumplir todo adaptador de incidentes."""

    def save_incident(self, incident: Incident) -> None:
        """Inserta un incidente validado y rechaza el conflicto de identificador.

        Nunca reemplaza ni fusiona: un identificador ya almacenado se informa
        como conflicto para que el alta no sobrescriba el incidente previo
        (FR-008/FR-016).
        """
        ...

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        """Devuelve el incidente con ese identificador, o `None`."""
        ...

    def find_open_duplicates(self, incident: Incident) -> Sequence[Incident]:
        """Candidatos activos del mismo componente, sin similitud (H003)."""
        ...

    def list_active_incidents(
        self, component_filter: Optional[str]
    ) -> Sequence[Incident]:
        """Incidentes OPEN/IN_PROGRESS, opcionalmente de un componente."""
        ...

    def check_health(self) -> bool:
        """Señal de conectividad del almacenamiento."""
        ...


@runtime_checkable
class ClockPort(Protocol):
    """Reloj inyectable para resolver el instante de la solicitud una sola vez."""

    def now(self) -> datetime:
        """Devuelve el instante actual como fecha naive local."""
        ...


@runtime_checkable
class IncidentSemanticSearchPort(Protocol):
    """Índice semántico de incidentes: indexación y recuperación por similitud."""

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: IncidentStatus,
    ) -> None:
        """Indexa o reindexa un incidente en el almacén vectorial.

        La operación es idempotente por `incident_id`: volver a indexar el
        mismo incidente actualiza sus datos y su vector, nunca duplica filas.
        """
        ...

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        """Devuelve los incidentes más similares ordenados por similitud coseno.

        `only_open` restringe a los estados abiertos del índice; `limit` acota
        el resultado y `min_similarity` descarta coincidencias por debajo del
        umbral. `exclude_incident_id` permite omitir el propio incidente.
        """
        ...


@runtime_checkable
class TriageClassifierPort(Protocol):
    """Clasificador de reportes: vía agéntica o respaldo determinista (H006).

    La firma no menciona LangGraph, Gemini, Pydantic ni tipos de transporte: la
    aplicación elige una implementación en la raíz de composición y aquí sólo
    conoce el contrato. La conformidad es estructural, de modo que la fachada
    determinista y el agente lo satisfacen sin heredar.
    """

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """Clasifica un reporte validado y declara la estrategia aplicada."""
        ...


@runtime_checkable
class DuplicateDetectorPort(Protocol):
    """Detector de duplicados abiertos, semántico o determinista."""

    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
        *,
        incident: Optional[Incident] = None,
    ) -> DuplicateDetectionResult:
        """Evalúa si el incidente entrante duplica a otro incidente abierto.

        El resultado es informativo: nunca modifica, fusiona ni reasigna el
        incidente previo. La estrategia y la justificación quedan auditadas en
        el propio resultado. `incident` es el contexto completo del alta; los
        detectores deterministas lo usan para reproducir la regla estructural
        exacta (componente, severidad y `created_at`) sin reconstruir el
        incidente a partir de aproximaciones.
        """
        ...
