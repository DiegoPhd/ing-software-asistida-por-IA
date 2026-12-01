# Delta de contrato · Alta enriquecida

**Documento base**: [../../003-incident-lifecycle-sla/contracts/incident-created.schema.json](../../003-incident-lifecycle-sla/contracts/incident-created.schema.json)

**Canales**: `POST /api/v1/incidents` (`201`), `cli create`, herramienta MCP `create_incident`.

H006 **no renombra, no retira y no reinterpreta** ningún campo del alta de H003. Añade dos campos
aditivos y obligatorios, calculados por el triaje que clasifica el alta y **nunca persistidos**.

## Campos añadidos

Ambos son **sólo de respuesta**: `CreateIncidentRequest` conserva `extra="forbid"`, así que
enviarlos en el cuerpo produce `422 CREATE_SOLICITUD_INVALIDA`.

| Campo | Tipo JSON | Obligatorio | Regla |
|---|---|---:|---|
| `triage_strategy` | string | Sí | Mismos literales y semántica que `strategy` del triaje: `"langgraph_agent"` o `"heuristic_fallback"` |
| `similar_incident_ids` | array de string | Sí | Mismo contrato: máximo 3, sin repetir, orden de similitud descendente y sin el propio incidente; puede ser `[]` |

Los once campos vigentes (`incident_id`, `title`, `component`, `severity`, `recommended_team`,
`status`, `created_at`, `resolved_at`, `duplicate_group_key`, `is_duplicate`, `duplicate_of`)
conservan nombre, tipo, significado y valores.

## Ejemplo

Alta sin duplicados, con la vía agéntica disponible y dos antecedentes parecidos:

```json
{
  "incident_id": "INC-6006",
  "title": "No podemos cobrar: el checkout queda cargando",
  "component": "payments-gateway",
  "severity": "P0",
  "recommended_team": "Backend-Core",
  "status": "OPEN",
  "created_at": "2026-12-01T10:00:00",
  "resolved_at": null,
  "duplicate_group_key": null,
  "is_duplicate": false,
  "duplicate_of": [],
  "triage_strategy": "langgraph_agent",
  "similar_incident_ids": ["INC-4101", "INC-4102"]
}
```

Sin credencial o con el proveedor caído, el mismo alta responde con
`triage_strategy: "heuristic_fallback"` y los campos anteriores idénticos. La degradación no cambia
`201`, el código de salida `0` ni el resultado de MCP.

## Invariantes

- `triage_strategy` y `similar_incident_ids` **no** se añaden a `incidents`, no tienen columna y no
  se recuperan después desde la base: se recalculan en cada operación (FR-019).
- `similar_incident_ids` es contexto informativo. **No** decide `duplicate_group_key`, no marca
  `is_duplicate` y no sustituye la detección de duplicados de H003/H005 (FR-013).
- `duplicate_group_key`, `is_duplicate` y `duplicate_of` conservan exactamente su semántica actual.
- La única escritura del alta sigue siendo el `INSERT` estricto del incidente nuevo. La consulta de
  contexto es de sólo lectura y no escribe el índice.
- Los tres canales comparten `IncidentService.create_incident` y la misma
  `IncidentCreationResult`; no recalculan la estrategia ni los IDs.

## Paridad

Para la misma entrada, el mismo historial y el mismo `created_at`:

- HTTP, CLI y MCP coinciden en todos los campos del documento, incluidos los dos nuevos.
- Las diferencias permitidas son el sobre del canal: estado HTTP, cabeceras, formato de salida y
  códigos de salida.
- Un alta con contexto histórico no fusiona, no reasigna y no modifica incidentes previos.

## Compatibilidad

- Los consumidores de H003 que ignoran campos desconocidos siguen funcionando: el cambio es
  aditivo.
- Las pruebas de H003 que comparan el documento completo añaden las dos claves nuevas; ningún
  valor anterior cambia. Es la única actualización de forma registrada en el PR.
- Los códigos de error del alta (`CREATE_*`) y sus estados HTTP no cambian. La degradación del
  proveedor no produce un error nuevo.
