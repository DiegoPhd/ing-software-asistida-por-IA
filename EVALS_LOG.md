# Registro de evaluación · Semana 4

Documento de evidencia del arnés de evaluación de agentes. No es una fuente de
verdad del negocio ni forma parte del producto: recoge qué se ejecutó, con qué
golden y qué calibración humana acompaña a los veredictos del juez.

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
- Run ids de referencia: `7a277d189c9d4dad83a48621171c6e6f` (base) y
  `de399d7a6be744e7b66a10a6900e1647` (agente).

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
uv run --env-file .env python -m evals.run_triage_eval
uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-triage-evals --output evals/triage_report.md
```
