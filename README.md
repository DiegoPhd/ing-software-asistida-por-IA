# IncidentOps — Proyecto Semilla (Semana 1)

**IncidentOps** es un sistema backend en Python gestionado con [`uv`](https://docs.astral.sh/uv/) que administra reportes de incidentes de software, evalúa acuerdos de nivel de servicio (**SLA**) sobre SQLite o PostgreSQL, ejecuta reglas de **triaje y enrutamiento de tickets** y recupera incidentes parecidos por **similitud semántica**.

Este repositorio sirve como banco de pruebas práctico para la **Semana 1** de *Ingeniería de Software Asistida por Inteligencia Artificial (ISIA)* bajo un enfoque **100% *AI for Software Engineering***.

---

## Requisitos e Instalación con `uv`

- **Python 3.10+** y **[`uv`](https://docs.astral.sh/uv/)**.
- **Docker + Compose v2** solo para el despliegue de referencia de H004.
- **PostgreSQL con la extensión `vector` y una `GEMINI_API_KEY`** solo para la capa semántica de H005; sin ellos el servicio funciona con SQLite y la regla determinista.
- Dependencias declaradas en [`pyproject.toml`](pyproject.toml):
  - `fastapi` + `pydantic` v2: canal HTTP.
  - `typer`: canal de consola.
  - `psycopg[binary]`: adaptador PostgreSQL sin ORM (H004).
  - `mcp[cli]`: tercer adaptador de entrada sobre stdio (H005).
  - `pgvector`: índice semántico sobre PostgreSQL (H005).
  - `langgraph` + `langchain-google-genai`: verificación de duplicados con Gemini (H005).
  - `tiktoken`: medición de tokens BPE (`o200k_base` / `cl100k_base`) en las estrategias de contexto.

```bash
uv sync
```

Todos los comandos se ejecutan desde la raíz del repositorio con `uv run`.

---

## Arquitectura (hexagonal)

```text
src/
├── domain/                 # Núcleo puro: sin frameworks, reloj ni E/S
│   ├── models.py           # Incident, SLAEvaluationDetail, SimilarIncidentMatch, DuplicateDetectionResult
│   ├── sla_calculator.py   # política, evaluación con contexto y resumen
│   ├── severity.py         # catálogo cerrado de severidades, equipos y componentes
│   └── triage_rules.py     # triaje (H001) y equivalencia de duplicados (H003)
├── application/
│   ├── ports.py            # IncidentRepositoryPort, ClockPort, IncidentSemanticSearchPort, DuplicateDetectorPort
│   └── services.py         # IncidentService: triaje, alta, resumen, SLA y búsqueda semántica
└── adapters/
    ├── inbound/            # api/app.py · cli.py · mcp_server.py · contratos compartidos
    └── outbound/           # sqlite/postgres repositories · pgvector_semantic_store · langgraph_duplicate_detector · factory
```

- Los adaptadores de entrada solo conocen el caso de uso, el contrato de
  transporte compartido y la fábrica de salida.
- El tercer adaptador de entrada es MCP sobre stdio
  (`uv run python -m src.adapters.inbound.mcp_server`): publica las herramientas
  `triage_incident`, `create_incident`, `get_active_incidents_summary`,
  `evaluate_incident_sla`, `search_similar_incidents` y `check_health` sobre el
  mismo `IncidentService`, sin reglas propias. `stdout` queda reservado al
  JSON-RPC; el diagnóstico va a `stderr`.
- `src/adapters/outbound/factory.py` es el único punto que instancia clases
  concretas, selecciona el repositorio por `DATABASE_URL` e inyecta
  `SystemClock` a través de `ClockPort`. También decide la capa semántica: solo
  con PostgreSQL y `GEMINI_API_KEY` compone el índice pgvector perezoso y el
  detector asistido; en el resto inyecta la detección estructural.
- Las fronteras se verifican con Ruff (`TID251`/`TID252`) mediante
  `src/domain/ruff.toml`, `src/application/ruff.toml` y
  `src/adapters/inbound/ruff.toml`.
- Decisiones: [ADR-002](docs/adr/002-calculo-sla-horario-habil.md),
  [ADR-003](docs/adr/003-arquitectura-hexagonal.md),
  [ADR-004](docs/adr/004-persistencia-postgresql-y-runtime-contenedores.md),
  [ADR-005](docs/adr/005-resumen-activos-hexagonal.md),
  [ADR-006](docs/adr/006-ciclo-vida-duplicados-sla.md),
  [ADR-008](docs/adr/008-runtime-contenedores-docker-compose.md),
  [ADR-009](docs/adr/009-contrato-interfaces-h001.md) y
  [ADR-010](docs/adr/010-indice-semantico-pgvector.md).

---

## 1. Auditoría de Tokens con `tiktoken`

Compara cuántos tokens consume leer todo el repositorio, leer los `.py`
coincidentes o extraer únicamente la definición, firmas y referencias de un
símbolo (estilo LSP):

```bash
uv run python -m src.context_audit --symbol evaluate_sla_status
uv run python -m src.context_audit --symbol get_active_incidents_summary
uv run python -m src.context_audit --symbol classify_impact
uv run python -m src.context_audit --compare-formats
```

---

## 2. H001 · Triaje por HTTP y CLI

El motor de triaje vive en `src/domain/triage_rules.py` y se expone a través de un
único caso de uso (`IncidentService.triage_incident`) consumido por dos
adaptadores. La operación es stateless: no lee ni escribe base de datos.

**CLI (Typer):**

```bash
uv run python -m src.adapters.inbound.cli triage --incident-id INC-1001 --raw-text "El gateway de pagos devuelve HTTP 502 en todas las transacciones."
uv run python -m src.adapters.inbound.cli triage --incident-id INC-1001 --raw-text -   # lee stdin
uv run python -m src.adapters.inbound.cli triage --file reporte.json                  # un único objeto
```

**HTTP (FastAPI):**

```bash
uv run uvicorn src.adapters.inbound.api.app:app --reload
```

```
POST /api/v1/incidents/triage
{"incident_id": "INC-1001", "raw_text": "..."}
```

Devuelve `200 OK` con `severity`, `component`, `recommended_team`, `rationale`,
`duplicate_group_key` (siempre `null` en el triaje stateless de H001; la clave
real la resuelve el alta persistente de H003), `strategy` y
`similar_incident_ids` (sobre el triaje enriquecido de H006). Las entradas
inválidas responden `422` con `application/problem+json` y un `code` estable.

Códigos de salida de la CLI: `0` éxito, `2` entrada inválida de argumentos y
`1` error de aplicación. El comando `triage` sale `1` ante una entrada inválida
de aplicación (identificador o texto vacío); los errores propios del adaptador
—fuente ambigua, archivo ilegible o identificador en conflicto— conservan `2`.

---

## 3. H002 · Resumen de incidentes activos

Expone el mismo caso de uso (`IncidentService.get_active_incidents_summary`) por
REST y CLI. El dominio calcula minutos de SLA, orden y totales; el adaptador
SQLite resuelve una sola consulta con `INNER JOIN sla_policies` e índice
`idx_incidents_component_status (component, status)`.

### Origen de datos

| `DATABASE_URL` | Resultado |
|---|---|
| ausente | Base SQLite en memoria, privada por repositorio |
| `sqlite:///:memory:` | Base SQLite en memoria |
| `sqlite:///ruta/incidentops.db` | Archivo relativo o absoluto |
| `postgresql://usuario:clave@host:5432/base` | PostgreSQL dedicado (H004) |
| vacía o solo espacios | Error de configuración; nunca cae a memoria |
| `postgres://…` u otro esquema | Error de configuración; no se intenta abrir |

```powershell
$env:DATABASE_URL = "sqlite:///resumen-demo.db"
$env:PYTHONIOENCODING = "utf-8"
```

### CLI

```bash
uv run python -m src.adapters.inbound.cli summary
uv run python -m src.adapters.inbound.cli summary --component payments-gateway
uv run python -m src.adapters.inbound.cli summary --reference-time 2026-11-20T12:00:00
```

La salida es un JSON por `stdout`, idéntico al del canal HTTP:

```json
{
  "total_active": 2,
  "breached_count": 1,
  "incidents": [
    {
      "incident_id": "INC-2001",
      "title": "Pasarela de pagos caída",
      "component": "payments-gateway",
      "severity": "P0",
      "status": "OPEN",
      "elapsed_minutes": 61,
      "is_breached": true,
      "requires_escalation": false
    }
  ]
}
```

### HTTP

```bash
uv run uvicorn src.adapters.inbound.api.app:app --reload
```

```
GET /api/v1/incidents/summary
GET /api/v1/incidents/summary?component=payments-gateway
GET /api/v1/incidents/summary?reference_time=2026-11-20T12:00:00
```

`reference_time` es opcional y usa `YYYY-MM-DDTHH:MM:SS[.ffffff]`, con separador
`T` y sin zona horaria. Un componente sin coincidencias responde `200` con
totales en cero.

### Errores estables

| HTTP | CLI | `code` | Causa |
|---|---|---|---|
| 422 | 2 | `SUMMARY_SOLICITUD_INVALIDA` | Parámetro desconocido o repetido |
| 422 | 2 | `SUMMARY_COMPONENTE_DEMASIADO_LARGO` | `component` supera 128 caracteres |
| 422 | 2 | `SUMMARY_REFERENCIA_INVALIDA` | Fecha con zona, con espacio o no parseable |
| 409 | 1 | `SUMMARY_REFERENCIA_INCONSISTENTE` | Activo creado después del instante de referencia |
| 500 | 1 | `SUMMARY_ERROR_INTERNO` | Fallo inesperado sin detalles internos |

Los contratos viven en
[`specs/002-active-incidents-summary/contracts/`](specs/002-active-incidents-summary/contracts/)
y la guía de validación en
[`specs/002-active-incidents-summary/quickstart.md`](specs/002-active-incidents-summary/quickstart.md).

---

## 4. H003 · Ciclo de vida, duplicados y SLA

Registra un incidente de forma persistente, avisa en la misma respuesta si ya
existe un equivalente abierto y audita su SLA en cualquier instante de
referencia. Las tres reglas viven en `src/domain/`; los dos canales comparten
los DTOs de `src/adapters/inbound/lifecycle_contract.py` y serializan con
`model_dump(mode="json")`.

### CLI

```bash
uv run python -m src.adapters.inbound.cli create \
  --incident-id INC-3001 \
  --raw-text "Pasarela de pagos caída: ningún comercio puede cobrar con tarjeta." \
  --created-at 2026-11-20T10:00:00

uv run python -m src.adapters.inbound.cli sla \
  --incident-id INC-3001 --reference-time 2026-11-20T10:45:00
```

`create` responde con `severity`, `component`, `recommended_team`, `status`,
`created_at`, `resolved_at`, `duplicate_group_key`, `is_duplicate` y
`duplicate_of`; `sla` responde con `elapsed_minutes`, `allowed_minutes`,
`remaining_minutes`, `is_breached`, `requires_escalation` y `window`.

### HTTP

```
POST /api/v1/incidents                      → 201
GET  /api/v1/incidents/{incident_id}/sla    → 200
```

El alta acepta `created_at` opcional y responde `201` aunque haya duplicados.
La auditoría acepta `reference_time` opcional, responde `404` si el incidente no
existe y congela el cómputo en `resolved_at` cuando es terminal.

### Errores estables

| HTTP | CLI | `code` | Causa |
|---|---|---|---|
| 422 | 2 | `CREATE_*` | Identificador, texto, título o fecha inválidos |
| 422 | 2 | `CREATE_SOLICITUD_INVALIDA` | Campo o parámetro fuera del contrato |
| 409 | 1 | `CREATE_ID_CONFLICTO` | El identificador ya está almacenado (sin sobrescribir) |
| 422 | 2 | `SLA_REFERENCIA_INVALIDA` / `SLA_SOLICITUD_INVALIDA` | Fecha o parámetro inválidos |
| 422 | 1 | `SLA_REFERENCIA_INCONSISTENTE` | Referencia anterior a la creación |
| 409 | 1 | `SLA_DATOS_INCONSISTENTES` | Severidad, estado, equipo o fechas incoherentes |
| 404 | 1 | `SLA_INCIDENTE_NO_ENCONTRADO` | El incidente no existe |

Contratos y guía de validación:
[`specs/003-incident-lifecycle-sla/`](specs/003-incident-lifecycle-sla/).

---

## 5. H004 · Runtime PostgreSQL en contenedores

Añade un adaptador PostgreSQL (`psycopg[binary]`, sin ORM), la selección de motor
por `DATABASE_URL`, una salud real por petición con paridad HTTP/CLI y el
despliegue de referencia con Docker Compose (ADR-004 y ADR-008).

### Salud del servicio

```bash
uv run python -m src.adapters.inbound.cli health   # 0 conectado / 1 no disponible
curl -i http://127.0.0.1:8000/health               # 200 / 503
docker compose exec api python -m src.adapters.inbound.cli health
```

| Estado | HTTP | Cuerpo exacto | CLI |
|---|---|---|---|
| Conectado | 200 | `{"status": "ok", "database": "connected"}` | mismo JSON, salida 0 |
| No disponible | 503 | `{"status": "error", "database": "unavailable"}` | mismo JSON, salida 1 |
| Configuración inválida | — | — | `CONFIG_DATABASE_URL_INVALIDA` en stderr, salida 2 |

La salud se evalúa en cada petición (`SELECT 1`), con `Cache-Control: no-store`,
sin caché y sin DDL; nunca responde 500 por una caída. Una configuración de motor
inválida (vacía, `postgres://` u otro esquema) impide arrancar la API y no cae a
memoria.

### Despliegue de referencia

```bash
docker compose up -d --build --wait
curl -i http://127.0.0.1:8000/health
docker compose ps
docker compose stop db      # /health → 503; la API sigue en ejecución
docker compose start db     # /health → 200 en ≤ 5 s, sin reiniciar la API
docker compose down         # conserva el volumen incidentops_pgdata
docker compose down -v      # eliminación explícita de los datos
```

- `db`: `postgres:16-alpine`, volumen nombrado `incidentops_pgdata` sobre
  `PGDATA`, healthcheck `pg_isready` y sin puertos publicados al host.
- `api`: build desde `Dockerfile` multietapa (`python:3.12-slim`, `uv sync
  --frozen --no-dev`, usuario UID/GID 10001), `depends_on: service_healthy`,
  healthcheck sobre `/health` y una sola réplica.
- Credenciales por entorno con marcadores en `.env.example`; `.env` está
  ignorado por Git y una contraseña con caracteres especiales debe codificarse
  para URL.
- Verificación automatizada: `uv run python tools/verify_runtime.py --compose
  --resiliencia` (arranque ordenado, 200 → 503 → 200, persistencia y latencias).

Contratos y guía de validación:
[`specs/004-postgres-container-runtime/`](specs/004-postgres-container-runtime/).

---

## 6. H005 · Recuperación semántica, duplicados asistidos y MCP

Añade un índice semántico sobre pgvector detrás de puertos, una verificación de
duplicados asistida por LLM con reserva determinista y un tercer adaptador de
entrada MCP. El índice es una **proyección derivada**: si el proveedor falla, el
alta sigue funcionando con la regla estructural de H003 y el veredicto queda
auditado en su `strategy`.

### Cuándo se activa

| Configuración | Índice semántico | Detección de duplicados | `search_similar_incidents` |
|---|---|---|---|
| SQLite o memoria | No | Estructural (H003) | 503 |
| PostgreSQL sin `GEMINI_API_KEY` | No | Estructural (H003) | 503 |
| PostgreSQL con `GEMINI_API_KEY` | Sí | LLM + reserva estructural | Resultados |

Variables: `GEMINI_API_KEY`, `GEMINI_MODEL` y `GEMINI_EMBEDDING_MODEL`. El adaptador
ejecuta `CREATE EXTENSION IF NOT EXISTS vector` de forma perezosa en la primera
operación semántica; si el rol no tiene privilegios, la indexación y la búsqueda
fallan y degradan a la heurística, y la extensión debe habilitarse a mano.

```bash
docker compose exec db psql -U incidentops -d incidentops -c "CREATE EXTENSION IF NOT EXISTS vector"
```

### Canal MCP sobre stdio

```bash
uv run python -m src.adapters.inbound.mcp_server
```

Seis herramientas sobre el mismo `IncidentService`: `triage_incident`,
`create_incident`, `get_active_incidents_summary`, `evaluate_incident_sla`,
`search_similar_incidents` y `check_health`. `stdout` pertenece en exclusiva al
JSON-RPC y todo diagnóstico va a `stderr`.

`search_similar_incidents` es de solo lectura y acepta `query`, `limit` (5 por
defecto) y `only_open` (`true` por defecto):

```json
{"query": "pasarela de pagos caída", "limit": 5, "only_open": true}
```

Devuelve `total` e `incidents`, cada uno con `incident_id`, `title`, `component`,
`status`, `similarity_score` y `snippet`. REST y CLI no publican esta capacidad.

### Errores estables

| HTTP equivalente | `code` | Causa |
|---|---|---|
| 422 | `SEARCH_CONSULTA_VACIA` | `query` vacío o solo espacios |
| 422 | `SEARCH_LIMITE_INVALIDO` | `limit` no es un entero mayor o igual a 1 |
| 503 | `SEARCH_ALMACEN_NO_DISPONIBLE` | Índice no configurado o no disponible |
| 500 | `SEARCH_ERROR_INTERNO` | Fallo inesperado sin detalles internos |

### Estrategias del veredicto de duplicados

| `strategy` | Cuándo |
|---|---|
| `semantic_verified` | Gemini verificó los candidatos recuperados |
| `semantic_short_circuit` | El índice no devolvió candidatos sobre el umbral 0.50 |
| `heuristic_fallback` | Índice, cuota, timeout o clave ausente: se aplica H003 |

La estrategia vive en `DuplicateDetectionResult` y se audita en el resultado del
servicio; el documento del alta expone `is_duplicate` y `duplicate_of` y no
persiste la estrategia ni añade columnas.

Evidencia: [ADR-010](docs/adr/010-indice-semantico-pgvector.md) y el registro de
trazabilidad [`specs/005-semantic-incident-index/`](specs/005-semantic-incident-index/README.md).

---

## 7. H006 · Triaje agéntico con contexto histórico y respaldo determinista

Añade el puerto `TriageClassifierPort` y dos implementaciones intercambiables: un
agente de LangGraph con Gemini que recupera incidentes parecidos como contexto de
sólo lectura y propone severidad, componente y equipo; y una fachada determinista
sobre `classify_impact` que actúa como respaldo. El triaje es **de sólo lectura**:
no persiste el resultado, no escribe el índice semántico, no modifica incidentes y
no decide `duplicate_group_key`.

El puerto vive en `src/application/ports.py`; el agente y la fachada en
`src/adapters/outbound/langgraph_triage_agent.py`, con imports perezosos de
LangGraph y LangChain; la composición sigue siendo única en
`src/adapters/outbound/factory.py`, que lee `GEMINI_API_KEY` una sola vez. Los
tres canales publican el mismo documento de
`src/adapters/inbound/triage_contract.py`.

### Cuándo se activa

| `DATABASE_URL` | `GEMINI_API_KEY` | Clasificador | Almacén semántico | Detector de duplicados |
|---|---|---|---|---|
| ausente / SQLite / memoria | ausente o vacía | `RuleBasedTriageClassifier` | No | Estructural (H003) |
| ausente / SQLite / memoria | presente | `LangGraphTriageAgent` | No (recuperación omitida) | Estructural (H003) |
| PostgreSQL | ausente o vacía | `RuleBasedTriageClassifier` | No | Estructural (H003) |
| PostgreSQL | presente | `LangGraphTriageAgent` | Proxy perezoso compartido | LLM + reserva estructural |

### Campos nuevos

`strategy` (en el triaje) y `triage_strategy` (en el alta) sólo admiten
`"langgraph_agent"` y `"heuristic_fallback"`. El valor interno `"heuristic"` del
`dataclass` del dominio no se publica: el contrato de transporte lo rechaza.
`similar_incident_ids` es la lista de hasta tres identificadores históricos
—abiertos o resueltos— sin repetir, en orden de similitud descendente y sin el
propio incidente. Ninguno de los dos se persiste ni exige columnas nuevas.

La recuperación de contexto usa `only_open=False`, `limit=3` y
`min_similarity=0.45`, se acota a 4 s en un hilo demonio y su fallo sólo deja la
lista vacía, sin degradar la estrategia. El proveedor se construye con
`temperature=0`, `timeout=15` y `max_retries=0`; sin credencial, con error, con
tiempo agotado o con una propuesta fuera del catálogo cerrado, la operación
responde con `heuristic_fallback` dentro del presupuesto de SC-007.

```bash
# Sin GEMINI_API_KEY: respaldo determinista, salida 0
uv run python -m src.adapters.inbound.cli triage --incident-id INC-6001 \
  --raw-text "La pasarela de pagos no responde: ningún comercio puede cobrar."

# Entrada inválida de aplicación: salida 1 y TRIAGE_TEXTO_VACIO en stderr
uv run python -m src.adapters.inbound.cli triage --incident-id INC-6001 --raw-text "   "
```

Evidencia: [ADR-011](docs/adr/011-agente-triaje-langgraph-con-fallback.md) y
[`specs/006-langgraph-triage-agent/`](specs/006-langgraph-triage-agent/tasks.md).

---

## 8. Pruebas, fronteras y rendimiento

```bash
uv run pytest -v
uv run ruff check src/
```

La suite cubre H001, H002, H003, H004, H005 y H006: escenarios BDD de cada
especificación, fronteras de SLA y de similitud en `tests/domain/`, alta,
auditoría, duplicados y salud en `tests/application/test_services.py`, migración,
conflicto, índice y microsegundos en
`tests/adapters/test_sqlite_repository.py`, la matriz de `DATABASE_URL` en
`tests/adapters/test_factory.py`, la paridad de motores en
`tests/contract/test_repository_contract.py` (PostgreSQL se omite sin
`TEST_POSTGRES_URL`) y la salud HTTP/CLI en
`tests/test_spec_004_runtime_health.py`, `tests/adapters/test_api.py`,
`tests/adapters/test_cli.py`, `tests/test_spec_002_summary.py` y
`tests/test_spec_003_lifecycle_sla.py`. La capa semántica y el canal MCP se
cubren sin red ni Gemini en `tests/adapters/test_pgvector_semantic_store.py`,
`tests/adapters/test_langgraph_duplicate_detector.py`,
`tests/adapters/test_mcp_server.py`, `tests/application/test_ports.py`,
`tests/domain/test_semantic_models.py` y
`tests/test_week3_mcp_and_dedup_agent.py`; la trazabilidad de H005 está en
[`specs/005-semantic-incident-index/`](specs/005-semantic-incident-index/README.md).
El triaje agéntico de H006 se cubre sin red, sin Gemini, sin PostgreSQL y sin
Docker en `tests/test_spec_006_triage_agent.py` (E-01…E-07 y paridad
REST/CLI/MCP) y `tests/adapters/test_langgraph_triage_agent.py` (recuperación,
plazo, validación del catálogo, respaldo y prompt); la matriz de composición se
prueba en `tests/adapters/test_factory.py` y la conformidad estructural del
puerto en `tests/application/test_ports.py`. La trazabilidad de H006 está en
[`specs/006-langgraph-triage-agent/`](specs/006-langgraph-triage-agent/tasks.md).

Prueba de contrato contra PostgreSQL real (opcional, fuera de la suite base):

```bash
export TEST_POSTGRES_URL="postgresql://incidentops:incidentops_local@127.0.0.1:5432/incidentops"
uv run pytest -q tests/contract/test_repository_contract.py
```

Benchmarks (no forman parte de `pytest` y no hacen aserciones de tiempo):

```bash
# Resumen filtrado sobre 10.000 activos, con plan de consulta,
# p95 del alta y de la auditoría, y plan de idx_incidents_dup_key
uv run python -m src.adapters.outbound.sqlite_repository --records 10000 --iterations 20

# Extremo a extremo por HTTP y CLI
uv run python tools/benchmark_summary.py --records 10000 --iterations 20
```

El motor histórico de triaje queda archivado en `legacy/triage_rules.py` como
evidencia: no se importa, no se modifica y no es fuente de verdad.

---

## 9. Governanza documental

- Constitución técnica: [`docs/constitution.md`](docs/constitution.md) y
  [`.specify/memory/constitution.md`](.specify/memory/constitution.md) (versión
  **1.4.0**).
- Hoja de ruta: [`docs/ROADMAP.md`](docs/ROADMAP.md).
- ADR: [`docs/adr/`](docs/adr/).
- Guía operativa para agentes: [`AGENTS.md`](AGENTS.md).
