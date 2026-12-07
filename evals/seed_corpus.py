"""Siembra del corpus de evaluación sobre una base PostgreSQL desechable.

Uso (con `db-eval` arriba, `docker compose --profile eval up -d --wait`):

    uv run --env-file .env python -m evals.seed_corpus

`resolve_eval_database_url` y `load_seed_corpus` son puras: leen el entorno y el
JSON de muestra sin abrir conexiones ni invocar al proveedor de embeddings, de
modo que pueden importarse y probarse sin PostgreSQL ni Gemini. Todo acceso a
`src/adapters` se importa de forma perezosa dentro de las funciones que sí
necesitan red.

La base de evaluación es siempre `EVAL_DATABASE_URL`: `DATABASE_URL` solo se
lee como guarda de seguridad y jamás se usa para conectar, truncar ni sembrar.
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple
from urllib.parse import unquote, urlsplit

from src.application.ports import (
    IncidentRepositoryPort,
    IncidentSemanticSearchPort,
)
from src.domain.models import Incident
from src.domain.triage_rules import classify_impact

__all__ = [
    "EXCLUDED_INCIDENT_IDS",
    "PAYMENTS_DUPLICATE_GROUP_KEY",
    "SAMPLE_INCIDENTS_PATH",
    "SEED_INCIDENT_IDS",
    "load_seed_corpus",
    "main",
    "prepare_eval_environment",
    "reset_eval_tables",
    "resolve_eval_database_url",
    "seed_eval_corpus",
]

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_INCIDENTS_PATH = REPO_ROOT / "data" / "sample_incidents.json"

# Corpus aprobado: se selecciona por lista blanca, no por descarte.
SEED_INCIDENT_IDS: Tuple[str, ...] = (
    "INC-1001",
    "INC-1002",
    "INC-1003",
    "INC-1004",
    "INC-1005",
    "INC-1007",
    "INC-1009",
    "INC-1010",
)

# Excluidos a propósito: INC-1006 duplica a INC-1001 e INC-1008 a INC-1003.
EXCLUDED_INCIDENT_IDS: Tuple[str, ...] = ("INC-1006", "INC-1008")

PAYMENTS_DUPLICATE_GROUP_KEY = "payments-gateway:http-502-outage"
PAYMENTS_DUPLICATE_GROUP_ID = "INC-1001"

EVAL_DATABASE_SCHEME = "postgresql"
EVAL_DATABASE_SUFFIX = "_eval"
EVAL_TABLES: Tuple[str, ...] = ("incident_embeddings", "incidents")
TIEMPO_DE_CONEXION_SEGUNDOS = 2

SQL_EXISTE_TABLA = "SELECT to_regclass(%s) AS tabla"

# Títulos limpios para el índice semántico. No alimentan `classify_impact`: la
# clasificación usa únicamente el `raw_text` original.
SEED_TITLES = {
    "INC-1001": (
        "Gateway de pagos devuelve HTTP 502 en todas las transacciones con tarjeta"
    ),
    "INC-1002": "Cuenta bloqueada tras tres intentos de acceso",
    "INC-1003": "Dashboard de reportes históricos lento con más de 10.000 órdenes",
    "INC-1004": "Solicitud de cambio de color del botón de exportar CSV",
    "INC-1005": "Cluster PostgreSQL al 94% de conexiones con timeouts en facturación",
    "INC-1007": "Fuga de facturas entre organizaciones al manipular company_id",
    "INC-1009": "Exportación mensual a Excel tarda 20 segundos",
    "INC-1010": "Certificado TLS de staging vence en 14 días",
}

OPCIONES_DSN = (
    "Defina EVAL_DATABASE_URL como "
    "'postgresql://usuario:clave@host:5433/incidentops_eval', con una base "
    "terminada en '_eval' y distinta de DATABASE_URL."
)


# ----------------------------------------------------------------------
# DSN de evaluación
# ----------------------------------------------------------------------


def _partes(dsn: str):
    """Separa el DSN sin exponer credenciales en los mensajes de error."""
    try:
        return urlsplit(dsn)
    except ValueError as exc:
        raise ValueError("El DSN de evaluación no es una URL válida. " + OPCIONES_DSN) from exc


def _nombre_base(dsn: str) -> str:
    """Devuelve el nombre de la base, ignorando barra final y query string."""
    ruta = _partes(dsn).path.rstrip("/")
    if not ruta:
        return ""
    return unquote(ruta.rsplit("/", 1)[-1])


def _huella(dsn: str) -> Optional[Tuple[str, Optional[str], Optional[int], str]]:
    """Identifica una base por esquema, host, puerto y ruta, sin credenciales."""
    try:
        partes = urlsplit(dsn)
    except ValueError:
        return None
    ruta = partes.path.rstrip("/")
    if not partes.scheme or not ruta:
        return None
    return (partes.scheme, partes.hostname, partes.port, ruta)


def _misma_base(primero: str, segundo: str) -> bool:
    """Verdadero si ambos DSN apuntan literalmente a la misma base.

    Compara la cadena y, cuando ambas parsean, la huella sin credenciales: así
    `postgresql://otro_usuario@host:5433/incidentops` no se cuela como "distinta"
    solo porque cambia el usuario.
    """
    if primero == segundo:
        return True
    firma_primero = _huella(primero)
    firma_segundo = _huella(segundo)
    return firma_primero is not None and firma_primero == firma_segundo


def _validar_dsn_eval(dsn: str) -> str:
    """Valida el DSN de evaluación sin abrir conexiones ni citar credenciales.

    Exige esquema `postgresql`, base terminada en `_eval` y que no coincida con
    `DATABASE_URL`. Reutilizable por `reset_eval_tables` para que el truncado
    sea seguro incluso si se invoca de forma directa.
    """
    limpio = (dsn or "").strip()
    if not limpio:
        raise ValueError(
            "EVAL_DATABASE_URL no está definida o está vacía. " + OPCIONES_DSN
        )

    esquema = _partes(limpio).scheme
    if esquema != EVAL_DATABASE_SCHEME:
        raise ValueError(
            "El DSN de evaluación debe usar el esquema 'postgresql' "
            f"(recibido '{esquema or 'sin esquema'}'). " + OPCIONES_DSN
        )

    nombre = _nombre_base(limpio)
    if (
        not nombre
        or nombre == EVAL_DATABASE_SUFFIX
        or not nombre.endswith(EVAL_DATABASE_SUFFIX)
    ):
        raise ValueError(
            "La base de evaluación debe tener un nombre terminado en "
            f"'{EVAL_DATABASE_SUFFIX}' (recibido '{nombre or 'sin nombre'}'). "
            + OPCIONES_DSN
        )

    produccion = (os.getenv("DATABASE_URL") or "").strip()
    if produccion and _misma_base(limpio, produccion):
        raise ValueError(
            "EVAL_DATABASE_URL no puede apuntar a la misma base que DATABASE_URL. "
            + OPCIONES_DSN
        )
    return limpio


def resolve_eval_database_url() -> str:
    """Devuelve el DSN de evaluación validado o lanza `ValueError`.

    No abre ninguna conexión y no cita el DSN completo en los errores: solo el
    esquema o el nombre de la base.
    """
    return _validar_dsn_eval(os.getenv("EVAL_DATABASE_URL") or "")


# ----------------------------------------------------------------------
# Corpus de muestra
# ----------------------------------------------------------------------


def _instante_naive(valor: object, identificador: str) -> datetime:
    """Parsea `created_at` y rechaza fechas con zona horaria."""
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError(f"El reporte {identificador} no tiene created_at válido.")
    try:
        instante = datetime.fromisoformat(valor)
    except ValueError as exc:
        raise ValueError(
            f"created_at inválido en {identificador}: {valor!r}"
        ) from exc
    if instante.tzinfo is not None and instante.tzinfo.utcoffset(instante) is not None:
        raise ValueError(
            f"created_at de {identificador} debe ser naive, sin zona horaria."
        )
    return instante


def _indexar_reportes(reportes: object, ruta: Path) -> dict:
    """Indexa los reportes por identificador rechazando duplicados y vacíos."""
    if not isinstance(reportes, list):
        raise ValueError(f"El corpus de muestra debe ser una lista: {ruta}")
    por_id: dict = {}
    for reporte in reportes:
        if not isinstance(reporte, dict):
            raise ValueError(f"El corpus de muestra contiene un reporte inválido: {ruta}")
        identificador = str(reporte.get("id") or "").strip()
        if not identificador:
            raise ValueError(f"El corpus de muestra contiene un id vacío: {ruta}")
        if identificador in por_id:
            raise ValueError(
                f"Identificador repetido en el corpus de muestra: {identificador}"
            )
        por_id[identificador] = reporte
    return por_id


def load_seed_corpus(sample_path: Optional[Path] = None) -> list[Incident]:
    """Carga los ocho incidentes sembrados desde `data/sample_incidents.json`.

    Selecciona exactamente `SEED_INCIDENT_IDS` en ese orden, asigna títulos
    limpios y deriva componente, severidad y equipo con `classify_impact` a
    partir del `raw_text` original. Todos quedan `OPEN`, sin `resolved_at`, y
    solo `INC-1001` hereda `duplicate_group_key`.
    """
    ruta = Path(sample_path) if sample_path is not None else SAMPLE_INCIDENTS_PATH
    reportes = json.loads(ruta.read_text(encoding="utf-8"))
    por_id = _indexar_reportes(reportes, ruta)

    incidentes: list[Incident] = []
    for identificador in SEED_INCIDENT_IDS:
        reporte = por_id.get(identificador)
        if reporte is None:
            raise ValueError(f"El corpus de muestra no contiene {identificador}.")
        raw_text = str(reporte.get("raw_text") or "").strip()
        if not raw_text:
            raise ValueError(
                f"El reporte {identificador} no tiene texto para clasificar."
            )
        triaje = classify_impact(identificador, raw_text)
        incidentes.append(
            Incident(
                incident_id=identificador,
                title=SEED_TITLES[identificador],
                component=triaje.component,
                severity=triaje.severity,
                status="OPEN",
                created_at=_instante_naive(reporte.get("created_at"), identificador),
                resolved_at=None,
                raw_text=raw_text,
                recommended_team=triaje.recommended_team,
                duplicate_group_key=(
                    PAYMENTS_DUPLICATE_GROUP_KEY
                    if identificador == PAYMENTS_DUPLICATE_GROUP_ID
                    else None
                ),
            )
        )

    if len(incidentes) != len(SEED_INCIDENT_IDS):
        raise ValueError(
            "El corpus de evaluación debe contener exactamente "
            f"{len(SEED_INCIDENT_IDS)} incidentes."
        )
    return incidentes


# ----------------------------------------------------------------------
# Reset y siembra sobre PostgreSQL
# ----------------------------------------------------------------------


def reset_eval_tables(eval_dsn: str) -> None:
    """Vacía `incident_embeddings` e `incidents` si existen.

    Usa una conexión corta contra el DSN de evaluación, nunca contra
    `DATABASE_URL`. `sla_policies` no se trunca: es la siembra idempotente del
    repositorio y el resumen depende de su `INNER JOIN`.
    """
    dsn = _validar_dsn_eval(eval_dsn)

    import psycopg
    from psycopg import sql
    from psycopg.rows import dict_row

    with psycopg.connect(
        dsn,
        row_factory=dict_row,
        connect_timeout=TIEMPO_DE_CONEXION_SEGUNDOS,
    ) as conexion:
        with conexion.cursor() as cursor:
            for tabla in EVAL_TABLES:
                cursor.execute(SQL_EXISTE_TABLA, (tabla,))
                fila = cursor.fetchone()
                if fila is not None and fila["tabla"] is not None:
                    cursor.execute(
                        sql.SQL("TRUNCATE TABLE {}").format(sql.Identifier(tabla))
                    )


def seed_eval_corpus(
    repository: IncidentRepositoryPort,
    semantic_store: Optional[IncidentSemanticSearchPort] = None,
    sample_path: Optional[Path] = None,
) -> list[str]:
    """Persiste el corpus y, si hay índice, lo indexa; devuelve los IDs.

    Primero se guardan los ocho incidentes y después se indexan, para que el
    corpus persistido quede completo aunque falle el proveedor de embeddings.
    Un fallo de indexación es ruidoso: el índice es una proyección derivada,
    pero una siembra a medias no debe pasar desapercibida.
    """
    incidentes = load_seed_corpus(sample_path)

    for incidente in incidentes:
        repository.save_incident(incidente)

    if semantic_store is not None:
        for incidente in incidentes:
            try:
                semantic_store.index_incident(
                    incident_id=incidente.incident_id,
                    title=incidente.title,
                    raw_text=incidente.raw_text or "",
                    component=incidente.component,
                    status=incidente.status,
                )
            except Exception as exc:
                raise RuntimeError(
                    "No se pudo indexar "
                    f"{incidente.incident_id} en el índice semántico: {exc}"
                ) from exc

    return [incidente.incident_id for incidente in incidentes]


def prepare_eval_environment() -> list[str]:
    """Resuelve el DSN, resetea la base de evaluación y siembra el corpus.

    Construye primero el repositorio y el índice: ambos crean su esquema de
    forma idempotente y tolerante, de modo que el truncado posterior solo borra
    filas y la siembra encuentra las tablas y las políticas de SLA listas.
    """
    eval_dsn = resolve_eval_database_url()

    from src.adapters.outbound.factory import create_repository
    from src.adapters.outbound.pgvector_semantic_store import (
        PgVectorIncidentSemanticStore,
    )

    repositorio = create_repository(eval_dsn)
    almacen = PgVectorIncidentSemanticStore(dsn=eval_dsn)
    reset_eval_tables(eval_dsn)
    return seed_eval_corpus(repositorio, almacen)


def main() -> int:
    """Valida la configuración, prepara el entorno e imprime los IDs.

    Exit 0 con los ocho IDs en `stdout` (uno por línea), 2 si falta
    `GEMINI_API_KEY` o el DSN de evaluación es inválido, y 1 ante cualquier otro
    fallo. El diagnóstico va siempre a `stderr`.
    """
    if not (os.getenv("GEMINI_API_KEY") or "").strip():
        print(
            "GEMINI_API_KEY no está definida: el índice semántico requiere embeddings.",
            file=sys.stderr,
        )
        return 2

    try:
        resolve_eval_database_url()
    except ValueError as exc:
        print(f"Configuración de evaluación inválida: {exc}", file=sys.stderr)
        return 2

    try:
        ids = prepare_eval_environment()
    except Exception as exc:
        print(
            f"La siembra del corpus de evaluación falló: {exc}",
            file=sys.stderr,
        )
        return 1

    for incident_id in ids:
        print(incident_id)
    print(f"{len(ids)} incidentes sembrados e indexados.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
