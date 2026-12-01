"""Pruebas del adaptador de triaje agéntico con LangGraph y su respaldo.

El grafo se ejercita con dobles: un LLM falso determinista inyectado por
`llm_factory` y un índice semántico en memoria. Ninguna prueba abre red,
Gemini, PostgreSQL ni Docker.
"""

import re
import threading
from typing import Any, Dict, List, Optional

import pytest

from src.adapters.outbound.langgraph_triage_agent import LangGraphTriageAgent
from src.domain.models import SimilarIncidentMatch
from src.domain.severity import COMPONENT_TEAM, team_for_component
from src.domain.triage_rules import classify_impact

REPORTE = (
    "no podemos cobrar a nadie: el checkout se queda cargando y ningún cliente "
    "completa su compra"
)

REPORTE_P0 = (
    "La pasarela de pagos está caída: ningún comercio puede cobrar con tarjeta."
)

PROPUESTA = {
    "severity": "P0",
    "component": "payments-gateway",
    "recommended_team": "Backend-Core",
    "rationale": "  La caída total del cobro impide completar las compras.  ",
}


class _LLMFalso:
    """Doble del modelo con salida estructurada y error controlable."""

    def __init__(
        self,
        respuesta: Any = None,
        error: Optional[BaseException] = None,
    ) -> None:
        self.respuesta = dict(PROPUESTA) if respuesta is None else respuesta
        self.error = error
        self.prompts: List[str] = []

    def with_structured_output(self, _schema: Any) -> "_LLMFalso":
        return self

    def invoke(self, prompt: str) -> Any:
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return self.respuesta


class _AlmacenFalso:
    """Doble de `IncidentSemanticSearchPort` que registra la consulta."""

    def __init__(self, matches: Optional[List[SimilarIncidentMatch]] = None) -> None:
        self.matches = list(matches or [])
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
        """Devuelve el historial configurado sin aplicar `limit`.

        El doble puede devolver duplicados o más elementos de los pedidos para
        comprobar que el adaptador normaliza el contexto (FR-003).
        """
        self.llamadas.append(
            {
                "query_text": query_text,
                "limit": limit,
                "only_open": only_open,
                "exclude_incident_id": exclude_incident_id,
                "min_similarity": min_similarity,
            }
        )
        return list(self.matches)


def _agente(
    almacen: Optional[_AlmacenFalso] = None,
    llm: Optional[_LLMFalso] = None,
) -> LangGraphTriageAgent:
    return LangGraphTriageAgent(almacen, llm_factory=lambda: llm)


def test_la_propuesta_valida_produce_el_resultado_agentico() -> None:
    """FR-007: la propuesta válida se publica con el equipo canónico."""
    llm = _LLMFalso()

    resultado = _agente(_AlmacenFalso(), llm).classify("INC-6001", REPORTE)

    assert resultado.incident_id == "INC-6001"
    assert resultado.severity == "P0"
    assert resultado.component == "payments-gateway"
    assert resultado.recommended_team == team_for_component("payments-gateway")
    assert resultado.rationale == "La caída total del cobro impide completar las compras."
    assert resultado.strategy == "langgraph_agent"
    assert resultado.similar_incident_ids == ()
    assert len(llm.prompts) == 1


def test_el_prompt_copia_el_catalogo_del_dominio_y_acota_los_candidatos() -> None:
    """FR-007/D15: criterios, catálogo del dominio, reporte delimitado y contexto."""
    estado: Dict[str, Any] = {
        "incident_id": "INC-6002",
        "raw_text": REPORTE,
        "candidates": [
            SimilarIncidentMatch(
                incident_id="INC-4101",
                title="El checkout no completa pagos desde esta mañana",
                component="payments-gateway",
                status="RESOLVED",
                similarity_score=0.87,
                snippet="x" * 500,
            )
        ],
    }

    prompt = LangGraphTriageAgent._construir_prompt(estado)

    for criterio in ("P0", "P1", "P2", "P3"):
        assert criterio in prompt
    catalogo = dict(
        re.findall(r"^- ([a-z-]+) → (\S+)$", prompt, flags=re.MULTILINE)
    )
    assert catalogo == {
        componente: team_for_component(componente) for componente in COMPONENT_TEAM
    }
    assert "<<<REPORTE>>>" in prompt
    assert "<<<FIN>>>" in prompt
    assert REPORTE in prompt
    for dato in (
        "INC-4101",
        "El checkout no completa pagos desde esta mañana",
        "payments-gateway",
        "RESOLVED",
        "0.8700",
    ):
        assert dato in prompt
    assert "x" * 400 in prompt
    assert "x" * 401 not in prompt


# ---------------------------------------------------------------------------
# US3 · Respaldo determinista ante fallos o propuestas inválidas (FR-008)
# ---------------------------------------------------------------------------


def _match(incident_id: str) -> SimilarIncidentMatch:
    """Coincidencia semántica mínima para alimentar el contexto del grafo."""
    return SimilarIncidentMatch(
        incident_id=incident_id,
        title=f"Reporte {incident_id}",
        component="payments-gateway",
        status="RESOLVED",
        similarity_score=0.83,
        snippet=f"Resumen de {incident_id}",
    )


@pytest.mark.parametrize(
    "propuesta",
    [
        pytest.param(
            {
                "severity": "P9",
                "component": "payments-gateway",
                "recommended_team": "Backend-Core",
                "rationale": "Severidad fuera del catálogo.",
            },
            id="severidad-fuera-del-catalogo",
        ),
        pytest.param(
            {
                "severity": "P0",
                "component": "checkout-ui",
                "recommended_team": "Backend-Core",
                "rationale": "Componente fuera del catálogo.",
            },
            id="componente-fuera-del-catalogo",
        ),
        pytest.param(
            {
                "severity": "P0",
                "component": "payments-gateway",
                "recommended_team": "Platform-SRE",
                "rationale": "Equipo incoherente con el componente.",
            },
            id="equipo-incoherente",
        ),
        pytest.param(
            {
                "severity": "P0",
                "component": "payments-gateway",
                "recommended_team": "Backend-Core",
                "rationale": "   ",
            },
            id="rationale-vacio",
        ),
        pytest.param(
            {
                "severity": "P0",
                "component": "payments-gateway",
                "recommended_team": "Backend-Core",
            },
            id="respuesta-incompleta",
        ),
    ],
)
def test_una_propuesta_invalida_activa_el_respaldo(propuesta: Dict[str, str]) -> None:
    """FR-023: la salida del modelo es una propuesta no confiable."""
    resultado = _agente(_AlmacenFalso(), _LLMFalso(respuesta=propuesta)).classify(
        "INC-6004", REPORTE
    )

    assert resultado.strategy == "heuristic_fallback"
    assert (resultado.severity, resultado.component) == ("P2", "reporting-api")
    assert resultado.recommended_team == team_for_component("reporting-api")
    assert resultado.rationale


def test_el_error_del_proveedor_activa_el_respaldo_determinista() -> None:
    """FR-008/FR-009: el fallo del proveedor no se propaga y degrada igual."""
    llm = _LLMFalso(error=TimeoutError("tiempo agotado"))

    resultado = _agente(_AlmacenFalso(), llm).classify("INC-6005", REPORTE_P0)

    esperado = classify_impact("INC-6005", REPORTE_P0)
    assert resultado.strategy == "heuristic_fallback"
    assert resultado.severity == esperado.severity == "P0"
    assert resultado.component == esperado.component == "payments-gateway"
    assert resultado.recommended_team == esperado.recommended_team


def test_el_respaldo_conserva_los_identificadores_recuperados() -> None:
    """D8: el contexto es independiente de quién clasifica."""
    almacen = _AlmacenFalso([_match("INC-4101"), _match("INC-4102")])
    llm = _LLMFalso(error=RuntimeError("cuota agotada"))

    resultado = _agente(almacen, llm).classify("INC-6006", REPORTE)

    assert resultado.strategy == "heuristic_fallback"
    assert resultado.similar_incident_ids == ("INC-4101", "INC-4102")


# ---------------------------------------------------------------------------
# US2 · Recuperación de contexto histórico (FR-003/FR-004/FR-005)
# ---------------------------------------------------------------------------


def test_la_recuperacion_usa_los_parametros_del_contrato() -> None:
    """FR-004: abiertos y resueltos, tres resultados, umbral 0.45 y exclusión."""
    almacen = _AlmacenFalso([_match("INC-4101")])

    resultado = _agente(almacen, _LLMFalso()).classify("INC-6002", REPORTE)

    assert almacen.llamadas == [
        {
            "query_text": REPORTE,
            "limit": 3,
            "only_open": False,
            "exclude_incident_id": "INC-6002",
            "min_similarity": 0.45,
        }
    ]
    assert resultado.similar_incident_ids == ("INC-4101",)
    assert resultado.strategy == "langgraph_agent"


def test_el_contexto_se_deduplica_se_recorta_y_excluye_el_propio_incidente() -> None:
    """FR-003: máximo tres, sin repetidos, orden del puerto y sin el propio id."""
    almacen = _AlmacenFalso(
        [
            _match("INC-6002"),
            _match("INC-4101"),
            _match("INC-4101"),
            _match("INC-4102"),
            _match("INC-4103"),
            _match("INC-4104"),
        ]
    )

    resultado = _agente(almacen, _LLMFalso()).classify("INC-6002", REPORTE)

    assert resultado.similar_incident_ids == ("INC-4101", "INC-4102", "INC-4103")


def test_sin_almacen_no_hay_recuperacion_ni_degradacion() -> None:
    """FR-025: sin índice el agente clasifica con el texto del reporte."""
    llm = _LLMFalso()

    resultado = LangGraphTriageAgent(None, llm_factory=lambda: llm).classify(
        "INC-6002", REPORTE
    )

    assert resultado.similar_incident_ids == ()
    assert resultado.strategy == "langgraph_agent"
    assert len(llm.prompts) == 1
    assert "(sin referencias históricas disponibles)" in llm.prompts[0]


def test_un_almacen_que_falla_no_degrada_la_estrategia() -> None:
    """FR-005: el fallo del índice sólo deja la lista vacía."""

    class _AlmacenCaido(_AlmacenFalso):
        def search_similar(self, *args: Any, **kwargs: Any) -> List[SimilarIncidentMatch]:
            raise RuntimeError("índice no disponible")

    llm = _LLMFalso()

    resultado = _agente(_AlmacenCaido(), llm).classify("INC-6002", REPORTE)

    assert resultado.similar_incident_ids == ()
    assert resultado.strategy == "langgraph_agent"
    assert len(llm.prompts) == 1


def test_el_plazo_de_recuperacion_agotado_no_degrada_la_estrategia() -> None:
    """FR-005/SC-007: el plazo acota la consulta y se continúa sin contexto."""
    libera = threading.Event()
    iniciado = threading.Event()

    class _AlmacenLento(_AlmacenFalso):
        def search_similar(self, *args: Any, **kwargs: Any) -> List[SimilarIncidentMatch]:
            iniciado.set()
            libera.wait(5.0)
            return [_match("INC-4101")]

    agente = LangGraphTriageAgent(
        _AlmacenLento(),
        llm_factory=lambda: _LLMFalso(),
        retrieval_timeout=0.05,
    )

    try:
        resultado = agente.classify("INC-6002", REPORTE)
    finally:
        libera.set()

    assert iniciado.is_set()
    assert resultado.similar_incident_ids == ()
    assert resultado.strategy == "langgraph_agent"
