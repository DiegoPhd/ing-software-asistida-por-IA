"""Pruebas del control opcional por clave y de las cotas HTTP de H008.

La clave se lee en cada petición: sin valor configurado la escritura sigue
abierta; con valor, las rutas de escritura exigen `X-API-Key` y las lecturas no.
Las cotas (64/4.000/200) se aplican en el esquema y nunca llegan al servicio.
"""

import pytest
from fastapi.testclient import TestClient

from src.adapters.inbound.api.app import create_app
from src.adapters.outbound.langgraph_triage_agent import RuleBasedTriageClassifier
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.services import IncidentService

RUTA_ALTA = "/api/v1/incidents"
RUTA_TRIAGE = "/api/v1/incidents/triage"
RUTA_RESUMEN = "/api/v1/incidents/summary"
TEXTO_P0 = "Pasarela de pagos caída: ningún comercio puede cobrar con tarjeta."
CLAVE = "clave-de-prueba-no-real"


@pytest.fixture()
def cliente_y_repositorio() -> tuple[TestClient, SQLiteIncidentRepository]:
    """Cliente HTTP sobre un servicio con repositorio SQLite aislado."""
    repositorio = SQLiteIncidentRepository(":memory:")
    servicio = IncidentService(
        repositorio, triage_classifier=RuleBasedTriageClassifier()
    )
    return TestClient(create_app(servicio)), repositorio


def _alta(cliente: TestClient, **encabezados: str):
    return cliente.post(
        RUTA_ALTA,
        json={
            "incident_id": "INC-8001",
            "raw_text": TEXTO_P0,
            "created_at": "2026-11-20T10:00:00",
        },
        headers=encabezados,
    )


def test_sin_clave_configurada_la_escritura_sigue_abierta(
    cliente_y_repositorio: tuple[TestClient, SQLiteIncidentRepository],
) -> None:
    """E-12: sin `INCIDENTOPS_API_KEY` no se exige ninguna cabecera."""
    cliente, repositorio = cliente_y_repositorio

    respuesta = _alta(cliente)

    assert respuesta.status_code == 201, respuesta.text
    assert repositorio.get_incident("INC-8001") is not None


def test_la_clave_solo_con_espacios_se_trata_como_no_configurada(
    monkeypatch: pytest.MonkeyPatch,
    cliente_y_repositorio: tuple[TestClient, SQLiteIncidentRepository],
) -> None:
    """Una variable mal escrita no rompe el desarrollo local."""
    monkeypatch.setenv("INCIDENTOPS_API_KEY", "   ")
    cliente, _ = cliente_y_repositorio

    assert _alta(cliente).status_code == 201


def test_una_cabecera_ausente_o_incorrecta_responde_401_sin_persistir(
    monkeypatch: pytest.MonkeyPatch,
    cliente_y_repositorio: tuple[TestClient, SQLiteIncidentRepository],
) -> None:
    """E-13: con clave, la ausencia o la discrepancia son 401 problem+json."""
    monkeypatch.setenv("INCIDENTOPS_API_KEY", CLAVE)
    cliente, repositorio = cliente_y_repositorio

    ausente = _alta(cliente)
    incorrecta = _alta(cliente, **{"X-API-Key": "otra-clave"})

    for respuesta in (ausente, incorrecta):
        assert respuesta.status_code == 401
        assert respuesta.headers["content-type"].startswith("application/problem+json")
        cuerpo = respuesta.json()
        assert cuerpo["code"] == "AUTH_NO_AUTORIZADO"
        assert cuerpo["status"] == 401
        assert cuerpo["errors"][0]["field"] == "X-API-Key"
        assert CLAVE not in respuesta.text
        assert "traceback" not in respuesta.text.lower()
    assert repositorio.get_incident("INC-8001") is None


def test_la_autenticacion_precede_a_la_validacion_del_cuerpo(
    monkeypatch: pytest.MonkeyPatch,
    cliente_y_repositorio: tuple[TestClient, SQLiteIncidentRepository],
) -> None:
    """FR-021: sin clave correcta, un cuerpo inválido no obtiene 422."""
    monkeypatch.setenv("INCIDENTOPS_API_KEY", CLAVE)
    cliente, _ = cliente_y_repositorio

    respuesta = cliente.post(RUTA_ALTA, json={"incident_id": "", "raw_text": ""})

    assert respuesta.status_code == 401
    assert respuesta.json()["code"] == "AUTH_NO_AUTORIZADO"


def test_con_clave_correcta_se_registra_y_las_lecturas_no_la_exigen(
    monkeypatch: pytest.MonkeyPatch,
    cliente_y_repositorio: tuple[TestClient, SQLiteIncidentRepository],
) -> None:
    """E-14: la cabecera correcta abre la escritura; lecturas y salud siguen abiertas."""
    monkeypatch.setenv("INCIDENTOPS_API_KEY", CLAVE)
    cliente, repositorio = cliente_y_repositorio

    respuesta = _alta(cliente, **{"X-API-Key": CLAVE})

    assert respuesta.status_code == 201, respuesta.text
    assert repositorio.get_incident("INC-8001") is not None
    assert cliente.get("/health").status_code == 200
    assert cliente.get(RUTA_RESUMEN).status_code == 200


def test_las_cotas_http_rechazan_65_4001_y_201(
    cliente_y_repositorio: tuple[TestClient, SQLiteIncidentRepository],
) -> None:
    """E-09: el esquema rechaza lo que supera 64/4.000/200 antes del servicio."""
    cliente, repositorio = cliente_y_repositorio

    casos = (
        (
            RUTA_ALTA,
            {"incident_id": "I" * 65, "raw_text": TEXTO_P0},
            "CREATE_SOLICITUD_INVALIDA",
        ),
        (
            RUTA_ALTA,
            {"incident_id": "INC-8001", "raw_text": "a" * 4_001},
            "CREATE_SOLICITUD_INVALIDA",
        ),
        (
            RUTA_ALTA,
            {"incident_id": "INC-8001", "raw_text": TEXTO_P0, "title": "T" * 201},
            "CREATE_SOLICITUD_INVALIDA",
        ),
        (
            RUTA_TRIAGE,
            {"incident_id": "INC-8001", "raw_text": "a" * 4_001},
            "TRIAGE_SOLICITUD_INVALIDA",
        ),
    )
    for ruta, cuerpo, codigo in casos:
        respuesta = cliente.post(ruta, json=cuerpo)
        assert respuesta.status_code == 422, respuesta.text
        assert respuesta.json()["code"] == codigo
    assert repositorio.get_incident("INC-8001") is None


def test_los_valores_en_el_limite_exacto_se_aceptan(
    cliente_y_repositorio: tuple[TestClient, SQLiteIncidentRepository],
) -> None:
    """E-11: 64/4.000/200 son cotas inclusivas."""
    cliente, repositorio = cliente_y_repositorio

    respuesta = cliente.post(
        RUTA_ALTA,
        json={
            "incident_id": "I" * 64,
            "raw_text": "a" * 4_000,
            "title": "T" * 200,
            "created_at": "2026-11-20T10:00:00",
        },
    )

    assert respuesta.status_code == 201, respuesta.text
    incidente = repositorio.get_incident("I" * 64)
    assert incidente is not None
    assert len(incidente.raw_text or "") == 4_000
    assert len(incidente.title) == 200
