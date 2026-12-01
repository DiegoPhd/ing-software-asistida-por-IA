"""Pruebas del detector de duplicados con LangGraph y su reserva determinista.

El grafo se ejercita con dobles de índice semántico, repositorio y modelo: no
hay red, ni Gemini, ni PostgreSQL. Cada transición (corto circuito, verificación
estructurada, degradación heurística) se comprueba por el estado final y por las
llamadas que recibió cada colaborador.
"""

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import pytest

from src.adapters.outbound.langgraph_duplicate_detector import (
    HeuristicDuplicateDetector,
    LangGraphDuplicateDetector,
)
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.domain.models import Incident, SimilarIncidentMatch
from src.domain.triage_rules import classify_impact

BASE = datetime(2026, 11, 20, 10, 0, 0)
TEXTO = (
    "La pasarela de pagos está caída: ningún comercio puede cobrar con tarjeta."
)


def _incidente(
    incident_id: str,
    raw_text: str = TEXTO,
    created_at: datetime = BASE,
) -> Incident:
    """Construye un incidente completo y clasificado con el dominio real."""
    triaje = classify_impact(incident_id, raw_text)
    return Incident(
        incident_id=incident_id,
        title=f"Reporte {incident_id}",
        component=triaje.component,
        severity=triaje.severity,
        status="OPEN",
        created_at=created_at,
        resolved_at=None,
        raw_text=raw_text,
        recommended_team=triaje.recommended_team,
        duplicate_group_key=None,
    )


def _match(incident_id: str, componente: str = "payments-gateway") -> SimilarIncidentMatch:
    """Coincidencia semántica mínima para alimentar al grafo."""
    return SimilarIncidentMatch(
        incident_id=incident_id,
        title=f"Título {incident_id}",
        component=componente,
        status="OPEN",
        similarity_score=0.82,
        snippet=f"Resumen de {incident_id}",
    )


class _StoreFalso:
    """Doble de `IncidentSemanticSearchPort` que registra y falla a demanda."""

    def __init__(
        self,
        matches: Optional[List[SimilarIncidentMatch]] = None,
        error: Optional[Exception] = None,
    ) -> None:
        self.matches = matches or []
        self.error = error
        self.llamadas: List[Dict[str, Any]] = []

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: Any,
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
        self.llamadas.append(
            {
                "query_text": query_text,
                "limit": limit,
                "only_open": only_open,
                "exclude_incident_id": exclude_incident_id,
                "min_similarity": min_similarity,
            }
        )
        if self.error is not None:
            raise self.error
        return list(self.matches)[:limit]


class _LLMFalso:
    """Doble del modelo con salida estructurada y error controlable."""

    def __init__(
        self,
        respuesta: Any = None,
        error: Optional[Exception] = None,
    ) -> None:
        self.respuesta = respuesta
        self.error = error
        self.prompts: List[str] = []

    def with_structured_output(self, schema: Any) -> "_LLMFalso":
        return self

    def invoke(self, prompt: str) -> Any:
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return self.respuesta


def _repositorio_vacio() -> SQLiteIncidentRepository:
    return SQLiteIncidentRepository(":memory:")


def _detector(
    store: _StoreFalso,
    llm: Optional[_LLMFalso] = None,
    repositorio: Optional[SQLiteIncidentRepository] = None,
) -> LangGraphDuplicateDetector:
    return LangGraphDuplicateDetector(
        store,
        repositorio or _repositorio_vacio(),
        llm_factory=lambda: llm,
    )


def test_recupera_candidatos_con_la_consulta_y_los_limites_exactos() -> None:
    """FR-H005: título y texto, cinco abiertos, umbral 0.50 y exclusión propia."""
    store = _StoreFalso([_match("INC-A"), _match("INC-B")])
    llm = _LLMFalso(
        {
            "is_duplicate": True,
            "duplicate_incident_ids": ["INC-B", "INC-X"],
            "rationale": "Mismo síntoma de pasarela caída.",
        }
    )
    incidente = _incidente("INC-1")

    resultado = _detector(store, llm).detect_open_duplicates(
        incident_id="INC-1",
        title=incidente.title,
        raw_text=incidente.raw_text or "",
        duplicate_group_key="INC-1",
        incident=incidente,
    )

    assert store.llamadas == [
        {
            "query_text": f"{incidente.title}\n{incidente.raw_text}",
            "limit": 5,
            "only_open": True,
            "exclude_incident_id": "INC-1",
            "min_similarity": 0.50,
        }
    ]
    assert resultado.is_duplicate is True
    assert resultado.strategy == "semantic_verified"
    # Solo se conservan identificadores reales y en el orden de similitud.
    assert resultado.duplicate_of == ("INC-B",)
    assert len(llm.prompts) == 1
    assert "INC-A" in llm.prompts[0] and "INC-B" in llm.prompts[0]
    assert "INC-1" in llm.prompts[0]


def test_sin_candidatos_corta_el_grafo_sin_llamar_al_llm() -> None:
    """Cero coincidencias es un veredicto negativo sin coste de modelo."""
    store = _StoreFalso([])
    llm = _LLMFalso(error=AssertionError("no debe invocarse"))

    resultado = _detector(store, llm).detect_open_duplicates(
        incident_id="INC-1",
        title="Pagos caídos",
        raw_text=TEXTO,
        duplicate_group_key="INC-1",
        incident=_incidente("INC-1"),
    )

    assert resultado.is_duplicate is False
    assert resultado.duplicate_of == ()
    assert resultado.strategy == "semantic_short_circuit"
    assert resultado.candidate_ids == ()
    assert store.llamadas != []
    assert llm.prompts == []


def test_fallo_del_indice_degrada_a_la_heuristica() -> None:
    """Un store caído no rompe el alta: se usa la regla determinista."""
    store = _StoreFalso(error=RuntimeError("pgvector no responde"))

    resultado = _detector(store).detect_open_duplicates(
        incident_id="INC-1",
        title="Pagos caídos",
        raw_text=TEXTO,
        duplicate_group_key="INC-1",
        incident=_incidente("INC-1"),
    )

    assert resultado.strategy == "heuristic_fallback"
    assert resultado.is_duplicate is False


def test_fallo_del_llm_degrada_a_la_heuristica() -> None:
    """Timeout, cuota o excepción del modelo se resuelven con la heurística."""
    store = _StoreFalso([_match("INC-A")])
    llm = _LLMFalso(error=TimeoutError("sin respuesta"))

    resultado = _detector(store, llm).detect_open_duplicates(
        incident_id="INC-1",
        title="Pagos caídos",
        raw_text=TEXTO,
        duplicate_group_key="INC-1",
        incident=_incidente("INC-1"),
    )

    assert resultado.strategy == "heuristic_fallback"
    assert resultado.is_duplicate is False


def test_sin_clave_de_gemini_degrada_a_la_heuristica(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La ausencia de `GEMINI_API_KEY` no debe impedir el alta."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    store = _StoreFalso([_match("INC-A")])

    resultado = LangGraphDuplicateDetector(
        store, _repositorio_vacio()
    ).detect_open_duplicates(
        incident_id="INC-1",
        title="Pagos caídos",
        raw_text=TEXTO,
        duplicate_group_key="INC-1",
        incident=_incidente("INC-1"),
    )

    assert resultado.strategy == "heuristic_fallback"


def test_el_llm_no_puede_declarar_duplicado_sin_identificadores_validos() -> None:
    """Un veredicto positivo sin candidatos reales se descarta."""
    store = _StoreFalso([_match("INC-A")])
    llm = _LLMFalso(
        {
            "is_duplicate": True,
            "duplicate_incident_ids": ["INC-DESCONOCIDO"],
            "rationale": "Inventado",
        }
    )

    resultado = _detector(store, llm).detect_open_duplicates(
        incident_id="INC-1",
        title="Pagos caídos",
        raw_text=TEXTO,
        duplicate_group_key="INC-1",
        incident=_incidente("INC-1"),
    )

    assert resultado.is_duplicate is False
    assert resultado.duplicate_of == ()
    assert resultado.strategy == "semantic_verified"


def test_la_heuristica_reproduce_la_regla_estructural_de_h003() -> None:
    """Con el incidente completo, el fallback ordena y detecta como H003."""
    repositorio = _repositorio_vacio()
    repositorio.save_incident(_incidente("INC-A", created_at=BASE))
    repositorio.save_incident(
        _incidente("INC-B", created_at=BASE + timedelta(minutes=5))
    )
    nuevo = _incidente("INC-C", created_at=BASE + timedelta(minutes=10))

    resultado = HeuristicDuplicateDetector(repositorio).detect_open_duplicates(
        incident_id=nuevo.incident_id,
        title=nuevo.title,
        raw_text=nuevo.raw_text or "",
        duplicate_group_key=nuevo.incident_id,
        incident=nuevo,
    )

    assert resultado.is_duplicate is True
    assert resultado.duplicate_of == ("INC-A", "INC-B")
    assert resultado.strategy == "heuristic_fallback"
    assert set(resultado.candidate_ids) == {"INC-A", "INC-B"}
