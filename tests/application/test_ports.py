"""Pruebas de contrato de los puertos semánticos de la aplicación (H005)."""

from typing import List, Optional

from src.application.ports import (
    DuplicateDetectorPort,
    IncidentSemanticSearchPort,
)
from src.domain.models import (
    DuplicateDetectionResult,
    Incident,
    IncidentStatus,
    SimilarIncidentMatch,
)


class _DobleCompleto:
    """Implementa ambos puertos con datos vacíos y sin E/S."""

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: IncidentStatus,
    ) -> None:
        return None

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> List[SimilarIncidentMatch]:
        return []

    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
        *,
        incident: Optional[Incident] = None,
    ) -> DuplicateDetectionResult:
        return DuplicateDetectionResult(
            is_duplicate=False,
            duplicate_of=(),
            strategy="STRUCTURAL",
            rationale="Sin candidatos.",
            candidate_ids=(),
        )


class _SoloBusqueda:
    """Doble incompleto: le falta indexar y detectar duplicados."""

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> List[SimilarIncidentMatch]:
        return []


def test_el_doble_completo_satisface_ambos_protocolos() -> None:
    doble = _DobleCompleto()

    assert isinstance(doble, IncidentSemanticSearchPort)
    assert isinstance(doble, DuplicateDetectorPort)


def test_un_doble_incompleto_no_satisface_el_protocolo_de_busqueda() -> None:
    assert not isinstance(_SoloBusqueda(), IncidentSemanticSearchPort)
    assert not isinstance(_SoloBusqueda(), DuplicateDetectorPort)
