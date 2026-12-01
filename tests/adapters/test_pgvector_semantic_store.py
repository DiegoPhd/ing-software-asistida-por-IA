"""Pruebas del adaptador pgvector sin exigir un PostgreSQL real (H005).

La suite base usa dobles de conexión, cursor y proveedor de embeddings. El caso
de integración solo corre cuando `TEST_POSTGRES_URL` apunta a una base con la
extensión `vector` disponible y se omite en caso contrario, igual que la suite
de contrato del repositorio.
"""

import os
import uuid
from typing import Any, Dict, List, Optional, Tuple, get_args

import pytest

import src.adapters.outbound.pgvector_semantic_store as modulo
from src.adapters.outbound.pgvector_semantic_store import (
    DIMENSION_EMBEDDING,
    PgVectorIncidentSemanticStore,
)
from src.domain.models import (
    IncidentStatus,
    InvalidIncidentError,
    SimilarIncidentMatch,
)

TEST_POSTGRES_URL = os.getenv("TEST_POSTGRES_URL")


class _EmbeddingsFalsos:
    """Proveedor determinista de vectores de la dimensión esperada."""

    def __init__(self, dimension: int = DIMENSION_EMBEDDING) -> None:
        self._dimension = dimension
        self.consultas: List[str] = []

    def embed_query(self, text: str) -> List[float]:
        self.consultas.append(text)
        return [0.01] * self._dimension


class _CursorFalso:
    """Cursor mínimo que registra sentencias y devuelve filas fijas."""

    def __init__(
        self,
        filas: Optional[List[Dict[str, Any]]] = None,
        eventos: Optional[List[Any]] = None,
    ) -> None:
        self.filas = list(filas or [])
        self.eventos = eventos if eventos is not None else []
        self.ejecuciones: List[Tuple[str, Optional[Tuple[Any, ...]]]] = []

    def __enter__(self) -> "_CursorFalso":
        return self

    def __exit__(self, *_args: Any) -> bool:
        return False

    def execute(self, sql: str, parametros: Any = None) -> None:
        self.ejecuciones.append((sql, parametros))
        self.eventos.append(("execute", sql))

    def fetchall(self) -> List[Dict[str, Any]]:
        return self.filas

    def fetchone(self) -> Optional[Dict[str, Any]]:
        return self.filas[0] if self.filas else None


class _ConexionFalsa:
    """Conexión mínima con commit observable y un cursor reutilizable."""

    def __init__(
        self,
        filas: Optional[List[Dict[str, Any]]] = None,
        eventos: Optional[List[Any]] = None,
    ) -> None:
        self.eventos = eventos if eventos is not None else []
        self.cursor_actual = _CursorFalso(filas, self.eventos)
        self.commits = 0

    def __enter__(self) -> "_ConexionFalsa":
        return self

    def __exit__(self, *_args: Any) -> bool:
        return False

    def commit(self) -> None:
        self.commits += 1
        self.eventos.append("commit")

    def cursor(self) -> _CursorFalso:
        return self.cursor_actual


@pytest.fixture()
def almacen(
    monkeypatch: pytest.MonkeyPatch,
) -> Tuple[PgVectorIncidentSemanticStore, Dict[str, Any], _EmbeddingsFalsos]:
    """Store con esquema y conexión simulados, listo para operar sin red."""
    estado: Dict[str, Any] = {"filas": [], "conexiones": []}

    def _connect(_self: PgVectorIncidentSemanticStore) -> _ConexionFalsa:
        conexion = _ConexionFalsa(estado["filas"])
        estado["conexiones"].append(conexion)
        return conexion

    monkeypatch.setattr(
        PgVectorIncidentSemanticStore, "_ensure_schema", lambda self: None
    )
    monkeypatch.setattr(PgVectorIncidentSemanticStore, "_connect", _connect)

    proveedor = _EmbeddingsFalsos()
    instancia = PgVectorIncidentSemanticStore(
        "postgresql://no-usado/base", embeddings=proveedor
    )
    return instancia, estado, proveedor


def test_los_estados_conocidos_cubren_el_catalogo_del_dominio() -> None:
    assert set(modulo.ESTADOS_CONOCIDOS) == set(get_args(IncidentStatus))


def test_ensure_schema_confirma_la_extension_antes_de_registrarla(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    eventos: List[Any] = []
    conexion = _ConexionFalsa(eventos=eventos)

    monkeypatch.setattr(
        PgVectorIncidentSemanticStore, "_connect", lambda self: conexion
    )
    monkeypatch.setattr(
        modulo, "register_vector", lambda conn: eventos.append("register_vector")
    )

    PgVectorIncidentSemanticStore(
        "postgresql://no-usado/base", embeddings=_EmbeddingsFalsos()
    )

    assert eventos[0] == ("execute", modulo.SQL_CREAR_EXTENSION)
    assert eventos[1] == "commit"
    assert eventos[2] == "register_vector"
    assert eventos[3] == ("execute", modulo.SQL_CREAR_TABLA)
    assert eventos[4] == ("execute", modulo.SQL_CREAR_INDICE)
    assert conexion.commits == 1


def test_index_incident_hace_upsert_con_titulo_y_texto(
    almacen: Tuple[PgVectorIncidentSemanticStore, Dict[str, Any], _EmbeddingsFalsos],
) -> None:
    instancia, estado, proveedor = almacen

    instancia.index_incident(
        "INC-1001",
        "Pagos caidos",
        "Texto del reporte",
        "payments",
        "OPEN",
    )

    assert proveedor.consultas == ["Pagos caidos\n\nTexto del reporte"]
    sql, parametros = estado["conexiones"][-1].cursor_actual.ejecuciones[-1]
    assert "ON CONFLICT (incident_id) DO UPDATE" in sql
    assert parametros is not None
    assert parametros[:5] == (
        "INC-1001",
        "Pagos caidos",
        "Texto del reporte",
        "payments",
        "OPEN",
    )
    assert "%s::vector" in sql
    assert isinstance(parametros[5], str)
    assert len(parametros[5].strip("[]").split(",")) == DIMENSION_EMBEDDING


def test_index_incident_admite_el_estado_de_escalado(
    almacen: Tuple[PgVectorIncidentSemanticStore, Dict[str, Any], _EmbeddingsFalsos],
) -> None:
    instancia, estado, _proveedor = almacen

    instancia.index_incident(
        "INC-1002",
        "Timeout",
        "Pool agotado",
        "gateway",
        "ESCALATION_REQUIRED",
    )

    _sql, parametros = estado["conexiones"][-1].cursor_actual.ejecuciones[-1]
    assert parametros[4] == "ESCALATION_REQUIRED"  # type: ignore[index]


def test_search_similar_filtra_abiertos_excluye_y_mapea(
    almacen: Tuple[PgVectorIncidentSemanticStore, Dict[str, Any], _EmbeddingsFalsos],
) -> None:
    instancia, estado, _proveedor = almacen
    estado["filas"] = [
        {
            "incident_id": "INC-1003",
            "title": "Pagos",
            "component": "payments",
            "status": "ESCALATION_REQUIRED",
            "raw_text": "x" * 300,
            "similarity_score": 0.87,
        }
    ]

    resultados = instancia.search_similar(
        "pasarela caida",
        limit=3,
        only_open=True,
        exclude_incident_id="INC-1001",
        min_similarity=0.5,
    )

    sql, parametros = estado["conexiones"][-1].cursor_actual.ejecuciones[-1]
    assert "status IN ('OPEN', 'IN_PROGRESS', 'ESCALATION_REQUIRED')" in sql
    assert "incident_id <> %s" in sql
    assert "ORDER BY embedding <=> %s::vector LIMIT %s" in sql
    assert parametros is not None
    assert parametros[2] == 0.5
    assert parametros[3] == "INC-1001"
    assert parametros[5] == 3
    assert len(parametros) == 6

    assert len(resultados) == 1
    assert isinstance(resultados[0], SimilarIncidentMatch)
    assert resultados[0].status == "ESCALATION_REQUIRED"
    assert resultados[0].similarity_score == 0.87
    assert len(resultados[0].snippet) == 200
    assert resultados[0].snippet.endswith("…")


def test_search_similar_sin_filtro_abierto_no_restringe_estados(
    almacen: Tuple[PgVectorIncidentSemanticStore, Dict[str, Any], _EmbeddingsFalsos],
) -> None:
    instancia, estado, _proveedor = almacen

    instancia.search_similar("pagos", limit=2, only_open=False, min_similarity=0.1)

    sql, parametros = estado["conexiones"][-1].cursor_actual.ejecuciones[-1]
    assert "status IN" not in sql
    assert "incident_id <>" not in sql
    assert parametros is not None
    assert len(parametros) == 5
    assert parametros[4] == 2


def test_search_similar_rechaza_texto_vacio(
    almacen: Tuple[PgVectorIncidentSemanticStore, Dict[str, Any], _EmbeddingsFalsos],
) -> None:
    instancia, _estado, _proveedor = almacen

    with pytest.raises(InvalidIncidentError):
        instancia.search_similar("   ")


def test_search_similar_valida_limite_y_umbral(
    almacen: Tuple[PgVectorIncidentSemanticStore, Dict[str, Any], _EmbeddingsFalsos],
) -> None:
    instancia, _estado, _proveedor = almacen

    with pytest.raises(ValueError):
        instancia.search_similar("pagos", limit=0)
    with pytest.raises(ValueError):
        instancia.search_similar("pagos", min_similarity=1.5)


def test_index_incident_rechaza_estado_desconocido(
    almacen: Tuple[PgVectorIncidentSemanticStore, Dict[str, Any], _EmbeddingsFalsos],
) -> None:
    instancia, _estado, _proveedor = almacen

    with pytest.raises(InvalidIncidentError):
        instancia.index_incident(
            "INC-1004",
            "Pagos",
            "Texto",
            "payments",
            "UNKNOWN",  # type: ignore[arg-type]
        )


def test_index_incident_rechaza_dimension_incorrecta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        PgVectorIncidentSemanticStore, "_ensure_schema", lambda self: None
    )
    monkeypatch.setattr(
        PgVectorIncidentSemanticStore, "_connect", lambda self: _ConexionFalsa()
    )
    instancia = PgVectorIncidentSemanticStore(
        "postgresql://no-usado/base",
        embeddings=_EmbeddingsFalsos(dimension=10),
    )

    with pytest.raises(InvalidIncidentError):
        instancia.index_incident("INC-1005", "Pagos", "Texto", "payments", "OPEN")


@pytest.mark.skipif(
    not TEST_POSTGRES_URL, reason="TEST_POSTGRES_URL no definida: se omite PostgreSQL"
)
def test_integracion_indexa_filtra_y_excluye() -> None:
    import psycopg

    sufijo = uuid.uuid4().hex[:8]
    identificadores = [
        f"INC-{sufijo}-A",
        f"INC-{sufijo}-B",
        f"INC-{sufijo}-C",
    ]
    almacen = PgVectorIncidentSemanticStore(
        TEST_POSTGRES_URL, embeddings=_EmbeddingsFalsos()
    )

    try:
        almacen.index_incident(
            identificadores[0], "Pagos", "Pasarela caida", "payments", "OPEN"
        )
        almacen.index_incident(
            identificadores[1], "Pagos", "Pasarela caida", "payments", "RESOLVED"
        )
        almacen.index_incident(
            identificadores[2],
            "Pagos",
            "Pasarela caida",
            "payments",
            "ESCALATION_REQUIRED",
        )

        resultados = almacen.search_similar(
            "pasarela caida",
            limit=10,
            only_open=True,
            exclude_incident_id=identificadores[0],
            min_similarity=0.0,
        )
        encontrados = {resultado.incident_id for resultado in resultados}

        assert identificadores[1] not in encontrados
        assert identificadores[0] not in encontrados
        assert identificadores[2] in encontrados
    finally:
        with psycopg.connect(TEST_POSTGRES_URL) as conexion:
            with conexion.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM incident_embeddings WHERE incident_id = ANY(%s)",
                    (identificadores,),
                )
