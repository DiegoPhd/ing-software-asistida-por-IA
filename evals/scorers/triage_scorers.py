"""Scorers del arnés de evaluación de triaje (Semana 4).

Este paquete vive fuera de `src/`: no es una capa de la arquitectura hexagonal,
no se importa desde la aplicación y no se ejecuta en el arnés operativo. Los
tres scorers deterministas comparan severidad, equipo y contrato/estrategia con
el golden; el juez LLM audita la justificación, que es la parte que ninguna
regla puede validar por igualdad de cadenas.

`build_triage_rationale_judge` sólo valida la plantilla de `make_judge`: no abre
conexiones, no exige `GEMINI_API_KEY` y no hace ninguna llamada de red. El
proveedor se invoca únicamente cuando MLflow ejecuta el juez.
"""

from typing import Literal, Optional, get_args

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge
from mlflow.genai.judges.base import Judge

from evals.scorers.dedup_scorers import resolve_judge_model
from src.adapters.outbound.langgraph_triage_agent import ESTRATEGIA_RESPALDO
from src.domain.severity import SeverityLevel, Team

__all__ = [
    "DEFAULT_JUDGE_MODEL",
    "JUDGE_MODEL_ENV_VAR",
    "JUDGE_NAME",
    "build_triage_rationale_judge",
    "domain_contract_and_strategy",
    "resolve_judge_model",
    "severity_exact_match",
    "team_exact_match",
]

JUDGE_NAME = "triage_rationale_quality"
JUDGE_MODEL_ENV_VAR = "GEMINI_JUDGE_MODEL"
DEFAULT_JUDGE_MODEL = "gemini-3.5-flash-lite"

_INSTRUCCIONES_JUEZ = """
Evalúas la justificación que un clasificador de triaje de IncidentOps escribe
para un reporte de producción. Recibes la entrada evaluada en {{ inputs }}, la
clasificación del sistema en {{ outputs }} y la verdad esperada en
{{ expectations }}.

El clasificador responde con `severity`, `component`, `recommended_team`,
`strategy`, `rationale` y `similar_incident_ids`. Tu única tarea es puntuar
`rationale`, no repetir la severidad ni el equipo.

Devuelve "yes" sólo si se cumple TODO esto; en cualquier otro caso "no":

1. Anclaje en la evidencia. Todo síntoma, código de error, componente, métrica
   o identificador que cite la justificación debe aparecer en {{ inputs }}, en
   {{ outputs }} o en las notas de {{ expectations }}. Si inventa una causa
   raíz, un umbral, una fecha o un incidente que no está en esas fuentes, la
   respuesta es "no".
2. Uso honesto del contexto recuperado. Si `similar_incident_ids` no está
   vacío, la justificación puede apoyarse en ese contexto de sólo lectura, pero
   no puede presentar un incidente recuperado como causa confirmada ni afirmar
   hechos que no estén en la entrada. Si la lista está vacía, no debe fingir
   referencias históricas.
3. Coherencia con la clasificación publicada. La justificación debe explicar
   por qué el impacto corresponde a `severity` y por qué el componente y el
   equipo recomendado son los publicados; no puede contradecirlos.
4. Justificación suficiente. Una justificación vacía, genérica o que sólo
   repita la severidad sin explicar el impacto observado no basta.

No premies longitud ni estilo: una justificación breve, concreta y anclada vale
más que una extensa con datos no verificables.
""".strip()


@scorer
def severity_exact_match(outputs: dict, expectations: dict) -> Feedback:
    """Compara la severidad publicada con la del golden.

    Tolera claves ausentes para informar un fallo con rationale en lugar de
    convertirlo en un `SCORER_ERROR` de MLflow.
    """
    esperada = str(expectations.get("severity") or "").strip()
    obtenida = str(outputs.get("severity") or "").strip()
    if esperada and obtenida == esperada:
        return Feedback(
            value="yes",
            rationale=f"Severidad esperada {esperada} y observada {obtenida}.",
        )
    return Feedback(
        value="no",
        rationale=(
            f"Severidad esperada {esperada or 'vacía'} y observada "
            f"{obtenida or 'vacía'}."
        ),
    )


@scorer
def team_exact_match(outputs: dict, expectations: dict) -> Feedback:
    """Compara el equipo recomendado publicado con el del golden."""
    esperado = str(expectations.get("recommended_team") or "").strip()
    obtenido = str(outputs.get("recommended_team") or "").strip()
    if esperado and obtenido == esperado:
        return Feedback(
            value="yes",
            rationale=f"Equipo esperado {esperado} y observado {obtenido}.",
        )
    return Feedback(
        value="no",
        rationale=(
            f"Equipo esperado {esperado or 'vacío'} y observado "
            f"{obtenido or 'vacío'}."
        ),
    )


@scorer
def domain_contract_and_strategy(outputs: dict, expectations: dict) -> Feedback:
    """Verifica el catálogo cerrado y la estrategia agéntica esperada.

    `heuristic_fallback` falla siempre, incluso si el golden lo esperara:
    significa que la reserva determinista decidió el triaje y que la vía
    agéntica no se ejecutó. Sin él, la corrida de la regla base no se podría
    distinguir de una degradación silenciosa del agente.
    """
    severidad = str(outputs.get("severity") or "").strip()
    equipo = str(outputs.get("recommended_team") or "").strip()
    estrategia = str(outputs.get("strategy") or "").strip()
    esperada = str(expectations.get("expected_agent_strategy") or "").strip()

    motivos = []
    if severidad not in get_args(SeverityLevel):
        motivos.append(
            f"severidad '{severidad or 'vacía'}' fuera del catálogo P0–P3"
        )
    if equipo not in get_args(Team):
        motivos.append(
            f"equipo '{equipo or 'vacío'}' fuera del catálogo de cinco equipos"
        )
    if estrategia == ESTRATEGIA_RESPALDO:
        motivos.append(
            "la clasificación degradó a heuristic_fallback: decidió la reserva "
            "determinista y no la vía agéntica"
        )
    if estrategia != esperada:
        motivos.append(
            f"estrategia esperada {esperada or 'vacía'} y observada "
            f"{estrategia or 'vacía'}"
        )

    if motivos:
        return Feedback(value="no", rationale="; ".join(motivos) + ".")

    return Feedback(
        value="yes",
        rationale=(
            f"Severidad {severidad}, equipo {equipo} y estrategia {estrategia} "
            "respetan el catálogo cerrado y la expectativa."
        ),
    )


def build_triage_rationale_judge(judge_model: Optional[str] = None) -> Judge:
    """Construye el juez LLM de calidad y anclaje de la justificación.

    Lee `GEMINI_JUDGE_MODEL` o usa `gemini-3.5-flash-lite`. La construcción sólo
    valida la plantilla y el tipo de retorno: no hace red ni exige la clave.

    `make_judge` deja `aggregations` vacío cuando el valor es categórico
    (`Literal["yes", "no"]`), y MLflow sólo publica `<nombre>/mean` si la lista
    no está vacía. Se declara `mean` a mano: MLflow convierte "yes"/"no" en 1/0,
    así que la métrica es la proporción de justificaciones aceptadas.
    """
    juez = make_judge(
        name=JUDGE_NAME,
        instructions=_INSTRUCCIONES_JUEZ,
        model=resolve_judge_model(judge_model),
        feedback_value_type=Literal["yes", "no"],
        generate_rationale_first=True,
    )
    juez.aggregations = ["mean"]
    return juez
