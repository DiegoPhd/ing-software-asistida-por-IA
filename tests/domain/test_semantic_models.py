"""Pruebas de los modelos semánticos puros del dominio (H005)."""

import dataclasses
from typing import get_args

import pytest

from src.domain.models import (
    DuplicateDetectionResult,
    IncidentStatus,
    SimilarIncidentMatch,
)


def test_similar_incident_match_es_inmutable() -> None:
    match = SimilarIncidentMatch(
        incident_id="INC-1001",
        title="Pasarela de pagos caída",
        component="payments",
        status="OPEN",
        similarity_score=0.91,
        snippet="Ningún comercio puede cobrar con tarjeta.",
    )

    with pytest.raises(dataclasses.FrozenInstanceError):
        match.title = "otro"  # type: ignore[misc]

    assert match.status == "OPEN"
    assert match.similarity_score == 0.91


def test_similar_incident_match_admite_el_estado_de_escalado() -> None:
    match = SimilarIncidentMatch(
        incident_id="INC-1002",
        title="Timeout del gateway",
        component="gateway",
        status="ESCALATION_REQUIRED",
        similarity_score=0.55,
        snippet="Pool de conexiones agotado.",
    )

    assert match.status == "ESCALATION_REQUIRED"


def test_duplicate_detection_result_es_inmutable_y_hashable() -> None:
    resultado = DuplicateDetectionResult(
        is_duplicate=True,
        duplicate_of=("INC-1001",),
        strategy="SEMANTIC",
        rationale="Mismo componente y texto equivalente.",
        candidate_ids=("INC-1001", "INC-1002"),
    )

    assert hash(resultado) == hash(resultado)
    assert resultado.duplicate_of == ("INC-1001",)

    with pytest.raises(dataclasses.FrozenInstanceError):
        resultado.is_duplicate = False  # type: ignore[misc]


def test_el_catalogo_de_estados_incluye_el_estado_semantico() -> None:
    assert set(get_args(IncidentStatus)) == {
        "OPEN",
        "IN_PROGRESS",
        "ESCALATION_REQUIRED",
        "RESOLVED",
        "CLOSED",
    }
