"""Pruebas de aceptación BDD de H006: triaje agéntico con respaldo determinista.

Cada escenario de `spec.md` (`E-01`…`E-07`) tiene una única función en este
módulo. Todas las pruebas son offline: el modelo real se sustituye por un LLM
falso determinista inyectado con `llm_factory` y el índice semántico por un
doble en memoria, de modo que ninguna abre red, Gemini, PostgreSQL ni Docker.
"""

from typing import Any, Dict, List, Optional

import pytest
from fastapi.testclient import TestClient
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from typer.testing import CliRunner

from src.adapters.inbound.api.app import create_app
from src.adapters.inbound.cli import app as cli_app
from src.adapters.inbound.mcp_server import create_server
from src.adapters.inbound.triage_contract import TriageResponse
from src.adapters.outbound.factory import build_incident_service
from src.adapters.outbound.langgraph_triage_agent import (
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.services import IncidentService
from src.domain.models import SimilarIncidentMatch
from src.domain.triage_rules import TriageResult

RUTA_TRIAJE = "/api/v1/incidents/triage"
RUTA_ALTA = "/api/v1/incidents"
CAMPOS_CONTRATO = tuple(TriageResponse.model_fields)

# Reporte de E-01: paráfrasis de una caída total de cobros que no usa "502" ni
# "urgente", y que la regla de impacto determinista no reconoce.
REPORTE_CAIDA = (
    "no podemos cobrar a nadie: el checkout se queda cargando y ningún cliente "
    "completa su compra"
)

# Reporte de E-03: caída total de cobros que la regla determinista sí reconoce
# como P0 de payments-gateway, para comprobar la validez del respaldo.
REPORTE_P0 = (
    "La pasarela de pagos está caída: ningún comercio puede cobrar con tarjeta."
)

PROPUESTA_P0: Dict[str, str] = {
    "severity": "P0",
    "component": "payments-gateway",
    "recommended_team": "Backend-Core",
    "rationale": "  La caída total del cobro impide completar las compras.  ",
}


class LLMFalsoDeterminista:
    """Modelo falso: devuelve la propuesta configurada o lanza el error dado."""

    def __init__(
        self,
        propuesta: Optional[Dict[str, str]] = None,
        error: Optional[BaseException] = None,
    ) -> None:
        self.propuesta = dict(PROPUESTA_P0) if propuesta is None else propuesta
        self.error = error
        self.prompts: List[str] = []

    def with_structured_output(self, _schema: Any) -> "LLMFalsoDeterminista":
        return self

    def invoke(self, prompt: str) -> Dict[str, str]:
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return self.propuesta


class AlmacenSemanticoEnMemoria:
    """Doble de `IncidentSemanticSearchPort` con historial fijo y sin E/S."""

    def __init__(
        self,
        historial: Optional[List[SimilarIncidentMatch]] = None,
        error: Optional[BaseException] = None,
    ) -> None:
        self.historial = list(historial or [])
        self.error = error
        self.llamadas: List[Dict[str, Any]] = []
        self.indexados: List[str] = []

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: Any,
    ) -> None:
        self.indexados.append(incident_id)

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> List[SimilarIncidentMatch]:
        """Devuelve el historial configurado sin aplicar `limit`.

        Un doble puede devolver duplicados o más elementos de los pedidos: así
        se comprueba que la normalización del adaptador recorta, deduplica y
        excluye el propio incidente (FR-003).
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
        if self.error is not None:
            raise self.error
        return list(self.historial)


def _servicio(
    almacen: Optional[AlmacenSemanticoEnMemoria] = None,
    llm: Optional[LLMFalsoDeterminista] = None,
) -> IncidentService:
    """Compone el caso de uso con el agente real y los dobles en memoria."""
    agente = LangGraphTriageAgent(almacen, llm_factory=lambda: llm)
    return IncidentService(
        SQLiteIncidentRepository(":memory:"),
        semantic_store=almacen,
        triage_classifier=agente,
    )


def _llamar_mcp(servidor: MCPServer, nombre: str, argumentos: Dict[str, Any]) -> Dict[str, Any]:
    """Invoca una herramienta MCP y devuelve el JSON de su contenido textual."""
    import asyncio
    import json

    resultado = asyncio.run(servidor.call_tool(nombre, argumentos))
    return json.loads(resultado.content[0].text)


def _problema_mcp(exc: pytest.ExceptionInfo[ToolError]) -> Dict[str, Any]:
    """Extrae el documento problem+json del mensaje de `ToolError`."""
    import json

    texto = str(exc.value)
    return json.loads(texto[texto.index("{"):])


class _ClasificadorEspia:
    """Clasificador que registra sus llamadas para probar que no se invoca."""

    def __init__(self) -> None:
        self.llamadas: List[Any] = []

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        self.llamadas.append((incident_id, raw_text))
        return RuleBasedTriageClassifier().classify(incident_id, raw_text)


def test_bdd_e01_triaje_agentico_de_caida_de_cobros_parafraseada() -> None:
    """E-01: el reporte INC-6001 parafraseado se clasifica por la vía agéntica.

    Dado que la vía agéntica está disponible y el reporte describe una caída
    total de cobros sin usar "502" ni "urgente",
    Cuando el reporte se envía al triaje por HTTP,
    Entonces la respuesta es 200 con P0, payments-gateway, Backend-Core y
    strategy="langgraph_agent", con similar_incident_ids presente.
    """
    almacen = AlmacenSemanticoEnMemoria()
    llm = LLMFalsoDeterminista()
    cliente = TestClient(create_app(_servicio(almacen, llm)))

    respuesta = cliente.post(
        RUTA_TRIAJE, json={"incident_id": "INC-6001", "raw_text": REPORTE_CAIDA}
    )

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert "502" not in REPORTE_CAIDA
    assert "urgente" not in REPORTE_CAIDA.lower()
    assert cuerpo["severity"] == "P0"
    assert cuerpo["component"] == "payments-gateway"
    assert cuerpo["recommended_team"] == "Backend-Core"
    assert cuerpo["strategy"] == "langgraph_agent"
    assert cuerpo["similar_incident_ids"] == []
    assert cuerpo["duplicate_group_key"] is None


def test_bdd_e02_recuperacion_de_incidentes_similares_como_contexto() -> None:
    """E-02: los incidentes históricos parecidos enriquecen la clasificación.

    Dado un historial con INC-4101 e INC-4102 parecidos al reporte INC-6002,
    Cuando el reporte se envía al triaje,
    Entonces similar_incident_ids trae como máximo tres identificadores, sin
    repetir, en orden de similitud descendente, incluye ambos antecedentes y es
    coherente con la clasificación P0 de payments-gateway.
    """
    almacen = AlmacenSemanticoEnMemoria(
        [
            SimilarIncidentMatch(
                incident_id="INC-6002",
                title="El propio reporte ya indexado",
                component="payments-gateway",
                status="OPEN",
                similarity_score=0.99,
                snippet="El propio reporte.",
            ),
            SimilarIncidentMatch(
                incident_id="INC-4101",
                title="El checkout no completa pagos desde esta mañana",
                component="payments-gateway",
                status="RESOLVED",
                similarity_score=0.91,
                snippet="El checkout no completa pagos.",
            ),
            SimilarIncidentMatch(
                incident_id="INC-4102",
                title="Los clientes no pueden finalizar la compra",
                component="payments-gateway",
                status="CLOSED",
                similarity_score=0.88,
                snippet="Los clientes no pueden finalizar la compra.",
            ),
            SimilarIncidentMatch(
                incident_id="INC-4101",
                title="Duplicado en el índice",
                component="payments-gateway",
                status="RESOLVED",
                similarity_score=0.70,
                snippet="Repetido.",
            ),
            SimilarIncidentMatch(
                incident_id="INC-4103",
                title="Cobros intermitentes en el comercio",
                component="payments-gateway",
                status="RESOLVED",
                similarity_score=0.62,
                snippet="Cobros intermitentes.",
            ),
            SimilarIncidentMatch(
                incident_id="INC-4104",
                title="Aviso de mantenimiento",
                component="infra-certificates",
                status="RESOLVED",
                similarity_score=0.50,
                snippet="Mantenimiento programado.",
            ),
        ]
    )
    llm = LLMFalsoDeterminista()
    cliente = TestClient(create_app(_servicio(almacen, llm)))

    respuesta = cliente.post(
        RUTA_TRIAJE, json={"incident_id": "INC-6002", "raw_text": REPORTE_CAIDA}
    )

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    referencias = cuerpo["similar_incident_ids"]
    assert referencias == ["INC-4101", "INC-4102", "INC-4103"]
    assert len(referencias) == len(set(referencias)) <= 3
    assert "INC-6002" not in referencias
    assert cuerpo["severity"] == "P0"
    assert cuerpo["component"] == "payments-gateway"
    assert cuerpo["strategy"] == "langgraph_agent"


def test_bdd_e03_fallback_determinista_ante_fallo_del_proveedor() -> None:
    """E-03: sin proveedor disponible, el triaje responde con el respaldo.

    Dado que el servicio de IA no está disponible por ausencia de credencial,
    error del proveedor, tiempo agotado o una respuesta fuera del catálogo,
    Cuando el reporte de caída de cobros se envía al triaje,
    Entonces la respuesta es 200 con P0, payments-gateway, Backend-Core y
    strategy="heuristic_fallback", sin error visible ni documento parcial.
    """
    proveedor_caido = LangGraphTriageAgent(
        AlmacenSemanticoEnMemoria(),
        llm_factory=lambda: LLMFalsoDeterminista(error=RuntimeError("proveedor caído")),
    )
    tiempo_agotado = LangGraphTriageAgent(
        AlmacenSemanticoEnMemoria(),
        llm_factory=lambda: LLMFalsoDeterminista(error=TimeoutError("tiempo agotado")),
    )
    fuera_del_catalogo = LangGraphTriageAgent(
        AlmacenSemanticoEnMemoria(),
        llm_factory=lambda: LLMFalsoDeterminista(
            propuesta={
                "severity": "P9",
                "component": "payments-gateway",
                "recommended_team": "Backend-Core",
                "rationale": "Severidad inventada.",
            }
        ),
    )

    clientes = {
        "sin credencial": TestClient(create_app(build_incident_service())),
        "error del proveedor": TestClient(
            create_app(
                IncidentService(
                    SQLiteIncidentRepository(":memory:"),
                    triage_classifier=proveedor_caido,
                )
            )
        ),
        "tiempo agotado": TestClient(
            create_app(
                IncidentService(
                    SQLiteIncidentRepository(":memory:"), triage_classifier=tiempo_agotado
                )
            )
        ),
        "fuera del catálogo": TestClient(
            create_app(
                IncidentService(
                    SQLiteIncidentRepository(":memory:"),
                    triage_classifier=fuera_del_catalogo,
                )
            )
        ),
    }

    for escenario, cliente in clientes.items():
        respuesta = cliente.post(
            RUTA_TRIAJE, json={"incident_id": "INC-6003", "raw_text": REPORTE_P0}
        )

        assert respuesta.status_code == 200, escenario
        cuerpo = respuesta.json()
        assert cuerpo["severity"] == "P0", escenario
        assert cuerpo["component"] == "payments-gateway", escenario
        assert cuerpo["recommended_team"] == "Backend-Core", escenario
        assert cuerpo["strategy"] == "heuristic_fallback", escenario
        assert cuerpo["similar_incident_ids"] == [], escenario
        assert cuerpo["rationale"], escenario


def test_bdd_e04_rechazo_de_entradas_invalidas_antes_del_agente(
    monkeypatch: pytest.MonkeyPatch, runner_cli: CliRunner
) -> None:
    """E-04: una entrada vacía se rechaza antes de clasificar y de tocar el índice.

    Dado un reporte con identificador o texto vacío, compuesto sólo por espacios,
    Cuando se envía al triaje por cualquiera de los tres canales,
    Entonces se rechaza con la respuesta de su canal antes de invocar al agente
    o al almacenamiento, y un campo o parámetro fuera del contrato responde
    ``422 TRIAGE_SOLICITUD_INVALIDA``.
    """
    espia = _ClasificadorEspia()
    almacen = AlmacenSemanticoEnMemoria()
    servicio = IncidentService(
        SQLiteIncidentRepository(":memory:"),
        semantic_store=almacen,
        triage_classifier=espia,
    )
    cliente = TestClient(create_app(servicio))
    monkeypatch.setattr(
        "src.adapters.inbound.cli.build_incident_service",
        lambda *args, **kwargs: servicio,
    )
    servidor = create_server(servicio)

    por_http = cliente.post(
        RUTA_TRIAJE, json={"incident_id": "INC-6004", "raw_text": "   "}
    )
    assert por_http.status_code == 422
    assert por_http.json()["code"] == "TRIAGE_TEXTO_VACIO"

    por_consola = runner_cli.invoke(
        cli_app, ["triage", "--raw-text", REPORTE_P0]
    )
    assert por_consola.exit_code == 1
    assert por_consola.stdout.strip() == ""
    assert "TRIAGE_ID_VACIO" in (por_consola.stderr or "") + (por_consola.output or "")

    with pytest.raises(ToolError) as info:
        _llamar_mcp(
            servidor, "triage_incident", {"incident_id": "   ", "raw_text": REPORTE_P0}
        )
    assert _problema_mcp(info)["code"] == "TRIAGE_ID_VACIO"

    campo_desconocido = cliente.post(
        RUTA_TRIAJE,
        json={"incident_id": "INC-6004", "raw_text": REPORTE_P0, "strategy": "langgraph_agent"},
    )
    assert campo_desconocido.status_code == 422
    assert campo_desconocido.json()["code"] == "TRIAGE_SOLICITUD_INVALIDA"

    parametro_desconocido = cliente.post(
        RUTA_TRIAJE,
        params={"verbose": "1"},
        json={"incident_id": "INC-6004", "raw_text": REPORTE_P0},
    )
    assert parametro_desconocido.status_code == 422
    assert parametro_desconocido.json()["code"] == "TRIAGE_SOLICITUD_INVALIDA"

    assert espia.llamadas == []
    assert almacen.llamadas == []


def test_bdd_e05_paridad_de_triaje_entre_rest_cli_y_mcp(
    monkeypatch: pytest.MonkeyPatch, runner_cli: CliRunner
) -> None:
    """E-05: los tres canales publican el mismo documento del triaje.

    Dado el mismo reporte INC-6005 y el mismo historial de incidentes parecidos,
    Cuando el reporte se envía al triaje por HTTP, por consola y por MCP,
    Entonces las tres respuestas tienen la misma forma del contrato y coinciden
    en severidad, componente, equipo, estrategia e identificadores de contexto.
    """
    import json

    almacen = AlmacenSemanticoEnMemoria(
        [
            SimilarIncidentMatch(
                incident_id="INC-4101",
                title="El checkout no completa pagos desde esta mañana",
                component="payments-gateway",
                status="RESOLVED",
                similarity_score=0.91,
                snippet="El checkout no completa pagos.",
            ),
            SimilarIncidentMatch(
                incident_id="INC-4102",
                title="Los clientes no pueden finalizar la compra",
                component="payments-gateway",
                status="CLOSED",
                similarity_score=0.88,
                snippet="Los clientes no pueden finalizar la compra.",
            ),
        ]
    )
    llm = LLMFalsoDeterminista()
    servicio = _servicio(almacen, llm)
    cliente = TestClient(create_app(servicio))
    monkeypatch.setattr(
        "src.adapters.inbound.cli.build_incident_service",
        lambda *args, **kwargs: servicio,
    )
    servidor = create_server(servicio)

    por_http = cliente.post(
        RUTA_TRIAJE, json={"incident_id": "INC-6005", "raw_text": REPORTE_CAIDA}
    ).json()
    por_consola = runner_cli.invoke(
        cli_app,
        ["triage", "--incident-id", "INC-6005", "--raw-text", REPORTE_CAIDA],
    )
    assert por_consola.exit_code == 0
    por_mcp = _llamar_mcp(
        servidor,
        "triage_incident",
        {"incident_id": "INC-6005", "raw_text": REPORTE_CAIDA},
    )

    documentos = {
        "http": por_http,
        "cli": json.loads(por_consola.stdout),
        "mcp": por_mcp,
    }
    for canal, documento in documentos.items():
        assert set(documento) == set(CAMPOS_CONTRATO), canal
        assert documento["strategy"] != "heuristic", canal
        assert documento["strategy"] in ("langgraph_agent", "heuristic_fallback"), canal
        for campo in (
            "severity",
            "component",
            "recommended_team",
            "strategy",
            "similar_incident_ids",
        ):
            assert documento[campo] == por_http[campo], (canal, campo)

    assert por_http["similar_incident_ids"] == ["INC-4101", "INC-4102"]
    assert por_http["strategy"] == "langgraph_agent"


def test_bdd_e06_alta_enriquecida_con_triage_strategy(
    monkeypatch: pytest.MonkeyPatch, runner_cli: CliRunner, tmp_path: Any
) -> None:
    """E-06: el alta informa la estrategia y el contexto sin persistirlos.

    Dado un reporte válido y un almacenamiento sin incidentes equivalentes,
    Cuando el incidente INC-6006 se registra por HTTP, por consola y por MCP,
    Entonces cada canal confirma el alta con ``triage_strategy`` y
    ``similar_incident_ids`` además de los campos vigentes, y el incidente
    persistido no gana columnas ni guarda esos datos.
    """
    import sqlite3

    def canal(nombre: str) -> Dict[str, Any]:
        ruta = tmp_path / f"{nombre}.db"
        almacen = AlmacenSemanticoEnMemoria(
            [
                SimilarIncidentMatch(
                    incident_id="INC-4101",
                    title="El checkout no completa pagos desde esta mañana",
                    component="payments-gateway",
                    status="RESOLVED",
                    similarity_score=0.91,
                    snippet="El checkout no completa pagos.",
                )
            ]
        )
        servicio = IncidentService(
            SQLiteIncidentRepository(str(ruta)),
            semantic_store=almacen,
            triage_classifier=LangGraphTriageAgent(
                almacen, llm_factory=lambda: LLMFalsoDeterminista()
            ),
        )
        cuerpo_reporte = {
            "incident_id": "INC-6006",
            "raw_text": REPORTE_CAIDA,
            "created_at": "2026-12-01T10:00:00",
        }

        if nombre == "http":
            cliente = TestClient(create_app(servicio))
            respuesta = cliente.post(RUTA_ALTA, json=cuerpo_reporte)
            assert respuesta.status_code == 201, respuesta.text
            documento = respuesta.json()
        elif nombre == "cli":
            monkeypatch.setattr(
                "src.adapters.inbound.cli.build_incident_service",
                lambda *args, **kwargs: servicio,
            )
            ejecucion = runner_cli.invoke(
                cli_app,
                [
                    "create",
                    "--incident-id",
                    "INC-6006",
                    "--raw-text",
                    REPORTE_CAIDA,
                    "--created-at",
                    "2026-12-01T10:00:00",
                ],
            )
            assert ejecucion.exit_code == 0, ejecucion.stderr
            import json

            documento = json.loads(ejecucion.stdout)
        else:
            documento = _llamar_mcp(
                create_server(servicio),
                "create_incident",
                {
                    "title": "No podemos cobrar: el checkout queda cargando",
                    "raw_text": REPORTE_CAIDA,
                    "incident_id": "INC-6006",
                    "created_at": "2026-12-01T10:00:00",
                },
            )

        return {"documento": documento, "ruta": ruta}

    resultados = {nombre: canal(nombre) for nombre in ("http", "cli", "mcp")}

    for nombre, resultado in resultados.items():
        documento = resultado["documento"]
        assert documento["incident_id"] == "INC-6006", nombre
        assert documento["triage_strategy"] == "langgraph_agent", nombre
        assert documento["similar_incident_ids"] == ["INC-4101"], nombre
        assert documento["status"] == "OPEN", nombre
        assert documento["duplicate_group_key"] is None, nombre
        assert documento["is_duplicate"] is False, nombre
        assert documento["duplicate_of"] == [], nombre

        with sqlite3.connect(resultado["ruta"]) as conexion:
            columnas = {
                fila[1] for fila in conexion.execute("PRAGMA table_info(incidents)")
            }
            guardado = conexion.execute(
                "SELECT incident_id, severity, component FROM incidents"
            ).fetchone()

        assert "triage_strategy" not in columnas
        assert "similar_incident_ids" not in columnas
        assert guardado == ("INC-6006", "P0", "payments-gateway")


def test_bdd_e07_compatibilidad_de_los_contratos_anteriores() -> None:
    """E-07: los campos, valores y códigos anteriores conservan su significado.

    Dado el mismo reporte y el mismo estado de las pruebas anteriores,
    Cuando se ejecuta el triaje y el alta vigentes,
    Entonces los campos previos mantienen nombre y valores, el aviso de
    duplicados conserva su semántica y los códigos estables no cambian.
    """
    from src.domain.triage_rules import classify_impact

    cliente = TestClient(create_app())
    esperado = classify_impact("INC-7001", REPORTE_P0)

    triaje = cliente.post(
        RUTA_TRIAJE, json={"incident_id": "INC-7001", "raw_text": REPORTE_P0}
    )
    assert triaje.status_code == 200
    cuerpo = triaje.json()
    assert cuerpo["incident_id"] == esperado.incident_id
    assert cuerpo["severity"] == esperado.severity == "P0"
    assert cuerpo["component"] == esperado.component == "payments-gateway"
    assert cuerpo["recommended_team"] == esperado.recommended_team
    assert cuerpo["rationale"] == esperado.rationale
    assert cuerpo["duplicate_group_key"] is None
    assert cuerpo["strategy"] == "heuristic_fallback"

    alta = cliente.post(
        RUTA_ALTA,
        json={
            "incident_id": "INC-7001",
            "raw_text": REPORTE_P0,
            "created_at": "2026-12-01T10:00:00",
        },
    )
    assert alta.status_code == 201
    creado = alta.json()
    assert {
        "incident_id",
        "title",
        "component",
        "severity",
        "recommended_team",
        "status",
        "created_at",
        "resolved_at",
        "duplicate_group_key",
        "is_duplicate",
        "duplicate_of",
    } <= set(creado)
    assert creado["status"] == "OPEN"
    assert creado["resolved_at"] is None
    assert creado["is_duplicate"] is False
    assert creado["duplicate_of"] == []
    assert creado["triage_strategy"] == "heuristic_fallback"

    repetido = cliente.post(
        RUTA_ALTA,
        json={
            "incident_id": "INC-7001",
            "raw_text": REPORTE_P0,
            "created_at": "2026-12-01T10:00:00",
        },
    )
    assert repetido.status_code == 409
    assert repetido.json()["code"] == "CREATE_ID_CONFLICTO"

    vacio = cliente.post(RUTA_TRIAJE, json={"incident_id": "INC-7001", "raw_text": "  "})
    assert vacio.status_code == 422
    assert vacio.json()["code"] == "TRIAGE_TEXTO_VACIO"
