# Contrato del inspector · Informe de evaluación

**Módulo**: `evals/inspect_eval.py`

**Comando**:

```powershell
uv run --env-file .env python -m evals.inspect_eval `
  --experiment incidentops-triage-evals `
  --output evals/triage_report.md
```

**Naturaleza**: lector de sólo lectura del servidor de MLflow. No escribe en MLflow, no toca
PostgreSQL, no modifica `src/` y no forma parte del producto. Genera un artefacto Markdown que está
excluido del control de versiones.

## 1. Opciones

| Opción | Obligatorio | Valor por defecto | Regla |
|---|---:|---|---|
| `--experiment` | No | `incidentops-dedup-evals` | Para triaje, `incidentops-triage-evals` |
| `--run-name` | No | — | Filtra por `tags.mlflow.runName`; sin él toma la más reciente de cada nombre |
| `--tracking-uri` | No | `MLFLOW_TRACKING_URI` o `http://localhost:5000` | Servidor de tracking |
| `--output` | No | — | Si se indica, escribe el Markdown en esa ruta; si no, sólo lo imprime |

## 2. Detección del tipo de corrida

El inspector reconoce el contrato por las claves, no por el nombre del experimento:

| Tipo | Claves de salida | Claves de expectativa | Render |
|---|---|---|---|
| Triaje | `severity`, `recommended_team` | `severity`, `recommended_team`, `expected_agent_strategy` | Severidad, equipo, componente, estrategia, similares |
| Duplicados | `is_duplicate`, `duplicate_of` | `is_duplicate`, `duplicate_of`, `expected_agent_strategy` | `is_duplicate`, `duplicate_of`, estrategia, candidatos |

Los dos contratos son disjuntos: el triaje nunca publica `is_duplicate` y los duplicados nunca
publican `severity`. Por eso la detección no depende del nombre y la salida histórica de duplicados
no cambia.

## 3. Estructura del informe

### 3.1 Cabecera y corridas

```markdown
# Experimento `incidentops-triage-evals`

Corrida más reciente de cada `tags.mlflow.runName`.

| Corrida | run_id | Inicio | Estado |
| --- | --- | --- | --- |
| `triage_rules_baseline` | `...` | ... | FINISHED |
| `triage_langgraph_agent` | `...` | ... | FINISHED |
```

### 3.2 Comparativa de métricas

```markdown
## Comparativa de métricas (`*/mean`)

| Métrica | triage_rules_baseline | triage_langgraph_agent |
| --- | --- | --- |
| `severity_exact_match/mean` | 0.700 | 0.900 |
| `team_exact_match/mean` | 0.700 | 0.900 |
| `domain_contract_and_strategy/mean` | 0.000 | 0.800 |
| `triage_rationale_quality/mean` | 0.600 | 0.800 |
```

- Una columna por corrida seleccionada.
- Una celda `--` si la corrida no registró esa métrica (por ejemplo, el juez con `--skip-judge`).
- Sin métricas, se publica `_Sin métricas */mean registradas._`.

### 3.3 Detalle por caso

Un bloque por caso, ordenado por `incident_id`:

```markdown
#### `TRIAGE-08` — 

- **Sistema**: `severity=P2`; `recommended_team=Backend-Core`; `component=payments-gateway`; estrategia `heuristic_fallback`; similares []
- **Rationale del sistema**: La regla detecta el cobro pero no la caída total.
- **Esperado**: `severity=P0`; `recommended_team=Backend-Core`; estrategia esperada `langgraph_agent`
- **Expectativa `notes`**: Paráfrasis de E-01.
- **Feedback**:
  - `severity_exact_match` = `no` — Severidad esperada P0 y observada P2.
  - `domain_contract_and_strategy` = `no` — la clasificación degradó a heuristic_fallback...
- **Traza**: `...`
```

Campos del sistema en triaje: `severity`, `recommended_team`, `component`, `strategy` y
`similar_incident_ids` (lista). Se añade `rationale` si existe. El feedback conserva el nombre del
scorer, el valor `yes`/`no` o el error, y el rationale.

### 3.4 Trazas agrupadas

MLflow 3.18 no persiste la traza de `predict_fn`: las expectativas y el feedback cuelgan de la traza
de la llamada al modelo o del embedding del mismo caso. El inspector:

1. Agrupa por la etiqueta `mlflow.eval.requestId`.
2. Ordena el grupo por `request_time` y elige la traza del caso si existe.
3. Si no hay traza de evaluación, advierte en el bloque del caso y recupera `incident_id`/`title`
   del prompt del detector (mejor esfuerzo).
4. Publica todas las trazas del grupo para que el caso sea auditable.

La ausencia de traza no altera la tabla de métricas ni invalida el informe.

## 4. Compatibilidad con duplicados

La rama de duplicados conserva **exactamente**:

- La línea de sistema con `is_duplicate`, `duplicate_of`, `strategy` y `candidate_ids`.
- La línea de esperado con `is_duplicate`, `duplicate_of` y `expected_agent_strategy`.
- Las expectativas adicionales (por ejemplo `notes`).
- El formato del feedback y de las trazas.
- El orden de las secciones y de los campos.

La generalización añade la rama de triaje; no renombra, no reordena y no reescribe la rama
histórica. `render_experiment_markdown` sigue siendo una función pura que recibe diccionarios
normalizados y se puede probar sin servidor.

## 5. Códigos de salida

| Código | Cuándo | Efecto |
|---:|---|---|
| `0` | El informe se compone | Markdown en `stdout` y, si se indicó, en `--output` |
| `2` | El experimento o la corrida pedida no existen | Diagnóstico en `stderr`; no se escribe archivo |
| `1` | Fallo del servidor de tracking, de lectura de trazas o de escritura | Diagnóstico en `stderr` |

El aviso de `--output` va a `stderr`; el Markdown va a `stdout` sin salto final duplicado. En una
consola Windows sin UTF-8, el inspector sugiere `PYTHONIOENCODING=utf-8` y devuelve `1`.

## 6. Artefacto generado

`evals/triage_report.md` está en `.gitignore`. El informe es evidencia reproducible, no una fuente
de verdad: se regenera desde el servidor de tracking y nunca se edita a mano. `evals/reports/`
también está ignorado.
