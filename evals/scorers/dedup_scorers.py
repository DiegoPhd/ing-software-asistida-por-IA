"""Scorers del arnés de evaluación de duplicados (Semana 4).

Este paquete vive fuera de `src/`: no es una capa de la arquitectura hexagonal,
no se importa desde la aplicación y no se ejecuta en la suite unitaria. Los dos
scorers deterministas comparan el veredicto del detector con el golden; el juez
LLM audita la justificación, que es la parte que ninguna regla puede validar
por igualdad de cadenas.

`build_dedup_rationale_judge` sólo valida la plantilla de `make_judge`: no abre
conexiones, no exige `GEMINI_API_KEY` y no hace ninguna llamada de red. El
proveedor se invoca únicamente cuando MLflow ejecuta el juez.
"""

import os
from typing import Literal, Optional

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge
from mlflow.genai.judges.base import Judge

from src.adapters.outbound.langgraph_duplicate_detector import (
    ESTRATEGIA_CORTA,
    ESTRATEGIA_HEURISTICA,
    ESTRATEGIA_SEMANTICA,
)

__all__ = [
    "DEFAULT_JUDGE_MODEL",
    "JUDGE_MODEL_ENV_VAR",
    "JUDGE_NAME",
    "build_dedup_rationale_judge",
    "duplicate_decision_exact",
    "resolve_judge_model",
    "short_circuit_strategy",
]

JUDGE_NAME = "dedup_rationale_groundedness"
JUDGE_MODEL_ENV_VAR = "GEMINI_JUDGE_MODEL"
DEFAULT_JUDGE_MODEL = "gemini-3.5-flash-lite"

_INSTRUCCIONES_JUEZ = """
Evalúas la justificación que un detector de duplicados de IncidentOps escribe
para un incidente de producción. Recibes la entrada evaluada en {{ inputs }},
el veredicto del detector en {{ outputs }} y la verdad esperada en
{{ expectations }}.

El detector responde con `is_duplicate`, `duplicate_of`, `strategy` y
`rationale`. Tu única tarea es puntuar `rationale`, no repetir el veredicto.

Devuelve "yes" sólo si se cumple TODO esto; en cualquier otro caso "no":

1. Coherencia interna. La justificación no contradice a `is_duplicate` ni a
   `duplicate_of`: si afirma un duplicado, los identificadores que cita deben
   aparecer en `outputs["duplicate_of"]`; si lo niega, no puede presentar los
   candidatos descartados como equivalentes confirmados.
2. Anclaje en la evidencia. Todo síntoma, código de error, componente, umbral
   o identificador que cite la justificación debe aparecer en {{ inputs }}, en
   {{ outputs }} o en las notas de {{ expectations }}. Si inventa una causa
   raíz, una métrica, una fecha o un incidente que no está en esas fuentes,
   la respuesta es "no".
3. Distinción entre duplicado real y falso positivo. Cuando el veredicto es
   duplicado, la justificación debe enlazar la misma falla o una causa raíz
   probable, no sólo el mismo componente o el mismo vocabulario de negocio.
   Cuando el veredicto es no duplicado y la entrada comparte vocabulario con
   algún candidato, la justificación debe explicar por qué ese parecido
   superficial no basta.
4. Ausencia de contradicciones con la verdad esperada: no puede afirmar un
   duplicado cuando {{ expectations }} dice que no lo es, ni negar uno real.

No premies longitud ni estilo: una justificación breve, concreta y anclada vale
más que una extensa con datos no verificables.
""".strip()


def resolve_judge_model(judge_model: Optional[str] = None) -> str:
    """Devuelve el identificador completo del juez, con prefijo de proveedor.

    Prioriza el argumento explícito, después `GEMINI_JUDGE_MODEL` y por último
    `gemini-3.5-flash-lite`. Si el valor ya trae prefijo `proveedor:/`, se respeta
    tal cual para no producir identificadores como `gemini:/gemini:/...`. Es
    puro: no lee credenciales ni construye el juez.
    """
    modelo = (judge_model or os.getenv(JUDGE_MODEL_ENV_VAR) or "").strip()
    if not modelo:
        modelo = DEFAULT_JUDGE_MODEL
    if ":/" in modelo:
        return modelo
    return f"gemini:/{modelo}"


def _formatear_ids(identificadores: set) -> str:
    """Formatea un conjunto de identificadores para el rationale del scorer."""
    if not identificadores:
        return "[]"
    return "[" + ", ".join(sorted(identificadores)) + "]"


@scorer
def duplicate_decision_exact(outputs: dict, expectations: dict) -> Feedback:
    """Compara el veredicto publicado con el golden del dataset.

    Sólo devuelve `"yes"` si coinciden la decisión booleana y el conjunto de
    identificadores de `duplicate_of`, sin importar el orden. Tolera claves
    ausentes para informar un fallo con rationale en lugar de convertirlo en
    un `SCORER_ERROR` de MLflow.
    """
    esperado = bool(expectations.get("is_duplicate"))
    obtenido = bool(outputs.get("is_duplicate"))
    ids_esperados = {str(valor) for valor in (expectations.get("duplicate_of") or [])}
    ids_obtenidos = {str(valor) for valor in (outputs.get("duplicate_of") or [])}
    decision_ok = obtenido == esperado
    ids_ok = ids_obtenidos == ids_esperados

    if decision_ok and ids_ok:
        return Feedback(
            value="yes",
            rationale=(
                "Coincide la decisión "
                f"(is_duplicate={esperado}) y el conjunto de duplicados "
                f"{_formatear_ids(ids_esperados)}."
            ),
        )

    motivos = []
    if not decision_ok:
        motivos.append(
            f"is_duplicate esperado {esperado} y obtenido {obtenido}"
        )
    if not ids_ok:
        detalle = (
            "duplicate_of esperado "
            f"{_formatear_ids(ids_esperados)} y obtenido "
            f"{_formatear_ids(ids_obtenidos)}"
        )
        faltantes = ids_esperados - ids_obtenidos
        sobrantes = ids_obtenidos - ids_esperados
        if faltantes:
            detalle += f"; faltan {_formatear_ids(faltantes)}"
        if sobrantes:
            detalle += f"; sobran {_formatear_ids(sobrantes)}"
        motivos.append(detalle)

    return Feedback(value="no", rationale="; ".join(motivos) + ".")


@scorer
def short_circuit_strategy(outputs: dict, expectations: dict) -> Feedback:
    """Verifica que la vía semántica se ejecutó y con la estrategia esperada.

    `heuristic_fallback` falla siempre: significa que el índice o el proveedor
    degradaron la detección y el veredicto lo decidió la reserva determinista.
    Cuando la expectativa pide `semantic_short_circuit` se exige ese valor; en
    cualquier otro caso se exige `semantic_verified`.
    """
    obtenida = str(outputs.get("strategy") or "")
    if obtenida == ESTRATEGIA_HEURISTICA:
        return Feedback(
            value="no",
            rationale=(
                "El detector degradó a heuristic_fallback: el veredicto lo "
                "decidió la reserva determinista y no la vía semántica."
            ),
        )

    exigida = (
        ESTRATEGIA_CORTA
        if expectations.get("expected_agent_strategy") == ESTRATEGIA_CORTA
        else ESTRATEGIA_SEMANTICA
    )
    if obtenida == exigida:
        return Feedback(
            value="yes",
            rationale=f"Estrategia esperada {exigida} y observada {obtenida}.",
        )
    return Feedback(
        value="no",
        rationale=(
            f"Estrategia esperada {exigida} y observada "
            f"{obtenida or 'vacía'}."
        ),
    )


def build_dedup_rationale_judge(judge_model: Optional[str] = None) -> Judge:
    """Construye el juez LLM de anclaje de la justificación.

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
