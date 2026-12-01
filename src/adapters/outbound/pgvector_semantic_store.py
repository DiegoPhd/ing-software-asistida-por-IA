"""Adaptador del índice semántico de incidentes sobre PostgreSQL y pgvector.

Implementa `IncidentSemanticSearchPort` con `psycopg` y `pgvector`. El dominio
y la aplicación no conocen la extensión vectorial: este módulo traduce entre
los modelos puros y la tabla auxiliar `incident_embeddings`.

El esquema es idempotente y perezoso. `CREATE EXTENSION` se confirma con un
`commit` explícito antes de `register_vector` porque el registro del tipo
`vector` necesita que la extensión sea visible en la conexión. La tabla es un
índice derivado: su `ON CONFLICT DO UPDATE` no toca `incidents` ni relaja el
`INSERT` estricto del ciclo de vida (ADR-006).
"""

import threading
from typing import Dict, List, Optional, Protocol, Tuple

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

from src.domain.models import (
    IncidentStatus,
    InvalidIncidentError,
    SimilarIncidentMatch,
)

DIMENSION_EMBEDDING = 768
MODELO_EMBEDDING_POR_DEFECTO = "gemini-embedding-001"
MAX_SNIPPET = 200
TIEMPO_DE_CONEXION_SEGUNDOS = 2
LIMITE_MAXIMO_BUSQUEDA = 100

# `ESCALATION_REQUIRED` vive solo en el índice semántico; el catálogo persistido
# de H003 sigue siendo `OPEN`, `IN_PROGRESS`, `RESOLVED` y `CLOSED`.
ESTADOS_ABIERTOS_SEMANTICOS: Tuple[str, ...] = (
    "OPEN",
    "IN_PROGRESS",
    "ESCALATION_REQUIRED",
)
ESTADOS_CONOCIDOS: Tuple[str, ...] = ESTADOS_ABIERTOS_SEMANTICOS + (
    "RESOLVED",
    "CLOSED",
)

SQL_CREAR_EXTENSION = "CREATE EXTENSION IF NOT EXISTS vector"

SQL_CREAR_TABLA = """
CREATE TABLE IF NOT EXISTS incident_embeddings (
    incident_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    component TEXT NOT NULL,
    status TEXT NOT NULL,
    embedding vector(768) NOT NULL
)
"""

# HNSW con distancia coseno: el índice acompaña a `<=>` en `search_similar`.
SQL_CREAR_INDICE = """
CREATE INDEX IF NOT EXISTS idx_incident_embeddings_hnsw
    ON incident_embeddings USING hnsw (embedding vector_cosine_ops)
"""

# Upsert sobre la tabla derivada: reindexar es idempotente y nunca duplica.
# El vector viaja como texto con cast explícito para no depender de que cada
# conexión de operación haya registrado el tipo `vector`.
SQL_INDEXAR = """
INSERT INTO incident_embeddings
    (incident_id, title, raw_text, component, status, embedding)
VALUES (%s, %s, %s, %s, %s, %s::vector)
ON CONFLICT (incident_id) DO UPDATE SET
    title = EXCLUDED.title,
    raw_text = EXCLUDED.raw_text,
    component = EXCLUDED.component,
    status = EXCLUDED.status,
    embedding = EXCLUDED.embedding
"""

SQL_BUSCAR_BASE = """
SELECT incident_id, title, component, status, raw_text,
       1 - (embedding <=> %s::vector) AS similarity_score
FROM incident_embeddings
"""

FILTRO_ESTADOS_ABIERTOS = "status IN (" + ", ".join(
    f"'{estado}'" for estado in ESTADOS_ABIERTOS_SEMANTICOS
) + ")"


class EmbeddingProvider(Protocol):
    """Proveedor mínimo de embeddings que consume el adaptador."""

    def embed_query(self, text: str) -> List[float]:
        """Devuelve el vector de similitud de una consulta de texto."""
        ...


def _texto_para_embedder(title: str, raw_text: str) -> str:
    """Compone el texto indexado: título y cuerpo, sin partes vacías."""
    partes = [(title or "").strip(), (raw_text or "").strip()]
    return "\n\n".join(parte for parte in partes if parte)


def _crear_snippet(raw_text: str) -> str:
    """Resume el reporte en una línea de hasta `MAX_SNIPPET` caracteres."""
    texto = " ".join((raw_text or "").split())
    if len(texto) <= MAX_SNIPPET:
        return texto
    return texto[: MAX_SNIPPET - 1].rstrip() + "…"


class PgVectorIncidentSemanticStore:
    """Índice semántico de incidentes sobre PostgreSQL con pgvector."""

    def __init__(
        self, dsn: str, embeddings: Optional[EmbeddingProvider] = None
    ) -> None:
        self._dsn = dsn
        self._embeddings = embeddings
        self._schema_lock = threading.Lock()
        self._schema_ready = False
        try:
            self._ensure_schema()
        except (psycopg.Error, OSError):
            # Arranque tolerante: el esquema se reintenta en la primera operación.
            self._schema_ready = False

    # ------------------------------------------------------------------
    # Conexión, esquema y embeddings
    # ------------------------------------------------------------------

    def _connect(self) -> "psycopg.Connection":
        """Abre una conexión corta con espera acotada y filas por nombre."""
        return psycopg.connect(
            self._dsn,
            row_factory=dict_row,
            connect_timeout=TIEMPO_DE_CONEXION_SEGUNDOS,
        )

    def _ensure_schema(self) -> None:
        """Crea la extensión, la tabla y el índice HNSW de forma idempotente."""
        if self._schema_ready:
            return
        with self._schema_lock:
            if self._schema_ready:
                return
            with self._connect() as conexion:
                with conexion.cursor() as cursor:
                    cursor.execute(SQL_CREAR_EXTENSION)
                # El tipo debe estar confirmado antes de registrarlo en psycopg.
                conexion.commit()
                register_vector(conexion)
                with conexion.cursor() as cursor:
                    cursor.execute(SQL_CREAR_TABLA)
                    cursor.execute(SQL_CREAR_INDICE)
            self._schema_ready = True

    def _proveedor(self) -> EmbeddingProvider:
        """Devuelve el proveedor inyectado o construye el de Gemini una vez."""
        if self._embeddings is None:
            self._embeddings = self._construir_proveedor_por_defecto()
        return self._embeddings

    @staticmethod
    def _construir_proveedor_por_defecto() -> EmbeddingProvider:
        """Construye Gemini solo cuando se necesita, sin exigir clave al crear."""
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        return GoogleGenerativeAIEmbeddings(
            model=MODELO_EMBEDDING_POR_DEFECTO,
            output_dimensionality=DIMENSION_EMBEDDING,
        )

    def _embeber(self, texto: str) -> Vector:
        """Emite el vector de `texto` y rechaza dimensiones incoherentes."""
        vector = self._proveedor().embed_query(texto)
        if not isinstance(vector, (list, tuple)):
            raise InvalidIncidentError(
                "El proveedor de embeddings no devolvió una lista de números."
            )
        if len(vector) != DIMENSION_EMBEDDING:
            raise InvalidIncidentError(
                "El embedding debe tener "
                f"{DIMENSION_EMBEDDING} dimensiones; se recibieron {len(vector)}."
            )
        return Vector([float(valor) for valor in vector])

    # ------------------------------------------------------------------
    # Puerto
    # ------------------------------------------------------------------

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: IncidentStatus,
    ) -> None:
        """Inserta o reindexa el incidente, validando estado y dimensión."""
        id_limpio = (incident_id or "").strip()
        if not id_limpio:
            raise InvalidIncidentError(
                "El campo incident_id no puede estar vacío ni contener solo espacios."
            )
        if status not in ESTADOS_CONOCIDOS:
            raise InvalidIncidentError(f"Estado de incidente desconocido: {status}")
        texto = _texto_para_embedder(title, raw_text)
        if not texto:
            raise InvalidIncidentError(
                "El incidente no tiene título ni texto que indexar."
            )

        self._ensure_schema()
        vector = self._embeber(texto)
        with self._connect() as conexion:
            with conexion.cursor() as cursor:
                cursor.execute(
                    SQL_INDEXAR,
                    (
                        id_limpio,
                        title,
                        raw_text,
                        component,
                        status,
                        vector.to_text(),
                    ),
                )

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> List[SimilarIncidentMatch]:
        """Recupera los incidentes más similares por distancia coseno.

        La similitud se calcula en SQL (`1 - distancia`) y se filtra en la
        misma consulta. El `ORDER BY embedding <=> ...` permite que el
        planificador use el índice HNSW; el resultado se acota con `limit`.
        """
        texto = (query_text or "").strip()
        if not texto:
            raise InvalidIncidentError(
                "El texto de consulta no puede estar vacío ni contener solo espacios."
            )
        if limit < 1:
            raise ValueError("limit debe ser mayor o igual a 1.")
        if limit > LIMITE_MAXIMO_BUSQUEDA:
            limit = LIMITE_MAXIMO_BUSQUEDA
        if not 0.0 <= min_similarity <= 1.0:
            raise ValueError("min_similarity debe estar entre 0.0 y 1.0.")

        self._ensure_schema()
        vector_texto = self._embeber(texto).to_text()
        excluir = (exclude_incident_id or "").strip()

        condiciones = ["1 - (embedding <=> %s::vector) >= %s"]
        parametros: List[object] = [vector_texto, vector_texto, min_similarity]
        if only_open:
            condiciones.append(FILTRO_ESTADOS_ABIERTOS)
        if excluir:
            condiciones.append("incident_id <> %s")
            parametros.append(excluir)
        parametros.append(vector_texto)
        parametros.append(limit)

        sentencia = (
            SQL_BUSCAR_BASE
            + " WHERE "
            + " AND ".join(condiciones)
            + " ORDER BY embedding <=> %s::vector LIMIT %s"
        )

        with self._connect() as conexion:
            with conexion.cursor() as cursor:
                cursor.execute(sentencia, tuple(parametros))
                filas = cursor.fetchall()
        return [self._fila_a_match(fila) for fila in filas]

    @staticmethod
    def _fila_a_match(fila: Dict[str, object]) -> SimilarIncidentMatch:
        """Mapea una fila `dict_row` al modelo de dominio, validando el estado."""
        status = fila["status"]
        if status not in ESTADOS_CONOCIDOS:
            raise InvalidIncidentError(
                f"Estado de incidente desconocido en el índice: {status}"
            )
        return SimilarIncidentMatch(
            incident_id=str(fila["incident_id"]),
            title=str(fila["title"]),
            component=str(fila["component"]),
            status=status,  # type: ignore[arg-type]
            similarity_score=float(fila["similarity_score"]),  # type: ignore[arg-type]
            snippet=_crear_snippet(str(fila["raw_text"] or "")),
        )
