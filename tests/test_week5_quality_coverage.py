"""Cobertura de calidad de la Semana 5: casos borde reales, 100 % offline.

Matriz de fronteras que cubre este archivo:

* SLA: 24x7 (P0/P1) frente a horario hábil (P2/P3); bordes 08:00/18:00, fin de
  semana, ventana multi-día, segundos incompletos y umbrales exactos de
  incumplimiento y escalamiento.
* Triaje: todas las ramas de `classify_impact` (marcadores P0-P3, valor por
  defecto P2, catálogo cerrado de componentes, precedencia y equipos).
* Duplicados: identidad, componente, estado, texto ausente, ventana exacta,
  orden canónico, herencia de clave y candidatos posteriores o disímiles.
* Aplicación: `ValidationError` con su código y campo, `IncidentNotFoundError`,
  alta con duplicados sobre SQLite real, conflicto del `INSERT` estricto y
  `search_similar_incidents` (validación, degradación 503 y solo lectura).

Nota de contrato: `RepositoryNotConfiguredError` no existe en este árbol. La
raíz de composición siempre construye un repositorio y la configuración inválida
se publica como `ConfigurationError`; el único puerto opcional del servicio es
el índice semántico, cuya ausencia se publica como
`SemanticStoreUnavailableError` (503). Se prueban ambas fronteras reales en
lugar de inventar una excepción fuera del contrato.

Los dobles viven solo en los puertos de salida; las reglas de dominio y el caso
de uso se ejecutan reales. Sin red, sin Gemini, sin PostgreSQL y sin `sleep`.
"""

from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence

import pytest

from src.adapters.outbound.factory import ConfigurationError, create_repository
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.services import (
    CREATE_CREACION_INVALIDA,
    CREATE_ID_CONFLICTO,
    CREATE_ID_DEMASIADO_LARGO,
    CREATE_ID_VACIO,
    CREATE_TEXTO_DEMASIADO_LARGO,
    CREATE_TEXTO_VACIO,
    CREATE_TITULO_DEMASIADO_LARGO,
    CREATE_TITULO_VACIO,
    SEARCH_ALMACEN_NO_DISPONIBLE,
    SEARCH_CONSULTA_VACIA,
    SEARCH_LIMITE_INVALIDO,
    SLA_DATOS_INCONSISTENTES,
    SLA_ID_VACIO,
    SLA_INCIDENTE_NO_ENCONTRADO,
    SLA_REFERENCIA_INCONSISTENTE,
    SLA_REFERENCIA_INVALIDA,
    SUMMARY_COMPONENTE_DEMASIADO_LARGO,
    SUMMARY_REFERENCIA_INCONSISTENTE,
    SUMMARY_REFERENCIA_INVALIDA,
    TRIAGE_ID_DEMASIADO_LARGO,
    TRIAGE_ID_VACIO,
    TRIAGE_TEXTO_DEMASIADO_LARGO,
    TRIAGE_TEXTO_VACIO,
    DataInconsistencyError,
    IncidentAlreadyExistsError,
    IncidentNotFoundError,
    IncidentService,
    SemanticStoreUnavailableError,
    ValidationError,
)
from src.domain.models import (
    DuplicateDetectionResult,
    Incident,
    IncidentStatus,
    InvalidIncidentError,
    SimilarIncidentMatch,
    TemporalInconsistencyError,
    derivar_titulo,
)
from src.domain.severity import COMPONENT_TEAM, team_for_component
from src.domain.sla_calculator import evaluate_sla_detail, evaluate_sla_status
from src.domain.triage_rules import (
    DuplicateAssessment,
    assess_duplicates,
    classify_impact,
    is_equivalent,
)

LUNES = datetime(2026, 11, 16, 8, 0, 0)
SABADO = datetime(2026, 11, 21, 0, 0, 0)
DOMINGO = datetime(2026, 11, 22, 0, 0, 0)
ALTA = datetime(2026, 11, 20, 10, 0, 0)
TEXTO_P0 = "Pasarela de pagos caída: ningún comercio puede cobrar con tarjeta."


# ---------------------------------------------------------------------------
# Dobles de los puertos de salida
# ---------------------------------------------------------------------------


class _RelojFijo:
    """Doble de `ClockPort` con un instante constante y determinista."""

    def __init__(self, instante: datetime = ALTA) -> None:
        self._instante = instante

    def now(self) -> datetime:
        return self._instante


class _RepositorioEspia:
    """Doble del puerto que registra escrituras y filtros del resumen."""

    def __init__(self, incidentes: Sequence[Incident] = ()) -> None:
        self.incidentes: List[Incident] = list(incidentes)
        self.guardados: List[Incident] = []
        self.filtros: List[Optional[str]] = []

    def save_incident(self, incident: Incident) -> None:
        if any(
            existente.incident_id == incident.incident_id
            for existente in self.incidentes
        ):
            raise IncidentAlreadyExistsError(incident.incident_id)
        self.incidentes.append(incident)
        self.guardados.append(incident)

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        return next(
            (
                incidente
                for incidente in self.incidentes
                if incidente.incident_id == incident_id
            ),
            None,
        )

    def find_open_duplicates(self, incident: Incident) -> Sequence[Incident]:
        return [
            otro
            for otro in self.incidentes
            if otro.status in ("OPEN", "IN_PROGRESS")
            and otro.component == incident.component
            and otro.incident_id != incident.incident_id
        ]

    def list_active_incidents(
        self, component_filter: Optional[str]
    ) -> Sequence[Incident]:
        self.filtros.append(component_filter)
        return [
            incidente
            for incidente in self.incidentes
            if incidente.status in ("OPEN", "IN_PROGRESS")
            and (
                component_filter is None
                or incidente.component == component_filter
            )
        ]

    def check_health(self) -> bool:
        return True


class _DetectorEspia:
    """Doble de `DuplicateDetectorPort` con un veredicto fijo."""

    def __init__(self, resultado: DuplicateDetectionResult) -> None:
        self.resultado = resultado
        self.llamadas: List[Dict[str, object]] = []

    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
        *,
        incident: Optional[Incident] = None,
    ) -> DuplicateDetectionResult:
        self.llamadas.append(
            {
                "incident_id": incident_id,
                "title": title,
                "raw_text": raw_text,
                "duplicate_group_key": duplicate_group_key,
                "incident": incident,
            }
        )
        return self.resultado


class _AlmacenEspia:
    """Doble de `IncidentSemanticSearchPort` que registra y puede fallar."""

    def __init__(
        self,
        resultados: Sequence[SimilarIncidentMatch] = (),
        error: Optional[Exception] = None,
    ) -> None:
        self.resultados = list(resultados)
        self.error = error
        self.indexados: List[tuple] = []
        self.busquedas: List[Dict[str, object]] = []

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: IncidentStatus,
    ) -> None:
        self.indexados.append((incident_id, title, raw_text, component, status))
        if self.error is not None:
            raise self.error

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> List[SimilarIncidentMatch]:
        self.busquedas.append(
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
        return list(self.resultados)


# ---------------------------------------------------------------------------
# Constructores deterministas
# ---------------------------------------------------------------------------


def _incidente(
    incident_id: str = "INC-1",
    created_at: datetime = LUNES,
    severity: str = "P0",
    status: str = "OPEN",
    resolved_at: Optional[datetime] = None,
    component: str = "payments-gateway",
    raw_text: Optional[str] = TEXTO_P0,
    duplicate_group_key: Optional[str] = None,
) -> Incident:
    """Construye un incidente de dominio con valores deterministas."""
    return Incident(
        incident_id=incident_id,
        title=f"Incidente {incident_id}",
        component=component,
        severity=severity,
        status=status,
        created_at=created_at,
        resolved_at=resolved_at,
        raw_text=raw_text,
        recommended_team=COMPONENT_TEAM.get(component),
        duplicate_group_key=duplicate_group_key,
    )


def _servicio_sqlite(instante: datetime = ALTA) -> tuple:
    """Compone el caso de uso real sobre SQLite en memoria."""
    repositorio = SQLiteIncidentRepository(":memory:")
    servicio = IncidentService(repositorio, clock=_RelojFijo(instante))
    return servicio, repositorio


# ---------------------------------------------------------------------------
# SLA · 24x7 frente a horario hábil
# ---------------------------------------------------------------------------


def test_p0_y_p2_contrastan_en_la_madrugada() -> None:
    """P0 corre 24x7; P2 solo acumula dentro de 08:00-18:00."""
    creado = datetime(2026, 11, 16, 22, 0, 0)
    referencia = datetime(2026, 11, 17, 0, 0, 0)

    p0 = evaluate_sla_status(
        _incidente(severity="P0", created_at=creado), referencia
    )
    p2 = evaluate_sla_status(
        _incidente(severity="P2", created_at=creado), referencia
    )

    assert p0.elapsed_minutes == 120
    assert p0.is_breached is True
    assert p2.elapsed_minutes == 0
    assert p2.is_breached is False


def test_p1_es_24x7_y_p3_no_acumula_el_fin_de_semana() -> None:
    """P1 mide el fin de semana completo; P3 lo ignora por completo."""
    p1 = evaluate_sla_status(
        _incidente(severity="P1", created_at=SABADO), DOMINGO
    )
    p3 = evaluate_sla_status(
        _incidente(severity="P3", created_at=SABADO), DOMINGO
    )

    assert p1.elapsed_minutes == 1440
    assert p1.is_breached is True
    assert p3.elapsed_minutes == 0
    assert p3.is_breached is False


@pytest.mark.parametrize(
    ("creado", "referencia", "minutos"),
    [
        (datetime(2026, 11, 16, 7, 30), datetime(2026, 11, 16, 7, 59), 0),
        (datetime(2026, 11, 16, 8, 0), datetime(2026, 11, 16, 8, 1), 1),
        (datetime(2026, 11, 16, 17, 59), datetime(2026, 11, 16, 18, 0), 1),
        (datetime(2026, 11, 16, 17, 30), datetime(2026, 11, 16, 18, 30), 30),
        (datetime(2026, 11, 16, 18, 0), datetime(2026, 11, 16, 19, 0), 0),
    ],
    ids=[
        "antes-de-las-08",
        "un-minuto-despues-de-las-08",
        "hasta-las-18",
        "despues-de-las-18-no-suma",
        "desde-las-18",
    ],
)
def test_bordes_del_horario_habil_p2(
    creado: datetime, referencia: datetime, minutos: int
) -> None:
    """P2 solo cuenta el intervalo [08:00, 18:00] de lunes a viernes."""
    evaluacion = evaluate_sla_status(
        _incidente(severity="P2", created_at=creado), referencia
    )

    assert evaluacion.elapsed_minutes == minutos


def test_p2_multi_dia_suma_solo_bloques_habiles() -> None:
    """De lunes 09:00 a miércoles 10:00 hay 1.260 minutos hábiles."""
    evaluacion = evaluate_sla_status(
        _incidente(
            severity="P2", created_at=datetime(2026, 11, 16, 9, 0, 0)
        ),
        datetime(2026, 11, 18, 10, 0, 0),
    )

    assert evaluacion.elapsed_minutes == 1260


def test_los_segundos_solo_completan_un_minuto_habil_completo() -> None:
    """59 segundos no redondean a un minuto; 60 segundos sí."""
    creado = datetime(2026, 11, 16, 8, 0, 0)

    casi = evaluate_sla_status(
        _incidente(severity="P2", created_at=creado),
        datetime(2026, 11, 16, 8, 0, 59),
    )
    completo = evaluate_sla_status(
        _incidente(severity="P2", created_at=creado),
        datetime(2026, 11, 16, 8, 1, 0),
    )

    assert casi.elapsed_minutes == 0
    assert completo.elapsed_minutes == 1


@pytest.mark.parametrize(
    ("severity", "referencia", "minutos", "incumplido", "escala"),
    [
        ("P1", datetime(2026, 11, 16, 11, 59), 239, False, True),
        ("P1", datetime(2026, 11, 16, 12, 0), 240, False, True),
        ("P1", datetime(2026, 11, 16, 12, 1), 241, True, False),
        ("P2", datetime(2026, 11, 16, 15, 59), 479, False, True),
        ("P2", datetime(2026, 11, 16, 16, 0), 480, False, True),
        ("P2", datetime(2026, 11, 16, 16, 1), 481, True, False),
        ("P3", datetime(2026, 11, 18, 11, 59), 1439, False, True),
        ("P3", datetime(2026, 11, 18, 12, 0), 1440, False, True),
        ("P3", datetime(2026, 11, 18, 12, 1), 1441, True, False),
    ],
    ids=[
        "p1-antes-del-limite",
        "p1-limite-exacto",
        "p1-un-minuto-despues",
        "p2-antes-del-limite",
        "p2-limite-exacto",
        "p2-un-minuto-despues",
        "p3-antes-del-limite",
        "p3-limite-exacto",
        "p3-un-minuto-despues",
    ],
)
def test_fronteras_de_incumplimiento_en_p1_p2_p3(
    severity: str,
    referencia: datetime,
    minutos: int,
    incumplido: bool,
    escala: bool,
) -> None:
    """El incumplimiento es estrictamente `elapsed > allowed`."""
    evaluacion = evaluate_sla_status(
        _incidente(severity=severity, created_at=LUNES), referencia
    )

    assert evaluacion.elapsed_minutes == minutos
    assert evaluacion.allowed_minutes == {"P1": 240, "P2": 480, "P3": 1440}[
        severity
    ]
    assert evaluacion.is_breached is incumplido
    assert evaluacion.requires_escalation is escala


def test_p0_a_los_sesenta_minutos_y_cincuenta_y_nueve_segundos_no_incumple() -> None:
    """El truncado a minutos mantiene el límite de 60 minutos."""
    evaluacion = evaluate_sla_status(
        _incidente(severity="P0"), LUNES + timedelta(minutes=60, seconds=59)
    )

    assert evaluacion.elapsed_minutes == 60
    assert evaluacion.is_breached is False
    assert evaluacion.requires_escalation is True


@pytest.mark.parametrize(
    ("severity", "referencia", "minutos", "escala"),
    [
        ("P0", LUNES + timedelta(minutes=44), 44, False),
        ("P0", LUNES + timedelta(minutes=45), 45, True),
        ("P1", LUNES + timedelta(minutes=179), 179, False),
        ("P1", LUNES + timedelta(minutes=180), 180, True),
        ("P2", datetime(2026, 11, 16, 13, 59), 359, False),
        ("P2", datetime(2026, 11, 16, 14, 0), 360, True),
        ("P3", datetime(2026, 11, 17, 15, 59), 1079, False),
        ("P3", datetime(2026, 11, 17, 16, 0), 1080, True),
    ],
    ids=[
        "p0-antes-del-75",
        "p0-en-el-75",
        "p1-antes-del-75",
        "p1-en-el-75",
        "p2-antes-del-75",
        "p2-en-el-75",
        "p3-antes-del-75",
        "p3-en-el-75",
    ],
)
def test_el_escalamiento_empieza_en_el_umbral_exacto(
    severity: str, referencia: datetime, minutos: int, escala: bool
) -> None:
    """El escalamiento se activa en `int(allowed * 0.75)`, no después."""
    evaluacion = evaluate_sla_status(
        _incidente(severity=severity, created_at=LUNES), referencia
    )

    assert evaluacion.elapsed_minutes == minutos
    assert evaluacion.is_breached is False
    assert evaluacion.requires_escalation is escala


def test_un_incidente_terminal_no_requiere_escalamiento() -> None:
    """El escalamiento exige un estado activo."""
    evaluacion = evaluate_sla_status(
        _incidente(
            severity="P2",
            created_at=LUNES,
            status="RESOLVED",
            resolved_at=LUNES + timedelta(minutes=400),
        ),
        LUNES + timedelta(minutes=500),
    )

    assert evaluacion.elapsed_minutes == 400
    assert evaluacion.requires_escalation is False


def test_los_minutos_restantes_pueden_ser_negativos_al_incumplir() -> None:
    """El contrato publica el saldo, aunque ya no quede tiempo."""
    evaluacion = evaluate_sla_status(
        _incidente(severity="P0"), LUNES + timedelta(minutes=75)
    )

    assert evaluacion.remaining_minutes == -15
    assert evaluacion.is_breached is True


@pytest.mark.parametrize("severity", ["P0", "P2"], ids=["24x7", "habil"])
def test_la_referencia_anterior_a_la_creacion_es_inconsistente(
    severity: str,
) -> None:
    """Ninguna ventana admite una referencia anterior a la creación."""
    with pytest.raises(TemporalInconsistencyError):
        evaluate_sla_status(
            _incidente(severity=severity), LUNES - timedelta(seconds=1)
        )


def test_el_detalle_publica_la_ventana_de_p1_y_p3() -> None:
    """La auditoría informa 24x7 para P1 y hábil para P3."""
    p1 = evaluate_sla_detail(
        _incidente(severity="P1"), LUNES + timedelta(minutes=10)
    )
    p3 = evaluate_sla_detail(
        _incidente(severity="P3"), LUNES + timedelta(minutes=10)
    )

    assert p1.window == "24x7"
    assert p3.window == "BUSINESS_HOURS"
    assert p1.evaluation.elapsed_minutes == 10
    assert p3.evaluation.elapsed_minutes == 10


# ---------------------------------------------------------------------------
# Triaje · todas las ramas de `classify_impact`
# ---------------------------------------------------------------------------


def _triaje(texto: str) -> object:
    """Clasifica un reporte con un identificador fijo y determinista."""
    return classify_impact("INC-TRIAGE", texto)


@pytest.mark.parametrize(
    ("texto", "severidad", "componente", "equipo"),
    [
        (
            "El servicio global presenta una indisponibilidad total.",
            "P0",
            "reporting-api",
            "otros",
        ),
        (
            "Afecta a otra empresa y a otra organización.",
            "P0",
            "security-audit",
            "Security-IAM",
        ),
        (
            "Despliegue multi-tenant con 502.",
            "P0",
            "infra-certificates",
            "Platform-SRE",
        ),
        (
            "Los pagos están caídos en la pasarela.",
            "P0",
            "payments-gateway",
            "Backend-Core",
        ),
        (
            "Los pagos no funcionan en ningún comercio.",
            "P0",
            "payments-gateway",
            "Backend-Core",
        ),
        (
            "El pool de conexiones está al 94%.",
            "P1",
            "database-cluster",
            "Data-DBA",
        ),
        (
            "Hay timeout intermitente en la API.",
            "P1",
            "reporting-api",
            "otros",
        ),
        (
            "La consulta está lenta y tarda segundos.",
            "P2",
            "reporting-api",
            "otros",
        ),
        (
            "Mi cuenta está bloqueada.",
            "P2",
            "auth-identity",
            "Security-IAM",
        ),
        (
            "El botón cambió de color en staging.",
            "P3",
            "reporting-api",
            "otros",
        ),
        (
            "El sistema reporta un comportamiento raro.",
            "P2",
            "reporting-api",
            "otros",
        ),
    ],
    ids=[
        "p0-global",
        "p0-otra-organizacion",
        "p0-multi-tenant-502",
        "p0-pagos-caidos",
        "p0-pagos-no-funcionan",
        "p1-pool-94",
        "p1-timeout",
        "p2-lenta-segundos",
        "p2-cuenta-bloqueada",
        "p3-boton-color-staging",
        "p2-por-defecto",
    ],
)
def test_severidad_por_impacto_cubre_las_ramas(
    texto: str, severidad: str, componente: str, equipo: str
) -> None:
    """Cada marcador de impacto y el valor por defecto tienen su caso."""
    resultado = _triaje(texto)

    assert resultado.severity == severidad
    assert resultado.component == componente
    assert resultado.recommended_team == equipo
    assert resultado.duplicate_group_key is None
    assert resultado.strategy == "heuristic"
    assert resultado.similar_incident_ids == ()


@pytest.mark.parametrize(
    ("texto", "severidad"),
    [
        ("502 con timeout y botón.", "P0"),
        ("timeout con botón cosmética.", "P1"),
        ("lenta y botón.", "P2"),
        ("botón y color.", "P3"),
    ],
    ids=["p0-gana", "p1-gana", "p2-gana", "solo-p3"],
)
def test_precedencia_de_severidad(texto: str, severidad: str) -> None:
    """La precedencia es P0 -> P1 -> P2 -> P3."""
    assert _triaje(texto).severity == severidad


@pytest.mark.parametrize(
    "texto",
    [
        "Pagos caídos en todos los comercios.",
        "El módulo de pagos no funciona.",
        "Pagos: ningún comercio puede cobrar.",
    ],
    ids=["caidos", "no-funciona", "ningun-comercio"],
)
def test_pagos_con_senal_de_caida_es_p0(texto: str) -> None:
    """La regla especial de pagos exige la palabra y una señal de caída."""
    assert _triaje(texto).severity == "P0"


def test_pagos_sin_senal_de_caida_no_es_p0() -> None:
    """La palabra 'pagos' por sí sola no eleva la severidad."""
    resultado = _triaje("El servicio de pagos presenta demoras.")

    assert resultado.severity == "P2"
    assert resultado.component == "payments-gateway"


@pytest.mark.parametrize(
    ("texto", "componente", "equipo"),
    [
        (
            "Transacciones con tarjeta rechazadas.",
            "payments-gateway",
            "Backend-Core",
        ),
        (
            "Cobro duplicado en el comercio.",
            "payments-gateway",
            "Backend-Core",
        ),
        ("No puedo ingresar a mi cuenta.", "auth-identity", "Security-IAM"),
        ("Acceso denegado al portal.", "auth-identity", "Security-IAM"),
        ("PostgreSQL no responde.", "database-cluster", "Data-DBA"),
        (
            "Conexiones agotadas en el clúster.",
            "database-cluster",
            "Data-DBA",
        ),
        (
            "Certificado TLS vencido.",
            "infra-certificates",
            "Platform-SRE",
        ),
        (
            "El gateway devuelve 502.",
            "infra-certificates",
            "Platform-SRE",
        ),
        (
            "Facturas pertenecientes a otra organización.",
            "security-audit",
            "Security-IAM",
        ),
        ("El reporte diario no carga.", "reporting-api", "otros"),
    ],
    ids=[
        "payments-tarjeta",
        "payments-cobro",
        "auth-ingresar",
        "auth-acceso",
        "database-postgresql",
        "database-conexiones",
        "infra-certificado",
        "infra-gateway-502",
        "security-audit",
        "reporting-por-defecto",
    ],
)
def test_enrutamiento_por_componente_cubre_el_catalogo(
    texto: str, componente: str, equipo: str
) -> None:
    """Cada componente y su equipo del catálogo cerrado tienen su caso."""
    resultado = _triaje(texto)

    assert resultado.component == componente
    assert resultado.recommended_team == equipo
    assert team_for_component(componente) == equipo


@pytest.mark.parametrize(
    ("texto", "componente"),
    [
        ("Pago con cuenta bloqueada.", "payments-gateway"),
        ("Ingresar a la base de datos.", "auth-identity"),
        ("Conexiones al gateway.", "database-cluster"),
        (
            "Gateway con facturas pertenecientes a otra organización.",
            "infra-certificates",
        ),
        ("Tarjeta en staging.", "payments-gateway"),
    ],
    ids=[
        "payments-antes-de-auth",
        "auth-antes-de-database",
        "database-antes-de-infra",
        "infra-antes-de-security",
        "payments-antes-de-default",
    ],
)
def test_precedencia_de_componentes(texto: str, componente: str) -> None:
    """El orden de comprobación de componentes es parte del contrato."""
    assert _triaje(texto).component == componente


def test_el_texto_se_normaliza_a_minusculas() -> None:
    """La clasificación no distingue mayúsculas de minúsculas."""
    resultado = _triaje("EL BOTÓN CAMBIÓ DE COLOR EN STAGING.")

    assert resultado.severity == "P3"
    assert resultado.component == "reporting-api"
    assert resultado.recommended_team == "otros"


@pytest.mark.parametrize(
    ("componente", "equipo"), list(COMPONENT_TEAM.items())
)
def test_team_for_component_cubre_el_catalogo(
    componente: str, equipo: str
) -> None:
    """Cada componente del catálogo resuelve su equipo responsable."""
    assert team_for_component(componente) == equipo


def test_team_for_component_fuera_del_catalogo_falla() -> None:
    """Un componente fuera del catálogo no inventa un equipo."""
    with pytest.raises(ValueError, match="fuera del catálogo"):
        team_for_component("frontend-ui")


def test_el_rationale_cita_componente_severidad_y_equipo() -> None:
    """La justificación es determinista y publica la decisión completa."""
    resultado = _triaje("El gateway devuelve 502.")

    assert resultado.rationale == (
        "Triaje basado en impacto. Componente: infra-certificates, "
        "Severidad: P0, Equipo: Platform-SRE."
    )


# ---------------------------------------------------------------------------
# Duplicados · identidad, ventana, orden y herencia de clave
# ---------------------------------------------------------------------------


def test_la_equivalencia_es_simetrica_con_el_mismo_instante() -> None:
    """El orden canónico desempata por identificador y admite delta cero."""
    primero = _incidente("INC-1", created_at=ALTA)
    segundo = _incidente("INC-2", created_at=ALTA)

    assert is_equivalent(primero, segundo) is True
    assert is_equivalent(segundo, primero) is True


def test_el_mismo_identificador_no_es_equivalente_aunque_cambie_el_instante() -> None:
    """La identidad distinta es requisito de la regla."""
    assert (
        is_equivalent(
            _incidente("INC-1", created_at=ALTA),
            _incidente("INC-1", created_at=ALTA + timedelta(minutes=1)),
        )
        is False
    )


def test_la_severidad_sin_politica_no_es_equivalente() -> None:
    """Sin ventana vigente no se inventa un valor por defecto."""
    assert (
        is_equivalent(
            _incidente("INC-1", severity="P9"),
            _incidente("INC-2", created_at=ALTA + timedelta(minutes=1)),
        )
        is False
    )


def test_la_similitud_ignora_mayusculas() -> None:
    """El texto se compara en minúsculas."""
    assert (
        is_equivalent(
            _incidente("INC-1", created_at=ALTA, raw_text="PAGOS CAÍDOS"),
            _incidente(
                "INC-2",
                created_at=ALTA + timedelta(minutes=1),
                raw_text="pagos caídos",
            ),
        )
        is True
    )


@pytest.mark.parametrize(
    ("texto_primero", "texto_segundo"),
    [
        (None, TEXTO_P0),
        (TEXTO_P0, None),
        ("   ", TEXTO_P0),
        (TEXTO_P0, "   "),
    ],
    ids=[
        "sin-texto-el-antiguo",
        "sin-texto-el-nuevo",
        "solo-espacios-el-antiguo",
        "solo-espacios-el-nuevo",
    ],
)
def test_el_texto_ausente_en_cualquiera_de_los_dos_no_es_equivalente(
    texto_primero: Optional[str], texto_segundo: Optional[str]
) -> None:
    """La comparación exige texto original no vacío en ambos lados."""
    assert (
        is_equivalent(
            _incidente("INC-1", raw_text=texto_primero),
            _incidente(
                "INC-2",
                created_at=ALTA + timedelta(minutes=1),
                raw_text=texto_segundo,
            ),
        )
        is False
    )


def test_assess_elige_al_primer_equivalente_no_al_primer_candidato() -> None:
    """Un candidato anterior disímil no se convierte en el original del grupo."""
    nuevo = _incidente("INC-9", created_at=ALTA + timedelta(hours=1))
    disimil = _incidente(
        "INC-1",
        created_at=ALTA,
        raw_text="El clima está soleado y sin incidentes.",
    )
    equivalente = _incidente(
        "INC-2", created_at=ALTA + timedelta(minutes=30)
    )

    evaluacion = assess_duplicates(nuevo, [disimil, equivalente])

    assert evaluacion.duplicate_of == ("INC-2",)
    assert evaluacion.duplicate_group_key == "INC-2"
    assert evaluacion.is_duplicate is True


def test_assess_hereda_la_clave_del_mas_antiguo_y_no_la_del_intermedio() -> None:
    """La clave se hereda del original más antiguo, no del intermedio."""
    nuevo = _incidente("INC-9", created_at=ALTA + timedelta(hours=2))
    original = _incidente(
        "INC-1", created_at=ALTA, duplicate_group_key="GRUPO-ORIGINAL"
    )
    intermedio = _incidente(
        "INC-2",
        created_at=ALTA + timedelta(minutes=30),
        duplicate_group_key="GRUPO-INTERMEDIO",
    )

    evaluacion = assess_duplicates(nuevo, [intermedio, original])

    assert evaluacion.duplicate_of == ("INC-1", "INC-2")
    assert evaluacion.duplicate_group_key == "GRUPO-ORIGINAL"


def test_assess_ordena_empates_por_identificador() -> None:
    """Con el mismo instante, el orden canónico desempata por identificador."""
    nuevo = _incidente("INC-9", created_at=ALTA + timedelta(hours=1))
    segundo = _incidente("INC-B", created_at=ALTA)
    primero = _incidente("INC-A", created_at=ALTA)

    evaluacion = assess_duplicates(nuevo, [segundo, primero])

    assert evaluacion.duplicate_of == ("INC-A", "INC-B")
    assert evaluacion.duplicate_group_key == "INC-A"


def test_assess_no_incluye_un_candidato_con_el_mismo_identificador() -> None:
    """Un candidato anterior con el mismo identificador nunca es equivalente."""
    nuevo = _incidente("INC-1", created_at=ALTA + timedelta(hours=1))
    copia = _incidente("INC-1", created_at=ALTA)

    assert assess_duplicates(nuevo, [copia]) == DuplicateAssessment(None, ())


@pytest.mark.parametrize(
    ("delta", "duplicado"),
    [
        (timedelta(days=2), True),
        (timedelta(days=2, seconds=1), False),
    ],
    ids=["ventana-exacta", "un-segundo-despues"],
)
def test_assess_aplica_la_ventana_del_mas_antiguo(
    delta: timedelta, duplicado: bool
) -> None:
    """La ventana se toma de la severidad del más antiguo del par."""
    original = _incidente("INC-1", created_at=ALTA, severity="P1")
    nuevo = _incidente(
        "INC-2", created_at=ALTA + delta, severity="P0"
    )

    evaluacion = assess_duplicates(nuevo, [original])

    assert evaluacion.is_duplicate is duplicado
    assert evaluacion.duplicate_of == (("INC-1",) if duplicado else ())
    assert evaluacion.duplicate_group_key == ("INC-1" if duplicado else None)


# ---------------------------------------------------------------------------
# Aplicación · validaciones con código y campo estables
# ---------------------------------------------------------------------------


def test_triaje_acepta_los_maximos_exactos() -> None:
    """64 caracteres de identificador y 10.000 de texto son válidos."""
    servicio = IncidentService(_RepositorioEspia(), clock=_RelojFijo())

    resultado = servicio.triage_incident("I" * 64, "a" * 10_000)

    assert resultado.severity == "P2"
    assert resultado.component == "reporting-api"


@pytest.mark.parametrize(
    ("incident_id", "raw_text", "codigo", "campo"),
    [
        ("", TEXTO_P0, TRIAGE_ID_VACIO, "incident_id"),
        ("   ", TEXTO_P0, TRIAGE_ID_VACIO, "incident_id"),
        ("I" * 65, TEXTO_P0, TRIAGE_ID_DEMASIADO_LARGO, "incident_id"),
        ("INC-1", "", TRIAGE_TEXTO_VACIO, "raw_text"),
        ("INC-1", "   ", TRIAGE_TEXTO_VACIO, "raw_text"),
        ("INC-1", "a" * 10_001, TRIAGE_TEXTO_DEMASIADO_LARGO, "raw_text"),
    ],
    ids=[
        "id-vacio",
        "id-solo-espacios",
        "id-65",
        "texto-vacio",
        "texto-solo-espacios",
        "texto-10001",
    ],
)
def test_triaje_rechaza_las_fronteras_invalidas(
    incident_id: str, raw_text: str, codigo: str, campo: str
) -> None:
    """Cada regla de entrada tiene su código y su campo."""
    servicio = IncidentService(_RepositorioEspia(), clock=_RelojFijo())

    with pytest.raises(ValidationError) as info:
        servicio.triage_incident(incident_id, raw_text)

    assert info.value.code == codigo
    assert info.value.field == campo
    assert info.value.detail


@pytest.mark.parametrize(
    ("kwargs", "codigo", "campo"),
    [
        (
            {"incident_id": "", "raw_text": TEXTO_P0},
            CREATE_ID_VACIO,
            "incident_id",
        ),
        (
            {"incident_id": "I" * 65, "raw_text": TEXTO_P0},
            CREATE_ID_DEMASIADO_LARGO,
            "incident_id",
        ),
        (
            {"incident_id": "INC-1", "raw_text": ""},
            CREATE_TEXTO_VACIO,
            "raw_text",
        ),
        (
            {"incident_id": "INC-1", "raw_text": "a" * 10_001},
            CREATE_TEXTO_DEMASIADO_LARGO,
            "raw_text",
        ),
        (
            {"incident_id": "INC-1", "raw_text": TEXTO_P0, "title": "   "},
            CREATE_TITULO_VACIO,
            "title",
        ),
        (
            {"incident_id": "INC-1", "raw_text": TEXTO_P0, "title": "T" * 201},
            CREATE_TITULO_DEMASIADO_LARGO,
            "title",
        ),
        (
            {
                "incident_id": "INC-1",
                "raw_text": TEXTO_P0,
                "created_at": "2026-11-20T10:00:00",
            },
            CREATE_CREACION_INVALIDA,
            "created_at",
        ),
        (
            {
                "incident_id": "INC-1",
                "raw_text": TEXTO_P0,
                "created_at": ALTA.astimezone(),
            },
            CREATE_CREACION_INVALIDA,
            "created_at",
        ),
    ],
    ids=[
        "id-vacio",
        "id-65",
        "texto-vacio",
        "texto-10001",
        "titulo-vacio",
        "titulo-201",
        "creacion-no-datetime",
        "creacion-aware",
    ],
)
def test_el_alta_rechaza_entradas_invalidas_sin_persistir(
    kwargs: Dict[str, object], codigo: str, campo: str
) -> None:
    """Ninguna entrada inválida llega al repositorio."""
    repositorio = _RepositorioEspia()
    servicio = IncidentService(repositorio, clock=_RelojFijo())

    with pytest.raises(ValidationError) as info:
        servicio.create_incident(**kwargs)

    assert info.value.code == codigo
    assert info.value.field == campo
    assert info.value.detail
    assert repositorio.guardados == []


def test_el_alta_acepta_los_maximos_exactos() -> None:
    """64, 10.000 y 200 son los límites inclusivos del contrato."""
    repositorio = _RepositorioEspia()
    servicio = IncidentService(repositorio, clock=_RelojFijo())

    resultado = servicio.create_incident(
        "I" * 64, "a" * 10_000, title="T" * 200, created_at=ALTA
    )

    assert len(resultado.incident.incident_id) == 64
    assert len(resultado.incident.raw_text or "") == 10_000
    assert len(resultado.incident.title) == 200
    assert repositorio.guardados == [resultado.incident]


def test_el_resumen_normaliza_el_componente_y_usa_none_para_vacio() -> None:
    """El filtro se recorta y el vacío se convierte en `None`."""
    repositorio = _RepositorioEspia()
    servicio = IncidentService(repositorio, clock=_RelojFijo())

    servicio.get_active_incidents_summary(
        reference_time=ALTA, component_filter="  payments-gateway  "
    )
    servicio.get_active_incidents_summary(
        reference_time=ALTA, component_filter="   "
    )

    assert repositorio.filtros == ["payments-gateway", None]


def test_el_resumen_acepta_128_y_rechaza_129_caracteres() -> None:
    """El máximo del componente es inclusivo."""
    repositorio = _RepositorioEspia()
    servicio = IncidentService(repositorio, clock=_RelojFijo())

    resumen = servicio.get_active_incidents_summary(
        reference_time=ALTA, component_filter="C" * 128
    )
    assert resumen.total_active == 0
    assert repositorio.filtros == ["C" * 128]

    with pytest.raises(ValidationError) as info:
        servicio.get_active_incidents_summary(
            reference_time=ALTA, component_filter="C" * 129
        )

    assert info.value.code == SUMMARY_COMPONENTE_DEMASIADO_LARGO
    assert info.value.field == "component"


def test_el_resumen_rechaza_una_referencia_aware() -> None:
    """La referencia del resumen debe ser naive."""
    servicio = IncidentService(_RepositorioEspia(), clock=_RelojFijo())

    with pytest.raises(ValidationError) as info:
        servicio.get_active_incidents_summary(reference_time=ALTA.astimezone())

    assert info.value.code == SUMMARY_REFERENCIA_INVALIDA
    assert info.value.field == "reference_time"


def test_el_resumen_con_un_incidente_posterior_es_409() -> None:
    """Una creación posterior a la referencia invalida el resumen completo."""
    repositorio = _RepositorioEspia(
        [_incidente("INC-1", created_at=ALTA + timedelta(minutes=1))]
    )
    servicio = IncidentService(repositorio, clock=_RelojFijo())

    with pytest.raises(DataInconsistencyError) as info:
        servicio.get_active_incidents_summary(reference_time=ALTA)

    assert info.value.code == SUMMARY_REFERENCIA_INCONSISTENTE
    assert info.value.status == 409


@pytest.mark.parametrize(
    ("incident_id", "reference_time", "codigo"),
    [
        ("", None, SLA_ID_VACIO),
        ("   ", None, SLA_ID_VACIO),
        ("INC-1", "2026-11-20T10:00:00", SLA_REFERENCIA_INVALIDA),
        ("INC-1", datetime(2026, 11, 20).date(), SLA_REFERENCIA_INVALIDA),
        ("INC-1", ALTA.astimezone(), SLA_REFERENCIA_INVALIDA),
    ],
    ids=[
        "id-vacio",
        "id-solo-espacios",
        "referencia-texto",
        "referencia-date",
        "referencia-aware",
    ],
)
def test_la_auditoria_rechaza_id_vacio_y_referencia_invalida(
    incident_id: str, reference_time: object, codigo: str
) -> None:
    """El identificador y la referencia se validan antes de leer el almacén."""
    servicio = IncidentService(
        _RepositorioEspia([_incidente("INC-1")]), clock=_RelojFijo()
    )

    with pytest.raises(ValidationError) as info:
        servicio.evaluate_incident_sla(
            incident_id, reference_time=reference_time
        )

    assert info.value.code == codigo
    assert info.value.detail


def test_la_auditoria_inexistente_publica_incident_not_found() -> None:
    """La ausencia se distingue con su código, campo y detalle."""
    servicio = IncidentService(_RepositorioEspia(), clock=_RelojFijo())

    with pytest.raises(IncidentNotFoundError) as info:
        servicio.evaluate_incident_sla("INC-404")

    assert info.value.code == SLA_INCIDENTE_NO_ENCONTRADO
    assert info.value.field == "incident_id"
    assert "INC-404" in info.value.detail


@pytest.mark.parametrize(
    "incidente",
    [
        _incidente("INC-1", severity="P9"),
        _incidente("INC-1", status="RESOLVED", resolved_at=None),
        _incidente(
            "INC-1",
            created_at=ALTA,
            status="RESOLVED",
            resolved_at=ALTA - timedelta(minutes=1),
        ),
    ],
    ids=["severidad-sin-politica", "terminal-sin-resolucion", "resolucion-antes"],
)
def test_la_auditoria_con_datos_incoherentes_es_409(
    incidente: Incident,
) -> None:
    """Un dato almacenado incoherente no se corrige en la lectura."""
    servicio = IncidentService(
        _RepositorioEspia([incidente]), clock=_RelojFijo()
    )

    with pytest.raises(DataInconsistencyError) as info:
        servicio.evaluate_incident_sla("INC-1", reference_time=ALTA)

    assert info.value.code == SLA_DATOS_INCONSISTENTES
    assert info.value.status == 409


def test_la_auditoria_con_referencia_anterior_es_422() -> None:
    """La referencia incoherente es distinta del dato incoherente."""
    servicio = IncidentService(
        _RepositorioEspia([_incidente("INC-1", created_at=ALTA)]),
        clock=_RelojFijo(),
    )

    with pytest.raises(DataInconsistencyError) as info:
        servicio.evaluate_incident_sla(
            "INC-1", reference_time=ALTA - timedelta(seconds=1)
        )

    assert info.value.code == SLA_REFERENCIA_INCONSISTENTE
    assert info.value.status == 422


class _RepositorioCorrupto(_RepositorioEspia):
    """Doble que falla al reconstruir un incidente almacenado."""

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        raise InvalidIncidentError("fila corrupta en el almacén")


def test_la_auditoria_con_fila_corrupta_es_409_no_500() -> None:
    """Un incidente ilegible se publica como dato inconsistente con su causa."""
    servicio = IncidentService(_RepositorioCorrupto(), clock=_RelojFijo())

    with pytest.raises(DataInconsistencyError) as info:
        servicio.evaluate_incident_sla("INC-1", reference_time=ALTA)

    assert info.value.code == SLA_DATOS_INCONSISTENTES
    assert info.value.field == "incident_id"
    assert info.value.status == 409
    assert isinstance(info.value.__cause__, InvalidIncidentError)


def test_sin_reloj_inyectado_el_resumen_usa_el_instante_actual() -> None:
    """`_ahora` conserva el respaldo `datetime.now()` cuando no hay reloj."""
    servicio = IncidentService(_RepositorioEspia())

    resumen = servicio.get_active_incidents_summary()

    assert resumen.total_active == 0
    assert resumen.incidents == ()


def test_derivar_titulo_con_texto_vacio_devuelve_cadena_vacia() -> None:
    """Un reporte sin texto no inventa un título."""
    assert derivar_titulo("   ") == ""
    assert derivar_titulo(None) == ""
    assert derivar_titulo("\n\n") == ""


def test_derivar_titulo_toma_la_primera_linea_no_vacia() -> None:
    """El título es la primera línea útil, recortada y acotada a 200."""
    assert derivar_titulo("  \n  Caída del gateway  \nDetalle") == (
        "Caída del gateway"
    )
    assert derivar_titulo("T" * 300) == "T" * 200


# ---------------------------------------------------------------------------
# Alta persistente · duplicados, herencia de clave y conflicto estricto
# ---------------------------------------------------------------------------


def test_el_alta_sin_previos_no_hereda_clave() -> None:
    """Sin equivalentes previos la clave de grupo es nula."""
    servicio, repositorio = _servicio_sqlite()

    resultado = servicio.create_incident("INC-1", TEXTO_P0)

    assert resultado.duplicate.is_duplicate is False
    assert resultado.duplicate.duplicate_of == ()
    assert resultado.incident.duplicate_group_key is None
    assert repositorio.get_incident("INC-1") == resultado.incident


def test_el_alta_equivalente_informa_duplicado_y_persiste_la_clave() -> None:
    """El aviso es informativo y la clave queda en el incidente nuevo."""
    servicio, repositorio = _servicio_sqlite()
    original = servicio.create_incident("INC-1", TEXTO_P0).incident

    resultado = servicio.create_incident(
        "INC-2", TEXTO_P0, created_at=ALTA + timedelta(minutes=5)
    )

    assert resultado.duplicate.is_duplicate is True
    assert resultado.duplicate.duplicate_of == ("INC-1",)
    assert resultado.incident.duplicate_group_key == "INC-1"
    assert repositorio.get_incident("INC-2") == resultado.incident
    assert repositorio.get_incident("INC-1") == original


def test_el_alta_con_varios_previos_hereda_la_clave_del_mas_antiguo() -> None:
    """La clave viene del original más antiguo, no del intermedio."""
    servicio, repositorio = _servicio_sqlite()
    repositorio.save_incident(
        _incidente(
            "INC-1",
            created_at=ALTA - timedelta(minutes=10),
            duplicate_group_key="GRUPO-ORIGINAL",
        )
    )
    repositorio.save_incident(
        _incidente(
            "INC-2",
            created_at=ALTA - timedelta(minutes=5),
            duplicate_group_key="GRUPO-INTERMEDIO",
        )
    )

    resultado = servicio.create_incident("INC-3", TEXTO_P0, created_at=ALTA)

    assert resultado.duplicate.duplicate_of == ("INC-1", "INC-2")
    assert resultado.incident.duplicate_group_key == "GRUPO-ORIGINAL"


@pytest.mark.parametrize(
    ("delta", "duplicado"),
    [
        (timedelta(days=1), True),
        (timedelta(days=1, seconds=1), False),
    ],
    ids=["ventana-exacta", "un-segundo-despues"],
)
def test_el_alta_respeta_la_ventana_de_p0(
    delta: timedelta, duplicado: bool
) -> None:
    """La frontera exacta de la ventana cuenta; un segundo más no."""
    servicio, repositorio = _servicio_sqlite()
    repositorio.save_incident(
        _incidente("INC-1", created_at=ALTA - delta)
    )

    resultado = servicio.create_incident("INC-2", TEXTO_P0, created_at=ALTA)

    assert resultado.duplicate.is_duplicate is duplicado
    assert resultado.incident.duplicate_group_key == (
        "INC-1" if duplicado else None
    )


def test_el_alta_no_duplica_un_incidente_terminal() -> None:
    """Los estados terminales quedan fuera de la detección."""
    servicio, repositorio = _servicio_sqlite()
    repositorio.save_incident(
        _incidente(
            "INC-1",
            created_at=ALTA - timedelta(minutes=10),
            status="RESOLVED",
            resolved_at=ALTA - timedelta(minutes=5),
        )
    )

    resultado = servicio.create_incident("INC-2", TEXTO_P0, created_at=ALTA)

    assert resultado.duplicate.is_duplicate is False
    assert resultado.incident.duplicate_group_key is None


def test_el_alta_no_duplica_un_incidente_de_otro_componente() -> None:
    """La detección estructural solo compara dentro del mismo componente."""
    servicio, repositorio = _servicio_sqlite()
    repositorio.save_incident(
        _incidente("INC-1", component="auth-identity", raw_text=TEXTO_P0)
    )

    resultado = servicio.create_incident("INC-2", TEXTO_P0, created_at=ALTA)

    assert resultado.incident.component == "payments-gateway"
    assert resultado.duplicate.is_duplicate is False


def test_el_alta_no_duplica_un_candidato_posterior() -> None:
    """Un candidato creado después del alta no es un duplicado previo."""
    servicio, repositorio = _servicio_sqlite()
    repositorio.save_incident(
        _incidente("INC-1", created_at=ALTA + timedelta(minutes=10))
    )

    resultado = servicio.create_incident("INC-2", TEXTO_P0, created_at=ALTA)

    assert resultado.duplicate.is_duplicate is False
    assert resultado.incident.duplicate_group_key is None


def test_el_alta_no_duplica_un_texto_disimil_del_mismo_componente() -> None:
    """La similitud mínima se aplica después del filtro estructural."""
    servicio, repositorio = _servicio_sqlite()
    repositorio.save_incident(
        _incidente(
            "INC-1",
            raw_text="El clima está soleado y sin incidentes.",
        )
    )

    resultado = servicio.create_incident("INC-2", TEXTO_P0, created_at=ALTA)

    assert resultado.duplicate.is_duplicate is False
    assert resultado.incident.duplicate_group_key is None


def test_el_alta_repetida_es_conflicto_y_no_sobrescribe() -> None:
    """El `INSERT` estricto rechaza el identificador existente."""
    servicio, repositorio = _servicio_sqlite()
    original = servicio.create_incident("INC-1", TEXTO_P0).incident

    with pytest.raises(IncidentAlreadyExistsError) as info:
        servicio.create_incident(
            "INC-1", "Otro reporte completamente distinto sobre el botón."
        )

    assert info.value.code == CREATE_ID_CONFLICTO
    assert info.value.field == "incident_id"
    assert repositorio.get_incident("INC-1") == original


def test_el_fallo_al_indexar_no_revierte_el_alta() -> None:
    """La proyección semántica es derivada: su fallo solo degrada recall."""
    repositorio = SQLiteIncidentRepository(":memory:")
    almacen = _AlmacenEspia(error=RuntimeError("cuota agotada"))
    servicio = IncidentService(
        repositorio, clock=_RelojFijo(), semantic_store=almacen
    )

    resultado = servicio.create_incident("INC-1", TEXTO_P0)

    assert repositorio.get_incident("INC-1") == resultado.incident
    assert len(almacen.indexados) == 1


def _veredicto(
    duplicate_of: Sequence[str], is_duplicate: bool = True
) -> DuplicateDetectionResult:
    """Construye el veredicto del detector con la estrategia semántica."""
    return DuplicateDetectionResult(
        is_duplicate=is_duplicate,
        duplicate_of=tuple(duplicate_of),
        strategy="semantic_verified" if is_duplicate else "heuristic_fallback",
        rationale="Veredicto determinista de la prueba.",
        candidate_ids=tuple(duplicate_of),
    )


def test_el_detector_inyectado_recibe_la_clave_estructural_como_semilla() -> None:
    """Si la regla estructural ya detecta el grupo, la semilla es su clave."""
    repositorio = SQLiteIncidentRepository(":memory:")
    repositorio.save_incident(
        _incidente(
            "INC-1",
            created_at=ALTA - timedelta(minutes=5),
            duplicate_group_key="GRUPO-SEMANTICO",
        )
    )
    detector = _DetectorEspia(_veredicto(["INC-1"]))
    servicio = IncidentService(
        repositorio, clock=_RelojFijo(), duplicate_detector=detector
    )

    resultado = servicio.create_incident("INC-2", TEXTO_P0, created_at=ALTA)

    assert resultado.duplicate is detector.resultado
    assert resultado.incident.duplicate_group_key == "GRUPO-SEMANTICO"
    assert detector.llamadas[0]["incident_id"] == "INC-2"
    assert detector.llamadas[0]["duplicate_group_key"] == "GRUPO-SEMANTICO"


def test_el_detector_inyectado_recibe_su_propio_id_sin_previo_estructural() -> None:
    """Sin equivalente estructural, la semilla del detector es el id entrante."""
    repositorio = SQLiteIncidentRepository(":memory:")
    repositorio.save_incident(
        _incidente(
            "INC-1",
            created_at=ALTA - timedelta(minutes=5),
            raw_text="El clima está soleado y sin incidentes.",
        )
    )
    detector = _DetectorEspia(_veredicto(["INC-1"]))
    servicio = IncidentService(
        repositorio, clock=_RelojFijo(), duplicate_detector=detector
    )

    resultado = servicio.create_incident("INC-2", TEXTO_P0, created_at=ALTA)

    assert detector.llamadas[0]["duplicate_group_key"] == "INC-2"
    assert resultado.incident.duplicate_group_key == "INC-1"


def test_el_detector_inyectado_puede_descartar_el_duplicado() -> None:
    """El veredicto del detector prevalece sobre la evaluación estructural."""
    repositorio = SQLiteIncidentRepository(":memory:")
    repositorio.save_incident(
        _incidente("INC-1", created_at=ALTA - timedelta(minutes=5))
    )
    detector = _DetectorEspia(_veredicto([], is_duplicate=False))
    servicio = IncidentService(
        repositorio, clock=_RelojFijo(), duplicate_detector=detector
    )

    resultado = servicio.create_incident("INC-2", TEXTO_P0, created_at=ALTA)

    assert resultado.duplicate.is_duplicate is False
    assert resultado.incident.duplicate_group_key is None


def test_el_detector_sin_originales_usa_el_primer_id_informado() -> None:
    """Si los IDs detectados no existen, se conserva el primero como clave."""
    repositorio = SQLiteIncidentRepository(":memory:")
    detector = _DetectorEspia(_veredicto(["INC-INVENTADO"]))
    servicio = IncidentService(
        repositorio, clock=_RelojFijo(), duplicate_detector=detector
    )

    resultado = servicio.create_incident("INC-2", TEXTO_P0, created_at=ALTA)

    assert resultado.incident.duplicate_group_key == "INC-INVENTADO"


# ---------------------------------------------------------------------------
# Búsqueda semántica · validación, solo lectura y degradación 503
# ---------------------------------------------------------------------------


def _match(incident_id: str = "INC-3001") -> SimilarIncidentMatch:
    """Construye un match semántico determinista."""
    return SimilarIncidentMatch(
        incident_id=incident_id,
        title="Pasarela de pagos caída",
        component="payments-gateway",
        status="OPEN",
        similarity_score=0.91,
        snippet=TEXTO_P0,
    )


def test_la_busqueda_delega_consulta_recortada_y_parametros() -> None:
    """La consulta se recorta y el límite se publica tal cual."""
    match = _match()
    almacen = _AlmacenEspia([match])
    repositorio = _RepositorioEspia()
    servicio = IncidentService(
        repositorio, clock=_RelojFijo(), semantic_store=almacen
    )

    resultado = servicio.search_similar_incidents(
        "  pasarela de pagos  ", limit=1, only_open=False
    )

    assert resultado == [match]
    assert almacen.busquedas == [
        {
            "query_text": "pasarela de pagos",
            "limit": 1,
            "only_open": False,
            "exclude_incident_id": None,
            "min_similarity": 0.45,
        }
    ]
    assert repositorio.guardados == []
    assert repositorio.filtros == []


def test_la_busqueda_usa_only_open_por_defecto() -> None:
    """El contrato por defecto restringe a incidentes abiertos."""
    almacen = _AlmacenEspia()
    servicio = IncidentService(
        _RepositorioEspia(), semantic_store=almacen
    )

    assert servicio.search_similar_incidents("pagos") == []

    assert almacen.busquedas[0]["only_open"] is True


@pytest.mark.parametrize(
    "query",
    [None, 123, "", "   "],
    ids=["none", "entero", "vacia", "solo-espacios"],
)
def test_la_busqueda_rechaza_una_consulta_no_texto_o_vacia(
    query: object,
) -> None:
    """La consulta debe ser texto no vacío antes de tocar el índice."""
    almacen = _AlmacenEspia()
    servicio = IncidentService(
        _RepositorioEspia(), semantic_store=almacen
    )

    with pytest.raises(ValidationError) as info:
        servicio.search_similar_incidents(query)

    assert info.value.code == SEARCH_CONSULTA_VACIA
    assert info.value.field == "query"
    assert info.value.detail
    assert almacen.busquedas == []


@pytest.mark.parametrize(
    "limit",
    [0, -1, True, False, 1.0, "5"],
    ids=["cero", "negativo", "true", "false", "float", "texto"],
)
def test_la_busqueda_rechaza_limites_invalidos(limit: object) -> None:
    """`bool` no es un límite válido aunque herede de `int`."""
    almacen = _AlmacenEspia()
    servicio = IncidentService(
        _RepositorioEspia(), semantic_store=almacen
    )

    with pytest.raises(ValidationError) as info:
        servicio.search_similar_incidents("pagos", limit=limit)

    assert info.value.code == SEARCH_LIMITE_INVALIDO
    assert info.value.field == "limit"
    assert info.value.detail
    assert almacen.busquedas == []


def test_la_busqueda_acepta_el_limite_minimo_uno() -> None:
    """Uno es el límite inclusivo inferior."""
    almacen = _AlmacenEspia()
    servicio = IncidentService(
        _RepositorioEspia(), semantic_store=almacen
    )

    assert servicio.search_similar_incidents("pagos", limit=1) == []

    assert almacen.busquedas[0]["limit"] == 1


def test_la_busqueda_sin_almacen_semantico_es_503() -> None:
    """Sin índice configurado el servicio publica indisponibilidad."""
    servicio = IncidentService(_RepositorioEspia())

    with pytest.raises(SemanticStoreUnavailableError) as info:
        servicio.search_similar_incidents("pagos")

    assert info.value.code == SEARCH_ALMACEN_NO_DISPONIBLE
    assert info.value.field == "semantic_store"
    assert info.value.status == 503
    assert "no está configurado" in info.value.detail


def test_la_busqueda_con_fallo_del_almacen_es_503_y_conserva_la_causa() -> None:
    """Un fallo del índice degrada a 503 y encadena la excepción original."""
    fallo = RuntimeError("índice caído")
    almacen = _AlmacenEspia(error=fallo)
    servicio = IncidentService(
        _RepositorioEspia(), semantic_store=almacen
    )

    with pytest.raises(SemanticStoreUnavailableError) as info:
        servicio.search_similar_incidents("  pagos  ")

    assert info.value.code == SEARCH_ALMACEN_NO_DISPONIBLE
    assert info.value.field == "semantic_store"
    assert info.value.status == 503
    assert info.value.__cause__ is fallo
    assert almacen.busquedas[0]["query_text"] == "pagos"


# ---------------------------------------------------------------------------
# Repositorio no configurado · contrato real de la raíz de composición
# ---------------------------------------------------------------------------


def test_un_dsn_vacio_es_error_de_configuracion() -> None:
    """Un `DATABASE_URL` definido pero vacío nunca cae a memoria."""
    with pytest.raises(ConfigurationError) as info:
        create_repository("   ")

    assert "DATABASE_URL" in str(info.value)
    assert "vacía" in str(info.value)


def test_un_esquema_no_soportado_no_expone_credenciales() -> None:
    """El mensaje cita como máximo el esquema, nunca el usuario ni la clave."""
    with pytest.raises(ConfigurationError) as info:
        create_repository("mysql://usuario:secreto@host/base")

    mensaje = str(info.value)
    assert "mysql" in mensaje
    assert "secreto" not in mensaje
