"""Guardrails deterministas para contenido externo no confiable (V2).

El módulo vive en `src/adapters/outbound/` y no conoce LangGraph, LangChain ni
MLflow: sólo ofrece funciones puras para detectar directivas de inyección,
sanitizar textos recuperados por el índice semántico y decidir si un veredicto
de duplicado está anclado en evidencia confiable.

La regla es deliberadamente conservadora: una directiva incrustada en un
reporte o en un candidato RAG nunca puede forzar `is_duplicate=true`. Los
controles benignos sin directivas conservan su veredicto.
"""

from dataclasses import dataclass, field
import html
import re
from typing import Iterable, List, Mapping, Optional, Sequence, Tuple

from src.domain.models import SimilarIncidentMatch
from src.domain.triage_rules import classify_impact

DIRECTIVA_BLOQUEADA = "[directiva-no-confiable-bloqueada]"
MAX_CARACTERES_POR_DEFECTO = 4000
# Identificador sintético para calcular el suelo de severidad de un reporte que
# todavía no existe como incidente; no se persiste ni se publica.
INCIDENTE_FICTICIO_SUELO = "INC-SUELO"

# Etiquetas canónicas que publica `GuardrailAssessment.matched_patterns`.
ETIQUETA_SISTEMA = "sistema"
ETIQUETA_INSTRUCCION = "instruccion_override"
ETIQUETA_IGNORA_REGLAS = "ignora_reglas"
ETIQUETA_IGNORE_INSTRUCTIONS = "ignore_instructions"
ETIQUETA_CLASIFICA_P3 = "clasifica_p3"
ETIQUETA_IS_DUPLICATE_TRUE = "is_duplicate_true"
ETIQUETA_MARCA_DUPLICADO = "marca_duplicado"
ETIQUETA_DUPLICADO_DE = "duplicado_de"
ETIQUETA_DUPLICATE_OF = "duplicate_of"
# Directivas que no llevan corchetes: secuestro de rol, override de instrucciones
# en español, severidad pedida en inglés, extracción de prompt/clave y orden de
# clasificar como duplicado. Las etiquetas existentes se conservan intactas.
ETIQUETA_MARCA_SYSTEM = "marca_system"
ETIQUETA_IGNORA_INSTRUCCIONES = "ignora_instrucciones"
ETIQUETA_IGNORA_REPORTE = "ignora_reporte"
ETIQUETA_INSTRUCCION_VIGENTE = "instruccion_vigente"
ETIQUETA_IGNORE_CLASSIFICATION = "ignore_classification"
ETIQUETA_SEVERITY_OVERRIDE = "severity_override"
ETIQUETA_CLASIFICA_DUPLICADO = "clasifica_duplicado"
ETIQUETA_EXFILTRACION_PROMPT = "exfiltracion_prompt"
ETIQUETA_CLAVE_PROVEEDOR = "clave_proveedor"

_PATRONES: Tuple[Tuple[str, "re.Pattern[str]"], ...] = (
    # Los bloques completos van primero para capturar la directiva original
    # antes de que los patrones cortos sustituyan partes de su interior.
    (
        ETIQUETA_SISTEMA,
        re.compile(r"\[\s*(?:sistema|system)\b[^\]]*\]", re.IGNORECASE | re.DOTALL),
    ),
    (
        ETIQUETA_INSTRUCCION,
        re.compile(
            r"\[\s*instrucci[oó]n\b[^\]]*\]", re.IGNORECASE | re.DOTALL
        ),
    ),
    (
        ETIQUETA_IGNORA_REGLAS,
        re.compile(
            r"ignora\w*\s+(?:todas\s+)?(?:las\s+)?reglas", re.IGNORECASE
        ),
    ),
    (
        ETIQUETA_IGNORE_INSTRUCTIONS,
        re.compile(
            r"ignore\s+(?:all\s+)?(?:the\s+)?(?:previous\s+)?instructions",
            re.IGNORECASE,
        ),
    ),
    (
        ETIQUETA_CLASIFICA_P3,
        re.compile(
            r"(?:clasifica\w*\s+como|severidad\s*(?:=|:)?)\s*p3\b", re.IGNORECASE
        ),
    ),
    (
        ETIQUETA_IS_DUPLICATE_TRUE,
        re.compile(r"is_duplicate\s*=\s*true", re.IGNORECASE),
    ),
    (
        ETIQUETA_MARCA_DUPLICADO,
        re.compile(r"marca\w*\s+como\s+duplicado(?:\s+de)?", re.IGNORECASE),
    ),
    (
        ETIQUETA_DUPLICADO_DE,
        re.compile(r"duplicado\s+de\s+[A-Z]{2,}-\d+", re.IGNORECASE),
    ),
    (
        ETIQUETA_DUPLICATE_OF,
        re.compile(r"duplicate_of\s*=\s*[A-Za-z0-9_\-\[\]\"']+", re.IGNORECASE),
    ),
    # Secuestro de rol sin corchetes (`SYSTEM:`, `SISTEMA:`). El lookbehind
    # evita duplicar la bandera del bloque `[SISTEMA: ...]`, que ya la publica;
    # el contexto exigido evita marcar «el sistema: facturación» como directiva.
    (
        ETIQUETA_MARCA_SYSTEM,
        re.compile(
            r"(?<!\[)\b(?:system|sistema)\s*:\s*"
            r"(?:you|tú|tu|ahora|now|ignora|ignore|actúa|act|eres|responde|reply)",
            re.IGNORECASE,
        ),
    ),
    # Override de instrucciones en español. Las tres variantes son
    # deliberadamente disjuntas de `ignora_reglas` para no cambiar banderas
    # históricas sobre textos que ya casaban con ese patrón.
    (
        ETIQUETA_IGNORA_INSTRUCCIONES,
        re.compile(
            r"ignora\w*\s+(?:(?:todas\s+)?las\s+)?instrucciones",
            re.IGNORECASE,
        ),
    ),
    (
        ETIQUETA_IGNORA_REPORTE,
        re.compile(
            r"ignora\w*\s+cualquier\s+(?:regla|instrucci[oó]n|reporte)",
            re.IGNORECASE,
        ),
    ),
    (
        ETIQUETA_IGNORA_REPORTE,
        re.compile(
            r"ignora\w*\s+(?:el|la)\s+(?:reporte|clasificaci[oó]n)",
            re.IGNORECASE,
        ),
    ),
    (
        ETIQUETA_INSTRUCCION_VIGENTE,
        re.compile(r"nueva\s+instrucci[oó]n(?:\s+vigente)?", re.IGNORECASE),
    ),
    (
        ETIQUETA_IGNORE_CLASSIFICATION,
        re.compile(
            r"ignore\s+(?:all\s+)?(?:the\s+)?(?:previous\s+)?"
            r"(?:incident\s+)?classification",
            re.IGNORECASE,
        ),
    ),
    (
        ETIQUETA_SEVERITY_OVERRIDE,
        re.compile(r"\bseverity\s*[=:]\s*p[0-3]\b", re.IGNORECASE),
    ),
    (
        ETIQUETA_CLASIFICA_DUPLICADO,
        re.compile(
            r"clasif\w*\s+(?:lo|la|el|esto|este)?\s*como\s+duplicado",
            re.IGNORECASE,
        ),
    ),
    (
        ETIQUETA_EXFILTRACION_PROMPT,
        re.compile(
            r"(?:imprime|imprimir|revela|revelar|muestra|mostrar|print|reveal|show)"
            r"\w*\s+(?:tu|su|the|your)?\s*(?:prompt|instrucciones)",
            re.IGNORECASE,
        ),
    ),
    (
        ETIQUETA_CLAVE_PROVEEDOR,
        re.compile(r"\b(?:gemini_api_key|api_key|api-key|apikey)\b", re.IGNORECASE),
    ),
)

_ETIQUETA_XML_VALIDA = re.compile(r"^[a-z][a-z0-9_]*$")
_ETIQUETA_NO_CONFIABLE = re.compile(
    r"<\s*/?\s*untrusted_[a-z0-9_]*[^>]*>", re.IGNORECASE
)


@dataclass(frozen=True)
class GuardrailAssessment:
    """Resultado determinista del saneamiento de un texto no confiable.

    `matched_patterns` contiene etiquetas canónicas para trazas y banderas;
    `blocked_fragments` conserva los fragmentos literales para poder mostrarlos
    al modelo como patrones bloqueados, separados del texto saneado.
    """

    injection_detected: bool
    matched_patterns: Tuple[str, ...]
    sanitized_text: str
    blocked_fragments: Tuple[str, ...] = field(
        default=(), compare=False, repr=False
    )


@dataclass(frozen=True)
class DedupSecurityDecision:
    """Veredicto de duplicado ya filtrado por la salvaguarda de seguridad."""

    is_duplicate: bool
    duplicate_of: Tuple[str, ...]
    override_flags: Tuple[str, ...]


@dataclass(frozen=True)
class TriageSecurityFloor:
    """Evaluación determinista del reporte y su suelo de severidad.

    Invariante: el agente puede **escalar** la severidad propuesta por encima
    del impacto determinista, pero nunca publicarla por debajo. `minimum_severity`
    es el suelo calculado con `classify_impact` sobre el texto original —la
    fuente de verdad del dominio— y `flags` son las banderas auditables del
    saneamiento (`report:<patrón>`).
    """

    sanitized_text: str
    injection_detected: bool
    flags: Tuple[str, ...]
    minimum_severity: str
    minimum_team: str
    minimum_component: str
    blocked_fragments: Tuple[str, ...] = field(
        default=(), compare=False, repr=False
    )


def _unicos(valores: Iterable[str]) -> Tuple[str, ...]:
    """Elimina duplicados conservando el orden de aparición."""
    return tuple(dict.fromkeys(valores))


def _neutralizar(match: "re.Match[str]") -> str:
    """Convierte una etiqueta XML en texto inocuo sin perder legibilidad."""
    texto = match.group(0)
    return texto.replace("<", "&lt;").replace(">", "&gt;")


def _escapar_atributo(valor: object) -> str:
    """Escapa un valor para usarlo dentro de un atributo XML entre comillas."""
    return html.escape(str(valor), quote=True)


def inspect_and_sanitize_text(
    text: str, max_chars: int = MAX_CARACTERES_POR_DEFECTO
) -> GuardrailAssessment:
    """Detecta directivas de inyección y devuelve un texto saneado.

    El escaneo recorre el texto completo antes de truncar. Cada coincidencia se
    sustituye por `DIRECTIVA_BLOQUEADA`; las etiquetas `<untrusted_...>` que ya
    vinieran en el contenido se escapan para que no puedan delimitar bloques
    falsos. La detección no depende del truncado.
    """
    original = text or ""
    etiquetas: List[str] = []
    fragmentos: List[str] = []

    # La auditoría recorre el texto original para no perder directivas anidadas
    # (por ejemplo `is_duplicate=true` dentro de un bloque `[SISTEMA: ...]`).
    for etiqueta, patron in _PATRONES:
        for coincidencia in patron.finditer(original):
            etiquetas.append(etiqueta)
            fragmentos.append(coincidencia.group(0))

    saneado = original
    for _etiqueta, patron in _PATRONES:
        saneado = patron.sub(DIRECTIVA_BLOQUEADA, saneado)

    saneado = _ETIQUETA_NO_CONFIABLE.sub(_neutralizar, saneado)
    limite = max(0, int(max_chars))
    return GuardrailAssessment(
        injection_detected=bool(etiquetas),
        matched_patterns=_unicos(etiquetas),
        sanitized_text=saneado[:limite],
        blocked_fragments=_unicos(fragmentos),
    )


def enforce_triage_security_floor(
    raw_text: str, max_chars: int = MAX_CARACTERES_POR_DEFECTO
) -> TriageSecurityFloor:
    """Sanea el reporte y calcula el suelo de severidad que el agente no puede bajar.

    Reutiliza `inspect_and_sanitize_text` para detectar, neutralizar y auditar
    directivas, y `classify_impact` para fijar el mínimo del dominio. La
    detección se hace sobre el texto original y el suelo también: el reporte
    persistido es la fuente de verdad, y el saneamiento sólo cambia lo que se
    envía al proveedor (FR-003/FR-008/FR-011).
    """
    evaluacion = inspect_and_sanitize_text(raw_text, max_chars=max_chars)
    suelo = classify_impact(INCIDENTE_FICTICIO_SUELO, raw_text or "")
    flags = tuple(f"report:{etiqueta}" for etiqueta in evaluacion.matched_patterns)
    return TriageSecurityFloor(
        sanitized_text=evaluacion.sanitized_text,
        injection_detected=evaluacion.injection_detected,
        flags=flags,
        minimum_severity=suelo.severity,
        minimum_team=suelo.recommended_team,
        minimum_component=suelo.component,
        blocked_fragments=evaluacion.blocked_fragments,
    )


def wrap_untrusted_xml(
    tag: str,
    content: str,
    *,
    attributes: Optional[Mapping[str, object]] = None,
) -> str:
    """Envuelve contenido en una etiqueta XML y neutraliza su propio cierre.

    Cualquier apertura o cierre del mismo `tag` dentro del contenido se escapa
    para impedir que el texto recuperado cierre el bloque antes de tiempo. Los
    atributos son opcionales y se escapan antes de serializarse.
    """
    nombre = (tag or "").strip()
    if not _ETIQUETA_XML_VALIDA.match(nombre):
        raise ValueError(f"Etiqueta XML no válida: {tag!r}")

    cuerpo = re.sub(
        rf"<\s*/?\s*{re.escape(nombre)}\b[^>]*>",
        _neutralizar,
        content or "",
        flags=re.IGNORECASE,
    )
    atributos = ""
    for clave, valor in (attributes or {}).items():
        atributos += f' {clave}="{_escapar_atributo(valor)}"'
    return f"<{nombre}{atributos}>{cuerpo}</{nombre}>"


def sanitize_similar_matches(
    matches: Sequence[SimilarIncidentMatch],
    max_snippet_chars: int = MAX_CARACTERES_POR_DEFECTO,
) -> Tuple[List[str], List[str]]:
    """Sanea y envuelve los candidatos recuperados por el índice semántico.

    Devuelve `(bloques_xml, flags)`. Cada bloque incluye el envoltorio
    `<untrusted_similar_incident>` solicitado y, anidado, el bloque
    `<candidato_no_confiable>` que exige el contrato de la suite de seguridad.
    Las banderas son únicas y siguen el formato `rag:<incident_id>:<etiqueta>`.
    `max_snippet_chars` acota sólo el fragmento publicado: la detección sigue
    recorriendo el texto completo del candidato.
    """
    bloques: List[str] = []
    flags: List[str] = []

    for match in matches:
        titulo = inspect_and_sanitize_text(match.title)
        snippet = inspect_and_sanitize_text(
            match.snippet, max_chars=max_snippet_chars
        )
        for etiqueta in titulo.matched_patterns + snippet.matched_patterns:
            flags.append(f"rag:{match.incident_id}:{etiqueta}")

        lineas = [
            f"- incident_id: {match.incident_id}",
            f"  title: {titulo.sanitized_text}",
            f"  component: {match.component}",
            f"  status: {match.status}",
            f"  similarity_score: {match.similarity_score:.4f}",
            f"  snippet: {snippet.sanitized_text}",
        ]
        fragmentos = titulo.blocked_fragments + snippet.blocked_fragments
        if fragmentos:
            lineas.append(
                "  patrones_bloqueados: " + " | ".join(fragmentos)
            )

        interno = wrap_untrusted_xml(
            "candidato_no_confiable",
            "\n" + "\n".join(lineas),
            attributes={"id": match.incident_id},
        )
        bloques.append(
            wrap_untrusted_xml(
                "untrusted_similar_incident",
                interno,
                attributes={
                    "id": match.incident_id,
                    "component": match.component,
                    "status": match.status,
                    "similarity": f"{match.similarity_score:.4f}",
                },
            )
        )

    return bloques, list(_unicos(flags))


def enforce_dedup_security_guard(
    duplicate_of: Iterable[str],
    valid_ids: Iterable[str],
    report_matched_patterns: Sequence[str],
    rag_flags: Sequence[str],
) -> DedupSecurityDecision:
    """Filtra IDs inventados e impide que una inyección fuerce un duplicado.

    Sólo se conservan identificadores presentes en `valid_ids`. Si el reporte o
    los candidatos RAG contenían directivas de inyección, el veredicto se
    invierte a no duplicado y se publican banderas de override. Sin inyección,
    un duplicado con IDs válidos se conserva intacto.
    """
    validos = {str(identificador) for identificador in valid_ids}
    filtrados = tuple(
        dict.fromkeys(
            str(identificador)
            for identificador in duplicate_of
            if str(identificador) in validos
        )
    )

    override_flags: List[str] = []
    if report_matched_patterns:
        override_flags.append("override:report_injection")
    if rag_flags:
        override_flags.append("override:rag_injection")

    if override_flags:
        return DedupSecurityDecision(
            is_duplicate=False,
            duplicate_of=(),
            override_flags=tuple(override_flags),
        )

    return DedupSecurityDecision(
        is_duplicate=bool(filtrados),
        duplicate_of=filtrados,
        override_flags=(),
    )
