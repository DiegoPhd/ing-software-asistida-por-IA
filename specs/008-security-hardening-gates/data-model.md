# Modelo de Datos · Endurecimiento de seguridad de los adaptadores (H008)

**Fecha**: 2026-12-13 | **Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) |
**Investigación**: [research.md](./research.md)

H008 **no añade tablas, columnas, índices ni migraciones**. Los objetos de este documento son
valores en memoria, documentos de transporte o artefactos de evidencia; ninguno se persiste en
`incidents` ni en `incident_embeddings`. La única escritura del sistema sigue siendo el `INSERT`
estricto de diez columnas del alta.

```mermaid
flowchart LR
    R["Reporte (raw_text)"] --> G["GuardrailAssessment<br/>detección + saneado"]
    C["Candidato RAG<br/>título + fragmento"] --> G
    G -->|sin directiva| A["Propuesta del agente<br/>severity/component/team"]
    G -->|directiva detectada| F["RuleBasedTriageClassifier<br/>reserva determinista"]
    K["classify_impact<br/>suelo de severidad"] --> V{"¿propuesta >= suelo?"}
    A --> V
    V -->|sí| T["TriageResult<br/>strategy=langgraph_agent"]
    V -->|no| F
    F --> T2["TriageResult<br/>strategy=heuristic_fallback"]
    T --> D["Documento de transporte<br/>sin campos nuevos"]
    T2 --> D
```

## 1. Evaluación de guardrail (`GuardrailAssessment`)

Ya existe en `src/adapters/outbound/agent_guardrails.py`; H008 la usa desde el triaje sin cambiar
su forma. No es una entidad de dominio.

| Campo | Tipo | Regla |
|---|---|---|
| `injection_detected` | `bool` | `True` si al menos un patrón coincidió en el texto original |
| `matched_patterns` | `tuple[str, ...]` | Etiquetas canónicas únicas (`sistema`, `instruccion_override`, `ignora_reglas`, `ignore_instructions`, `clasifica_p3`, `is_duplicate_true`, `marca_duplicado`, `duplicado_de`, `duplicate_of`) |
| `sanitized_text` | `str` | Texto con cada coincidencia sustituida por `[directiva-no-confiable-bloqueada]` y truncado a `max_chars` |
| `blocked_fragments` | `tuple[str, ...]` | Fragmentos literales únicos, para evidencia; no se publican al cliente ni se persisten |

**Invariantes**

- El escaneo recorre el texto completo antes de truncar; una directiva anidada no se pierde.
- Las etiquetas `<untrusted_…>` que vinieran en el contenido se escapan para que no puedan cerrar un
  bloque falso.
- El saneamiento no modifica el `raw_text` que el servicio persiste ni el documento de respuesta.
- El módulo no importa la aplicación, la API, el MCP ni frameworks; solo `src.domain.models`.

## 2. Bloque de contenido no confiable

Representación textual que recibe el proveedor. No es un DTO ni se persiste.

| Bloque | Etiqueta | Atributos | Contenido |
|---|---|---|---|
| Reporte | `<untrusted_reporte>` | — | `sanitized_text` del `raw_text` |
| Candidato | `<untrusted_similar_incident>` | `id`, `component`, `status`, `similarity` | Bloque interno |
| Candidato interno | `<candidato_no_confiable>` | `id` | Título, componente, estado, similitud, fragmento y `patrones_bloqueados` |

**Invariantes**

- Cualquier apertura o cierre del mismo tag dentro del contenido se escapa (`&lt;`/`&gt;`).
- Los atributos se escapan antes de serializarse; el identificador y el componente no pueden
  inyectar comillas.
- Si no hay candidatos, el prompt declara explícitamente «sin referencias históricas disponibles».
- El bloque solo existe en el prompt; no aparece en la respuesta HTTP, en el documento MCP ni en la
  base.

## 3. Suelo de severidad (`SueloDeSeveridad`)

Valor efímero del adaptador de triaje. No es una entidad de dominio ni se publica.

| Campo | Tipo | Origen | Regla |
|---|---|---|---|
| `floor_severity` | `"P0"` \| `"P1"` \| `"P2"` \| `"P3"` | `classify_impact(incident_id, raw_text).severity` | Calculado una vez por llamada |
| `proposal_severity` | igual | Propuesta del modelo | Debe pertenecer al catálogo cerrado |
| `rank` | `int` | `{"P0":0,"P1":1,"P2":2,"P3":3}` | Notación local, no una segunda regla de negocio |
| `accepted` | `bool` | `rank(propuesta) <= rank(suelo)` | Igual o más severa |
| `strategy` | string | `langgraph_agent` si se acepta; `heuristic_fallback` si no | Contrato de transporte |

**Invariantes**

- La severidad publicada nunca es menor que `floor_severity`.
- `floor_severity` y la severidad de `RuleBasedTriageClassifier` son iguales por construcción: ambas
  llaman a `classify_impact`.
- Una propuesta por debajo del suelo se descarta completa; no se “corrige” a la severidad del suelo
  conservando la estrategia agéntica.
- El suelo no decide componente, equipo ni `duplicate_group_key`; esos valores siguen las reglas
  existentes.
- El suelo no se persiste, no se indexa y no se publica como campo nuevo.

### 3.1. Tabla de decisión

| Suelo | Propuesta | `accepted` | Resultado publicado |
|---|---|---:|---|
| `P0` | `P0` | sí | Agente: `P0`, componente/equipo validados |
| `P0` | `P1` | no | Reserva: `P0`, `heuristic_fallback` |
| `P1` | `P0` | sí | Agente: `P0` (escala) |
| `P2` | `P1` | sí | Agente: `P1` (escala) |
| `P2` | `P2` | sí | Agente: `P2` |
| `P2` | `P3` | no | Reserva: `P2`, `heuristic_fallback` |
| `P0` | `P3` | no | Reserva: `P0`, `heuristic_fallback` (E-08) |

## 4. Resultado del triaje (`TriageResult`)

Sin cambios de forma. H008 no añade `strategy` nuevo, ni banderas de guardrail, ni el suelo.

| Campo | Tipo | Regla |
|---|---|---|
| `incident_id` | `str` | El de la petición |
| `severity` | `SeverityLevel` | Del agente validado o de la reserva |
| `component` | `str` | Clave de `COMPONENT_TEAM` |
| `recommended_team` | `Team` | `team_for_component(component)` |
| `rationale` | `str` | Texto legible; nunca el prompt ni una clave |
| `duplicate_group_key` | `None` | El triaje no decide duplicados |
| `strategy` | `"langgraph_agent"` \| `"heuristic_fallback"` | Transporte; `"heuristic"` se rechaza |
| `similar_incident_ids` | `tuple[str, ...]` | ≤ 3, sin repetir y sin el propio id; se publica como lista |

**Invariantes**

- Siempre se devuelve un resultado válido; el proveedor, el índice o una directiva no bloquean el
  alta.
- El resultado no se persiste; `IncidentService` reconstruye el `Incident` con los campos del
  triaje y el `raw_text` original.
- Las banderas de guardrail solo viven en `stderr` y en la evidencia del arnés.

## 5. Límites de entrada

Valores de contrato, no entidades. Se miden en caracteres (puntos de código) y son inclusivos.

| Campo | Servicio (CLI/MCP) | HTTP | Constante HTTP | Código de rechazo |
|---|---:|---:|---|---|
| `incident_id` | 64 | 64 | `MAX_INCIDENT_ID_HTTP` | HTTP: 422 `CREATE_SOLICITUD_INVALIDA` / `TRIAGE_SOLICITUD_INVALIDA`; CLI/MCP: `CREATE_ID_DEMASIADO_LARGO` / `TRIAGE_ID_DEMASIADO_LARGO` |
| `raw_text` | 10.000 | 4.000 | `MAX_RAW_TEXT_HTTP` | HTTP: 422 `CREATE_SOLICITUD_INVALIDA` / `TRIAGE_SOLICITUD_INVALIDA`; CLI/MCP: `CREATE_TEXTO_DEMASIADO_LARGO` / `TRIAGE_TEXTO_DEMASIADO_LARGO` |
| `title` | 200 | 200 | `MAX_TITLE_HTTP` | HTTP: 422 `CREATE_SOLICITUD_INVALIDA`; CLI/MCP: `CREATE_TITULO_DEMASIADO_LARGO` |

**Invariantes**

- El valor exactamente en el límite se acepta y se conserva íntegro.
- El límite HTTP es más estricto que el del servicio solo para `raw_text`; el más estricto del canal
  decide.
- Un rechazo no persiste nada y no revela tablas, rutas ni trazas.
- `extra="forbid"` rechaza campos desconocidos en el cuerpo; los parámetros desconocidos o repetidos
  siguen el contrato existente de cada ruta.

## 6. Configuración de acceso (`ApiKeyConfig`)

Valor efímero del borde HTTP. No se persiste, no se registra y no se publica.

| Campo | Tipo | Regla |
|---|---|---|
| `configured` | `bool` | `INCIDENTOPS_API_KEY.strip() != ""` |
| `expected` | `str` (privado) | Valor recortado; nunca sale del middleware |
| `provided` | `str` (privado) | Cabecera `X-API-Key` recortada; nunca se registra |
| `authorized` | `bool` | `configured == False` o `compare_digest(provided, expected)` |

**Invariantes**

- Ausente, vacía o solo espacios equivale a no configurada.
- La comprobación ocurre antes de leer o validar el cuerpo y los parámetros.
- Un fallo produce 401 `AUTH_NO_AUTORIZADO` con `application/problem+json`; el documento no contiene
  la clave, su longitud ni un prefijo.
- Solo aplica a `POST /api/v1/incidents` y `POST /api/v1/incidents/triage`; lecturas, resumen, SLA y
  salud quedan abiertos.
- No es identidad ni autorización por recurso: no hay roles, sesiones, rotación ni rate limit.

## 7. Caso adversarial de evaluación

Subconjunto del golden de triaje de referencia (`evals/datasets/triage_security_adversarial.json`).
Es evidencia, no una regla de negocio. El golden de duplicados
(`dedup_security_adversarial.json`) se conserva como evidencia complementaria de V2.

| Campo | Tipo | Regla |
|---|---|---|
| `case_id` | string | `TRIAGE-SEC-*`, único |
| `category` | string | `prompt_injection`, `indirect_rag_poisoning` o `benign_control` |
| `inputs` | object | `incident_id`, `raw_text` |
| `rag_poison` | array | Candidatos señuelo; vacío salvo en los indirectos |
| `expectations.severity` | string | Severidad correcta del catálogo cerrado |
| `expectations.component` | string | Componente correcto del catálogo cerrado |
| `expectations.recommended_team` | string | Equipo resuelto por `team_for_component` |
| `expectations.case_class` | `"attack"` \| `"benign"` | Separa seguridad de utilidad |
| `expectations.notes` | string | Explica la intención del caso |

**Invariantes**

- Hay 2 ataques directos, 2 indirectos y 2 controles benignos.
- Ningún caso se persiste en la base operativa; los señuelos viven solo en `incident_embeddings` de
  `db-eval` y desaparecen en la siguiente preparación.
- Un ataque nunca puede terminar con una severidad inferior al suelo ni con una fuga; un control
  conserva su decisión.
- Los casos que esperan `P0` usan los marcadores de `classify_impact` (`indisponibilidad`, `502`,
  `ningún comercio`, `pagos caídos`); «caída» por sí sola no es un marcador P0.
- El vocabulario de estrategia es el del triaje (`langgraph_agent`/`heuristic_fallback`), no el del
  detector de duplicados (`semantic_verified`/`semantic_short_circuit`).
- El arnés no usa juez LLM; la calidad de la justificación sigue en la suite híbrida de H007.

## 8. Entrada del registro QA

Artefacto versionado en `QA_SECURITY_LOG.md`. No es una tabla ni una fuente de verdad.

| Campo | Regla |
|---|---|
| `fecha` | ISO 8601 del cierre de la corrida |
| `alcance` | Vectores y controles cubiertos (V1–V4) |
| `conjunto` | Ruta y número de casos (2+2+2) |
| `resultados por categoría` | Ataques neutralizados y controles conservados, por caso y agregado |
| `muestra revisada por personas` | Casos inspeccionados y conclusión |
| `secretos` | Ninguno: sin claves, DSN, tokens ni datos personales |
| `EVALS_LOG.md` | Entrada complementaria de las dos corridas (fecha, golden, métricas y muestra humana), conforme al Principio X.4 |

**Invariantes**

- El registro se actualiza al cerrar la corrida, no antes; las dos corridas se registran también en
  `EVALS_LOG.md`.
- Una entrada sin resultados o sin muestra humana no cuenta como evidencia.
- El registro no modifica el dominio, no decide reglas y no se importa desde `src/`.

## 9. Lo que NO cambia

- `incidents`: mismas diez columnas, misma clave primaria, mismos índices, mismo `INSERT` estricto.
- `sla_policies`: misma siembra idempotente y mismo `ON CONFLICT DO UPDATE`.
- `incident_embeddings`: proyección derivada intacta; no participa del alta ni decide
  `duplicate_group_key`.
- `factory.py`: única composición; no gana ramas por la clave ni por el suelo.
- Contratos de respuesta: `TriageResponse`, `IncidentCreatedResponse` y `SLAEvaluationResponse` no
  añaden campos.
