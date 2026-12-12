"""Trazabilidad opt-in de MLflow para los adaptadores de salida.

El módulo vive en `src/adapters/outbound/`, la única capa sin veto de Ruff para
`mlflow`: el ban `TID251` sigue vigente en `src/domain/`, `src/application/` y
`src/adapters/inbound/`, de modo que ninguna capa interna conoce el proveedor de
trazas ni el arnés de `evals/`.

Todo es opt-in. Sin `MLFLOW_TRACING_ENABLED` activo, `configure_mlflow_tracing`
y `record_trace_attributes` devuelven de inmediato y **no importan** `mlflow`:
las pruebas offline y las evaluaciones sin servidor de tracking no pagan el
import ni abren conexiones. La configuración es idempotente por proceso (se
serializa con un cerrojo y el `autolog` se ejecuta una sola vez) y **nunca
propaga excepciones**: un servidor inaccesible sólo deja un diagnóstico en
`stderr` y degrada a la ejecución sin trazas. `stdout` no se usa.

Si `MLFLOW_TRACKING_URI` apunta a un servidor inaccesible, los reintentos
propios de MLflow retrasan **sólo** la primera construcción; el fallo se
diagnostica una vez y el proceso sigue operando sin trazas.
"""

import os
import sys
import threading
from typing import Any, Dict, Mapping, Optional

VARIABLE_ENTORNO = "MLFLOW_TRACING_ENABLED"
VARIABLE_TRACKING = "MLFLOW_TRACKING_URI"
TRACKING_URI_POR_DEFECTO = "http://localhost:5000"
EXPERIMENTO_POR_DEFECTO = "incidentops-runtime"
VALORES_ACTIVOS = frozenset({"1", "true", "yes", "on", "si", "sí"})

MAXIMO_CARACTERES_CLAVE = 250
MAXIMO_CARACTERES_VALOR = 500

_cerrojo = threading.Lock()
_autolog_configurado = False


def _log(mensaje: str) -> None:
    """Escribe un diagnóstico en `stderr` sin tocar `stdout`."""
    print(f"[observability] {mensaje}", file=sys.stderr)


def is_mlflow_tracing_enabled() -> bool:
    """Indica si la traza está activada; ausente o `false` significa apagada."""
    return (os.getenv(VARIABLE_ENTORNO) or "").strip().lower() in VALORES_ACTIVOS


def configure_mlflow_tracing(
    tracking_uri: Optional[str] = None,
    experiment_name: Optional[str] = None,
) -> bool:
    """Activa el `autolog` de LangChain una sola vez por proceso.

    Sin la variable activa es un no-op que ni siquiera importa `mlflow`. Con la
    variable activa resuelve la URI (argumento, entorno o el valor por defecto
    del entorno de evaluación), fija el experimento y registra el `autolog`.
    Devuelve `True` sólo si todo se aplicó; cualquier fallo se registra en
    `stderr` y devuelve `False`, nunca se propaga.
    """
    global _autolog_configurado

    if not is_mlflow_tracing_enabled():
        return False

    uri = (tracking_uri or os.getenv(VARIABLE_TRACKING) or "").strip()
    uri = uri or TRACKING_URI_POR_DEFECTO
    experimento = (experiment_name or "").strip() or EXPERIMENTO_POR_DEFECTO

    with _cerrojo:
        if _autolog_configurado:
            return False
        try:
            import mlflow
            import mlflow.langchain
        except Exception as exc:  # noqa: BLE001 - degradar sin trazas
            _log(f"MLflow no está disponible: {type(exc).__name__}: {exc}")
            return False

        # La bandera se marca antes de la parte de red: un tracking inaccesible
        # no debe repetir la espera en cada construcción de agente.
        _autolog_configurado = True
        try:
            mlflow.set_tracking_uri(uri)
            mlflow.set_experiment(experimento)
            mlflow.langchain.autolog(log_traces=True, silent=True)
        except Exception as exc:  # noqa: BLE001 - degradar sin trazas
            _log(
                f"No se pudo activar el autolog de MLflow en {uri} "
                f"(experimento '{experimento}'): {type(exc).__name__}: {exc}"
            )
            return False

        _log(f"Trazas MLflow activas en {uri} (experimento '{experimento}').")
        return True


def _serializar_atributos(attributes: Mapping[str, Any]) -> Dict[str, Any]:
    """Reduce el mapeo a escalares acotados que MLflow acepta como atributos."""
    limpios: Dict[str, Any] = {}
    for clave, valor in attributes.items():
        if valor is None:
            continue
        nombre = str(clave)[:MAXIMO_CARACTERES_CLAVE]
        if isinstance(valor, (bool, int, float)):
            limpios[nombre] = valor
        elif isinstance(valor, str):
            limpios[nombre] = valor[:MAXIMO_CARACTERES_VALOR]
        else:
            limpios[nombre] = str(valor)[:MAXIMO_CARACTERES_VALOR]
    return limpios


def record_trace_attributes(attributes: Mapping[str, Any]) -> bool:
    """Adjunta atributos serializables al span activo, si existe.

    Devuelve `True` sólo cuando se aplicaron. Sin traza activa, con la variable
    apagada o ante cualquier error del proveedor devuelve `False` sin lanzar:
    la observabilidad nunca condiciona la operación de negocio.
    """
    if not attributes or not is_mlflow_tracing_enabled():
        return False

    limpios = _serializar_atributos(attributes)
    if not limpios:
        return False

    try:
        import mlflow

        span = mlflow.get_current_active_span()
        if span is None:
            return False
        span.set_attributes(limpios)
        return True
    except Exception as exc:  # noqa: BLE001 - degradar sin trazas
        _log(
            "No se pudieron adjuntar atributos a la traza: "
            f"{type(exc).__name__}: {exc}"
        )
        return False
