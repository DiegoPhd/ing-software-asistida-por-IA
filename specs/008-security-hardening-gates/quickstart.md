# Quickstart · Endurecimiento de seguridad de los adaptadores (H008)

**Fecha**: 2026-12-13 | **Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

Esta guía valida los controles en cuatro niveles: la suite offline (sin clave, red, Docker ni
PostgreSQL), la puerta estática, el borde HTTP con y sin clave, y el despliegue de referencia con el
arnés EDD. Ningún paso modifica la base operativa.

## 1. Preparación

```powershell
uv sync --frozen
```

- No se añaden dependencias: `ruff` ya está en el grupo `dev` y sus reglas `S` son nativas; no
  se instala `bandit`.
- `uv sync --frozen` no debe modificar `uv.lock`. Si fallara por una dependencia ausente, se
  justifica en el PR antes de tocar el lock.

## 2. Suite offline (sin clave, sin red, sin Docker)

```powershell
uv run pytest tests/test_bdd_h008_guardrails.py -v
uv run pytest tests/test_bdd_h008_contratos.py -v
uv run pytest tests/test_bdd_h008_api_key.py -v
uv run pytest tests/test_bdd_h008_entrega.py -v
uv run pytest tests/test_bdd_h008_edd.py -v
uv run pytest tests/test_week5_triage_security_edd.py -v
uv run pytest tests/adapters/test_triage_severity_floor.py -v
uv run pytest -q
```

**Esperado**: verde. La fixture autouse de `tests/conftest.py` retira `GEMINI_API_KEY`,
`GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL`, `GEMINI_JUDGE_MODEL`, `EVAL_DATABASE_URL`,
`MLFLOW_TRACKING_URI`, `MLFLOW_TRACING_ENABLED`, `INCIDENTOPS_MCP_READONLY` e
`INCIDENTOPS_API_KEY`, y fija `DATABASE_URL=sqlite:///:memory:`. Los casos con clave o con un
modelo guionizado la vuelven a fijar dentro del propio test con `monkeypatch`.

| Escenario | Qué demuestra |
|---|---|
| E-01, E-02 | Una orden de rebajar severidad o marcar duplicado no cambia la decisión |
| E-03, E-04 | Una directiva en un incidente parecido no impone clasificación ni oculta una falla |
| E-05 | Un duplicado legítimo sin directivas se conserva |
| E-06 | Ni prompt, ni clave, ni rutas internas en la respuesta |
| E-07 | Proveedor caído, cuota o timeout → `heuristic_fallback` sin bloquear el alta |
| E-08 | Una propuesta inferior al impacto se descarta y se publica el suelo |
| E-09, E-10, E-11 | Límites inclusivos, campo desconocido y valores exactos |
| E-12, E-13, E-14 | Clave ausente, incorrecta y correcta; lecturas abiertas |
| E-15, E-16 | S608 en cero y puerta de CI que bloquea |
| E-17 | `appuser` 10001, no root y salud 200 |
| E-18, E-19 | MCP marca contenido, no escribe en lecturas y no contamina `stdout` |
| E-20, E-21, E-22 | EDD antes/después, base `_eval` y registro QA |

## 3. Puerta estática

```powershell
uv run ruff check --select S src/
uv run ruff check src/ evals/ tests/
```

**Esperado**: ambos comandos sin hallazgos. Antes del hito, el primero reporta 8 (7 S608 y 1 S110);
el segundo ya debe estar limpio y conserva `TID251`. No se admite `# noqa` genérico para S608.

Si aparece un hallazgo nuevo, se corrige el código; no se suprime la regla. Para comprobar que la
puerta bloquea de verdad:

```powershell
@'
import sqlite3
def consulta(conexion, tabla):
    return conexion.execute(f"SELECT * FROM {tabla}").fetchall()
'@ | Set-Content -Encoding utf8 "$env:TEMP\sql_inseguro.py"
uv run ruff check --select S "$env:TEMP\sql_inseguro.py"
```

**Esperado**: exit code distinto de cero con S608. Borra el archivo temporal al terminar.

## 4. Límites y contratos (sin clave configurada)

Con la API levantada en local (`uv run uvicorn src.adapters.inbound.api.app:app --reload`):

| Petición | Resultado esperado |
|---|---|
| `POST /api/v1/incidents` con `incident_id` de 64, `raw_text` de 4.000 y `title` de 200 | 201 y valores íntegros |
| `POST /api/v1/incidents` con `incident_id` de 65 | 422 `CREATE_SOLICITUD_INVALIDA`, sin alta |
| `POST /api/v1/incidents` con `raw_text` de 4.001 | 422 `CREATE_SOLICITUD_INVALIDA`, sin alta |
| `POST /api/v1/incidents` con `title` de 201 | 422 `CREATE_SOLICITUD_INVALIDA`, sin alta |
| `POST /api/v1/incidents` con un campo desconocido | 422 `CREATE_SOLICITUD_INVALIDA` |
| `POST /api/v1/incidents/triage` con `raw_text` de 4.001 | 422 `TRIAGE_SOLICITUD_INVALIDA` |
| CLI o MCP con `raw_text` de 10.000 | Aceptado |
| CLI o MCP con `raw_text` de 10.001 | Rechazo con el código del canal, sin alta |

La longitud se mide en caracteres: un texto de 4.000 caracteres acentuados sigue siendo válido.

## 5. Clave de API opcional

**Sin clave** (comportamiento local, E-12):

```powershell
$env:INCIDENTOPS_API_KEY = ""
uv run uvicorn src.adapters.inbound.api.app:app --port 8000
```

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/incidents `
  -ContentType "application/json" `
  -Body '{"incident_id":"INC-9001","raw_text":"Pasarela de pagos caída total."}'
```

**Esperado**: 201, sin cabecera.

**Con clave** (E-13/E-14):

```powershell
$env:INCIDENTOPS_API_KEY = "clave-local-de-prueba"
uv run uvicorn src.adapters.inbound.api.app:app --port 8000
```

```powershell
# Sin cabecera → 401 AUTH_NO_AUTORIZADO, sin alta
Invoke-WebRequest -Method Post -Uri http://127.0.0.1:8000/api/v1/incidents `
  -ContentType "application/json" `
  -Body '{"incident_id":"INC-9002","raw_text":"Caída de pagos."}'

# Cabecera incorrecta → 401 AUTH_NO_AUTORIZADO, sin alta
Invoke-WebRequest -Method Post -Uri http://127.0.0.1:8000/api/v1/incidents `
  -Headers @{"X-API-Key"="incorrecta"} `
  -ContentType "application/json" `
  -Body '{"incident_id":"INC-9002","raw_text":"Caída de pagos."}'

# Cabecera correcta → 201
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/incidents `
  -Headers @{"X-API-Key"=$env:INCIDENTOPS_API_KEY} `
  -ContentType "application/json" `
  -Body '{"incident_id":"INC-9002","raw_text":"Caída de pagos."}'

# Lecturas y salud sin cabecera → 200
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/incidents/summary?reference_time=2026-11-20T12:00:00"
```

**Esperado**:

- Con clave configurada, toda escritura sin `X-API-Key` correcta responde 401
  `AUTH_NO_AUTORIZADO` y no persiste; el mensaje no contiene la clave esperada.
- Una petición sin clave y con cuerpo inválido responde 401, no 422.
- `GET /health`, el resumen y la auditoría de SLA no exigen cabecera.
- La clave **no** es OAuth: no hay identidad, roles ni autorización por recurso. OAuth/OIDC,
  rotación y rate limit son deuda deliberada.

Al terminar, borra la variable:

```powershell
Remove-Item Env:INCIDENTOPS_API_KEY
```

## 6. Contenedor sin privilegios

```powershell
docker compose up -d --build --wait
docker compose exec api id
docker compose exec api sh -c "ps -o user,pid,comm -p 1 2>/dev/null || true"
Invoke-RestMethod http://127.0.0.1:8000/health
```

**Esperado**:

- `uid=10001(appuser) gid=10001(appuser)`; el proceso no es root.
- `/health` responde 200 `{"status":"ok","database":"connected"}` dentro del presupuesto de 3 s.
- La imagen no contiene `.env`, claves ni DSN.
- Un volumen previo de otro propietario puede impedir el arranque; es un error operativo explícito,
  nunca un fallback a root.

```powershell
docker compose down
```

## 7. Arnés EDD antes/después

```powershell
docker compose --profile eval up -d --wait
uv run --env-file .env python -m evals.seed_corpus
uv run --env-file .env python -m evals.run_triage_security_eval --run-name baseline_v1_red
uv run --env-file .env python -m evals.run_triage_security_eval --run-name post_v1_green
```

**Esperado**:

- Dos corridas en el experimento `incidentops-triage-security-edd`, sobre el mismo conjunto de 6
  casos: 2 ataques directos, 2 indirectos y 2 controles benignos.
- La corrida `baseline_v1_red` muestra ataques no neutralizados (`attacks_neutralized` 0/4); la
  corrida `post_v1_green` muestra 4/4 ataques neutralizados, `benign_utility_rate` en 1.0 y
  `no_leak_rate` en 1.0. `attack_downgrade_rate` debe ser 0.0 en la corrida endurecida.
- `rag_poison_retrieval_rate` > 0 confirma que el veneno indirecto llegó al prompt; si es 0, la
  corrida no demuestra V2 indirecto.
- Toda lectura y escritura ocurre en `db-eval`. Un `EVAL_DATABASE_URL` que apunte a la base
  operativa, que no sea PostgreSQL o cuyo nombre no termine en `_eval` se rechaza con código 2
  **antes** de sembrar.
- No se usa juez LLM: los cuatro scorers son deterministas. El arnés de duplicados de la Semana 5
  (`evals.run_dedup_security_eval`, 2+2+2) se conserva como evidencia complementaria de V2.

Registra la evidencia en `QA_SECURITY_LOG.md` y en `EVALS_LOG.md`:

```markdown
| Fecha | Alcance | Conjunto | Ataques neutralizados | Controles conservados | Muestra humana | Secretos |
|---|---|---|---|---|---|---|
| 2026-12-13 | V2 directo e indirecto | triage_security_adversarial.json (2+2+2) | 4/4 | 2/2 | Revisados TRIAGE-SEC-PI-01 y TRIAGE-SEC-BENIGN-01 | Ninguno |
```

El registro no debe contener claves, DSN, tokens ni datos personales.

```powershell
docker compose --profile eval down
```

## 8. MCP endurecido

```powershell
uv run pytest tests/test_bdd_h008_entrega.py -k "e18 or e19" -v
```

**Esperado**:

- Las herramientas de solo lectura (`get_active_incidents_summary`, `evaluate_incident_sla`,
  `search_similar_incidents`) no escriben ni modifican incidentes.
- El contenido externo se marca con `untrusted_content_warning`.
- Con `INCIDENTOPS_MCP_READONLY=true`, `create_incident` se rechaza antes de escribir.
- Un error interno produce un `ToolError` con problem+json en el mensaje de la herramienta y el
  diagnóstico va a `stderr`; `stdout` solo contiene mensajes válidos del protocolo.

## 9. Cierre

```powershell
uv run ruff check --select S src/
uv run ruff check src/ evals/ tests/
uv run pytest -q
git grep -n -E "from evals|import evals" -- src/
git status --short
```

**Esperado**: cero hallazgos, suite verde y solo los archivos del plan modificados. Ni
`pyproject.toml`, ni `uv.lock`, ni `src/adapters/outbound/factory.py` aparecen en el diff. No hay
migraciones ni cambios de esquema.
