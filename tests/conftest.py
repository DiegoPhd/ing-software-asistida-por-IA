"""Fixtures compartidas de la suite."""

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from src.adapters.inbound.api.app import create_app

RAIZ = Path(__file__).resolve().parent.parent
RUTA_MUESTRA = RAIZ / "data" / "sample_incidents.json"


def cargar_reportes_de_muestra() -> List[Dict[str, Any]]:
    """Lee los diez reportes de muestra usados como evidencia."""
    return json.loads(RUTA_MUESTRA.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def entorno_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Aísla cada prueba del proveedor de IA y de un PostgreSQL real (D14).

    La composición inyecta el agente cuando existe `GEMINI_API_KEY` y el
    repositorio PostgreSQL cuando `DATABASE_URL` apunta a ese motor. Sin esta
    fixture, la suite dependería de la máquina del desarrollador: haría red,
    consumiría cuota o intentaría abrir el servidor. Las pruebas que simulan la
    clave o un DSN concreto los vuelven a fijar con `monkeypatch` dentro del
    propio test; `monkeypatch` restaura el entorno original al terminar.
    También borra `GEMINI_JUDGE_MODEL`, `EVAL_DATABASE_URL`,
    `MLFLOW_TRACKING_URI`, `MLFLOW_TRACING_ENABLED`, `INCIDENTOPS_MCP_READONLY` e
    `INCIDENTOPS_API_KEY`: las pruebas de las Semanas 4 y 5 no deben depender de
    un juez configurado, de una base `_eval`, de un MLflow real, de la traza
    opt-in del runtime, del modo solo lectura del canal MCP ni de una clave de
    API configurada en la máquina del desarrollador.
    """
    for nombre in (
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "GEMINI_EMBEDDING_MODEL",
        # Semana 4: juez del arnés, base de evaluación, tracking y trazas.
        "GEMINI_JUDGE_MODEL",
        "EVAL_DATABASE_URL",
        "MLFLOW_TRACKING_URI",
        "MLFLOW_TRACING_ENABLED",
        # Semana 5: el canal MCP arranca siempre con escritura habilitada y la
        # clave HTTP no debe activarse por el entorno del desarrollador.
        "INCIDENTOPS_MCP_READONLY",
        "INCIDENTOPS_API_KEY",
    ):
        monkeypatch.delenv(nombre, raising=False)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")


@pytest.fixture(scope="session")
def reportes_muestra() -> List[Dict[str, Any]]:
    return cargar_reportes_de_muestra()


@pytest.fixture()
def cliente_http() -> TestClient:
    """Cliente HTTP contra la aplicación real, sin levantar servidor."""
    return TestClient(create_app())


@pytest.fixture()
def runner_cli() -> CliRunner:
    """Ejecutor de la aplicación Typer en proceso."""
    return CliRunner()
