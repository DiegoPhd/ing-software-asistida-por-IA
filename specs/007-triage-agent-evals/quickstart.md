# Quickstart · Evaluación comparativa del triaje agéntico (H007)

**Fecha**: 2026-12-07 | **Spec**: [spec.md](./spec.md) | **Contratos**: [contracts/](./contracts/)

Esta guía valida el arnés de triaje en dos niveles: la suite offline, que no necesita clave, red,
Docker ni PostgreSQL, y la ejecución completa contra `db-eval` y MLflow. El producto (`src/`) no se
modifica en ninguno de los dos.

## 1. Preparación

```powershell
uv sync --frozen
```

- No se añaden dependencias: `mlflow`, `langgraph`, `langchain-google-genai`, `pgvector` y `psycopg`
  ya están en `pyproject.toml` y `uv.lock`.
- `uv sync --frozen` no debe modificar `uv.lock`. Si fallara por una dependencia ausente, se
  justifica en el PR antes de tocar el lock.

## 2. Suite offline (sin clave, sin red, sin Docker)

```powershell
uv run pytest tests/test_week4_triage_evals.py -v
```

**Esperado**: verde. La fixture autouse de `tests/conftest.py` retira `GEMINI_API_KEY`,
`GEMINI_JUDGE_MODEL`, `EVAL_DATABASE_URL` y `MLFLOW_TRACKING_URI`, y fija
`DATABASE_URL=sqlite:///:memory:`. La prueba de E-05 usa un MLflow falso y un almacén falso; ningún
test abre una conexión ni invoca al proveedor.

También debe seguir verde la suite histórica:

```powershell
uv run pytest tests/test_week4_dedup_evals.py -v
uv run pytest -q
```

Cobertura mínima:

| Escenario | Qué demuestra |
|---|---|
| E-01 | Diez casos únicos, P0–P3, los cinco equipos, siete literales y tres sintéticos |
| E-02 | Severidad y equipo publican `yes`/`no` por separado, con rationale |
| E-03 | Rechazo de literales fuera de catálogo, estrategia distinta y `heuristic_fallback` |
| E-04 | El juez se construye offline con `gemini:/gemini-3.5-flash-lite`, `mean` y rationale primero |
| E-05 | Dos corridas en `incidentops-triage-evals`, diez casos, parámetros y `src/` intacto |
| Complementaria | `--skip-judge` conserva los tres deterministas; el render de triaje no rompe duplicados |

## 3. Entorno de evaluación

```powershell
docker compose --profile eval up -d --wait
docker compose --profile eval ps
```

**Esperado**:

- `db-eval`: `pgvector/pgvector:pg16`, host `5433`, base `incidentops_eval`.
- `mlflow`: `ghcr.io/mlflow/mlflow:v3.18.0`, host `5000`, backend SQLite y artefactos en volumen.
- El perfil por defecto (`docker compose up -d`) sigue levantando sólo `db` y `api`.

Variables de `.env` (sin versionar):

```dotenv
GEMINI_API_KEY=...
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_EMBEDDING_MODEL=...
GEMINI_JUDGE_MODEL=gemini-3.5-flash-lite
EVAL_DATABASE_URL=postgresql://usuario:clave@localhost:5433/incidentops_eval
MLFLOW_TRACKING_URI=http://localhost:5000
DATABASE_URL=postgresql://usuario:clave@localhost:5432/incidentops
```

`EVAL_DATABASE_URL` debe usar `postgresql`, terminar en `_eval` y apuntar a una base distinta de
`DATABASE_URL`. Si no, el runner termina con código 2 antes de sembrar.

## 4. Siembra del corpus (opcional si se ejecuta el runner)

```powershell
uv run --env-file .env python -m evals.seed_corpus
```

**Esperado**: los ocho IDs (`INC-1001`–`INC-1005`, `INC-1007`, `INC-1009`, `INC-1010`), uno por
línea en `stdout`, y `8 incidentes sembrados e indexados.` en `stderr`. El runner también prepara el
entorno, así que este paso sirve para comprobar la conectividad y el índice por separado.

## 5. Comparación sin juez (iteración barata)

```powershell
$env:PYTHONIOENCODING='utf-8'
uv run --env-file .env python -m evals.run_triage_eval --skip-judge
```

**Esperado**:

- Código de salida `0`.
- Dos corridas en el experimento `incidentops-triage-evals`: `triage_rules_baseline` y
  `triage_langgraph_agent`.
- Tabla en `stdout` con `severity_exact_match/mean`, `team_exact_match/mean` y
  `domain_contract_and_strategy/mean` para ambas corridas.
- `judge="skipped"` en los parámetros; no se invoca al proveedor para el juez.
- La línea base publica `heuristic_fallback` y su `domain_contract_and_strategy/mean` es `0.000`
  por diseño.
- Ningún error de red ni de PostgreSQL en `stderr`; el diagnóstico, si lo hay, no contiene
  credenciales.

## 6. Comparación completa con juez

```powershell
uv run --env-file .env python -m evals.run_triage_eval
```

**Esperado**:

- Código `0` y las mismas dos corridas, ahora con `judge=gemini:/gemini-3.5-flash-lite`.
- Cuarta métrica `triage_rationale_quality/mean` en ambas corridas.
- Parámetros de la corrida agéntica: `candidate_limit=3` y `min_similarity=0.45`; la línea base no
  los registra.
- Cada corrida con `dataset_cases=10`, `engine=postgresql` y su `classifier`.
- Si el proveedor falla o la propuesta es inválida, el agente publica `heuristic_fallback` y el
  scorer de contrato lo marca `no`; no se oculta la degradación.
- Si falta `GEMINI_API_KEY` o el DSN es inválido: código `2`, sin siembra y sin corridas.
- Si el tracking o la siembra fallan: código `1`, sin comparativa parcial.

La evaluación es descriptiva: no hay un umbral de aceptación fijo. La decisión se apoya en la
comparación de las cuatro medias y en la calibración humana de §8.

## 7. Informe Markdown

```powershell
uv run --env-file .env python -m evals.inspect_eval `
  --experiment incidentops-triage-evals `
  --output evals/triage_report.md
```

**Esperado**:

- `evals/triage_report.md` con la cabecera del experimento, la tabla de corridas, la comparativa
  `*/mean` y el detalle por caso.
- Por caso: severidad, equipo, componente, estrategia, referencias similares, rationale, esperado,
  notas y feedback de cada scorer.
- Si MLflow no persistió la traza del caso, el bloque lo advierte y recupera el `incident_id` del
  prompt; la tabla de métricas sigue siendo válida.
- `evals/triage_report.md` no aparece en `git status` (está ignorado).

El informe histórico de duplicados sigue funcionando sin cambios:

```powershell
uv run --env-file .env python -m evals.inspect_eval `
  --experiment incidentops-dedup-evals `
  --output evals/dedup_report.md
```

**Esperado**: mismos campos, mismo orden y mismo texto que antes de H007.

## 8. Calibración humana

Antes de presentar el experimento como evidencia de calidad:

1. Revisar una muestra de los diez casos por corrida y anotar el veredicto humano de la
   justificación (`yes`/`no`).
2. Comparar con el juez y registrar en `EVALS_LOG.md` la fecha, el modelo del juez, el golden, las
   métricas y la muestra revisada.
3. Calcular el acuerdo simple; si casi todos los veredictos son `yes`, añadir Kappa de Cohen, porque
   un acuerdo alto sobre una clase dominante no demuestra discriminación.
4. Si el acuerdo es bajo, revisar la rúbrica o el modelo del juez (`GEMINI_JUDGE_MODEL`) antes de
   concluir que el agente mejora. El juez no sustituye a los scorers deterministas.

## 9. Validación de fronteras

```powershell
uv run ruff check src/ evals/ tests/
uv run pytest -q
git status --short
```

**Esperado**:

- Ruff sin errores; `mlflow` sigue prohibido en `src/domain/`, `src/application/` y
  `src/adapters/inbound/`.
- `pytest` completo en verde sin clave, sin red, sin PostgreSQL y sin Docker.
- `git status` no muestra cambios en `src/`, `pyproject.toml` ni `uv.lock`.
- `git status` no muestra `evals/triage_report.md` ni `evals/reports/`.

## 10. Checklist de cierre

- [ ] `uv sync --frozen` sin cambios en `uv.lock`.
- [ ] `uv run pytest tests/test_week4_triage_evals.py -v` verde y offline.
- [ ] `uv run pytest -q` verde completo, incluida la suite de duplicados.
- [ ] `uv run ruff check src/ evals/ tests/` limpio.
- [ ] `db-eval` y `mlflow` levantan bajo `profiles: eval`; el perfil por defecto no cambia.
- [ ] Las dos corridas aparecen en `incidentops-triage-evals` con diez casos y los parámetros
      esperados.
- [ ] `--skip-judge` conserva las tres métricas deterministas y no invoca al proveedor.
- [ ] El informe de triaje publica los campos del contrato; el de duplicados no cambia.
- [ ] `evals/triage_report.md` está ignorado por Git.
- [ ] La calibración humana de una muestra queda registrada en `EVALS_LOG.md`.
