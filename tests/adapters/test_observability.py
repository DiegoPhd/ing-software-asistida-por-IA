"""Pruebas del soporte opt-in de trazabilidad MLflow (adaptador de salida).

Ninguna prueba habla con un servidor de tracking ni requiere `mlflow` real: el
paquete se sustituye en `sys.modules` por un doble que registra las llamadas.
Se verifica que apagado no se toca el SDK, que el `autolog` se ejecuta una sola
vez, que un tracking inaccesible degrada sin excepción y que los atributos se
adjuntan al span activo únicamente cuando existe.
"""

import sys
import types
from typing import Any, Dict, List, Optional

import pytest

from src.adapters.outbound import observability
from src.adapters.outbound.factory import build_incident_service


class _SpanFalso:
    """Doble del span activo de MLflow."""

    def __init__(self, error: Optional[BaseException] = None) -> None:
        self.atributos: Dict[str, Any] = {}
        self.error = error

    def set_attributes(self, atributos: Dict[str, Any]) -> None:
        if self.error is not None:
            raise self.error
        self.atributos.update(atributos)


class _MLflowFalso(types.ModuleType):
    """Doble del paquete `mlflow` con el submódulo `langchain`."""

    def __init__(self) -> None:
        super().__init__("mlflow")
        self.tracking_uris: List[str] = []
        self.experimentos: List[str] = []
        self.intentos_experimento = 0
        self.autolog: List[Dict[str, Any]] = []
        self.span: Optional[_SpanFalso] = None
        self.error_experimento: Optional[BaseException] = None

        self.langchain = types.ModuleType("mlflow.langchain")

        def _autolog(**kwargs: Any) -> None:
            self.autolog.append(kwargs)

        self.langchain.autolog = _autolog

    def set_tracking_uri(self, uri: str) -> None:
        self.tracking_uris.append(uri)

    def set_experiment(self, nombre: str) -> None:
        self.intentos_experimento += 1
        if self.error_experimento is not None:
            raise self.error_experimento
        self.experimentos.append(nombre)

    def get_current_active_span(self) -> Optional[_SpanFalso]:
        return self.span


class _Serializable:
    """Objeto ajeno que sólo puede viajar como texto."""

    def __str__(self) -> str:
        return "INC-1001"


@pytest.fixture()
def mlflow_falso(monkeypatch: pytest.MonkeyPatch) -> _MLflowFalso:
    """Instala el doble de MLflow y activa la traza por entorno."""
    modulo = _MLflowFalso()
    monkeypatch.setitem(sys.modules, "mlflow", modulo)
    monkeypatch.setitem(sys.modules, "mlflow.langchain", modulo.langchain)
    monkeypatch.setattr(observability, "_autolog_configurado", False)
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", "true")
    return modulo


@pytest.mark.parametrize("valor", ["false", "0", "", "no", "apagado"])
def test_variable_apagada_por_valor(
    monkeypatch: pytest.MonkeyPatch, valor: str
) -> None:
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", valor)
    assert observability.is_mlflow_tracing_enabled() is False


def test_variable_ausente_es_apagada(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MLFLOW_TRACING_ENABLED", raising=False)
    assert observability.is_mlflow_tracing_enabled() is False


@pytest.mark.parametrize("valor", ["true", "1", "yes", "on", "TRUE", " Si "])
def test_variable_activa(monkeypatch: pytest.MonkeyPatch, valor: str) -> None:
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", valor)
    assert observability.is_mlflow_tracing_enabled() is True


def test_configurar_apagado_no_toca_mlflow(monkeypatch: pytest.MonkeyPatch) -> None:
    modulo = _MLflowFalso()
    monkeypatch.setitem(sys.modules, "mlflow", modulo)
    monkeypatch.setitem(sys.modules, "mlflow.langchain", modulo.langchain)
    monkeypatch.setattr(observability, "_autolog_configurado", False)
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", "false")

    assert observability.configure_mlflow_tracing() is False
    assert modulo.tracking_uris == []
    assert modulo.autolog == []


def test_configurar_activa_autolog_una_sola_vez(
    mlflow_falso: _MLflowFalso, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "http://tracking:5000")

    assert observability.configure_mlflow_tracing() is True
    assert observability.configure_mlflow_tracing() is False

    assert mlflow_falso.tracking_uris == ["http://tracking:5000"]
    assert mlflow_falso.experimentos == ["incidentops-runtime"]
    assert mlflow_falso.autolog == [{"log_traces": True, "silent": True}]


def test_configurar_usa_uri_por_defecto_y_experimento_explicito(
    mlflow_falso: _MLflowFalso, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)

    assert (
        observability.configure_mlflow_tracing(experiment_name="mi-experimento")
        is True
    )

    assert mlflow_falso.tracking_uris == [observability.TRACKING_URI_POR_DEFECTO]
    assert mlflow_falso.experimentos == ["mi-experimento"]


def test_configurar_prioriza_los_argumentos(
    mlflow_falso: _MLflowFalso, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "http://entorno:5000")

    assert (
        observability.configure_mlflow_tracing(
            tracking_uri="http://explicito:5000",
            experiment_name="explicito",
        )
        is True
    )

    assert mlflow_falso.tracking_uris == ["http://explicito:5000"]
    assert mlflow_falso.experimentos == ["explicito"]


def test_configurar_degrada_si_el_tracking_falla(
    mlflow_falso: _MLflowFalso,
) -> None:
    mlflow_falso.error_experimento = RuntimeError("servidor inaccesible")

    assert observability.configure_mlflow_tracing() is False
    # No se reintenta en cada construcción: la bandera se marca antes de la red.
    assert observability.configure_mlflow_tracing() is False
    assert mlflow_falso.intentos_experimento == 1
    assert mlflow_falso.autolog == []


def test_configurar_reintenta_si_el_sdk_no_se_puede_importar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(observability, "_autolog_configurado", False)
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", "true")
    monkeypatch.setitem(sys.modules, "mlflow", None)

    assert observability.configure_mlflow_tracing() is False
    assert observability._autolog_configurado is False


def test_record_attributes_adjunta_al_span_activo(
    mlflow_falso: _MLflowFalso,
) -> None:
    span = _SpanFalso()
    mlflow_falso.span = span

    aplicado = observability.record_trace_attributes(
        {
            "incident_id": "INC-1001",
            "severity": 1,
            "duplicado": False,
            "nota": None,
            "objeto": _Serializable(),
            "largo": "x" * 600,
        }
    )

    assert aplicado is True
    assert span.atributos["incident_id"] == "INC-1001"
    assert span.atributos["severity"] == 1
    assert span.atributos["duplicado"] is False
    assert "nota" not in span.atributos
    assert span.atributos["objeto"] == "INC-1001"
    assert len(span.atributos["largo"]) == observability.MAXIMO_CARACTERES_VALOR


def test_record_attributes_sin_span_no_lanza(mlflow_falso: _MLflowFalso) -> None:
    mlflow_falso.span = None

    assert observability.record_trace_attributes({"incident_id": "INC-1"}) is False


def test_record_attributes_apagado_no_toca_el_span(
    mlflow_falso: _MLflowFalso, monkeypatch: pytest.MonkeyPatch
) -> None:
    span = _SpanFalso()
    mlflow_falso.span = span
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", "false")

    assert observability.record_trace_attributes({"incident_id": "INC-1"}) is False
    assert span.atributos == {}


def test_record_attributes_no_propaga_error_del_proveedor(
    mlflow_falso: _MLflowFalso,
) -> None:
    mlflow_falso.span = _SpanFalso(error=RuntimeError("span cerrado"))

    assert observability.record_trace_attributes({"incident_id": "INC-1"}) is False


def test_record_attributes_ignora_mapeo_vacio(mlflow_falso: _MLflowFalso) -> None:
    mlflow_falso.span = _SpanFalso()

    assert observability.record_trace_attributes({}) is False
    assert observability.record_trace_attributes({"nota": None}) is False


def test_la_fabrica_configura_la_traza(monkeypatch: pytest.MonkeyPatch) -> None:
    llamadas: List[bool] = []

    def _registro() -> bool:
        llamadas.append(True)
        return False

    monkeypatch.setattr(
        "src.adapters.outbound.factory.configure_mlflow_tracing", _registro
    )
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")

    servicio = build_incident_service()

    assert servicio is not None
    assert llamadas == [True]


def test_los_agentes_configuran_antes_de_compilar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llamadas: List[str] = []

    def _registro(nombre: str) -> None:
        llamadas.append(nombre)

    monkeypatch.setattr(
        "src.adapters.outbound.langgraph_triage_agent.configure_mlflow_tracing",
        lambda: _registro("triaje") or False,
    )
    monkeypatch.setattr(
        "src.adapters.outbound.langgraph_duplicate_detector.configure_mlflow_tracing",
        lambda: _registro("duplicados") or False,
    )

    from src.adapters.outbound.langgraph_duplicate_detector import (
        LangGraphDuplicateDetector,
    )
    from src.adapters.outbound.langgraph_triage_agent import LangGraphTriageAgent

    LangGraphTriageAgent()
    LangGraphDuplicateDetector(object(), object())  # type: ignore[arg-type]

    assert llamadas == ["triaje", "duplicados"]
