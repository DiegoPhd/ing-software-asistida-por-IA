# Contrato MCP · `triage_incident`

**Herramienta**: `triage_incident` del servidor `incidentops` (transporte stdio)

**Naturaleza**: sólo lectura; traduce la llamada a `IncidentService.triage_incident` y devuelve el
mismo documento que REST y CLI. No persiste, no indexa, no detecta duplicados reales y no decide
`duplicate_group_key`.

## Firma

| Argumento | Tipo | Obligatorio | Regla |
|---|---|---:|---|
| `incident_id` | texto | Sí | Recortado; no vacío; máximo 64 caracteres; no necesita existir en la base |
| `raw_text` | texto | Sí | No vacío ni sólo espacios; máximo 10 000 caracteres |

## Resultado

Diccionario con las claves del documento de [triage.schema.json](./triage.schema.json):

- `incident_id`, `severity`, `component`, `recommended_team`, `rationale`,
  `duplicate_group_key` (siempre `null` aquí).
- `strategy`: `"langgraph_agent"` o `"heuristic_fallback"` en las operaciones publicadas.
- `similar_incident_ids`: lista de hasta 3 identificadores, sin repetir y sin el propio incidente;
  vacía si no hay contexto o el índice no está disponible.

```json
{
  "incident_id": "INC-6001",
  "severity": "P0",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "rationale": "La caída total del cobro impide completar compras a todos los clientes.",
  "duplicate_group_key": null,
  "strategy": "langgraph_agent",
  "similar_incident_ids": ["INC-4101", "INC-4102"]
}
```

## Errores

Se devuelven como `ToolError` con el documento `problem+json` serializado y el `status` equivalente
al canal REST.

| Equivalente HTTP | `code` | Causa |
|---|---|---|
| 422 | `TRIAGE_ID_VACIO` | Identificador vacío o sólo espacios |
| 422 | `TRIAGE_ID_DEMASIADO_LARGO` | Identificador de más de 64 caracteres |
| 422 | `TRIAGE_TEXTO_VACIO` | Texto vacío o sólo espacios |
| 422 | `TRIAGE_TEXTO_DEMASIADO_LARGO` | Texto de más de 10 000 caracteres |
| 422 | `CONFIG_DATABASE_URL_INVALIDA` | `DATABASE_URL` mal configurada al construir el servicio |
| 500 | `TRIAGE_ERROR_INTERNO` | Fallo inesperado; no expone traza |

- La herramienta no falla por conexión: el triaje no escribe en la base de datos ni exige que las
  tablas del ciclo de vida existan. Un fallo del índice semántico no produce error; sólo deja
  `similar_incident_ids` vacía y mantiene la estrategia.
- La degradación del proveedor tampoco es un error de herramienta: devuelve un resultado válido con
  `strategy="heuristic_fallback"`.

## Diagnóstico y canal

- `stdout` pertenece en exclusiva al protocolo JSON-RPC: todos los diagnósticos del agente y del
  servidor van a `stderr` mediante `_log`.
- La herramienta no imprime nada por `stdout` ni usa `print`.

## Docstring de la herramienta

El docstring detallado de `triage_incident` debe describir:

- Qué hace: clasifica por impacto real, con o sin memoria semántica, sin persistir.
- `strategy`: `"langgraph_agent"` cuando clasifica la vía agéntica; `"heuristic_fallback"` cuando
  falta la credencial, el proveedor falla o agota el tiempo, o su propuesta no respeta el catálogo.
- `similar_incident_ids`: referencias históricas de sólo lectura, máximo 3, sin el propio
  incidente; vacía sin almacén o si el índice falla.
- Que la operación no crea, modifica ni consulta incidentes por identificador y que
  `duplicate_group_key` siempre llega `null`.
- Los errores estables de la tabla anterior.

La herramienta `create_incident` debe documentar además `triage_strategy` y
`similar_incident_ids` en su resultado, sin presentarlos como datos persistidos.

## Reglas de paridad

- Para el mismo reporte y el mismo historial, el resultado coincide con HTTP y CLI en los cinco
  valores de negocio: severidad, componente, equipo, estrategia e identificadores de contexto.
- La herramienta comparte `IncidentService.triage_incident` con los otros canales; no elige la
  estrategia ni duplica reglas.
