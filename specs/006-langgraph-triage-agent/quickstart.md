# Quickstart · Triaje agéntico con contexto histórico y respaldo determinista (H006)

**Fecha**: 2026-12-01 | **Spec**: [spec.md](./spec.md) | **Contratos**: [contracts/](./contracts/)

Esta guía valida el comportamiento observable de H006 **sin clave, sin red, sin Docker y sin
PostgreSQL**. El agente real se ejercita opcionalmente al final; la suite de aceptación nunca lo
hace.

## 1. Preparación

```powershell
uv sync --frozen
```

- No se añaden dependencias: `langgraph`, `langchain-google-genai`, `pgvector` y `mcp` ya están en
  `pyproject.toml` y `uv.lock`.
- `uv sync --frozen` no debe modificar `uv.lock`. Si fallara por una dependencia ausente, se
  justifica en el PR antes de tocar el lock.

## 2. Suite offline de la capacidad

```powershell
uv run pytest tests/test_spec_006_triage_agent.py -v
uv run pytest tests/adapters/test_langgraph_triage_agent.py -v
```

**Esperado**: verde, sin acceso a red, sin Gemini, sin PostgreSQL y sin Docker. La fixture de
`tests/conftest.py` retira `GEMINI_API_KEY` aunque esté definida en la máquina; las pruebas que
simulan la clave la fijan dentro del test.

Cobertura mínima:

| Escenario | Qué demuestra |
|---|---|
| E-01 | Un reporte parafraseado de caída de cobros se clasifica P0/payments-gateway/Backend-Core por la vía agéntica |
| E-02 | El contexto histórico aparece acotado a 3, sin repetidos, ordenado y sin el propio incidente |
| E-03 | Sin proveedor, con error, timeout o literal inválido, la respuesta es válida y `heuristic_fallback` |
| E-04 | La entrada vacía se rechaza antes del agente y del almacenamiento en HTTP, CLI y MCP |
| E-05 | REST, CLI y MCP devuelven la misma estrategia y los mismos IDs |
| E-06 | El alta publica `triage_strategy` y `similar_incident_ids` sin persistirlos |
| E-07 | Los campos, rutas, comandos y códigos anteriores conservan su significado |

## 3. Degradación determinista por consola (sin clave)

Con `GEMINI_API_KEY` sin definir o vacía, la composición inyecta `RuleBasedTriageClassifier`.

```powershell
$env:PYTHONIOENCODING='utf-8'
uv run python -m src.adapters.inbound.cli triage `
  --incident-id INC-6001 `
  --raw-text "La pasarela de pagos no responde: ningún comercio puede cobrar."
```

**Esperado**: salida `0`, JSON en `stdout` con `severity: "P0"`, `component:
"payments-gateway"`, `recommended_team: "Backend-Core"`, `strategy: "heuristic_fallback"` y
`similar_incident_ids: []`. En `stderr` no hay trazas.

Comprobación de entrada inválida (E-04):

```powershell
uv run python -m src.adapters.inbound.cli triage --incident-id INC-6005 --raw-text "   "
```

**Esperado**: salida `1`, sin documento en `stdout` y `problem+json` en `stderr` con
`TRIAGE_TEXTO_VACIO`. Sin `--incident-id` la consola trata el identificador como vacío: salida `1` y
`TRIAGE_ID_VACIO`. Los errores de fuente (`--raw-text` y `--file` a la vez, archivo ilegible) siguen
saliendo `2`.

## 4. Triaje por HTTP (dobles en memoria, sin red)

```powershell
uv run uvicorn src.adapters.inbound.api.app:app --reload --port 8000
```

En otra terminal:

```powershell
curl -s -X POST http://127.0.0.1:8000/api/v1/incidents/triage `
  -H "Content-Type: application/json" `
  -d '{"incident_id":"INC-6001","raw_text":"La pasarela de pagos no responde: ningún comercio puede cobrar."}'
```

**Esperado**: `200` con el documento de [contracts/triage.schema.json](./contracts/triage.schema.json):
los ocho campos, `strategy` obligatoria (`langgraph_agent` o `heuristic_fallback`) y
`similar_incident_ids` como lista (posiblemente vacía). Sin clave, `strategy` es
`"heuristic_fallback"`; el estado de éxito no cambia.

Entrada inválida:

```powershell
curl -i -X POST http://127.0.0.1:8000/api/v1/incidents/triage `
  -H "Content-Type: application/json" `
  -d '{"incident_id":"INC-6001","raw_text":"   "}'
```

**Esperado**: `422` con `application/problem+json` y `TRIAGE_TEXTO_VACIO`; el agente y el
almacenamiento no se tocan.

## 5. Alta enriquecida

```powershell
curl -s -X POST http://127.0.0.1:8000/api/v1/incidents `
  -H "Content-Type: application/json" `
  -d '{"incident_id":"INC-6006","raw_text":"No podemos cobrar: el checkout queda cargando.","created_at":"2026-12-01T10:00:00"}'
```

**Esperado**: `201` con todos los campos vigentes más `triage_strategy` y `similar_incident_ids`.
`duplicate_group_key` conserva su semántica (nulo si no hay equivalentes). La estrategia y los IDs
**no** aparecen en `incidents` ni en el índice: sólo en la respuesta.

Por consola:

```powershell
uv run python -m src.adapters.inbound.cli create `
  --incident-id INC-6006 `
  --raw-text "No podemos cobrar: el checkout queda cargando." `
  --created-at 2026-12-01T10:00:00
```

**Esperado**: mismo documento que HTTP para la misma entrada y el mismo `created_at`.

## 6. Herramienta MCP

La herramienta `triage_incident` se valida con `create_server(servicio)` y `call_tool`, sin stdio ni
red. En una prueba o en un REPL:

```python
import asyncio, json
from src.adapters.inbound.mcp_server import create_server
from src.adapters.outbound.langgraph_triage_agent import RuleBasedTriageClassifier
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.services import IncidentService

servicio = IncidentService(
    SQLiteIncidentRepository(":memory:"),
    triage_classifier=RuleBasedTriageClassifier(),
)
servidor = create_server(servicio)
resultado = asyncio.run(servidor.call_tool("triage_incident", {
    "incident_id": "INC-6005",
    "raw_text": "La pasarela de pagos no responde: ningún comercio puede cobrar.",
}))
print(json.loads(resultado.content[0].text))
```

**Esperado**: el mismo documento que REST y CLI, con `strategy` y `similar_incident_ids`. Una
entrada vacía produce un `ToolError` con `problem+json` y `TRIAGE_ID_VACIO`; `stdout` del servidor
MCP permanece reservado al protocolo.

Para arrancar el servidor real por stdio:

```powershell
uv run python -m src.adapters.inbound.mcp_server
```

No se ejecuta en la suite: el transporte se prueba con `call_tool`.

## 7. Comportamiento con `GEMINI_API_KEY` (opcional y real)

- La clave **no** es requisito de arranque. Sin clave, todo sigue funcionando con
  `heuristic_fallback`.
- Con clave y SQLite/memoria, el agente se inyecta y la recuperación se omite (`similar_incident_ids`
  vacío); la estrategia es `"langgraph_agent"` si la propuesta es válida.
- Con clave y PostgreSQL + índice, además aparecen hasta tres referencias históricas.
- La operación real consume cuota y envía el texto del incidente al proveedor. La política de
  redacción y retención sigue siendo deuda de ADR-011: no se usa con datos reales sin un ADR previo.
- Un timeout de 15 s o un error del proveedor degrada a `"heuristic_fallback"` sin romper el canal.

## 8. Validación de fronteras y de la compatibilidad

```powershell
uv run ruff check src/
uv run pytest -q
```

**Esperado**:

- Ruff sin errores, incluidas las prohibiciones de LangGraph/LangChain en dominio, aplicación,
  inbound y api.
- La suite completa en verde sin red, sin base real y sin Docker.
- H001–H005 conservan sus campos, rutas, comandos, herramientas y códigos estables. Las únicas
  actualizaciones de pruebas existentes son de forma: dos claves aditivas en la aserción del
  documento de alta y la salida `1` del triaje de la CLI fijada por E-04.
- El JSON schema de 003 valida el documento de alta enriquecido; el de 002 no cambia porque el
  resumen no publica triaje.

## 9. Checklist de cierre

- [ ] `uv sync --frozen` sin cambios en `uv.lock`.
- [ ] `uv run pytest tests/test_spec_006_triage_agent.py -v` verde y offline.
- [ ] `uv run pytest -q` verde completo.
- [ ] `uv run ruff check src/` limpio.
- [ ] Los tres canales publican `strategy`/`triage_strategy` y `similar_incident_ids` con los mismos
      valores.
- [ ] Sin clave, toda operación de triaje responde con `heuristic_fallback`; con clave y salida
      inválida, también.
- [ ] El triaje y la recuperación no escriben en `incidents` ni en `incident_embeddings`.
- [ ] Constitución 1.4.0 y ADR-011 enmendados en este mismo cambio (ya aplicado).
