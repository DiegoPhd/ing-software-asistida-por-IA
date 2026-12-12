"""Raíz de composición: selección del repositorio por `DATABASE_URL` (ADR-004).

Único punto que conoce clases concretas y el único que interpreta el DSN. El
inbound nunca instancia un repositorio ni lee la variable. La ausencia total de
la variable habilita la ruta local en memoria; un valor definido pero vacío es
un error de configuración y nunca cae a memoria en silencio (FR-006).

`build_incident_service` es la entrada compartida por los tres adaptadores de
entrada (REST, CLI y MCP): cada uno decide cuándo construir o reutilizar la
instancia, pero ninguno compone el repositorio ni el reloj por su cuenta.
"""

import os
import threading
from typing import Any, List, Optional

from src.adapters.outbound.observability import configure_mlflow_tracing
from src.adapters.outbound.postgres_repository import PostgresIncidentRepository
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.adapters.outbound.system_clock import SystemClock
from src.application.ports import IncidentRepositoryPort
from src.application.services import IncidentService
from src.domain.models import IncidentStatus, SimilarIncidentMatch

ESQUEMA_POSTGRESQL = "postgresql"
ESQUEMA_SQLITE = "sqlite"
PREFIJO_SQLITE = "sqlite:///"
PREFIJO_SQLITE_GENERICO = "sqlite://"
PREFIJO_POSTGRESQL = "postgresql://"
MEMORIA = ":memory:"

OPCIONES_VALIDAS = (
    "Use 'sqlite:///ruta/incidentops.db', 'sqlite:///:memory:' o "
    "'postgresql://usuario:clave@host:5432/base'."
)
DETALLE_VACIO = "DATABASE_URL está definida pero vacía. " + OPCIONES_VALIDAS
DETALLE_SIN_RUTA = "DATABASE_URL no indica archivo ni memoria. " + OPCIONES_VALIDAS


class ConfigurationError(RuntimeError):
    """Configuración inválida de la fuente de datos."""


def _leer_database_url(database_url: Optional[str]) -> Optional[str]:
    """Lee el DSN explícito o, si se omite, el de `DATABASE_URL`."""
    return database_url if database_url is not None else os.getenv("DATABASE_URL")


def _esquema(url: str) -> str:
    """Devuelve solo el esquema del DSN para mensajes sin credenciales."""
    return url.split("://", 1)[0] if "://" in url else url


def _error_de_esquema(url: str) -> ConfigurationError:
    """Error que cita como máximo el esquema, nunca el DSN ni credenciales."""
    return ConfigurationError(
        f"Esquema de DATABASE_URL no soportado: '{_esquema(url)}'. " + OPCIONES_VALIDAS
    )


def resolve_database_path(database_url: Optional[str] = None) -> str:
    """Traduce `DATABASE_URL` a la ruta que espera `sqlite3`.

    Ausente → memoria; `sqlite:///:memory:` → memoria; `sqlite:///ruta` →
    archivo; cualquier otro esquema o valor vacío → error de configuración sin
    intentar abrir nada.
    """
    url = _leer_database_url(database_url)
    if url is None:
        return MEMORIA
    limpia = url.strip()
    if not limpia:
        raise ConfigurationError(DETALLE_VACIO)
    if limpia == PREFIJO_SQLITE_GENERICO:
        raise ConfigurationError(DETALLE_SIN_RUTA)
    if not limpia.startswith(PREFIJO_SQLITE):
        raise _error_de_esquema(limpia)
    ruta = limpia[len(PREFIJO_SQLITE):]
    if not ruta.strip():
        raise ConfigurationError(DETALLE_SIN_RUTA)
    return ruta


def create_repository(database_url: Optional[str] = None) -> IncidentRepositoryPort:
    """Construye el repositorio concreto a partir del DSN."""
    url = _leer_database_url(database_url)
    if url is None:
        return SQLiteIncidentRepository(MEMORIA)

    limpia = url.strip()
    if not limpia:
        raise ConfigurationError(DETALLE_VACIO)
    if limpia.startswith(PREFIJO_POSTGRESQL):
        if not limpia[len(PREFIJO_POSTGRESQL):]:
            raise ConfigurationError(
                "DATABASE_URL no incluye usuario, host ni base. " + OPCIONES_VALIDAS
            )
        return PostgresIncidentRepository(limpia)
    if limpia.startswith(PREFIJO_SQLITE_GENERICO):
        return SQLiteIncidentRepository(resolve_database_path(limpia))
    raise _error_de_esquema(limpia)


class _AlmacenSemanticoPerezoso:
    """Proxy que construye el índice pgvector en su primera operación.

    Diferir la construcción evita que `build_incident_service` abra conexiones
    o ejecute DDL. Así `cli health` conserva su contrato de solo conectividad y
    el arranque no depende de que PostgreSQL o la extensión `vector` estén
    listos.
    """

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._instancia: Optional[Any] = None
        self._cerrojo = threading.Lock()

    def _obtener(self) -> Any:
        if self._instancia is None:
            with self._cerrojo:
                if self._instancia is None:
                    from src.adapters.outbound.pgvector_semantic_store import (
                        PgVectorIncidentSemanticStore,
                    )

                    self._instancia = PgVectorIncidentSemanticStore(self._dsn)
        return self._instancia

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: IncidentStatus,
    ) -> None:
        """Delega la indexación en el almacén real ya construido."""
        self._obtener().index_incident(
            incident_id=incident_id,
            title=title,
            raw_text=raw_text,
            component=component,
            status=status,
        )

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> List[SimilarIncidentMatch]:
        """Delega la búsqueda coseno en el almacén real ya construido."""
        return self._obtener().search_similar(
            query_text=query_text,
            limit=limit,
            only_open=only_open,
            exclude_incident_id=exclude_incident_id,
            min_similarity=min_similarity,
        )


def build_incident_service(database_url: Optional[str] = None) -> IncidentService:
    """Ensambla el caso de uso con persistencia, reloj, duplicados y triaje.

    Es la única construcción de `IncidentService` del proyecto: REST, CLI y MCP
    la comparten y ningún adaptador instancia el repositorio, el reloj, el
    índice semántico ni el clasificador. `GEMINI_API_KEY` se lee una sola vez y
    decide el clasificador: con clave se inyecta el agente de LangGraph en
    cualquier motor y sin clave la fachada determinista; el almacén pgvector
    perezoso sólo existe con PostgreSQL y clave. El detector de duplicados
    conserva su regla (LangGraph sólo con PostgreSQL y clave; heurístico en el
    resto). La trazabilidad MLflow es opt-in (`MLFLOW_TRACING_ENABLED`) y se
    configura aquí de forma idempotente; con la variable apagada no importa
    `mlflow`. Construir el servicio no abre conexiones ni ejecuta DDL y, sin
    trazabilidad, tampoco importa el SDK del proveedor.
    """
    configure_mlflow_tracing()
    url = _leer_database_url(database_url)
    repositorio = create_repository(url)
    reloj = SystemClock()
    clave_gemini = (os.getenv("GEMINI_API_KEY") or "").strip()

    from src.adapters.outbound.langgraph_duplicate_detector import (
        HeuristicDuplicateDetector,
        LangGraphDuplicateDetector,
    )
    from src.adapters.outbound.langgraph_triage_agent import (
        LangGraphTriageAgent,
        RuleBasedTriageClassifier,
    )

    if isinstance(repositorio, PostgresIncidentRepository) and clave_gemini:
        almacen = _AlmacenSemanticoPerezoso((url or "").strip())
        return IncidentService(
            repositorio,
            clock=reloj,
            semantic_store=almacen,
            duplicate_detector=LangGraphDuplicateDetector(almacen, repositorio),
            triage_classifier=LangGraphTriageAgent(almacen),
        )

    return IncidentService(
        repositorio,
        clock=reloj,
        duplicate_detector=HeuristicDuplicateDetector(repositorio),
        triage_classifier=(
            LangGraphTriageAgent() if clave_gemini else RuleBasedTriageClassifier()
        ),
    )
