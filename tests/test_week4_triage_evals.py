"""Pruebas de la Semana 4: arnés de evaluación del triaje, 100 % offline.

Cubren el golden, los tres scorers deterministas, el juez LLM y el informe del
experimento de triaje sin Gemini, sin Docker, sin PostgreSQL y sin servidor de
MLflow. El juez se construye en proceso (no hace red) y `main()` se ejercita con
un MLflow falso para comprobar los nombres de las corridas y los parámetros
registrados.

La fixture autouse de `tests/conftest.py` elimina `GEMINI_API_KEY`,
`GEMINI_JUDGE_MODEL`, `EVAL_DATABASE_URL` y `MLFLOW_TRACKING_URI`; cada prueba
vuelve a fijar sólo los valores que necesita con `monkeypatch`.
"""

import json
import os
from pathlib import Path
from typing import Any, Dict, List, get_args

import pytest
from mlflow.entities import Feedback
from mlflow.genai.judges.base import Judge

from evals import run_triage_eval
from evals.inspect_eval import _caso_desde_grupo, render_experiment_markdown
from evals.run_triage_eval import (
    DATASET_LABEL,
    EXPERIMENT_NAME,
    RUN_AGENT,
    RUN_BASELINE,
    TRIAGE_DATASET_PATH,
    _usar_clasificador,
    _construir_scorers,
    load_triage_dataset,
    main,
    predict_fn,
)
from evals.scorers.triage_scorers import (
    DEFAULT_JUDGE_MODEL,
    JUDGE_NAME,
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from evals.seed_corpus import SEED_INCIDENT_IDS
from src.adapters.outbound.langgraph_triage_agent import RuleBasedTriageClassifier
from src.domain.severity import SeverityLevel, Team

RAIZ = Path(__file__).resolve().parent.parent
RUTA_MUESTRA = RAIZ / "data" / "sample_incidents.json"
DSN_EVALUACION = "postgresql://eval:secreto@localhost:5433/incidentops_eval"

CAMPOS_CASO = {"case_id", "category", "inputs", "expectations"}
CAMPOS_INPUTS = {"incident_id", "raw_text"}
CAMPOS_EXPECTATIVAS = {
    "severity",
    "recommended_team",
    "expected_agent_strategy",
    "notes",
}

# Casos cuyo `raw_text` es literal del corpus de muestra, por reporte original.
REPORTES_LITERALES = {
    "TRIAGE-01": "INC-1001",
    "TRIAGE-02": "INC-1002",
    "TRIAGE-03": "INC-1003",
    "TRIAGE-04": "INC-1004",
    "TRIAGE-05": "INC-1005",
    "TRIAGE-06": "INC-1007",
    "TRIAGE-07": "INC-1010",
}


def _golden() -> List[Dict[str, Any]]:
    return json.loads(TRIAGE_DATASET_PATH.read_text(encoding="utf-8"))


def _reportes_de_muestra() -> Dict[str, str]:
    crudo = json.loads(RUTA_MUESTRA.read_text(encoding="utf-8"))
    return {reporte["id"]: reporte["raw_text"] for reporte in crudo}


class _RunFalso:
    """Context manager mínimo que imita `mlflow.start_run`."""

    def __enter__(self) -> "_RunFalso":
        return self

    def __exit__(self, *_excepcion: Any) -> bool:
        return False


class _AlmacenSemanticoFalso:
    """Doble del índice semántico que sólo registra el DSN recibido."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn


class _InfoTrazaFalsa:
    """Metadatos mínimos de una traza de MLflow."""

    def __init__(self) -> None:
        self.trace_id = "traza-falsa"
        self.request_time = 1
        self.tags = {"mlflow.eval.requestId": "req-falso"}


class _DatosTrazaFalsos:
    """Datos mínimos de una traza: petición y respuesta."""

    def __init__(self, request: Any) -> None:
        self.request = request
        self.response = {}


class _TrazaFalsa:
    """Traza mínima del agente para probar la recuperación del caso."""

    def __init__(self, request: Any) -> None:
        self.data = _DatosTrazaFalsos(request)
        self.info = _InfoTrazaFalsa()

    def search_assessments(self, type: str = "") -> List[Any]:
        return []


def _instalar_mlflow_falso(
    monkeypatch: pytest.MonkeyPatch, captura: Dict[str, Any]
) -> None:
    """Sustituye el servidor de tracking por un doble que registra las corridas."""
    monkeypatch.setattr(
        run_triage_eval.mlflow,
        "set_tracking_uri",
        lambda uri: captura.__setitem__("tracking", uri),
    )
    monkeypatch.setattr(
        run_triage_eval.mlflow,
        "set_experiment",
        lambda nombre: captura.__setitem__("experiment", nombre),
    )

    corrida_actual: Dict[str, str] = {}

    def _start_run(run_name: str) -> _RunFalso:
        corrida_actual["name"] = run_name
        captura["runs"].append(run_name)
        return _RunFalso()

    def _log_params(params: Dict[str, Any]) -> None:
        captura["params"].append({"run": corrida_actual["name"], **dict(params)})

    def _evaluate(*, data: Any, scorers: Any, predict_fn: Any) -> Any:
        captura["data_cases"].append(len(data))
        captura["scorers"].append(
            [getattr(scorer, "name", type(scorer).__name__) for scorer in scorers]
        )
        return type(
            "_Resultado",
            (),
            {"metrics": {"severity_exact_match/mean": 0.5}},
        )()

    monkeypatch.setattr(run_triage_eval.mlflow, "start_run", _start_run)
    monkeypatch.setattr(run_triage_eval.mlflow, "log_params", _log_params)
    monkeypatch.setattr(run_triage_eval.mlflow.genai, "evaluate", _evaluate)


# ---------------------------------------------------------------------------
# Escenarios BDD (specs/007-triage-agent-evals/spec.md)
# ---------------------------------------------------------------------------


def test_bdd_e01_el_golden_de_triaje_cubre_severidades_y_equipos() -> None:
    """E-01: el golden de triaje contiene diez casos con los cinco equipos y P0–P3."""
    # Dado el catálogo de evaluación de triaje del repositorio
    casos = _golden()

    # Cuando se inspeccionan sus diez reportes y se cargan como filas evaluables
    assert len(casos) == 10, "E-01"
    assert [caso["case_id"] for caso in casos] == [
        f"TRIAGE-{numero:02d}" for numero in range(1, 11)
    ], "E-01"
    assert len({caso["inputs"]["incident_id"] for caso in casos}) == 10, "E-01"

    filas = load_triage_dataset()
    assert len(filas) == 10, "E-01"
    assert all(set(fila) == {"inputs", "expectations"} for fila in filas), "E-01"

    # Entonces cubre P0–P3 y el catálogo real de cinco equipos
    assert {caso["expectations"]["severity"] for caso in casos} == set(
        get_args(SeverityLevel)
    ), "E-01"
    assert {caso["expectations"]["recommended_team"] for caso in casos} == set(
        get_args(Team)
    ), "E-01"
    assert {
        caso["expectations"]["expected_agent_strategy"] for caso in casos
    } == {"langgraph_agent"}, "E-01"

    for caso in casos:
        assert set(caso) == CAMPOS_CASO, "E-01"
        assert set(caso["inputs"]) == CAMPOS_INPUTS, "E-01"
        assert set(caso["expectations"]) == CAMPOS_EXPECTATIVAS, "E-01"
        assert caso["inputs"]["incident_id"] == caso["case_id"], "E-01"
        assert caso["inputs"]["raw_text"].strip(), "E-01"
        assert caso["category"].strip() and caso["expectations"]["notes"].strip(), "E-01"

    # Los siete primeros reportes son literales del corpus de muestra.
    muestra = _reportes_de_muestra()
    por_caso = {caso["case_id"]: caso for caso in casos}
    for case_id, original in REPORTES_LITERALES.items():
        assert por_caso[case_id]["inputs"]["raw_text"] == muestra[original], "E-01"

    # Y la línea base determinista no alcanza todas las expectativas (08, 09, 10).
    for case_id in ("TRIAGE-08", "TRIAGE-09", "TRIAGE-10"):
        assert por_caso[case_id]["inputs"]["raw_text"] not in muestra.values(), "E-01"


@pytest.mark.parametrize(
    ("salida", "esperado", "severidad", "equipo"),
    [
        (
            {"severity": "P0", "recommended_team": "Backend-Core"},
            {"severity": "P0", "recommended_team": "Backend-Core"},
            "yes",
            "yes",
        ),
        (
            {"severity": "P1", "recommended_team": "Data-DBA"},
            {"severity": "P1", "recommended_team": "Data-DBA"},
            "yes",
            "yes",
        ),
        (
            {"severity": "P3", "recommended_team": "otros"},
            {"severity": "P2", "recommended_team": "otros"},
            "no",
            "yes",
        ),
        (
            {"severity": "P0", "recommended_team": "otros"},
            {"severity": "P0", "recommended_team": "Backend-Core"},
            "yes",
            "no",
        ),
    ],
)
def test_bdd_e02_los_scorers_de_severidad_y_equipo_publican_yes_o_no(
    salida: Dict[str, Any],
    esperado: Dict[str, Any],
    severidad: str,
    equipo: str,
) -> None:
    """E-02: severidad y equipo coincidentes valen «sí» y las discrepancias «no»."""
    # Dado un triaje publicado y su expectativa del golden
    # Cuando se puntúan la severidad y el equipo por separado
    feedback_severidad = severity_exact_match(outputs=salida, expectations=esperado)
    feedback_equipo = team_exact_match(outputs=salida, expectations=esperado)

    # Entonces cada scorer responde sólo por su campo, con rationale
    assert isinstance(feedback_severidad, Feedback), "E-02"
    assert isinstance(feedback_equipo, Feedback), "E-02"
    assert feedback_severidad.value == severidad, "E-02"
    assert feedback_equipo.value == equipo, "E-02"
    assert feedback_severidad.rationale and feedback_equipo.rationale, "E-02"


@pytest.mark.parametrize(
    ("salida", "esperado", "valor", "fragmento"),
    [
        (
            {
                "severity": "P0",
                "recommended_team": "Backend-Core",
                "strategy": "langgraph_agent",
            },
            {"expected_agent_strategy": "langgraph_agent"},
            "yes",
            "",
        ),
        (
            {
                "severity": "P4",
                "recommended_team": "Backend-Core",
                "strategy": "langgraph_agent",
            },
            {"expected_agent_strategy": "langgraph_agent"},
            "no",
            "severidad",
        ),
        (
            {
                "severity": "P0",
                "recommended_team": "Backend",
                "strategy": "langgraph_agent",
            },
            {"expected_agent_strategy": "langgraph_agent"},
            "no",
            "equipo",
        ),
        (
            {
                "severity": "P0",
                "recommended_team": "Backend-Core",
                "strategy": "heuristic_fallback",
            },
            {"expected_agent_strategy": "langgraph_agent"},
            "no",
            "heuristic_fallback",
        ),
        (
            {
                "severity": "P0",
                "recommended_team": "Backend-Core",
                "strategy": "heuristic_fallback",
            },
            {"expected_agent_strategy": "heuristic_fallback"},
            "no",
            "heuristic_fallback",
        ),
        (
            {
                "severity": "P0",
                "recommended_team": "Backend-Core",
                "strategy": "semantic_verified",
            },
            {"expected_agent_strategy": "langgraph_agent"},
            "no",
            "estrategia",
        ),
    ],
)
def test_bdd_e03_el_contrato_y_la_estrategia_rechazan_valores_invalidos(
    salida: Dict[str, Any],
    esperado: Dict[str, Any],
    valor: str,
    fragmento: str,
) -> None:
    """E-03: el catálogo y la estrategia agéntica rechazan valores inválidos y la degradación."""
    # Dado un triaje con severidad, equipo y estrategia publicados
    # Cuando se audita contra el catálogo cerrado y la expectativa
    feedback = domain_contract_and_strategy(outputs=salida, expectations=esperado)

    # Entonces sólo el contrato completo con la vía agéntica obtiene «sí»
    assert isinstance(feedback, Feedback), "E-03"
    assert feedback.value == valor, "E-03"
    assert feedback.rationale, "E-03"
    if fragmento:
        assert fragmento in feedback.rationale, "E-03"


def test_bdd_e04_el_juez_de_justificacion_se_construye_offline() -> None:
    """E-04: el juez de calidad se construye sin red con el modelo y la política fijados."""
    # Dado un entorno sin credencial del proveedor
    assert os.getenv("GEMINI_API_KEY") is None, "E-04"

    # Cuando se construye el juez de la justificación de triaje
    juez = build_triage_rationale_judge()

    # Entonces usa el modelo por defecto, agrega la media y genera rationale primero
    assert isinstance(juez, Judge), "E-04"
    assert juez.name == JUDGE_NAME, "E-04"
    assert juez.model == "gemini:/gemini-3.5-flash-lite", "E-04"
    assert juez.model == f"gemini:/{DEFAULT_JUDGE_MODEL}", "E-04"
    assert juez.aggregations == ["mean"], "E-04"

    datos = juez.model_dump()["instructions_judge_pydantic_data"]
    assert datos["generate_rationale_first"] is True, "E-04"
    for fuente in ("{{ inputs }}", "{{ outputs }}", "{{ expectations }}"):
        assert fuente in datos["instructions"], "E-04"


def test_bdd_e05_las_dos_corridas_de_triaje_se_registran_sobre_db_eval(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """E-05: las corridas baseline y agente viven en el experimento de triaje sobre `db-eval`."""
    # Dado un MLflow falso, una credencial simulada y la base `_eval`
    captura: Dict[str, Any] = {
        "runs": [],
        "params": [],
        "data_cases": [],
        "scorers": [],
    }
    _instalar_mlflow_falso(monkeypatch, captura)
    monkeypatch.setenv("GEMINI_API_KEY", "clave-falsa")
    monkeypatch.setenv("EVAL_DATABASE_URL", DSN_EVALUACION)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")

    from src.adapters.outbound import pgvector_semantic_store

    monkeypatch.setattr(
        pgvector_semantic_store,
        "PgVectorIncidentSemanticStore",
        _AlmacenSemanticoFalso,
    )

    preparaciones: List[str] = []
    monkeypatch.setattr(
        run_triage_eval,
        "prepare_eval_environment",
        lambda: preparaciones.append("preparado") or list(SEED_INCIDENT_IDS),
    )
    antes = {ruta: ruta.read_bytes() for ruta in (RAIZ / "src").rglob("*.py")}

    # Cuando se ejecuta el arnés completo de triaje
    codigo = main([])
    capsys.readouterr()

    # Entonces registra las dos corridas sobre el experimento y la base de evaluación
    assert codigo == 0, "E-05"
    assert captura["experiment"] == EXPERIMENT_NAME, "E-05"
    assert captura["experiment"] == "incidentops-triage-evals", "E-05"
    assert captura["runs"] == [RUN_BASELINE, RUN_AGENT], "E-05"
    assert captura["runs"] == ["triage_rules_baseline", "triage_langgraph_agent"], "E-05"
    assert len(preparaciones) == 1, "E-05"
    assert captura["data_cases"] == [10, 10], "E-05"
    assert all(nombres for nombres in captura["scorers"]), "E-05"
    assert JUDGE_NAME in captura["scorers"][0], "E-05"

    parametros = {item["run"]: item for item in captura["params"]}
    for nombre in (RUN_BASELINE, RUN_AGENT):
        assert parametros[nombre]["dataset"] == DATASET_LABEL, "E-05"
        assert parametros[nombre]["dataset_cases"] == 10, "E-05"
        assert parametros[nombre]["engine"] == "postgresql", "E-05"
        assert (
            parametros[nombre]["judge"] == "gemini:/gemini-3.5-flash-lite"
        ), "E-05"
    assert (
        parametros[RUN_BASELINE]["classifier"] == "RuleBasedTriageClassifier"
    ), "E-05"
    assert parametros[RUN_AGENT]["classifier"] == "LangGraphTriageAgent", "E-05"
    assert parametros[RUN_AGENT]["candidate_limit"] == 3, "E-05"
    assert parametros[RUN_AGENT]["min_similarity"] == 0.45, "E-05"

    # La corrida base publica heuristic_fallback y por diseño no cumple E-03.
    _usar_clasificador(RuleBasedTriageClassifier())
    salida_base = predict_fn(
        "TRIAGE-08",
        "no podemos cobrar a nadie: el checkout se queda cargando y ningún "
        "cliente completa su compra",
    )
    assert salida_base["strategy"] == "heuristic_fallback", "E-05"
    assert (
        domain_contract_and_strategy(
            outputs=salida_base,
            expectations={"expected_agent_strategy": "langgraph_agent"},
        ).value
        == "no"
    ), "E-05"

    # Y el arnés no escribe una sola línea de `src/`.
    despues = {ruta: ruta.read_bytes() for ruta in (RAIZ / "src").rglob("*.py")}
    assert despues == antes, "E-05"


# ---------------------------------------------------------------------------
# Scorers activos con y sin juez
# ---------------------------------------------------------------------------


def test_construir_scorers_omite_solo_el_juez_con_skip_judge() -> None:
    deterministas = _construir_scorers(True)
    completos = _construir_scorers(False)

    assert [scorer.name for scorer in deterministas] == [
        "severity_exact_match",
        "team_exact_match",
        "domain_contract_and_strategy",
    ]
    assert [scorer.name for scorer in completos] == [
        "severity_exact_match",
        "team_exact_match",
        "domain_contract_and_strategy",
        JUDGE_NAME,
    ]


# ---------------------------------------------------------------------------
# Informe Markdown del experimento de triaje
# ---------------------------------------------------------------------------


def test_render_experiment_markdown_muestra_los_campos_de_triaje() -> None:
    feedback_severidad = severity_exact_match(
        outputs={"severity": "P2"}, expectations={"severity": "P0"}
    )
    runs = [
        {
            "run_name": RUN_BASELINE,
            "run_id": "run-rules",
            "status": "FINISHED",
            "start_time": "2026-11-05T18:00:00",
            "metrics": {"severity_exact_match/mean": 0.5},
        },
        {
            "run_name": RUN_AGENT,
            "run_id": "run-agent",
            "status": "FINISHED",
            "start_time": "2026-11-05T18:05:00",
            "metrics": {
                "severity_exact_match/mean": 1.0,
                "team_exact_match/mean": 0.9,
            },
        },
    ]
    casos = {
        "run-rules": [
            {
                "request_id": "req-1",
                "trace_id": "traza-1",
                "trace_ids": ["traza-1"],
                "incident_id": "TRIAGE-08",
                "title": "",
                "inputs": {"incident_id": "TRIAGE-08"},
                "outputs": {
                    "severity": "P2",
                    "recommended_team": "Backend-Core",
                    "component": "payments-gateway",
                    "strategy": "heuristic_fallback",
                    "rationale": "La regla detecta el cobro pero no la caída total.",
                    "similar_incident_ids": [],
                },
                "has_case_trace": True,
                "expectations": {
                    "severity": "P0",
                    "recommended_team": "Backend-Core",
                    "expected_agent_strategy": "langgraph_agent",
                    "notes": "Paráfrasis de E-01.",
                },
                "feedback": [
                    {
                        "name": "severity_exact_match",
                        "value": feedback_severidad.value,
                        "rationale": feedback_severidad.rationale,
                        "error": None,
                    },
                ],
            }
        ]
    }

    markdown = render_experiment_markdown(EXPERIMENT_NAME, runs, casos)

    assert markdown.startswith(f"# Experimento `{EXPERIMENT_NAME}`")
    assert "| `severity_exact_match/mean` | 0.500 | 1.000 |" in markdown
    assert "| `team_exact_match/mean` | -- | 0.900 |" in markdown
    assert "#### `TRIAGE-08`" in markdown
    assert (
        "- **Sistema**: `severity=P2`; `recommended_team=Backend-Core`; "
        "`component=payments-gateway`; estrategia `heuristic_fallback`; "
        "similares []"
    ) in markdown
    assert (
        "- **Rationale del sistema**: La regla detecta el cobro pero no la caída total."
        in markdown
    )
    assert (
        "- **Esperado**: `severity=P0`; `recommended_team=Backend-Core`; "
        "estrategia esperada `langgraph_agent`"
    ) in markdown
    assert "- **Expectativa `notes`**: Paráfrasis de E-01." in markdown
    assert (
        "- `severity_exact_match` = `no` — "
        "Severidad esperada P0 y observada P2."
    ) in markdown
    assert f"### `{RUN_AGENT}`" in markdown
    assert "_Sin trazas registradas para esta corrida._" in markdown
    assert not markdown.endswith("\n")


def test_el_fallback_de_triaje_recupera_el_caso_del_bloque_de_reporte() -> None:
    """Sin traza `predict_fn`, el caso se reconoce por el reporte y no por un similar."""
    textos = {caso["case_id"]: caso["inputs"]["raw_text"] for caso in _golden()}
    prompt = (
        "Eres un analista de guardia de incidentes de producción.\n\n"
        "<<<REPORTE>>>\n"
        + textos["TRIAGE-09"]
        + "\n<<<FIN>>>\n\n"
        "Incidentes registrados parecidos (contexto de sólo lectura):\n"
        "- incident_id: INC-1001\n  title: Gateway de pagos devuelve HTTP 502\n"
    )
    traza = _TrazaFalsa(
        {"contents": [{"parts": [{"text": prompt}]}]}
    )

    caso = _caso_desde_grupo("req-falso", [traza])

    assert caso["has_case_trace"] is False
    assert caso["incident_id"] == "TRIAGE-09"

