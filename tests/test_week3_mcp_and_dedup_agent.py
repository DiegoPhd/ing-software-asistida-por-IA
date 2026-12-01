"""Pruebas de la semana 3: agente de duplicados y adaptador MCP, 100 % offline.

No se llama a Google AI, no se abre PostgreSQL y no se levanta Docker:

* el índice semántico es un doble en memoria de `IncidentSemanticSearchPort`
  que calcula similitud coseno sobre bolsas de palabras en Python puro;
* el LLM es un doble determinista que decide por causa raíz declarada, con la
  misma interfaz de salida estructurada que consume el grafo de LangGraph;
* la persistencia es SQLite en memoria y el reloj se evita enviando instantes
  ISO 8601 explícitos;
* la comprobación de fronteras ejecuta Ruff sobre `src/`, sin red.

Se cubren los cuatro comportamientos del detector (duplicado parafraseado,
falso positivo semántico rechazado, cortocircuito sin LLM y reserva automática
cuando el modelo falla) y la invocación directa de `create_incident` y
`search_similar_incidents` del adaptador `src/adapters/inbound/mcp_server.py`.
"""

import asyncio
import json
import math
import re
import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcp.server import MCPServer

from src.adapters.inbound.mcp_server import create_server
from src.adapters.outbound.langgraph_duplicate_detector import (
    LangGraphDuplicateDetector,
)
from src.adapters.outbound.langgraph_triage_agent import RuleBasedTriageClassifier
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.services import IncidentService
from src.domain.models import Incident, SimilarIncidentMatch
from src.domain.triage_rules import classify_impact, is_equivalent

RAIZ = Path(__file__).resolve().parent.parent
BASE = datetime(2026, 11, 20, 10, 0, 0)

# Paráfrasis de la misma causa raíz: la regla estructural de H003 no la marca,
# pero la recuperación semántica la sitúa por encima del umbral de 0.50.
TITULO_3101 = "Pagos caídos en producción"
TEXTO_3101 = (
    "La pasarela de pagos está caída: los comercios no pueden cobrar con tarjeta."
)
TITULO_3102 = "Pasarela de pagos inoperativa"
TEXTO_3102 = (
    "No se pueden procesar pagos con tarjeta porque la pasarela está caída "
    "y los comercios no cobran."
)

# Dos incidentes de Redis con vocabulario casi idéntico y causas raíz distintas:
# agotamiento de memoria con expulsión de claves frente a latencia de red.
TITULO_3201 = "Redis cache de sesiones sin memoria libre"
TEXTO_3201 = (
    "El nodo de Redis del cache de sesiones agota la memoria libre del clúster "
    "y las claves se expulsan: los usuarios pierden la sesión."
)
TITULO_3202 = "Redis cache de sesiones con latencia de red"
TEXTO_3202 = (
    "El nodo de Redis del cache de sesiones registra latencia de red: los "
    "comandos responden despacio y los usuarios pierden la sesión."
)

# Reporte ajeno y de baja similitud léxica con los anteriores.
TITULO_3300 = "Botón con color incorrecto"
TEXTO_3300 = (
    "El botón de exportar del reporte tiene un color incorrecto en la consola."
)

# Mismo texto literal: la reserva heurística debe reproducir la regla de H003.
TITULO_3401 = "PostgreSQL sin conexiones disponibles"
TEXTO_3401 = (
    "El pool de conexiones de PostgreSQL está agotado y la base de datos no "
    "responde a las consultas de los servicios."
)

ESTADOS_ABIERTOS = ("OPEN", "IN_PROGRESS", "ESCALATION_REQUIRED")

# Guion del LLM falso: causa raíz declarada por incidente. Dos incidentes solo
# son duplicados si comparten la causa raíz, no si comparten vocabulario.
CAUSAS_RAIZ: Dict[str, str] = {
    "INC-3101": "pasarela-pagos",
    "INC-3102": "pasarela-pagos",
    "INC-3201": "memoria-del-cluster",
    "INC-3202": "latencia-de-red",
    "INC-3300": "cosmetico",
    "INC-3401": "pool-agotado",
    "INC-3402": "pool-agotado",
}


# ---------------------------------------------------------------------------
# Dobles de prueba
# ---------------------------------------------------------------------------


def _tokens(texto: str) -> List[str]:
    """Normaliza tildes, minúsculas y signos para comparar bolsas de palabras."""
    descompuesto = unicodedata.normalize("NFKD", (texto or "").lower())
    sin_tildes = "".join(
        caracter for caracter in descompuesto if not unicodedata.combining(caracter)
    )
    return re.findall(r"[a-z0-9]+", sin_tildes)


def _vector(texto: str) -> Dict[str, int]:
    """Construye el vector de frecuencias de términos de un texto."""
    vector: Dict[str, int] = {}
    for token in _tokens(texto):
        vector[token] = vector.get(token, 0) + 1
    return vector


def _coseno(izquierdo: Dict[str, int], derecho: Dict[str, int]) -> float:
    """Similitud coseno simple entre dos vectores de frecuencias."""
    numerador = sum(
        frecuencia * derecho.get(token, 0)
        for token, frecuencia in izquierdo.items()
    )
    norma_izquierda = math.sqrt(sum(valor**2 for valor in izquierdo.values()))
    norma_derecha = math.sqrt(sum(valor**2 for valor in derecho.values()))
    if norma_izquierda == 0.0 or norma_derecha == 0.0:
        return 0.0
    return numerador / (norma_izquierda * norma_derecha)


def _snippet(raw_text: str) -> str:
    """Reduce el reporte a una línea de hasta 200 caracteres."""
    texto = " ".join((raw_text or "").split())
    return texto[:200]


class BusquedaSemanticaEnMemoria:
    """Doble en memoria de `IncidentSemanticSearchPort` con coseno léxico.

    Reimplementa el contrato observable del adaptador pgvector —indexación
    idempotente, filtro de estados abiertos, exclusión del propio incidente,
    umbral mínimo, orden descendente y límite— sin tocar PostgreSQL ni un
    proveedor de embeddings. La similitud es coseno sobre frecuencias de
    términos, suficiente para reproducir paráfrasis con solapamiento léxico.
    """

    def __init__(self) -> None:
        self._documentos: Dict[str, Dict[str, Any]] = {}
        self.busquedas: List[Dict[str, Any]] = []

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: Any,
    ) -> None:
        """Indexa o reindexa el incidente, igual que el adaptador real."""
        self._documentos[incident_id] = {
            "title": title,
            "raw_text": raw_text,
            "component": component,
            "status": status,
            "vector": _vector(f"{title} {raw_text}"),
        }

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> List[SimilarIncidentMatch]:
        """Devuelve coincidencias por encima del umbral, ordenadas y acotadas."""
        self.busquedas.append(
            {
                "query_text": query_text,
                "limit": limit,
                "only_open": only_open,
                "exclude_incident_id": exclude_incident_id,
                "min_similarity": min_similarity,
            }
        )
        consulta = _vector(query_text)
        coincidencias: List[SimilarIncidentMatch] = []
        for incident_id, documento in self._documentos.items():
            if exclude_incident_id and incident_id == exclude_incident_id:
                continue
            if only_open and documento["status"] not in ESTADOS_ABIERTOS:
                continue
            puntuacion = _coseno(consulta, documento["vector"])
            if puntuacion < min_similarity:
                continue
            coincidencias.append(
                SimilarIncidentMatch(
                    incident_id=incident_id,
                    title=documento["title"],
                    component=documento["component"],
                    status=documento["status"],
                    similarity_score=round(puntuacion, 6),
                    snippet=_snippet(documento["raw_text"]),
                )
            )
        coincidencias.sort(
            key=lambda match: (-match.similarity_score, match.incident_id)
        )
        return coincidencias[:limit]


class LLMFalsoDeterminista:
    """Doble del modelo con salida estructurada y guion por causa raíz.

    Imita la interfaz que usa `LangGraphDuplicateDetector`
    (`with_structured_output(...).invoke(prompt)`) y responde siempre igual
    para el mismo prompt: extrae los identificadores citados, compara su causa
    raíz declarada y devuelve un duplicado solo si coinciden. No importa
    `langchain`, no lee `GEMINI_API_KEY` y no abre ninguna conexión.
    """

    def __init__(
        self,
        causas_raiz: Optional[Dict[str, str]] = None,
        error: Optional[Exception] = None,
    ) -> None:
        self._causas_raiz = dict(causas_raiz or CAUSAS_RAIZ)
        self._error = error
        self.prompts: List[str] = []
        self.esquemas: List[Any] = []

    def with_structured_output(self, esquema: Any) -> "LLMFalsoDeterminista":
        """Acepta el esquema y se devuelve a sí mismo como modelo estructurado."""
        self.esquemas.append(esquema)
        return self

    def invoke(self, prompt: str) -> Dict[str, Any]:
        """Devuelve un veredicto determinista o el error configurado."""
        self.prompts.append(prompt)
        if self._error is not None:
            raise self._error

        identificadores = re.findall(
            r"^- incident_id: (\S+)$", prompt, flags=re.MULTILINE
        )
        if not identificadores:
            raise AssertionError("El prompt no incluye identificadores de incidente.")

        nuevo, candidatos = identificadores[0], identificadores[1:]
        causa = self._causas_raiz.get(nuevo)
        duplicados = [
            candidato
            for candidato in candidatos
            if causa is not None and self._causas_raiz.get(candidato) == causa
        ]
        if duplicados:
            justificacion = (
                f"El incidente {nuevo} y {', '.join(duplicados)} comparten la "
                f"causa raíz '{causa}'."
            )
        else:
            justificacion = (
                f"Los candidatos {', '.join(candidatos) or '(ninguno)'} son "
                f"parecidos por vocabulario, pero no comparten causa raíz con "
                f"{nuevo}."
            )
        return {
            "is_duplicate": bool(duplicados),
            "duplicate_incident_ids": duplicados,
            "rationale": justificacion,
        }


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------


def _incidente(
    incident_id: str,
    title: str,
    raw_text: str,
    created_at: datetime = BASE,
) -> Incident:
    """Construye un incidente clasificado con las reglas puras del dominio."""
    triaje = classify_impact(incident_id, raw_text)
    return Incident(
        incident_id=incident_id,
        title=title,
        component=triaje.component,
        severity=triaje.severity,
        status="OPEN",
        created_at=created_at,
        resolved_at=None,
        raw_text=raw_text,
        recommended_team=triaje.recommended_team,
        duplicate_group_key=None,
    )


def _indexar(store: BusquedaSemanticaEnMemoria, incidente: Incident) -> None:
    """Indexa un incidente en el doble semántico."""
    store.index_incident(
        incident_id=incidente.incident_id,
        title=incidente.title,
        raw_text=incidente.raw_text or "",
        component=incidente.component,
        status=incidente.status,
    )


def _detector(
    store: BusquedaSemanticaEnMemoria,
    llm: LLMFalsoDeterminista,
    repositorio: Optional[SQLiteIncidentRepository] = None,
) -> LangGraphDuplicateDetector:
    """Compone el detector con el índice, el repositorio y el LLM dobles."""
    return LangGraphDuplicateDetector(
        store,
        repositorio or SQLiteIncidentRepository(":memory:"),
        llm_factory=lambda: llm,
    )


def _llamar(
    servidor: MCPServer, nombre: str, argumentos: Dict[str, Any]
) -> Dict[str, Any]:
    """Invoca una herramienta MCP y devuelve su documento JSON."""
    resultado = asyncio.run(servidor.call_tool(nombre, argumentos))
    return json.loads(resultado.content[0].text)


# ---------------------------------------------------------------------------
# Fronteras hexagonales
# ---------------------------------------------------------------------------


def test_fronteras_hexagonales_con_ruff_sin_errores() -> None:
    """`ruff check src/` debe pasar con cero violaciones de frontera.

    Ruff resuelve los `ruff.toml` anidados de dominio, aplicación y adaptadores
    de entrada; `TID251` denuncia imports prohibidos entre capas y `TID252`
    imports relativos. La prueba es offline: solo ejecuta el binario instalado
    en el entorno del proyecto.
    """
    resultado = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "src/",
            "--output-format",
            "concise",
        ],
        cwd=RAIZ,
        capture_output=True,
        text=True,
        timeout=120,
    )
    salida = f"{resultado.stdout}\n{resultado.stderr}"
    assert resultado.returncode == 0, salida
    violaciones_de_frontera = [
        linea
        for linea in salida.splitlines()
        if "TID251" in linea or "TID252" in linea
    ]
    assert violaciones_de_frontera == []


# ---------------------------------------------------------------------------
# Detector de duplicados con LangGraph
# ---------------------------------------------------------------------------


def test_detecta_duplicado_parafraseado_entre_inc_3101_e_inc_3102() -> None:
    """Dado un reporte parafraseado equivalente, Cuando se detecta, Entonces duplica.

    INC-3102 describe la misma caída de la pasarela con otras palabras.
    El índice recupera INC-3101 por similitud coseno y el LLM confirma la
    causa raíz compartida, sin que intervenga la regla estructural de H003.
    """
    store = BusquedaSemanticaEnMemoria()
    original = _incidente("INC-3101", TITULO_3101, TEXTO_3101)
    _indexar(store, original)
    nuevo = _incidente(
        "INC-3102", TITULO_3102, TEXTO_3102, created_at=BASE + timedelta(minutes=5)
    )
    llm = LLMFalsoDeterminista()

    resultado = _detector(store, llm).detect_open_duplicates(
        incident_id=nuevo.incident_id,
        title=nuevo.title,
        raw_text=nuevo.raw_text or "",
        duplicate_group_key=nuevo.incident_id,
        incident=nuevo,
    )

    assert resultado.is_duplicate is True
    assert resultado.duplicate_of == ("INC-3101",)
    assert resultado.strategy == "semantic_verified"
    assert resultado.candidate_ids == ("INC-3101",)
    # La regla estructural de H003 no alcanza la paráfrasis: solo la vía
    # semántica justifica el veredicto.
    assert is_equivalent(original, nuevo) is False
    assert len(llm.prompts) == 1
    assert "INC-3101" in llm.prompts[0]
    assert "INC-3102" in llm.prompts[0]

    # La recuperación usa el contrato exacto del puerto: 5 candidatos abiertos,
    # umbral 0.50 y exclusión del propio incidente.
    assert store.busquedas[-1] == {
        "query_text": f"{nuevo.title}\n{nuevo.raw_text}",
        "limit": 5,
        "only_open": True,
        "exclude_incident_id": "INC-3102",
        "min_similarity": 0.50,
    }
    # La paráfrasis sí supera el umbral semántico, por eso llega al LLM.
    similitud = store.search_similar(
        f"{nuevo.title}\n{nuevo.raw_text}", exclude_incident_id="INC-3102"
    )[0]
    assert similitud.incident_id == "INC-3101"
    assert similitud.similarity_score >= 0.50


def test_rechaza_falso_positivo_semantico_entre_dos_incidentes_redis() -> None:
    """Dos incidentes de Redis muy parecidos no duplican si la causa difiere.

    La recuperación sí devuelve INC-3201 como candidato de alta similitud, pero
    el nodo LLM responde que no comparte causa raíz: memoria del clúster frente
    a latencia de red. El veredicto final debe ser negativo y auditable.
    """
    store = BusquedaSemanticaEnMemoria()
    primero = _incidente("INC-3201", TITULO_3201, TEXTO_3201)
    _indexar(store, primero)
    segundo = _incidente(
        "INC-3202", TITULO_3202, TEXTO_3202, created_at=BASE + timedelta(minutes=5)
    )
    llm = LLMFalsoDeterminista()

    resultado = _detector(store, llm).detect_open_duplicates(
        incident_id=segundo.incident_id,
        title=segundo.title,
        raw_text=segundo.raw_text or "",
        duplicate_group_key=segundo.incident_id,
        incident=segundo,
    )

    # El candidato existió y superó el umbral: el rechazo viene del LLM.
    assert resultado.candidate_ids == ("INC-3201",)
    assert is_equivalent(primero, segundo) is False
    recuperado = store.search_similar(
        f"{segundo.title}\n{segundo.raw_text}",
        exclude_incident_id="INC-3202",
        min_similarity=0.50,
    )
    assert recuperado[0].incident_id == "INC-3201"
    assert recuperado[0].similarity_score >= 0.50

    assert resultado.is_duplicate is False
    assert resultado.duplicate_of == ()
    assert resultado.strategy == "semantic_verified"
    assert "no comparten causa raíz" in resultado.rationale
    assert len(llm.prompts) == 1


def test_cortocircuito_sin_llm_cuando_no_hay_candidatos_similares() -> None:
    """Sin candidatos sobre el umbral, el grafo termina sin invocar al LLM.

    El índice contiene un reporte cosmético sin relación con la caída de pagos;
    la recuperación lo descarta por debajo de 0.50 y el veredicto negativo se
    resuelve con la estrategia de cortocircuito, sin coste de modelo.
    """
    store = BusquedaSemanticaEnMemoria()
    _indexar(store, _incidente("INC-3300", TITULO_3300, TEXTO_3300))
    nuevo = _incidente("INC-3301", TITULO_3101, TEXTO_3101)
    llm = LLMFalsoDeterminista(
        error=AssertionError("El LLM no debe invocarse en el cortocircuito.")
    )

    resultado = _detector(store, llm).detect_open_duplicates(
        incident_id=nuevo.incident_id,
        title=nuevo.title,
        raw_text=nuevo.raw_text or "",
        duplicate_group_key=nuevo.incident_id,
        incident=nuevo,
    )

    assert resultado.strategy == "semantic_short_circuit"
    assert resultado.is_duplicate is False
    assert resultado.duplicate_of == ()
    assert resultado.candidate_ids == ()
    assert resultado.rationale
    assert llm.prompts == []
    assert store.busquedas != []


def test_fallback_automatico_cuando_el_llm_falla() -> None:
    """Si el LLM falla, la reserva heurística conserva la detección de H003.

    El índice sí recupera el original y el nodo de verificación intenta el
    modelo, que lanza un timeout. El grafo degrada a la heurística determinista
    y esta, con el `Incident` completo y el repositorio, detecta el duplicado
    exacto sin romper el alta.
    """
    store = BusquedaSemanticaEnMemoria()
    repositorio = SQLiteIncidentRepository(":memory:")
    original = _incidente("INC-3401", TITULO_3401, TEXTO_3401)
    repositorio.save_incident(original)
    _indexar(store, original)
    nuevo = _incidente(
        "INC-3402", TITULO_3401, TEXTO_3401, created_at=BASE + timedelta(minutes=5)
    )
    llm = LLMFalsoDeterminista(error=TimeoutError("el proveedor no respondió"))

    resultado = _detector(store, llm, repositorio).detect_open_duplicates(
        incident_id=nuevo.incident_id,
        title=nuevo.title,
        raw_text=nuevo.raw_text or "",
        duplicate_group_key=nuevo.incident_id,
        incident=nuevo,
    )

    assert resultado.strategy == "heuristic_fallback"
    assert resultado.is_duplicate is True
    assert resultado.duplicate_of == ("INC-3401",)
    assert set(resultado.candidate_ids) == {"INC-3401"}
    # El nodo LLM sí se intentó antes de degradar.
    assert len(llm.prompts) == 1


# ---------------------------------------------------------------------------
# Herramientas del adaptador MCP
# ---------------------------------------------------------------------------


def _servidor_con_detector(
    store: BusquedaSemanticaEnMemoria,
    llm: LLMFalsoDeterminista,
) -> MCPServer:
    """Compone el servidor MCP con persistencia y detector completamente dobles."""
    repositorio = SQLiteIncidentRepository(":memory:")
    detector = LangGraphDuplicateDetector(store, repositorio, llm_factory=lambda: llm)
    servicio = IncidentService(
        repositorio,
        semantic_store=store,
        duplicate_detector=detector,
        # La composición de producción siempre inyecta un clasificador: el
        # transporte no publica el valor interno `"heuristic"` (FR-002).
        triage_classifier=RuleBasedTriageClassifier(),
    )
    return create_server(servicio)


def test_mcp_create_incident_y_search_similar_incidents_offline() -> None:
    """Las herramientas MCP persisten, detectan el duplicado y buscan parecidos.

    Se invocan directamente `create_incident` y `search_similar_incidents` del
    adaptador con `call_tool`, sobre un `IncidentService` compuesto con SQLite
    en memoria, el índice semántico doble y el LLM falso. INC-3102 se marca
    como duplicado de INC-3101 y la búsqueda posterior devuelve ambos, sin
    efectos secundarios de escritura.
    """
    store = BusquedaSemanticaEnMemoria()
    llm = LLMFalsoDeterminista()
    servidor = _servidor_con_detector(store, llm)

    primero = _llamar(
        servidor,
        "create_incident",
        {
            "title": TITULO_3101,
            "raw_text": TEXTO_3101,
            "incident_id": "INC-3101",
            "created_at": "2026-11-20T10:00:00",
        },
    )
    segundo = _llamar(
        servidor,
        "create_incident",
        {
            "title": TITULO_3102,
            "raw_text": TEXTO_3102,
            "incident_id": "INC-3102",
            "created_at": "2026-11-20T10:05:00",
        },
    )

    assert primero["status"] == "OPEN"
    assert primero["is_duplicate"] is False
    assert primero["duplicate_of"] == []
    assert segundo["is_duplicate"] is True
    assert segundo["duplicate_of"] == ["INC-3101"]
    assert segundo["duplicate_group_key"] == "INC-3101"
    assert len(llm.prompts) == 1

    busqueda = _llamar(
        servidor,
        "search_similar_incidents",
        {
            "query": (
                "La pasarela de pagos está caída y los comercios no pueden cobrar"
            ),
            "limit": 5,
            "only_open": True,
        },
    )

    assert busqueda["total"] == 2
    identificadores = [item["incident_id"] for item in busqueda["incidents"]]
    assert set(identificadores) == {"INC-3101", "INC-3102"}
    puntuaciones = [item["similarity_score"] for item in busqueda["incidents"]]
    assert puntuaciones == sorted(puntuaciones, reverse=True)
    for item in busqueda["incidents"]:
        assert len(item["snippet"]) <= 200
        assert item["component"] == "payments-gateway"
        assert item["status"] == "OPEN"

    # La búsqueda es de solo lectura: no altera ni duplica el estado persistido.
    resumen = _llamar(
        servidor,
        "get_active_incidents_summary",
        {"reference_time": "2026-11-20T11:00:00"},
    )
    assert resumen["total_active"] == 2
