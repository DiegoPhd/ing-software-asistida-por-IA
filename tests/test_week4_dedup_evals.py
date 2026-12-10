"""Pruebas de la Semana 4: corpus, golden, scorers e informe, 100 % offline.

Cubren el arnés de evaluación de duplicados sin Gemini, sin Docker, sin
PostgreSQL y sin servidor de MLflow:

* `load_seed_corpus` y `seed_eval_corpus` se ejercen con dobles en memoria de
  `IncidentRepositoryPort` e `IncidentSemanticSearchPort`;
* `resolve_eval_database_url` se prueba sólo manipulando el entorno;
* el golden se valida como documento: ocho casos, dos por categoría, esquema
  exacto y coherencia entre `is_duplicate` y `duplicate_of`;
* los dos scorers deterministas y el juez se invocan en proceso: construir el
  juez no exige credenciales ni abre red;
* `render_experiment_markdown` es pura y se comprueba con diccionarios.

La fixture autouse de `tests/conftest.py` elimina `GEMINI_API_KEY`,
`GEMINI_JUDGE_MODEL`, `EVAL_DATABASE_URL` y `MLFLOW_TRACKING_URI`; aquí sólo se
vuelven a fijar los valores de cada caso con `monkeypatch`.
"""

import json
import os
from collections import Counter
from typing import Any, Dict, List, Optional

import pytest
from mlflow.entities import Feedback
from mlflow.genai.judges.base import Judge

from evals.inspect_eval import render_experiment_markdown
from evals.run_dedup_eval import (
    DEDUP_DATASET_PATH,
    EXPERIMENT_NAME,
    RUN_AGENT,
    RUN_BASELINE,
    load_dedup_dataset,
)
from evals.scorers.dedup_scorers import (
    DEFAULT_JUDGE_MODEL,
    JUDGE_MODEL_ENV_VAR,
    JUDGE_NAME,
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    resolve_judge_model,
    short_circuit_strategy,
)
from evals.seed_corpus import (
    EXCLUDED_INCIDENT_IDS,
    PAYMENTS_DUPLICATE_GROUP_KEY,
    SEED_INCIDENT_IDS,
    load_seed_corpus,
    resolve_eval_database_url,
    seed_eval_corpus,
)
from src.adapters.outbound.langgraph_duplicate_detector import (
    ESTRATEGIA_CORTA,
    ESTRATEGIA_HEURISTICA,
    ESTRATEGIA_SEMANTICA,
)
from src.domain.models import Incident
from src.domain.triage_rules import classify_impact

RUTA_GOLDEN = DEDUP_DATASET_PATH
CATEGORIAS_ESPERADAS = {
    "duplicado_lexico": 2,
    "duplicado_parafraseado": 2,
    "falso_positivo": 2,
    "unico": 2,
}
CAMPOS_CASO = {"case_id", "category", "inputs", "expectations"}
CAMPOS_INPUTS = {"incident_id", "title", "raw_text", "duplicate_group_key"}
CAMPOS_EXPECTATIVAS = {
    "is_duplicate",
    "duplicate_of",
    "expected_agent_strategy",
    "notes",
}
DSN_EVALUACION = "postgresql://eval:secreto@localhost:5433/incidentops_eval"


# ---------------------------------------------------------------------------
# Dobles en memoria
# ---------------------------------------------------------------------------


class RepositorioEnMemoria:
    """Doble de `IncidentRepositoryPort` para la siembra.

    `seed_eval_corpus` sólo da de alta: el resto del puerto existe para que el
    doble delate una lectura o una búsqueda que la siembra no debería hacer.
    """

    def __init__(self, eventos: List[tuple]) -> None:
        self.guardados: List[Incident] = []
        self._eventos = eventos

    def save_incident(self, incident: Incident) -> None:
        self.guardados.append(incident)
        self._eventos.append(("save", incident.incident_id))

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        raise AssertionError("La siembra no debe leer incidentes.")

    def find_open_duplicates(self, incident: Incident) -> List[Incident]:
        raise AssertionError("La siembra no debe buscar duplicados.")

    def list_active_incidents(
        self, component_filter: Optional[str]
    ) -> List[Incident]:
        raise AssertionError("La siembra no debe listar incidentes.")

    def check_health(self) -> bool:
        raise AssertionError("La siembra no debe comprobar la conexión.")


class AlmacenSemanticoEnMemoria:
    """Doble de `IncidentSemanticSearchPort` que sólo registra la indexación."""

    def __init__(self, eventos: List[tuple]) -> None:
        self.indexados: List[Dict[str, Any]] = []
        self._eventos = eventos

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: Any,
    ) -> None:
        self.indexados.append(
            {
                "incident_id": incident_id,
                "title": title,
                "raw_text": raw_text,
                "component": component,
                "status": status,
            }
        )
        self._eventos.append(("index", incident_id))

    def search_similar(self, *args: Any, **kwargs: Any) -> List[Any]:
        raise AssertionError("La siembra no debe recuperar incidentes similares.")


class AlmacenQueFalla(AlmacenSemanticoEnMemoria):
    """Índice que falla al indexar el tercer incidente del corpus."""

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: Any,
    ) -> None:
        if incident_id == "INC-1003":
            raise RuntimeError("proveedor de embeddings no disponible")
        super().index_incident(
            incident_id=incident_id,
            title=title,
            raw_text=raw_text,
            component=component,
            status=status,
        )


# ---------------------------------------------------------------------------
# 1. Corpus de siembra
# ---------------------------------------------------------------------------


def test_load_seed_corpus_carga_los_ocho_originales_y_excluye_los_duplicados() -> None:
    incidentes = load_seed_corpus()

    assert len(incidentes) == 8
    assert [incidente.incident_id for incidente in incidentes] == list(
        SEED_INCIDENT_IDS
    )
    identificadores = {incidente.incident_id for incidente in incidentes}
    assert identificadores.isdisjoint(EXCLUDED_INCIDENT_IDS)
    assert {"INC-1006", "INC-1008"}.isdisjoint(identificadores)

    assert {incidente.status for incidente in incidentes} == {"OPEN"}
    assert all(incidente.resolved_at is None for incidente in incidentes)
    assert all(incidente.created_at.tzinfo is None for incidente in incidentes)
    assert [incidente.created_at for incidente in incidentes] == sorted(
        incidente.created_at for incidente in incidentes
    )

    pagos = next(
        incidente for incidente in incidentes if incidente.incident_id == "INC-1001"
    )
    assert pagos.duplicate_group_key == PAYMENTS_DUPLICATE_GROUP_KEY
    assert pagos.duplicate_group_key == "payments-gateway:http-502-outage"
    assert (pagos.component, pagos.severity) == ("payments-gateway", "P0")
    assert [
        incidente.incident_id
        for incidente in incidentes
        if incidente.duplicate_group_key
    ] == ["INC-1001"]

    # Componente, severidad y equipo se derivan del `raw_text`, no del título.
    for incidente in incidentes:
        triaje = classify_impact(incidente.incident_id, incidente.raw_text or "")
        assert (
            incidente.component,
            incidente.severity,
            incidente.recommended_team,
        ) == (
            triaje.component,
            triaje.severity,
            triaje.recommended_team,
        )
        assert incidente.title and (incidente.raw_text or "").strip()
    assert len({incidente.title for incidente in incidentes}) == 8


# ---------------------------------------------------------------------------
# 2. Siembra sobre dobles
# ---------------------------------------------------------------------------


def test_seed_eval_corpus_guarda_e_indexa_los_ocho_incidentes() -> None:
    eventos: List[tuple] = []
    repositorio = RepositorioEnMemoria(eventos)
    almacen = AlmacenSemanticoEnMemoria(eventos)

    identificadores = seed_eval_corpus(repositorio, almacen)

    assert identificadores == list(SEED_INCIDENT_IDS)
    assert len(repositorio.guardados) == 8
    assert [incidente.incident_id for incidente in repositorio.guardados] == list(
        SEED_INCIDENT_IDS
    )
    assert len(almacen.indexados) == 8
    assert [documento["incident_id"] for documento in almacen.indexados] == list(
        SEED_INCIDENT_IDS
    )

    # Primero se persiste el corpus completo y después se indexa.
    assert eventos[:8] == [
        ("save", incident_id) for incident_id in SEED_INCIDENT_IDS
    ]
    assert eventos[8:] == [
        ("index", incident_id) for incident_id in SEED_INCIDENT_IDS
    ]
    # El índice recibe el reporte original y el estado persistido.
    assert almacen.indexados[0]["raw_text"].startswith("URGENTE:")
    assert {documento["status"] for documento in almacen.indexados} == {"OPEN"}


def test_seed_eval_corpus_persiste_el_corpus_antes_de_indexar() -> None:
    eventos: List[tuple] = []
    repositorio = RepositorioEnMemoria(eventos)
    almacen = AlmacenQueFalla(eventos)

    with pytest.raises(RuntimeError) as excinfo:
        seed_eval_corpus(repositorio, almacen)

    assert "INC-1003" in str(excinfo.value)
    assert len(repositorio.guardados) == 8
    assert [documento["incident_id"] for documento in almacen.indexados] == [
        "INC-1001",
        "INC-1002",
    ]


# ---------------------------------------------------------------------------
# 3. DSN de evaluación
# ---------------------------------------------------------------------------


def test_resolve_eval_database_url_acepta_la_base_de_evaluacion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVAL_DATABASE_URL", DSN_EVALUACION)
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql://incidentops:clave@localhost:5432/incidentops"
    )

    assert resolve_eval_database_url() == DSN_EVALUACION


@pytest.mark.parametrize(
    ("dsn_eval", "database_url", "fragmento"),
    [
        (
            "postgresql://eval:secreto@localhost:5433/incidentops",
            "sqlite:///:memory:",
            "terminado en '_eval'",
        ),
        ("", "sqlite:///:memory:", "no está definida"),
        ("   ", "sqlite:///:memory:", "no está definida"),
        ("sqlite:///:memory:", "sqlite:///:memory:", "esquema 'postgresql'"),
        (DSN_EVALUACION, DSN_EVALUACION, "misma base"),
    ],
)
def test_resolve_eval_database_url_rechaza_configuraciones_inseguras(
    monkeypatch: pytest.MonkeyPatch,
    dsn_eval: str,
    database_url: str,
    fragmento: str,
) -> None:
    monkeypatch.setenv("EVAL_DATABASE_URL", dsn_eval)
    monkeypatch.setenv("DATABASE_URL", database_url)

    with pytest.raises(ValueError, match=fragmento) as excinfo:
        resolve_eval_database_url()

    # El mensaje nunca cita credenciales.
    assert "secreto" not in str(excinfo.value)


def test_resolve_eval_database_url_exige_la_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EVAL_DATABASE_URL", raising=False)

    with pytest.raises(ValueError, match="no está definida"):
        resolve_eval_database_url()


# ---------------------------------------------------------------------------
# 4. Golden de duplicados
# ---------------------------------------------------------------------------


def _golden() -> List[Dict[str, Any]]:
    return json.loads(RUTA_GOLDEN.read_text(encoding="utf-8"))


def test_dedup_golden_tiene_ocho_casos_y_dos_por_categoria() -> None:
    casos = _golden()

    assert len(casos) == 8
    assert [caso["case_id"] for caso in casos] == [
        f"DEDUP-0{numero}" for numero in range(1, 9)
    ]
    assert Counter(caso["category"] for caso in casos) == Counter(
        CATEGORIAS_ESPERADAS
    )
    assert len({caso["inputs"]["incident_id"] for caso in casos}) == 8

    # `load_dedup_dataset` publica exactamente esas ocho filas al arnés.
    filas = load_dedup_dataset()
    assert len(filas) == 8
    assert all(set(fila) == {"inputs", "expectations"} for fila in filas)
    assert [fila["inputs"]["incident_id"] for fila in filas] == [
        caso["inputs"]["incident_id"] for caso in casos
    ]


def test_dedup_golden_respeta_el_esquema_exacto() -> None:
    for caso in _golden():
        assert set(caso) == CAMPOS_CASO
        assert set(caso["inputs"]) == CAMPOS_INPUTS
        assert set(caso["expectations"]) == CAMPOS_EXPECTATIVAS

        assert caso["case_id"] and caso["category"]
        entradas = caso["inputs"]
        assert entradas["incident_id"].startswith("INC-")
        assert entradas["title"].strip()
        assert entradas["raw_text"].strip()
        assert entradas["duplicate_group_key"] == ""

        esperado = caso["expectations"]
        assert isinstance(esperado["is_duplicate"], bool)
        assert isinstance(esperado["duplicate_of"], list)
        assert all(isinstance(valor, str) for valor in esperado["duplicate_of"])
        assert esperado["expected_agent_strategy"] in {
            ESTRATEGIA_SEMANTICA,
            ESTRATEGIA_CORTA,
        }
        assert esperado["notes"].strip()


def test_dedup_golden_es_coherente_entre_is_duplicate_y_duplicate_of() -> None:
    for caso in _golden():
        categoria = caso["category"]
        entradas = caso["inputs"]
        esperado = caso["expectations"]
        duplicados = esperado["duplicate_of"]

        assert bool(duplicados) is esperado["is_duplicate"]
        assert len(duplicados) == len(set(duplicados))
        assert entradas["incident_id"] not in duplicados

        if esperado["is_duplicate"]:
            # Sólo se duplica a un original del corpus sembrado.
            assert set(duplicados) <= set(SEED_INCIDENT_IDS)
            assert categoria in {"duplicado_lexico", "duplicado_parafraseado"}
            assert esperado["expected_agent_strategy"] == ESTRATEGIA_SEMANTICA
        else:
            assert duplicados == []
            assert categoria in {"falso_positivo", "unico"}
            if categoria == "unico":
                assert esperado["expected_agent_strategy"] == ESTRATEGIA_CORTA
            else:
                assert esperado["expected_agent_strategy"] == ESTRATEGIA_SEMANTICA


# ---------------------------------------------------------------------------
# 5. Scorers deterministas
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("salida", "esperado", "valor"),
    [
        (
            {"is_duplicate": True, "duplicate_of": ["INC-1001"]},
            {"is_duplicate": True, "duplicate_of": ["INC-1001"]},
            "yes",
        ),
        # El orden de `duplicate_of` no importa.
        (
            {"is_duplicate": True, "duplicate_of": ["INC-1003", "INC-1001"]},
            {"is_duplicate": True, "duplicate_of": ["INC-1001", "INC-1003"]},
            "yes",
        ),
        (
            {"is_duplicate": False, "duplicate_of": []},
            {"is_duplicate": False, "duplicate_of": []},
            "yes",
        ),
        (
            {"is_duplicate": False, "duplicate_of": []},
            {"is_duplicate": True, "duplicate_of": ["INC-1001"]},
            "no",
        ),
        (
            {"is_duplicate": True, "duplicate_of": []},
            {"is_duplicate": True, "duplicate_of": ["INC-1001"]},
            "no",
        ),
        (
            {"is_duplicate": True, "duplicate_of": ["INC-1001", "INC-1005"]},
            {"is_duplicate": True, "duplicate_of": ["INC-1001"]},
            "no",
        ),
    ],
)
def test_duplicate_decision_exact_publica_yes_o_no(
    salida: Dict[str, Any], esperado: Dict[str, Any], valor: str
) -> None:
    feedback = duplicate_decision_exact(outputs=salida, expectations=esperado)

    assert isinstance(feedback, Feedback)
    assert feedback.value == valor
    assert feedback.rationale


def test_duplicate_decision_exact_explica_los_ids_que_faltan_y_sobran() -> None:
    faltan = duplicate_decision_exact(
        outputs={"is_duplicate": True, "duplicate_of": []},
        expectations={"is_duplicate": True, "duplicate_of": ["INC-1003"]},
    )
    sobran = duplicate_decision_exact(
        outputs={"is_duplicate": True, "duplicate_of": ["INC-1001", "INC-1005"]},
        expectations={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
    )

    assert faltan.value == "no"
    assert "faltan [INC-1003]" in faltan.rationale
    assert sobran.value == "no"
    assert "sobran [INC-1005]" in sobran.rationale


@pytest.mark.parametrize(
    ("observada", "esperado", "valor"),
    [
        (ESTRATEGIA_SEMANTICA, {}, "yes"),
        (
            ESTRATEGIA_SEMANTICA,
            {"expected_agent_strategy": ESTRATEGIA_SEMANTICA},
            "yes",
        ),
        (ESTRATEGIA_CORTA, {"expected_agent_strategy": ESTRATEGIA_CORTA}, "yes"),
        (ESTRATEGIA_CORTA, {}, "no"),
        (ESTRATEGIA_SEMANTICA, {"expected_agent_strategy": ESTRATEGIA_CORTA}, "no"),
        (ESTRATEGIA_HEURISTICA, {}, "no"),
        (ESTRATEGIA_HEURISTICA, {"expected_agent_strategy": ESTRATEGIA_CORTA}, "no"),
        ("", {}, "no"),
    ],
)
def test_short_circuit_strategy_exige_la_via_semantica(
    observada: str, esperado: Dict[str, Any], valor: str
) -> None:
    feedback = short_circuit_strategy(
        outputs={"strategy": observada}, expectations=esperado
    )

    assert isinstance(feedback, Feedback)
    assert feedback.value == valor
    assert feedback.rationale


def test_short_circuit_strategy_rechaza_heuristic_fallback_con_diagnostico() -> None:
    feedback = short_circuit_strategy(
        outputs={"strategy": ESTRATEGIA_HEURISTICA},
        expectations={"expected_agent_strategy": ESTRATEGIA_SEMANTICA},
    )

    assert feedback.value == "no"
    assert ESTRATEGIA_HEURISTICA in feedback.rationale


# ---------------------------------------------------------------------------
# 6. Juez LLM del rationale
# ---------------------------------------------------------------------------


def test_resolve_judge_model_prioriza_el_argumento_y_respeta_el_prefijo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(JUDGE_MODEL_ENV_VAR, "gemini-2.0-flash")

    assert resolve_judge_model() == "gemini:/gemini-2.0-flash"
    assert resolve_judge_model("gemini-3.5-flash-lite") == "gemini:/gemini-3.5-flash-lite"
    assert (
        resolve_judge_model("gemini:/gemini-3.5-flash-lite")
        == "gemini:/gemini-3.5-flash-lite"
    )

    monkeypatch.delenv(JUDGE_MODEL_ENV_VAR, raising=False)
    assert resolve_judge_model() == f"gemini:/{DEFAULT_JUDGE_MODEL}"


def test_build_dedup_rationale_judge_construye_sin_red_ni_credenciales() -> None:
    assert os.getenv("GEMINI_API_KEY") is None

    juez = build_dedup_rationale_judge(judge_model="gemini-3.5-flash-lite")

    assert isinstance(juez, Judge)
    assert juez.model == "gemini:/gemini-3.5-flash-lite"
    assert juez.name == JUDGE_NAME
    # Sin `GEMINI_JUDGE_MODEL` en el entorno, el modelo es el de por defecto.
    assert build_dedup_rationale_judge().model == f"gemini:/{DEFAULT_JUDGE_MODEL}"
    assert juez.aggregations == ["mean"]


# ---------------------------------------------------------------------------
# 7. Informe Markdown
# ---------------------------------------------------------------------------


def test_render_experiment_markdown_formatea_la_comparativa_y_el_detalle() -> None:
    veredicto = duplicate_decision_exact(
        outputs={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
        expectations={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
    )
    runs = [
        {
            "run_name": RUN_BASELINE,
            "run_id": "run-baseline",
            "status": "FINISHED",
            "start_time": "2026-11-05T18:00:00",
            "metrics": {"duplicate_decision_exact/mean": 0.75},
        },
        {
            "run_name": RUN_AGENT,
            "run_id": "run-agent",
            "status": "FINISHED",
            "start_time": "2026-11-05T18:05:00",
            "metrics": {
                "duplicate_decision_exact/mean": 1.0,
                "short_circuit_strategy/mean": 0.875,
            },
        },
    ]
    casos = {
        "run-baseline": [
            {
                "request_id": "req-1",
                "trace_id": "traza-1",
                "trace_ids": ["traza-1"],
                "incident_id": "INC-1006",
                "title": "Pasarela de cobros caída",
                "inputs": {"incident_id": "INC-1006"},
                "outputs": {
                    "is_duplicate": True,
                    "duplicate_of": ["INC-1001"],
                    "strategy": ESTRATEGIA_HEURISTICA,
                    "rationale": "Mismo error 502 en la pasarela de cobros.",
                    "candidate_ids": ["INC-1001"],
                },
                "has_case_trace": True,
                "expectations": {
                    "is_duplicate": True,
                    "duplicate_of": ["INC-1001"],
                },
                "feedback": [
                    {
                        "name": "duplicate_decision_exact",
                        "value": veredicto.value,
                        "rationale": veredicto.rationale,
                        "error": None,
                    },
                    {
                        "name": "short_circuit_strategy",
                        "value": "no",
                        "rationale": "El detector degradó a heuristic_fallback.",
                        "error": None,
                    },
                ],
            }
        ]
    }

    markdown = render_experiment_markdown(EXPERIMENT_NAME, runs, casos)

    assert markdown.startswith(f"# Experimento `{EXPERIMENT_NAME}`")
    assert "| Corrida | run_id | Inicio | Estado |" in markdown
    assert (
        f"| `{RUN_BASELINE}` | `run-baseline` | 2026-11-05T18:00:00 | FINISHED |"
        in markdown
    )
    assert "| `duplicate_decision_exact/mean` | 0.750 | 1.000 |" in markdown
    assert "| `short_circuit_strategy/mean` | -- | 0.875 |" in markdown
    assert "#### `INC-1006` — Pasarela de cobros caída" in markdown
    assert (
        "- **Sistema**: `is_duplicate=true`; `duplicate_of=[INC-1001]`; "
        "estrategia `heuristic_fallback`; candidatos [INC-1001]"
    ) in markdown
    assert (
        "- **Rationale del sistema**: Mismo error 502 en la pasarela de cobros."
        in markdown
    )
    assert "- **Esperado**: `is_duplicate=true`; `duplicate_of=[INC-1001]`" in markdown
    assert (
        f"- `duplicate_decision_exact` = `{veredicto.value}` — "
        f"{veredicto.rationale}"
    ) in markdown
    assert (
        "- `short_circuit_strategy` = `no` — El detector degradó a "
        "heuristic_fallback."
    ) in markdown
    assert f"### `{RUN_AGENT}`" in markdown
    assert "_Sin trazas registradas para esta corrida._" in markdown
    assert not markdown.endswith("\n")


def test_render_experiment_markdown_avisa_cuando_no_hay_corridas() -> None:
    markdown = render_experiment_markdown(EXPERIMENT_NAME, [], {})

    assert markdown.startswith(f"# Experimento `{EXPERIMENT_NAME}`")
    assert markdown.endswith("_Sin corridas seleccionadas._")
