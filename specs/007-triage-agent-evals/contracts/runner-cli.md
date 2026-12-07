# Contrato del runner · Evaluación del triaje

**Módulo**: `evals/run_triage_eval.py`

**Comando**: `uv run --env-file .env python -m evals.run_triage_eval [--skip-judge]`

**Naturaleza**: evaluación batch de sólo lectura sobre el producto. Compone
`RuleBasedTriageClassifier` y `LangGraphTriageAgent`, prepara `db-eval` una vez, lanza dos corridas
en MLflow y publica una tabla comparativa. **No** modifica `src/`, no escribe en la base operativa y
no forma parte del arranque del producto.

## 1. Requisitos previos

| Recurso | Obligatorio | Valor |
|---|---:|---|
| `GEMINI_API_KEY` | Sí (incluso con `--skip-judge`) | Credencial del proveedor para el agente y el índice |
| `EVAL_DATABASE_URL` | Sí | PostgreSQL, base terminada en `_eval`, distinta de `DATABASE_URL` |
| `MLFLOW_TRACKING_URI` | No | `http://localhost:5000` por defecto |
| `db-eval` | Sí | `docker compose --profile eval up -d --wait` |
| `mlflow` | Sí | Mismo comando; experimento `incidentops-triage-evals` |
| Corpus semilla | Se prepara solo | Ocho incidentes de `evals/seed_corpus.py` |

La preparación se hace **una sola vez** con `prepare_eval_environment()`; el DSN se valida con
`resolve_eval_database_url()` antes de tocar la base. Un fallo de configuración no siembra ni lanza
corridas.

## 2. Opciones

| Opción | Efecto |
|---|---|
| *(sin opciones)* | Tres scorers deterministas + juez `triage_rationale_quality` |
| `--skip-judge` | Sólo los tres scorers deterministas; registra `judge="skipped"` y no invoca al proveedor para el juez |

## 3. Corridas

| Orden | `run_name` | Clasificador | Parámetros adicionales |
|---:|---|---|---|
| 1 | `triage_rules_baseline` | `RuleBasedTriageClassifier()` | — |
| 2 | `triage_langgraph_agent` | `LangGraphTriageAgent(PgVectorIncidentSemanticStore(dsn))` | `candidate_limit=3`, `min_similarity=0.45` |

**Parámetros comunes** (ambas corridas):

| Parámetro | Valor |
|---|---|
| `dataset` | `evals/datasets/triage_golden.json` |
| `dataset_cases` | `10` |
| `judge` | `gemini:/gemini-3.5-flash-lite` o `skipped` |
| `engine` | `postgresql` |
| `classifier` | `RuleBasedTriageClassifier` o `LangGraphTriageAgent` |

**Invariantes**

- Ambas corridas usan el mismo golden, el mismo corpus y los mismos scorers.
- Las corridas son secuenciales; el clasificador activo se publica en `_CLASIFICADOR` antes de
  `mlflow.genai.evaluate` porque MLflow sólo inyecta las claves de `inputs`.
- La línea base no registra parámetros de recuperación.
- La corrida agéntica recupera contexto con `only_open=False`, `limit=3`, `min_similarity=0.45` y
  exclusión del propio `incident_id`.
- Ninguna corrida persiste el triaje, escribe el índice ni decide `duplicate_group_key`.

## 4. Función de predicción

```text
predict_fn(incident_id: str, raw_text: str) -> dict
```

Devuelve exactamente:

```json
{
  "severity": "P0",
  "recommended_team": "Backend-Core",
  "component": "payments-gateway",
  "strategy": "langgraph_agent",
  "rationale": "La caída total del cobro impide completar compras a todos los clientes.",
  "similar_incident_ids": ["INC-1001", "INC-1009"]
}
```

- `similar_incident_ids` es una lista, nunca una tupla.
- No incluye `duplicate_group_key`, `is_duplicate` ni campos de transporte adicionales.
- Si no hay clasificador configurado, lanza `RuntimeError` con un mensaje que remite a `main()`.

## 5. Salida

`stdout` contiene la tabla comparativa:

```text
MLflow: http://localhost:5000 · experimento: incidentops-triage-evals
Resumen comparativo (media de cada scorer sobre el golden):
Métrica                        triage_rules_baseline  triage_langgraph_agent
--------------------------------  ---------------------  ----------------------
domain_contract_and_strategy/mean                    0.000                   0.800
severity_exact_match/mean                            0.700                   0.900
team_exact_match/mean                                0.700                   0.900
triage_rationale_quality/mean                        0.600                   0.800
```

Las cifras son ilustrativas. Una métrica ausente se muestra como `--`; si no se registró ninguna
métrica `*/mean`, el aviso va a `stderr` y la tabla no se inventa.

`stderr` contiene diagnósticos y errores. Nunca se imprime la clave, el DSN completo ni credenciales.

## 6. Códigos de salida

| Código | Cuándo | Efecto |
|---:|---|---|
| `0` | Ambas corridas terminan | Se publica la comparativa |
| `2` | Falta `GEMINI_API_KEY` o `EVAL_DATABASE_URL` es inválido | No se siembra, no se lanza ninguna corrida |
| `1` | Fallo de tracking, de siembra, de dataset o de evaluación | No se publica una comparativa parcial |

Un golden corrupto o vacío también termina con `1` antes de sembrar; un experimento o una corrida
inexistente no aplican a este comando (son propios del inspector).

## 7. Efectos secundarios

| Recurso | Efecto |
|---|---|
| `db-eval` | Reset y siembra de los ocho incidentes; índice semántico derivado |
| MLflow | Dos corridas con parámetros, métricas y trazas |
| Base operativa `db` | **Ninguno** |
| `src/` | **Ninguno**; una prueba compara los bytes antes y después |
| Sistema de archivos | **Ninguno**; el informe lo escribe el inspector |

## 8. Prohibiciones

- No se añaden dependencias ni se modifican `pyproject.toml`/`uv.lock`.
- No se usa `DATABASE_URL` para conectar, sembrar ni evaluar.
- No se usa un tercer clasificador, un corpus distinto ni un golden distinto.
- No se registran credenciales ni el DSN como parámetros de MLflow.
- No se convierte la evaluación en una puerta automática de CI ni en un servicio continuo.
