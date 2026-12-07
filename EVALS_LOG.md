# Registro de evaluación · Semana 4

Documento de evidencia del arnés de evaluación de agentes. No es una fuente de
verdad del negocio ni forma parte del producto: recoge qué se ejecutó, con qué
golden y qué calibración humana acompaña a los veredictos del juez.

## H007 · Evaluación comparativa del detector de duplicados (2026-12-07)

| Aspecto | Valor |
|---|---|
| Experimento | `incidentops-dedup-evals` |
| Golden | `evals/datasets/dedup_golden.json` (8 casos: 4 duplicados y 4 no duplicados) |
| Modelo del juez | `gemini:/gemini-3.5-flash-lite` |
| Entorno | `db-eval` (`pgvector/pgvector:pg16`, `:5433`, base `incidentops_eval`) y MLflow `v3.18.0` (`:5000`) |
| Corridas | `dedup_heuristic_baseline` (`HeuristicDuplicateDetector`) y `dedup_langgraph_agent` (`LangGraphDuplicateDetector` sobre `PgVectorIncidentSemanticStore`) |
| Parámetros de recuperación | `candidate_limit=3`, `min_similarity=0.45`; sólo en la corrida agéntica |

### Métricas de la última ejecución

| Métrica | `dedup_heuristic_baseline` | `dedup_langgraph_agent` |
|---|---:|---:|
| `duplicate_decision_exact/mean` | 0.500 | 1.000 |
| `short_circuit_strategy/mean` | 0.000 | 0.750 |
| `dedup_rationale_groundedness/mean` | 0.500 | 1.000 |

- La línea base acierta los cuatro casos no duplicados y falla los cuatro
  duplicados: la regla estructural de H003 no supera el umbral léxico y su
  estrategia siempre es `heuristic_fallback`.
- La corrida agéntica acierta los ocho veredictos. El `0.750` de estrategia se
  debe a `INC-4102` e `INC-4103`: el golden esperaba `semantic_short_circuit` y
  el detector recuperó candidatos y verificó con `semantic_verified`, sin cambiar
  el veredicto de no duplicado.
- Run ids de referencia: `c7b329c7acd2448fb450c40e70560f86` (base) y
  `e8269a03529e4397980935080d7cff8e` (agente).
- No quedó ninguna métrica pendiente: el juez 3.5 publicó
  `dedup_rationale_groundedness/mean` en ambas corridas.

### Muestra revisada y acuerdo con el juez

Se revisaron los dieciséis veredictos de `dedup_rationale_groundedness` (ocho por
corrida) contra la evidencia del golden y las notas de la expectativa:

| Caso | Base | Agente | Revisión |
|---|---|---|---|
| `INC-1006` | no | yes | Coincide: la base contradice la verdad esperada; el agente ancla la pasarela y el HTTP 502. |
| `INC-1008` | no | yes | Coincide: la base no reconoce la causa raíz compartida; el agente cita la lentitud y los 10 000 registros. |
| `INC-3101` | no | yes | Coincide: la base no marca el duplicado; el agente lo enlaza con `INC-1001`. |
| `INC-3202` | no | yes | Coincide: la base no marca la paráfrasis; el agente la enlaza con `INC-1001`. |
| `INC-3203` | yes | yes | Coincide: ambos justifican el no duplicado pese al vocabulario de pagos. |
| `INC-4101` | yes | yes | Coincide: ambos rechazan el falso positivo técnico de PostgreSQL. |
| `INC-4102` | yes | yes | Coincide: ambos justifican el no duplicado de los webhooks. |
| `INC-4103` | yes | yes | Coincide: ambos justifican el no duplicado de los cronjobs. |

- **Acuerdo simple**: 16/16 = **1.000**.
- **Kappa de Cohen** (16 veredictos, 12 `yes` y 4 `no`): **1.000**. Con
  `po = 1.0` y `pe = 0.625` (0.75² + 0.25²), `κ = (po − pe) / (1 − pe) = 1.0`.
- La muestra es pequeña y la línea base está diseñada para fallar los
  duplicados parafraseados; un Kappa perfecto aquí no demuestra discriminación
  fuera de este golden.

### Limitaciones registradas

1. **Revisión no independiente**: la calibración la realizó el asistente de IA que
   ejecutó el arnés, no una persona distinta del autor del cambio.
2. **Auto-preferencia del juez**: el juez comparte familia y modelo con el
   agente; la rúbrica exige anclaje en la evidencia y nunca sustituye a los dos
   scorers deterministas.
3. **Trazas del agente**: MLflow 3.18 no persiste la traza de `predict_fn` en la
   corrida agéntica; el informe recupera el caso del prompt del detector y la
   tabla de métricas no depende de esa traza.
4. **Nota de entorno**: si el proceso hereda `GEMINI_JUDGE_MODEL=gemini-2.5-flash`,
   `python-dotenv` no sobrescribe esa variable y el juez falla con el modelo
   retirado. Las corridas registradas aquí se ejecutaron con
   `GEMINI_JUDGE_MODEL=gemini-3.5-flash-lite` exportado en el proceso.

### Reproducción

```powershell
docker compose --profile eval up -d db-eval mlflow
uv run --env-file .env python -m evals.seed_corpus
$env:GEMINI_JUDGE_MODEL = "gemini-3.5-flash-lite"
uv run --env-file .env python -m evals.run_dedup_eval
uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-dedup-evals --output evals/dedup_report.md
```

## H007 · Evaluación comparativa del triaje agéntico (2026-12-07)

| Aspecto | Valor |
|---|---|
| Experimento | `incidentops-triage-evals` |
| Golden | `evals/datasets/triage_golden.json` (10 casos `TRIAGE-01`…`TRIAGE-10`) |
| Modelo del juez | `gemini:/gemini-3.5-flash-lite` |
| Entorno | `db-eval` (`pgvector/pgvector:pg16`, `:5433`, base `incidentops_eval`) y MLflow `v3.18.0` (`:5000`) |
| Corridas | `triage_rules_baseline` (`RuleBasedTriageClassifier`) y `triage_langgraph_agent` (`LangGraphTriageAgent` sobre `PgVectorIncidentSemanticStore`) |
| Parámetros de recuperación | `candidate_limit=3`, `min_similarity=0.45`; sólo en la corrida agéntica |

### Métricas de la última ejecución

| Métrica | `triage_rules_baseline` | `triage_langgraph_agent` |
|---|---:|---:|
| `severity_exact_match/mean` | 0.800 | 1.000 |
| `team_exact_match/mean` | 0.800 | 1.000 |
| `domain_contract_and_strategy/mean` | 0.000 | 1.000 |
| `triage_rationale_quality/mean` | 0.000 | 1.000 |

- La línea base publica siempre `heuristic_fallback`: el `0.000` del scorer de
  contrato es por diseño, no un defecto de la corrida.
- La corrida agéntica no degradó a la reserva determinista en ninguno de los
  diez casos.
- Run ids de referencia: `bc9ed0c630e04ceb92b8481fb7c98b33` (base) y
  `497683d20d2e4fce93b1d70aa888d31d` (agente).

### Muestra revisada y acuerdo con el juez

Se revisaron los veinte veredictos de `triage_rationale_quality` (diez por
corrida) contra la evidencia del golden y las notas de la expectativa:

| Caso | Base | Agente | Revisión |
|---|---|---|---|
| `TRIAGE-01` | no | yes | Coincide: la base es genérica; la justificación agéntica cita el HTTP 502 y la caída de cobros. |
| `TRIAGE-02` | no | yes | Coincide: la base repite campos; el agente explica la cuenta bloqueada y el impacto moderado. |
| `TRIAGE-03` | no | yes | Coincide: el agente ancla la lentitud y las 10 000 órdenes. |
| `TRIAGE-04` | no | yes | Coincide: petición cosmética correctamente justificada por el agente. |
| `TRIAGE-05` | no | yes | Coincide: el agente cita el 94 % de conexiones y los timeouts. |
| `TRIAGE-06` | no | yes | Coincide: el agente ancla el `company_id` y la exposición multi-tenant. |
| `TRIAGE-07` | no | yes | Coincide: el agente usa el vencimiento a 14 días sin inventar hechos. |
| `TRIAGE-08` | no | yes | Coincide: el agente reconoce la indisponibilidad total del checkout. |
| `TRIAGE-09` | no | yes | Coincide: el agente explica la reincidencia del cobro sin tratarla como causa confirmada. |
| `TRIAGE-10` | no | yes | Coincide: el agente ancla los timeouts del Ingress y la severidad P1. |

- **Acuerdo simple**: 20/20 = **1.000**.
- **Kappa de Cohen** (20 veredictos, dos clases balanceadas): **1.000**. Con
  `po = 1.0` y `pe = 0.5`, `κ = (po − pe) / (1 − pe) = 1.0`.
- La muestra es pequeña y está construida para separar una línea base genérica
  de un agente anclado; un Kappa perfecto aquí no demuestra discriminación
  fuera de este golden.

### Limitaciones registradas

1. **Revisión no independiente**: la calibración de esta entrada la realizó el
   asistente de IA que ejecutó el arnés, no una persona distinta del autor del
   cambio. Antes de presentar el experimento como evidencia de calidad externa,
   una persona debe repetir la revisión y firmar el acuerdo.
2. **Auto-preferencia del juez**: el juez comparte familia y modelo con el
   agente. Se mitiga con `generate_rationale_first=True`, una rúbrica de cuatro
   criterios anclada en la evidencia y la comparación con los tres scorers
   deterministas; el juez nunca sustituye esa señal.
3. **Trazas del agente**: MLflow 3.18 no persiste la traza de `predict_fn` en la
   corrida agéntica. El informe publica severidad, equipo, componente,
   estrategia, similares y feedback cuando existen; para la corrida agéntica
   advierte y recupera el caso del bloque de reporte del prompt contra el
   golden. La tabla de métricas no depende de esa traza.
4. **Muestra casi unánime por corrida**: el agente obtiene `yes` en los diez
   casos y la base `no` en los diez. Hace falta una muestra con casos dudosos
   para medir la capacidad real de discriminación del juez.

### Reproducción

```powershell
docker compose --profile eval up -d --wait
uv run --env-file .env python -m evals.seed_corpus
uv run --env-file .env python -m evals.run_triage_eval --skip-judge
$env:GEMINI_JUDGE_MODEL = "gemini-3.5-flash-lite"
uv run --env-file .env python -m evals.run_triage_eval
uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-triage-evals --output evals/triage_report.md
```
