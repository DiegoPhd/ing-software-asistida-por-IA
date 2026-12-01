# Contrato de consola · `triage`

**Comando**: `uv run python -m src.adapters.inbound.cli triage`

**Naturaleza**: sólo lectura; delega en `IncidentService.triage_incident` y escribe JSON en
`stdout`. No clasifica, no calcula SLA y no importa el adaptador HTTP.

## Opciones

| Opción | Obligatorio | Regla |
|---|---:|---|
| `--incident-id` | No | Recortado; no vacío; máximo 64 caracteres. Puede venir en `--file` |
| `--raw-text` | Una fuente | Texto del reporte; `-` lee `stdin`; no vacío; máximo 10 000 caracteres |
| `--file` | Una fuente | JSON con un único objeto `{incident_id, raw_text}` |

`--raw-text` y `--file` son mutuamente excluyentes; indicar ambos o ninguno es
`TRIAGE_FUENTE_TEXTO_INVALIDA`. El identificador de `--file` debe coincidir con `--incident-id` si
se indican ambos; si no, `TRIAGE_ID_CONFLICTO`.

## Salida

`stdout` contiene únicamente el documento de [triage.schema.json](./triage.schema.json), con los
ocho campos. `stderr` contiene diagnósticos o el `problem+json` de error.

```json
{
  "incident_id": "INC-6005",
  "severity": "P0",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "rationale": "Triaje basado en impacto. Componente: payments-gateway, Severidad: P0, Equipo: Backend-Core.",
  "duplicate_group_key": null,
  "strategy": "heuristic_fallback",
  "similar_incident_ids": []
}
```

## Códigos de salida

| Salida | Cuándo | Dónde escribe |
|---:|---|---|
| `0` | Clasificación producida, sea agéntica o de respaldo | Documento en `stdout` |
| `1` | `ValidationError` de la aplicación: identificador o texto vacío/demasiado largo | `problem+json` en `stderr`, sin documento |
| `2` | Error de fuente o de argumentos del adaptador (`TRIAGE_FUENTE_TEXTO_INVALIDA`, `TRIAGE_ARCHIVO_INVALIDO`, `TRIAGE_ID_CONFLICTO`) o configuración inválida | `problem+json` en `stderr`, sin documento |

**Nota de contrato**: E-04/FR-014 fijan la salida `1` para el triaje con entrada inválida de
aplicación (por ejemplo, `incident_id` vacío o `--incident-id` omitido). Los errores propios del
adaptador de consola conservan la salida `2` de H001. Los códigos estables (`TRIAGE_ID_VACIO`,
`TRIAGE_TEXTO_VACIO`, etc.) no cambian; es una de las dos excepciones declaradas en FR-017/SC-006,
no una excepción registrada sólo en el PR.

La degradación del proveedor no cambia el código de salida: sigue siendo `0` y sólo cambia el valor
de `strategy`.

## Ejemplos

Sin clave (respaldo determinista):

```powershell
uv run python -m src.adapters.inbound.cli triage `
  --incident-id INC-6005 `
  --raw-text "La pasarela de pagos no responde: ningún comercio puede cobrar."
```

Desde `stdin`:

```powershell
"El checkout no completa pagos desde esta mañana." | `
  uv run python -m src.adapters.inbound.cli triage --incident-id INC-6005 --raw-text -
```

Entrada inválida:

```powershell
uv run python -m src.adapters.inbound.cli triage --incident-id INC-6005 --raw-text "   "
# salida 1; stderr con TRIAGE_TEXTO_VACIO; stdout vacío
```

Sin `--incident-id`, la consola trata el identificador como vacío: salida `1` y
`TRIAGE_ID_VACIO` en `stderr`.

## Reglas de paridad

- Para el mismo reporte y el mismo historial, el documento coincide con el de HTTP y MCP en
  `severity`, `component`, `recommended_team`, `strategy` y `similar_incident_ids`.
- Las diferencias permitidas son el sobre: `stdout`/`stderr`, formato de impresión y códigos de
  salida.
- La estrategia y los IDs no se recalculan en la consola: vienen del mismo `TriageResult`.
