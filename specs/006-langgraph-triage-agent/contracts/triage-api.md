# Contrato HTTP · Triaje enriquecido

**Método y ruta**: `POST /api/v1/incidents/triage`

**Naturaleza**: operación de **sólo lectura**. No registra el incidente, no escribe el índice
semántico, no modifica otros incidentes y no decide `duplicate_group_key`.

## Cuerpo de la petición

`application/json`, campos desconocidos rechazados.

| Campo | Tipo | Obligatorio | Regla |
|---|---|---:|---|
| `incident_id` | texto | Sí | Recortado; no vacío; máximo 64 caracteres |
| `raw_text` | texto | Sí | Texto original; recortado para validar; no vacío; máximo 10 000 caracteres |

```json
{
  "incident_id": "INC-6001",
  "raw_text": "No podemos cobrar a nadie: el checkout se queda cargando y ningún cliente completa su compra."
}
```

## Respuesta 200

Documento de [triage.schema.json](./triage.schema.json).

| Campo | Tipo | Significado |
|---|---|---|
| `incident_id` | texto | Identificador del reporte |
| `severity` | `P0`–`P3` | Severidad del catálogo cerrado |
| `component` | texto | Componente del catálogo cerrado |
| `recommended_team` | texto | Equipo derivado del componente |
| `rationale` | texto | Justificación legible |
| `duplicate_group_key` | nulo | Reservado; el triaje no lo decide |
| `strategy` | texto | `langgraph_agent` o `heuristic_fallback` en las operaciones publicadas |
| `similar_incident_ids` | lista de texto | Hasta 3 referencias, sin repetir y sin el propio incidente |

Vía agéntica disponible:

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

Respaldo determinista (sin clave, proveedor caído, timeout o propuesta fuera del catálogo):

```json
{
  "incident_id": "INC-6001",
  "severity": "P0",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "rationale": "Triaje basado en impacto. Componente: payments-gateway, Severidad: P0, Equipo: Backend-Core.",
  "duplicate_group_key": null,
  "strategy": "heuristic_fallback",
  "similar_incident_ids": []
}
```

La degradación **no** cambia el estado de éxito: sigue siendo `200`. Sólo cambia `strategy` y, si
no había contexto disponible, la lista vacía.

## Errores

Todos usan `application/problem+json` con `type`, `title`, `status`, `detail`, `code` y `errors[]`.

| HTTP | `code` | Causa |
|---|---|---|
| 422 | `TRIAGE_ID_VACIO` | Identificador vacío o sólo espacios |
| 422 | `TRIAGE_ID_DEMASIADO_LARGO` | Identificador de más de 64 caracteres |
| 422 | `TRIAGE_TEXTO_VACIO` | Texto vacío o sólo espacios |
| 422 | `TRIAGE_TEXTO_DEMASIADO_LARGO` | Texto de más de 10 000 caracteres |
| 422 | `TRIAGE_SOLICITUD_INVALIDA` | Campo desconocido en el cuerpo, parámetro de consulta desconocido o repetido, cuerpo no conforme o JSON inválido |
| 500 | `TRIAGE_ERROR_INTERNO` | Fallo inesperado; no expone detalles internos |

La validación de entrada ocurre **antes** de invocar al agente y antes de tocar el almacenamiento.
Una entrada vacía no produce documento parcial ni clasificación.

## Reglas de paridad

- La CLI (`triage`) y la herramienta MCP (`triage_incident`) devuelven los mismos valores para el
  mismo reporte y el mismo historial. Sólo cambia el sobre del canal. Los tres canales publican el
  mismo `TriageResponse` de `triage_contract.py`.
- `strategy` es obligatoria: una degradación nunca es silenciosa.
- `similar_incident_ids` es una lista JSON; una lista vacía es válida.
- Las referencias históricas son sólo contexto: no cambian por sí mismas la severidad, el
  componente ni el equipo, no marcan duplicados y no modifican incidentes previos.
- Un fallo del índice semántico no degrada la estrategia: la lista queda vacía y se continúa.
