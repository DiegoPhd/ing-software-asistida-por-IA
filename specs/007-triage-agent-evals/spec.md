# Especificación: Evaluación del triaje agéntico (Feature 007)

**Feature**: `007-triage-agent-evals` · **Fecha**: 2026-12-07

**Estado**: implementada en `evals/` y `tests/`; no modifica `src/`.

## 1. Objetivo

Medir cuantitativamente `LangGraphTriageAgent` frente a
`RuleBasedTriageClassifier` sobre diez reportes representativos, con MLflow 3
local, para responder a una pregunta de ingeniería: ¿la vía agéntica mejora la
clasificación determinista sin romper el catálogo cerrado y sin justificar con
datos inventados?

## 2. Alcance

- El código nuevo vive en `evals/` y `tests/`; `src/` no se toca.
- No se añaden dependencias ni se modifican `pyproject.toml` o `uv.lock`.
- El corpus semilla y `prepare_eval_environment()` se reutilizan de la Práctica
  Guiada; la base es siempre `db-eval` (`EVAL_DATABASE_URL`).
- No se usa ningún modelo Gemini 2.5 en el arnés; el juez usa
  `gemini-3.5-flash-lite` por defecto.

## 3. Golden de triaje

`evals/datasets/triage_golden.json` contiene exactamente diez objetos con el
esquema:

```json
{
  "case_id": "TRIAGE-01",
  "category": "...",
  "inputs": {"incident_id": "TRIAGE-01", "raw_text": "..."},
  "expectations": {
    "severity": "P0",
    "recommended_team": "Backend-Core",
    "expected_agent_strategy": "langgraph_agent",
    "notes": "..."
  }
}
```

- `TRIAGE-01`, `02`, `03`, `04`, `05`, `06` y `07` reutilizan literalmente el
  `raw_text` de `INC-1001`, `1002`, `1003`, `1004`, `1005`, `1007` y `1010` de
  `data/sample_incidents.json`.
- `TRIAGE-08` y `TRIAGE-09` son paráfrasis de caída de cobros que la regla
  determinista no reconoce como P0.
- `TRIAGE-10` es el caso de borde de timeouts en el Ingress de Kubernetes.
- Los diez casos esperan `expected_agent_strategy="langgraph_agent"`.
- Las expectativas usan el catálogo real del repositorio. En particular,
  `reporting-api` pertenece a `otros`; por eso `TRIAGE-03` y `TRIAGE-04` usan
  `otros` y no el `Backend-Core` del PDF, para no contradecir
  `tests/domain/test_triage_rules.py`.

## 4. Métricas

| Scorer | Qué mide | Valores |
|--------|----------|---------|
| `severity_exact_match` | `severity` publicada frente a la del golden | `yes` / `no` |
| `team_exact_match` | `recommended_team` frente al del golden | `yes` / `no` |
| `domain_contract_and_strategy` | catálogo P0–P3, cinco equipos, estrategia esperada y ausencia de degradación | `yes` / `no` |
| `triage_rationale_quality` | anclaje de la justificación en el reporte y el contexto, sin alucinaciones | `yes` / `no` |

`triage_rationale_quality` es un juez LLM construido con
`generate_rationale_first=True`, modelo por defecto
`gemini-3.5-flash-lite` (configurable con `GEMINI_JUDGE_MODEL`) y
`aggregations=["mean"]` para que MLflow publique `triage_rationale_quality/mean`.

## 5. Corridas

`evals/run_triage_eval.py` siembra el corpus una sola vez y lanza dos corridas
en el experimento `incidentops-triage-evals`:

| Corrida | Clasificador | Estrategia real |
|---------|--------------|-----------------|
| `triage_rules_baseline` | `RuleBasedTriageClassifier` | `heuristic_fallback` |
| `triage_langgraph_agent` | `LangGraphTriageAgent` sobre pgvector | `langgraph_agent` o degradación |

`--skip-judge` mantiene los tres scorers deterministas y omite el juez. El
comando de informe es:

```text
uv run --env-file .env python -m evals.inspect_eval \
  --experiment incidentops-triage-evals --output evals/triage_report.md
```

`evals/triage_report.md` es un artefacto generado y está en `.gitignore`.

## 6. Escenarios BDD

### E-01 — El catálogo de evaluación cubre diez reportes, P0–P3 y los cinco equipos

**Dado** que el catálogo de evaluación de triaje del repositorio contiene diez
reportes representativos,
**Cuando** se inspeccionan sus identificadores, severidades y equipos esperados,
**Entonces** hay exactamente diez casos únicos, las severidades cubren `P0`,
`P1`, `P2` y `P3`, y los equipos cubren `Backend-Core`, `Security-IAM`,
`Data-DBA`, `Platform-SRE` y `otros`.

**Prueba**: `tests/test_week4_triage_evals.py::test_bdd_e01_el_golden_de_triaje_cubre_severidades_y_equipos`

### E-02 — Una severidad o un equipo distinto se puntúa como «no»

**Dado** un triaje publicado y su expectativa del golden,
**Cuando** se puntúan la severidad y el equipo por separado,
**Entonces** el campo coincidente vale `yes` y el discrepante vale `no`, con una
justificación legible en ambos casos.

**Prueba**: `tests/test_week4_triage_evals.py::test_bdd_e02_los_scorers_de_severidad_y_equipo_publican_yes_o_no`

### E-03 — El catálogo y la estrategia rechazan valores inválidos y la degradación

**Dado** un triaje con severidad, equipo y estrategia publicados,
**Cuando** se audita contra el catálogo cerrado y la estrategia esperada,
**Entonces** una severidad fuera de `P0`–`P3`, un equipo fuera de los cinco del
catálogo, una estrategia distinta o una degradación a `heuristic_fallback` valen
`no`, incluso si la expectativa también pidiera la degradación.

**Prueba**: `tests/test_week4_triage_evals.py::test_bdd_e03_el_contrato_y_la_estrategia_rechazan_valores_invalidos`

### E-04 — El juez de la justificación se construye sin red con el modelo configurado

**Dado** un entorno sin credencial del proveedor,
**Cuando** se construye el juez de calidad de la justificación,
**Entonces** el juez existe sin abrir red, usa `gemini:/gemini-3.5-flash-lite`,
agrega la media con `["mean"]`, genera el rationale antes del veredicto y su
plantilla sólo referencia `inputs`, `outputs` y `expectations`.

**Prueba**: `tests/test_week4_triage_evals.py::test_bdd_e04_el_juez_de_justificacion_se_construye_offline`

### E-05 — Las dos corridas se registran en el experimento de triaje sobre `db-eval`

**Dado** la base de evaluación desechable y un servidor de tracking disponible,
**Cuando** se ejecuta el arnés de triaje,
**Entonces** quedan dos corridas nombradas `triage_rules_baseline` y
`triage_langgraph_agent` en `incidentops-triage-evals`, ambas sobre PostgreSQL,
con diez casos, el juez registrado y los parámetros de recuperación del agente;
la corrida base publica `heuristic_fallback` y no cumple el contrato por diseño,
y ninguna escritura toca `src/`.

**Prueba**: `tests/test_week4_triage_evals.py::test_bdd_e05_las_dos_corridas_de_triaje_se_registran_sobre_db_eval`

## 7. Trazabilidad

| Escenario | Comportamiento | Prueba |
|-----------|----------------|--------|
| E-01 | Golden de diez casos con P0–P3 y los cinco equipos | `test_bdd_e01_el_golden_de_triaje_cubre_severidades_y_equipos` |
| E-02 | Coincidencia y discrepancia de severidad y equipo | `test_bdd_e02_los_scorers_de_severidad_y_equipo_publican_yes_o_no` |
| E-03 | Rechazo de literales inválidos y de `heuristic_fallback` | `test_bdd_e03_el_contrato_y_la_estrategia_rechazan_valores_invalidos` |
| E-04 | Juez construido offline con modelo y política fijados | `test_bdd_e04_el_juez_de_justificacion_se_construye_offline` |
| E-05 | Dos corridas en `incidentops-triage-evals` sobre `db-eval` | `test_bdd_e05_las_dos_corridas_de_triaje_se_registran_sobre_db_eval` |

## 8. Verificación

```text
uv run pytest -q tests/test_week4_triage_evals.py
uv run ruff check src/ evals/ tests/
```
