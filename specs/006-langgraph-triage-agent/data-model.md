# Modelo de Datos · Triaje agéntico con contexto histórico y respaldo determinista (H006)

**Fecha**: 2026-12-01 | **Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

H006 **no añade tablas, columnas ni migraciones**. El modelo describe los objetos que atraviesan el
caso de uso, el puerto y la respuesta observable. La estrategia y los identificadores de contexto
son datos de respuesta, nunca datos persistidos (FR-019).

## 1. Entidades del dominio

### 1.1 `TriageResult` (`src/domain/triage_rules.py`)

`@dataclass(frozen=True)`. Es el único resultado de clasificación y lo comparten el camino
determinista y el agéntico.

| Campo | Tipo | Obligatorio | Valor por defecto | Significado |
|---|---|---:|---|---|
| `incident_id` | `str` | Sí | — | Identificador del reporte |
| `severity` | `SeverityLevel` (`"P0"`–`"P3"`) | Sí | — | Severidad del catálogo cerrado |
| `component` | `str` | Sí | — | Componente del catálogo cerrado |
| `recommended_team` | `Team` | Sí | — | Equipo derivado con `team_for_component` |
| `rationale` | `str` | Sí | — | Justificación legible en español |
| `duplicate_group_key` | `Optional[str]` | No | `None` | Reservado; el triaje no lo decide |
| `strategy` | `str` | No | `"heuristic"` | Camino que produjo la clasificación |
| `similar_incident_ids` | `Tuple[str, ...]` | No | `()` | Referencias históricas, máximo 3 |

**Invariantes**

- Los seis campos vigentes conservan nombre, tipo y significado (FR-001).
- Los dos campos nuevos van **al final** para no romper constructores posicionales.
- `duplicate_group_key` es `None` en el triaje directo: el triaje no registra el incidente ni
  participa en la detección de duplicados (FR-013).
- `similar_incident_ids` no repite identificadores, no incluye `incident_id`, respeta el orden de
  similitud descendente y tiene como máximo 3 elementos (FR-003).
- `severity`, `component` y `recommended_team` pertenecen al catálogo cerrado; el equipo es siempre
  `team_for_component(component)` (FR-007/FR-023).

### 1.2 Estrategia de clasificación

| Valor | Quién lo produce | Significado | ¿Operación publicada? |
|---|---|---|---|
| `"langgraph_agent"` | `LangGraphTriageAgent` con propuesta válida | La vía agéntica clasificó | Sí |
| `"heuristic_fallback"` | `RuleBasedTriageClassifier` o respaldo del agente | La vía agéntica no pudo usarse y clasificó el baseline | Sí |
| `"heuristic"` | `classify_impact` invocado directamente (sin clasificador inyectado) | Valor heredado del `dataclass` por compatibilidad | **No**: el transporte lo rechaza |

`"heuristic"` **nunca** se publica: no es una degradación declarada ni una clasificación asistida.
El valor por defecto del `dataclass` se conserva sólo para no romper constructores anteriores y la
composición de producción siempre inyecta una implementación del puerto, de modo que las operaciones
publicadas sólo informan `"langgraph_agent"` o `"heuristic_fallback"`. El contrato de transporte tipa
la estrategia con esos dos literales (FR-002, SC-010).

### 1.3 `RuleBasedTriageClassifier` (`src/adapters/outbound/langgraph_triage_agent.py`)

Fachada pura sobre `classify_impact`. No es una entidad persistida ni una regla nueva: delega en el
dominio y cambia la etiqueta.

| Aspecto | Regla |
|---|---|
| Entrada | `incident_id: str`, `raw_text: str` |
| Salida | `TriageResult` con `strategy="heuristic_fallback"` |
| Dependencias | Sólo `src.domain.triage_rules` y `dataclasses`; no importa la aplicación ni el puerto |
| Efectos | Ninguno: sin red, sin reloj, sin estado |
| Determinismo | Misma entrada → misma salida que `classify_impact` salvo `strategy` |
| Contexto histórico | `similar_incident_ids=()`: la fachada no conoce el almacén |

## 2. Puerto de aplicación

### 2.1 `TriageClassifierPort` (`src/application/ports.py`)

```text
TriageClassifierPort (Protocol, runtime_checkable)
└── classify(incident_id: str, raw_text: str) -> TriageResult
```

**Reglas**

- La firma no menciona LangGraph, Gemini, Pydantic, MCP ni tipos de transporte.
- La aplicación no elige la implementación ni consulta el entorno.
- La conformidad es estructural; no hay herencia obligatoria.
- Un doble en memoria debe implementar `classify` para satisfacer el protocolo.

### 2.2 `IncidentService` (firma ampliada)

| Parámetro | Tipo | Obligatorio | Valor por defecto | Regla |
|---|---|---:|---|---|
| `repository` | `IncidentRepositoryPort` | Sí | — | Sin cambios |
| `clock` | `Optional[ClockPort]` | No | `None` | Sin cambios |
| `semantic_store` | `Optional[IncidentSemanticSearchPort]` | No | `None` | Sin cambios |
| `duplicate_detector` | `Optional[DuplicateDetectorPort]` | No | `None` | Sin cambios |
| `triage_classifier` | `Optional[TriageClassifierPort]` | No | `None` | Nuevo, al final |

**Comportamiento**

- `triage_incident(incident_id, raw_text)`: valida y delega en el clasificador inyectado; si es
  `None`, llama a `classify_impact` para no romper usos directos, pero ese resultado
  (`strategy="heuristic"`) no es publicable: el contrato de transporte lo rechaza (FR-002).
- `create_incident(...)`: valida identificador, texto, título e instante; clasifica con el mismo
  clasificador; construye el `Incident`; detecta duplicados y persiste. La clasificación ocurre
  fuera del cerrojo por componente.
- El servicio no normaliza los IDs de contexto ni reinterpreta la estrategia: sólo los transporta.

### 2.3 `IncidentCreationResult` (resultado del alta)

| Campo | Tipo | Valor por defecto | Significado |
|---|---|---|---|
| `incident` | `Incident` | — | Incidente persistido |
| `duplicate` | `DuplicateAssessment \| DuplicateDetectionResult` | — | Aviso informativo de duplicados |
| `triage_strategy` | `str` | sin defecto (obligatorio) | Estrategia del triaje que clasificó el alta |
| `similar_incident_ids` | `Tuple[str, ...]` | sin defecto (obligatorio) | Contexto histórico del triaje |

Los dos campos nuevos se añaden al final, son obligatorios y **no** forman parte de `Incident`: no
se escriben en `incidents` ni en el índice (FR-019). Al ser obligatorios, el transporte no puede
publicar una estrategia vacía o un defecto engañoso.

## 3. Estado interno del agente

`LangGraphTriageAgent` usa un `TypedDict(total=False)` que sólo vive durante la invocación. Se
construye con `semantic_store` (opcional), `llm_factory` (opcional, para pruebas) y
`retrieval_timeout` (4.0 s por defecto, inyectable para probar el plazo sin esperar).

| Campo | Tipo | Productor | Regla |
|---|---|---|---|
| `incident_id` | `str` | Servicio | Se usa para excluir el propio incidente |
| `raw_text` | `str` | Servicio | Consulta de recuperación y cuerpo del prompt |
| `candidates` | `List[SimilarIncidentMatch]` | `retrieve_similar_incidents` | Máximo 3, sin el propio id |
| `retrieval_failed` | `bool` | `retrieve_similar_incidents` | Sólo diagnóstico; no degrada la estrategia |
| `llm_failed` | `bool` | `reason_triage` | Activa el respaldo |
| `result` | `Optional[TriageResult]` | `reason_triage` / `fallback_rule_based` | Resultado final |
| `strategy` | `str` | `reason_triage` / `fallback_rule_based` | `"langgraph_agent"` o `"heuristic_fallback"` |

### 3.1 Transiciones del grafo

```mermaid
flowchart LR
    S([START]) --> R[retrieve_similar_incidents]
    R --> T[reason_triage]
    T -->|propuesta válida| E([END])
    T -->|fallo o propuesta inválida| F[fallback_rule_based]
    F --> E
```

- **`retrieve_similar_incidents`**: si no hay almacén, devuelve lista vacía y continúa; si el
  almacén falla, registra en `stderr`, devuelve lista vacía y continúa. Nunca enruta al respaldo.
- **`reason_triage`**: construye el prompt, invoca el modelo estructurado y valida la propuesta. Si
  es válida, produce `TriageResult(strategy="langgraph_agent")` y termina; si no, enruta al
  respaldo.
- **`fallback_rule_based`**: ejecuta `RuleBasedTriageClassifier`, conserva los IDs recuperados y
  produce `TriageResult(strategy="heuristic_fallback")`.
- Un fallo inesperado de `graph.invoke` se captura en `classify` y se resuelve ejecutando el nodo
  de respaldo.

## 4. Recuperación de contexto

| Parámetro | Valor | Origen |
|---|---|---|
| Texto de consulta | `raw_text` | Reporte entrante |
| `limit` | `3` | FR-004 |
| `only_open` | `False` | FR-004 (abiertos y resueltos) |
| `min_similarity` | `0.45` | FR-004 |
| `exclude_incident_id` | `incident_id` | FR-003 |
| Plazo de la llamada | `4 s` (hilo demonio, `join`) | SC-007: 4 s + 15 s del LLM < 20 s |

**Salida normalizada**: hasta 3 identificadores, sin repetidos, en el orden del puerto (similitud
descendente) y sin el propio incidente.

**Casos límite**

| Caso | `candidates` | `similar_incident_ids` | `strategy` |
|---|---|---|---|
| Sin almacén | `[]` | `[]` | `"langgraph_agent"` si el LLM responde |
| Almacén vacío | `[]` | `[]` | `"langgraph_agent"` si el LLM responde |
| Almacén caído | `[]` | `[]` | `"langgraph_agent"` si el LLM responde |
| Almacén que agota el plazo de 4 s | `[]` | `[]` | `"langgraph_agent"` si el LLM responde |
| Más de tres parecidos | 3 | 3 | Sin cambio |
| IDs repetidos | Deduplicados | Sin repetir | Sin cambio |
| El propio incidente | Excluido | Excluido | Sin cambio |
| LLM caído con contexto | Los recuperados | Los recuperados | `"heuristic_fallback"` |

## 5. Validación de la propuesta del modelo

| Regla | Entrada válida | Si falla |
|---|---|---|
| Severidad | `P0`, `P1`, `P2` o `P3` | Respaldo completo |
| Componente | Clave de `COMPONENT_TEAM` | Respaldo completo |
| Equipo | Igual a `team_for_component(component)` | Respaldo completo |
| Rationale | Texto no vacío tras recortar | Respaldo completo |
| Completitud | Los cuatro campos presentes | Respaldo completo |
| Error/timeout/cuota/clave | — | Respaldo completo, diagnóstico en `stderr` |

El equipo publicado es siempre el canónico; la propuesta del modelo se contrasta pero no se impone.

## 6. Contratos de transporte

### 6.1 Documento de triaje (`TriageResponse`)

| Campo | Tipo JSON | Obligatorio | Regla |
|---|---|---:|---|
| `incident_id` | string | Sí | No vacío |
| `severity` | string | Sí | `P0`–`P3` |
| `component` | string | Sí | Catálogo cerrado |
| `recommended_team` | string | Sí | Catálogo cerrado |
| `rationale` | string | Sí | Texto libre |
| `duplicate_group_key` | string \| null | Sí | `null` en triaje directo |
| `strategy` | string | Sí | `langgraph_agent` \| `heuristic_fallback`; el transporte rechaza `heuristic` |
| `similar_incident_ids` | array de string | Sí | ≤ 3, único, sin el propio id |

El documento lo emite `src/adapters/inbound/triage_contract.py` (`TriageResponse` +
`to_triage_response`), compartido por REST, CLI y MCP; ningún canal publica
`asdict(TriageResult)`. `TriageRequest` declara `extra="forbid"` y un parámetro de consulta fuera
del contrato responde `422 TRIAGE_SOLICITUD_INVALIDA`.

### 6.2 Documento de alta (`IncidentCreatedResponse`)

Conserva los once campos vigentes y añade:

| Campo | Tipo JSON | Obligatorio | Regla |
|---|---|---:|---|
| `triage_strategy` | string | Sí | Mismos literales y semántica que `strategy`: `langgraph_agent` \| `heuristic_fallback` |
| `similar_incident_ids` | array de string | Sí | Mismo contrato que en triaje |

Ambos son obligatorios y se mapean en `lifecycle_contract.to_incident_created_response`, que sigue
usando `extra="forbid"`: por eso los dos campos deben añadirse al modelo y al mapeo en el mismo
commit.

`duplicate_group_key`, `is_duplicate` y `duplicate_of` conservan exactamente su significado: la
recuperación de contexto **no** decide duplicados (FR-013).

## 7. Persistencia y composición

| Dato | ¿Se persiste? | Dónde |
|---|---|---|
| `strategy` / `triage_strategy` | No | Sólo respuesta |
| `similar_incident_ids` | No | Sólo respuesta |
| `severity`, `component`, `recommended_team` | Sí (como hasta H005) | `incidents` |
| `duplicate_group_key` | Sí, decidido por el camino de duplicados | `incidents` |
| Candidatos históricos | No | Lectura del índice derivado |

**Matriz de composición** (detalle en [plan.md](./plan.md) y [research.md](./research.md) D10):

| Motor | Clave | Clasificador | Almacén |
|---|---|---|---|
| memoria / SQLite | ausente | `RuleBasedTriageClassifier` | `None` |
| memoria / SQLite | presente | `LangGraphTriageAgent` | `None` |
| PostgreSQL | ausente | `RuleBasedTriageClassifier` | no se construye |
| PostgreSQL | presente | `LangGraphTriageAgent` | proxy perezoso compartido |

Ninguna fila de la matriz abre conexiones, ejecuta DDL o lee la clave en el dominio. La construcción
del agente no importa LangGraph hasta que la composición lo instancia con clave.
