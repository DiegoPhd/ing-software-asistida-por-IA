# Plan de Implementación: Triaje agéntico con contexto histórico y respaldo determinista (H006)

**Rama de la funcionalidad**: `006-langgraph-triage-agent` · **Fecha**: 2026-12-01

**Spec**: [spec.md](./spec.md) · **ADR**: [ADR-011](../../docs/adr/011-agente-triaje-langgraph-con-fallback.md)

**Entrada**: `specs/006-langgraph-triage-agent/spec.md`: cuando llega un reporte, el sistema debe
entender el problema real aunque no use las palabras clave del catálogo, consultar incidentes
pasados parecidos como contexto de sólo lectura y responder siempre con una clasificación válida,
incluso sin credencial, con el proveedor caído o con una propuesta fuera del catálogo cerrado.

> **Nota de alcance (escenarios)**: la spec define **siete** escenarios BDD (E-01…E-07) y su tabla
> de trazabilidad exige una función por escenario en `tests/test_spec_006_triage_agent.py`. El
> encargo menciona «5 escenarios»; el plan entrega los siete para no dejar escenarios de aceptación
> sin prueba. Si se quisiera reducir el alcance, la spec debe enmendarse primero: no se silencia un
> escenario. Los cinco comportamientos nucleares son E-01…E-05 y E-06/E-07 cubren el alta y la
> compatibilidad de contratos.
>
> **Nota de gobierno**: la inyección del agente con clave aunque no exista índice histórico
> (FR-025 y punto 4 del encargo) contradice lo que decía ADR-011 §3.d y la Constitución 1.3.0
> §IV/§VIII. Por eso este mismo cambio ejecuta la **enmienda MINOR 1.3.0 → 1.4.0** de la
> Constitución (ambas copias: `docs/constitution.md` y `.specify/memory/constitution.md`) y la
> **enmienda puntual de ADR-011** (§3.b, §3.d, §4 y diagrama). Es una ampliación material —el
> agente pasa a operar en cualquier motor y, por tanto, también en despliegues locales— y no un
> PATCH de redacción. Sin esa enmienda, la matriz de composición del punto 4 incumple la
> gobernanza vigente.

## Resumen

H006 añade un **puerto de clasificación** (`TriageClassifierPort`) y dos implementaciones
intercambiables: un **agente LangGraph + Gemini** que recupera incidentes parecidos y propone
severidad, componente y equipo; y una **fachada determinista** sobre `classify_impact` que actúa
como respaldo. El dominio conserva la clasificación por impacto, el catálogo cerrado y la
resolución de equipo; la aplicación sólo secuencia y valida la entrada; la raíz de composición
decide qué implementación se inyecta. El resultado de triaje gana `strategy` y
`similar_incident_ids`, y los tres canales (REST, CLI y MCP) los publican con paridad.

El agente es **opcional y de sólo lectura**: no persiste el triaje, no escribe en el índice
semántico, no decide `duplicate_group_key` y nunca propaga un fallo del proveedor al canal. Si falta
`GEMINI_API_KEY`, el proveedor falla o agota el tiempo, o la propuesta no respeta el catálogo, la
respuesta sigue siendo válida con `strategy="heuristic_fallback"`. La consulta de contexto usa
`only_open=False`, `limit=3`, `min_similarity=0.45` y excluye el propio incidente; un índice
ausente o caído sólo deja la lista vacía y **no** degrada la estrategia.

## Contexto Técnico

**Lenguaje / Versión**: Python >= 3.10, gestionado con `uv`, `[tool.uv] package = false` e imports
absolutos desde la raíz. Sin cambios de versión.

**Dependencias principales**: FastAPI + Pydantic v2, Typer, Uvicorn, `sqlite3` y
`psycopg[binary]`; `langgraph`, `langchain-google-genai`, `pgvector` y `mcp` ya están instalados y
aprobados por ADR-010/ADR-011. **No se añade ninguna dependencia** ni se tocan `pyproject.toml` ni
`uv.lock`; `uv sync --frozen` es la comprobación.

**Almacenamiento**: sin cambios de esquema. `incidents` y `sla_policies` conservan sus columnas y
su `INSERT` estricto. La estrategia y los identificadores de contexto **no se persisten**. El
índice `incident_embeddings` sigue siendo una proyección derivada de sólo lectura para el agente;
`create_incident` no lo escribe por causa del triaje (la indexación del alta sigue siendo la de
H005 y ocurre después del `INSERT`, como hasta ahora).

**Pruebas**: `pytest` con `TestClient`, `CliRunner`, `create_server(...).call_tool(...)`, dobles en
memoria de `IncidentSemanticSearchPort`, repositorio SQLite en memoria y un **LLM falso
determinista** inyectado por `llm_factory`. La suite de H006 es 100 % offline: sin red, sin Gemini,
sin PostgreSQL y sin Docker. Se añade una fixture autouse que retira `GEMINI_API_KEY` del entorno
para que la suite no dependa de la máquina del desarrollador.

**Plataforma objetivo**: Windows, macOS y Linux; el mismo código para API, CLI y MCP.

**Tipo de proyecto**: aplicación Python única con tres adaptadores de entrada y varios de salida
intercambiables; el triaje es un puerto secundario más.

**Objetivos de rendimiento**: la operación de triaje responde en < 20 s incluso con el proveedor
caído (SC-007). El LLM se construye con `timeout=15` s y `max_retries=0` (un único intento). Sin
almacén semántico no hay llamada de recuperación; con almacén, la consulta está acotada a 3
resultados y a un plazo de 4 s con un hilo demonio (`join`), de modo que 4 s + 15 s = 19 s quedan
dentro del presupuesto. Un plazo agotado se trata como almacén no disponible: lista vacía y sin
degradar la estrategia.

**Restricciones**:

- El dominio no importa LangGraph, LangChain, Gemini, Pydantic, MCP, red ni entorno; `classify_impact`
  sigue siendo puro y sin imports nuevos.
- `src/application/` sólo conoce `TriageClassifierPort`; no elige implementación ni lee
  `GEMINI_API_KEY`.
- Todo el SDK del proveedor y el grafo viven en `src/adapters/outbound/langgraph_triage_agent.py`
  con imports perezosos.
- El agente no puede decidir `duplicate_group_key`, no indexa y no participa en la transacción del
  alta.
- La recuperación no puede bloquear el canal: plazo de 4 s con hilo demonio; si no llega, lista
  vacía y estrategia sin degradar.
- Los diagnósticos van a `stderr` con `_log`; en MCP `stdout` queda limpio para JSON-RPC.
- Ruff (`E4`, `E7`, `E9`, `F`, `TID`) con las fronteras activas; la frontera
  `adapters → application → domain` no cambia.
- Los contratos de H001–H005 se conservan: los campos nuevos son aditivos.

**Escala / Alcance**: una réplica de API, tres canales, un puerto nuevo, dos implementaciones del
puerto, 4 severidades, 6 componentes, 5 equipos, hasta 3 referencias históricas por respuesta y un
historial de 10 000 incidentes sin degradar la exactitud (SC-009).

## Verificación de la Constitución

*PUERTA: debe pasar antes de la Fase 0. Reevaluada tras el diseño de la Fase 1.*

La verificación se hace contra **`.specify/memory/constitution.md` 1.4.0** (idéntica a
`docs/constitution.md`). El diseño cumple los principios, y la enmienda de gobierno que antes
quedaba pendiente **ya está aplicada en este cambio**:

1. **Enmienda MINOR 1.3.0 → 1.4.0** (ya redactada en ambos ficheros):
   - §IV, párrafo de composición: el agente se inyecta siempre que exista la clave del proveedor,
     con cualquier motor, y el índice semántico es un soporte opcional que sólo habilita la
     recuperación de contexto.
   - §VIII.2: misma regla; se retira la referencia a «el soporte definido en ADR-011».
   - §VIII.6: se precisa el alcance —la clasificación ocurre antes del cerrojo y no ejecuta E/S
     dentro de la escritura; estrategia y contexto no se persisten—.
   - Se añade la regla de que toda operación publicada informa sólo `langgraph_agent` o
     `heuristic_fallback`.
   - Bloque de versión y fecha actualizados.
2. **Enmienda puntual de ADR-011** (§3.b, §3.d, §4 y diagrama): el agente se compone con
   `GEMINI_API_KEY` y el índice semántico es opcional; la fachada determinista se dibuja en
   `outbound/`, donde vive. Nota de enmienda fechada 2026-12-01. No se crea un ADR nuevo porque la
   decisión estructural (puerto + adaptador + respaldo) no cambia.
3. Si el mantenedor rechazara la enmienda en revisión, la alternativa es la fila «PostgreSQL +
   clave» como única habilitada para el agente; el resto de H006 no cambia. No se implementa la
   matriz sin gobernanza vigente.

| Principio / invariante | Estado | Evidencia o acción requerida |
|---|---|---|
| I. Núcleo determinista único | PASS | `TriageResult` y `classify_impact` siguen en `src/domain/triage_rules.py`; el catálogo y `team_for_component` no se duplican. El prompt se **genera** desde `COMPONENT_TEAM` y `team_for_component`, sin copiar literales. Los DTO sólo transportan. |
| II. Dominio puro y auditable | PASS | Los dos campos nuevos son datos con valor por defecto; no se añaden imports, reloj, entorno ni E/S. `classify_impact` conserva precedencia, defecto y orden de componentes. |
| III. Arquitectura hexagonal estricta | PASS | Puerto en `application/`; agente y fachada determinista en `outbound/`; REST/CLI/MCP sólo traducen con el contrato compartido `inbound/triage_contract.py`. La fachada determinista no importa la aplicación (conformidad estructural del `Protocol`); el agente sólo importa el puerto semántico que implementa. |
| IV. Puertos explícitos y composición única | PASS | `TriageClassifierPort` es `typing.Protocol`; `factory.build_incident_service` es el único punto que decide la implementación y lee la clave. La enmienda 1.4.0 alinea la composición con FR-025. |
| V. Stack gobernado | PASS | No hay dependencias nuevas; LangGraph y `langchain-google-genai` ya están aprobados y se importan de forma perezosa. |
| VI. Fronteras verificadas con Ruff | PASS | Dominio y aplicación prohíben `langgraph`, `langchain`, `langchain_core`, `langchain_google_genai`, `mcp`, `pydantic`, `psycopg` y `pgvector`; la aplicación además prohíbe `os` para no consultar el entorno. `inbound/ruff.toml` prohíbe el adaptador del agente y `api/ruff.toml` se amplía con las mismas prohibiciones. |
| VII. BDD y pruebas ejecutables | PASS con excepciones justificadas | Siete escenarios E-01…E-07 en `tests/test_spec_006_triage_agent.py`; dobles en memoria y LLM falso. Se actualizan **sólo aserciones de forma**: el documento de alta añade dos claves en `test_spec_003_lifecycle_sla.py` y el triaje de la CLI pasa a salida 1 en dos pruebas de `test_cli.py` (decisión E-04). Ambas excepciones están declaradas en FR-017/SC-006, no sólo en el PR. Ningún campo, ruta, comando ni código estable cambia. |
| VIII. Triaje asistido por IA | PASS | El baseline sigue en el dominio; el agente está confinado a `outbound/`; toda salida inválida degrada a `heuristic_fallback`; la estrategia se audita y sólo se publican los dos literales; no decide duplicados, no escribe el índice y no ejecuta E/S dentro del cerrojo del alta. |
| Invariantes de SLA | PASS | No se tocan política, ventana, 75 %, truncado ni incumplimiento estricto. `create_incident` conserva el orden de validación y el reloj. |
| Estados del incidente | PASS | El alta sigue produciendo `OPEN`; no hay estados nuevos ni transiciones nuevas. |
| Contrato de persistencia entre motores | PASS | Sin DDL, sin columnas, sin `UPSERT`; la ruta de alta sigue siendo `INSERT` estricto. `strategy` y `similar_incident_ids` no se escriben. |
| Deuda deliberada | PASS | Festivos, cerrojo de proceso, `legacy/triage_rules.py` y el índice como proyección derivada no se tocan. El respaldo determinista no se retira. |
| Gobernanza documental | PASS | Enmiendas de Constitución 1.4.0 y ADR-011 aplicadas en este cambio; `AGENTS.md`, `README.md` y `docs/ROADMAP.md` se actualizan en el mismo PR; contratos de 003 actualizados y 002 justificado sin cambios. |

**Reevaluación tras el diseño de la Fase 1**: se mantiene. Los contratos nuevos son aditivos, no
introducen tipos de dominio paralelos y la única arista nueva (`outbound → application` a través del
puerto) es la permitida. El agente no escribe estado y la fachada determinista no abre conexiones.

## Estructura del Proyecto

### Documentación (esta funcionalidad)

```text
specs/006-langgraph-triage-agent/
├── plan.md                 # Este documento
├── research.md             # Fase 0 · D1–D16 con alternativas
├── data-model.md           # Fase 1 · TriageResult, puerto, estado del grafo, DTO
├── quickstart.md           # Fase 1 · validación offline y demostración por canal
├── contracts/
│   ├── triage.schema.json  # Documento canónico del triaje enriquecido
│   ├── triage-api.md       # POST /api/v1/incidents/triage · 200/422
│   ├── triage-cli.md       # triage · 0/1/2
│   ├── triage-mcp.md       # triage_incident · resultado y ToolError
│   └── creation-delta.md   # Delta aditivo del alta respecto de 003
└── tasks.md                # Fase 2 (/speckit.tasks), no se crea aquí
```

### Código fuente (raíz del repositorio)

```text
src/
├── domain/
│   └── triage_rules.py                     # MODIFICADO · TriageResult + strategy/similar_incident_ids
├── application/
│   ├── ports.py                            # MODIFICADO · TriageClassifierPort
│   └── services.py                         # MODIFICADO · inyección del clasificador, _clasificar y
│                                           #   IncidentCreationResult con estrategia e IDs
└── adapters/
    ├── inbound/
    │   ├── api/schemas.py                  # MODIFICADO · TriageRequest con extra="forbid"
    │   ├── triage_contract.py              # NUEVO · TriageResponse + to_triage_response
    │   │                                   #   (contrato compartido por REST, CLI y MCP)
    │   ├── api/app.py                      # MODIFICADO · serializa con triage_contract y rechaza
    │   │                                   #   parámetros fuera del contrato (FR-020)
    │   ├── cli.py                          # MODIFICADO · serializa con triage_contract; triaje
    │   │                                   #   sale 1 ante ValidationError (E-04)
    │   ├── mcp_server.py                   # MODIFICADO · triage_incident/create_incident y docstrings
    │   ├── lifecycle_contract.py           # MODIFICADO · IncidentCreatedResponse + mapping
    │   └── api/ruff.toml                   # MODIFICADO · prohíbe el adaptador y los SDK de agentes
    └── outbound/
        ├── langgraph_triage_agent.py       # NUEVO · RuleBasedTriageClassifier + LangGraphTriageAgent
        └── factory.py                      # MODIFICADO · matriz de composición del clasificador

tests/
├── conftest.py                             # MODIFICADO · fixture autouse que aísla GEMINI_API_KEY
├── test_spec_006_triage_agent.py           # NUEVO · E-01…E-07 y paridad REST/CLI/MCP
├── adapters/
│   ├── test_langgraph_triage_agent.py      # NUEVO · recuperación, validación, fallback y prompt
│   ├── test_factory.py                     # MODIFICADO · matriz con/sin clave y con/sin almacén
│   ├── test_cli.py                         # MODIFICADO · dos aserciones de salida 2 → 1 (E-04)
│   └── test_mcp_server.py                  # MODIFICADO · campos nuevos en triaje y alta
├── application/
│   ├── test_ports.py                       # MODIFICADO · doble que satisface TriageClassifierPort
│   └── test_services.py                    # MODIFICADO · delegación y resultado enriquecido
└── test_spec_003_lifecycle_sla.py          # MODIFICADO · dos claves aditivas en la aserción de forma

specs/003-incident-lifecycle-sla/contracts/
├── incident-created.schema.json            # MODIFICADO · campos aditivos obligatorios
└── create-api.md                           # MODIFICADO · ejemplo y reglas de paridad

docs/adr/011-agente-triaje-langgraph-con-fallback.md   # ENMENDADO · composición con clave sin índice
.specify/memory/constitution.md · docs/constitution.md # ENMENDADOS · MINOR 1.4.0
AGENTS.md · README.md · docs/ROADMAP.md                # MODIFICADOS · H006 y comandos
```

**Decisión de estructura**: se mantiene un único proyecto Python. El dominio sólo amplía un
`dataclass`; la aplicación declara un puerto y lo consume; el outbound concentra el grafo, el
prompt, la validación del catálogo y la fachada determinista en un solo módulo, de modo que la
frontera entre «agente» y «respaldo» sea local y auditable. El inbound no gana lógica: sigue
serializando el mismo resultado del caso de uso.

## Fase 0 · Investigación

Salida: [research.md](./research.md). No quedan `NEEDS CLARIFICATION`. Resumen de decisiones:

| # | Decisión | Motivo central |
|---|---|---|
| D1 | `TriageResult` gana `strategy: str = "heuristic"` y `similar_incident_ids: Tuple[str, ...] = ()` al final | Compatibilidad con constructores posicionales y pureza del dominio (FR-001/FR-002, §I–§II). |
| D2 | `TriageClassifierPort.classify(incident_id, raw_text) -> TriageResult` como `Protocol` `runtime_checkable` | La aplicación no conoce LangGraph ni Gemini; dobles estructurales (§IV, ADR-011 §3.a). |
| D3 | `IncidentService` inyecta el puerto al final del constructor; sin puerto delega en `classify_impact` | Conserva la firma de H001–H005 y el camino determinista histórico. |
| D4 | `RuleBasedTriageClassifier` vive con el agente en `outbound/`, importa sólo el dominio y devuelve `heuristic_fallback` | Una sola fachada determinista, sin arista dominio → aplicación; el baseline sigue en el dominio (ADR-011 §3.b). |
| D5 | Grafo de tres nodos con una arista condicional hacia el respaldo; `Command(goto=...)` | Sigue el patrón probado de `langgraph_duplicate_detector.py` y permite degradar sin excepción. |
| D6 | Recuperación con `only_open=False`, `limit=3`, `min_similarity=0.45` y exclusión del propio id | FR-004/FR-005; el almacén ausente o caído no degrada la estrategia. |
| D7 | Los IDs de contexto se deduplican, se ordenan por similitud y se recortan a 3 en el adaptador | FR-003; el servicio no contiene reglas y el agente es el único productor. |
| D8 | El respaldo conserva los IDs recuperados | El contexto es independiente de la clasificación y sigue siendo útil si el LLM falla. |
| D9 | Validación explícita de severidad, componente, equipo y rationale contra el catálogo | La salida del modelo es una propuesta no confiable (FR-007/FR-008/FR-023). |
| D10 | Composición: clave → agente (almacén sólo en PostgreSQL); sin clave → fachada determinista | FR-025 y punto 4; la enmienda 1.4.0 y la de ADR-011 ya están aplicadas en este cambio. |
| D11 | `IncidentCreationResult` gana `triage_strategy` e `similar_incident_ids` obligatorios, sin defecto | El transporte recibe la estrategia sin persistirla y no puede publicar un valor vacío (FR-011/FR-019). |
| D12 | `TriageResponse` y `IncidentCreatedResponse` publican los campos con los nombres acordados desde `inbound/triage_contract.py` | `strategy` en triaje y `triage_strategy` en alta, con dos literales (FR-018, D18). |
| D13 | La CLI de triaje sale 1 ante `ValidationError`; los errores de fuente/argumentos siguen saliendo 2 | E-04/FR-014; se actualizan dos aserciones y la excepción queda declarada en FR-017/SC-006, no sólo en el PR |
| D14 | Fixture autouse **de función** que retira `GEMINI_API_KEY`, `GEMINI_MODEL` y `GEMINI_EMBEDDING_MODEL` y fija `DATABASE_URL=sqlite:///:memory:` | Garantiza pruebas offline aunque la máquina tenga clave o PostgreSQL configurados (§VII) |
| D15 | Prompt con criterios P0–P3 y catálogo cerrado **generados desde el dominio** (no copiados), reporte delimitado y defensa ante instrucciones embebidas | FR-007 y entrada no confiable; una copia literal del catálogo sería una segunda fuente que puede divergir (§I) |
| D16 | Sin dependencias nuevas; `uv sync --frozen` como verificación | Stack gobernado (§V); LangGraph y Gemini ya están instalados. |
| D17 | El contrato de alta de 003 se actualiza; el resumen de 002 no cambia | El alta publica los campos nuevos; el resumen no los contiene y su forma es idéntica. |
| D18 | `src/adapters/inbound/triage_contract.py` con `TriageResponse` y `to_triage_response` como único contrato de los tres canales | REST, CLI y MCP deben publicar el mismo documento; `asdict` del dataclass no es un contrato de transporte (§I) ni normaliza `tuple → list` |
| D19 | `TriageRequest` con `extra="forbid"` y rechazo de parámetros de consulta con `TRIAGE_SOLICITUD_INVALIDA` | FR-020: el alta y el resumen ya lo hacen; el triaje no puede ignorar campos en silencio |
| D20 | `strategy`/`triage_strategy` se tipan con `Literal["langgraph_agent", "heuristic_fallback"]` en el transporte | Una respuesta publicada con `"heuristic"` es un contrato incumplido, no una degradación silenciosa (FR-002/SC-010) |

## Fase 1 · Diseño y Contratos

Salidas: [data-model.md](./data-model.md), [contracts/triage.schema.json](./contracts/triage.schema.json),
[contracts/triage-api.md](./contracts/triage-api.md), [contracts/triage-cli.md](./contracts/triage-cli.md),
[contracts/triage-mcp.md](./contracts/triage-mcp.md),
[contracts/creation-delta.md](./contracts/creation-delta.md) y [quickstart.md](./quickstart.md).

Puntos contractuales fijados:

- **Dominio**: `TriageResult(incident_id, severity, component, recommended_team, rationale,
  duplicate_group_key=None, strategy="heuristic", similar_incident_ids=())`. `classify_impact`
  devuelve `strategy="heuristic"` y lista vacía sin cambiar su aritmética ni sus imports.
- **Puerto**: `TriageClassifierPort.classify(incident_id: str, raw_text: str) -> TriageResult`;
  la firma no menciona LangGraph, Gemini, Pydantic ni transporte.
- **Servicio**: `IncidentService(..., triage_classifier: Optional[TriageClassifierPort] = None)`.
  `triage_incident` y `create_incident` llaman al mismo `_clasificar`; con `None` se usa
  `classify_impact`. La validación de `incident_id` y `raw_text` ocurre **antes** del clasificador.
- **Agente**: estado tipado con `incident_id`, `raw_text`, `candidates`, `retrieval_failed`,
  `llm_failed`, `result` y `strategy`. Nodos `retrieve_similar_incidents` → `reason_triage` →
  (`__end__` | `fallback_rule_based`). Sin almacén se omite la recuperación; un fallo o un plazo
  agotado del almacén (4 s, hilo demonio) se registra y se continúa. Cualquier fallo o propuesta
  inválida del LLM va al respaldo.
- **Estrategias**: `"langgraph_agent"` (vía agéntica) y `"heuristic_fallback"` (degradación
  explícita de la vía agéntica o ausencia de credencial) son los **únicos valores publicables**;
  `"heuristic"` sobrevive sólo como defecto del `dataclass` del dominio para no romper
  constructores anteriores y el contrato de transporte lo rechaza. La composición de producción
  siempre inyecta una implementación del puerto, de modo que ninguna operación publicada lo emite.
- **Recuperación**: `only_open=False`, `limit=3`, `min_similarity=0.45`,
  `exclude_incident_id=incident_id`, consulta = `raw_text`, plazo máximo de 4 s en hilo demonio.
  Resultado: máximo 3 identificadores, sin repetir, en orden de similitud descendente y sin el
  propio incidente. Un plazo agotado equivale a historial no disponible.
- **Prompt**: criterios P0–P3 y catálogo cerrado componente → equipo **construidos en tiempo de
  ejecución** a partir de las constantes del dominio (`COMPONENT_TEAM`, `team_for_component`), sin
  copiar literales; reporte delimitado y candidatos con título, componente, estado, similitud y
  fragmento (≤ 400 caracteres). La prueba compara el catálogo del prompt con el del dominio.
- **Modelo**: `ChatGoogleGenerativeAI` con `temperature=0`, `timeout=15`, `max_retries=0`, modelo
  `GEMINI_MODEL` o `gemini-3.5-flash-lite`, construido sólo en la invocación. El constructor acepta
  `llm_factory` y `retrieval_timeout` (4.0 s por defecto) para las pruebas; la raíz de composición
  no los usa.
- **Composición**:

  | `DATABASE_URL` | `GEMINI_API_KEY` | Clasificador inyectado | Almacén semántico | Detector de duplicados |
  |---|---|---|---|---|
  | ausente / SQLite / memoria | ausente o vacía | `RuleBasedTriageClassifier` | `None` | `HeuristicDuplicateDetector` |
  | ausente / SQLite / memoria | presente | `LangGraphTriageAgent` | `None` (recuperación omitida) | `HeuristicDuplicateDetector` |
  | PostgreSQL | ausente o vacía | `RuleBasedTriageClassifier` | no se construye | `HeuristicDuplicateDetector` |
  | PostgreSQL | presente | `LangGraphTriageAgent` | `_AlmacenSemanticoPerezoso` compartido | `LangGraphDuplicateDetector` |

  La construcción no abre conexiones, no ejecuta DDL y no lee la clave en el dominio. La selección
  de repositorio y el reloj no cambian.
- **Transporte**:
  - `src/adapters/inbound/triage_contract.py` es el contrato único del triaje: `TriageResponse`
    añade `strategy: Literal["langgraph_agent", "heuristic_fallback"]` y
    `similar_incident_ids: List[str]`, y `to_triage_response` convierte la tupla del dominio en
    lista. REST, CLI y MCP lo comparten; ninguno publica `asdict(TriageResult)`.
  - `TriageRequest` declara `extra="forbid"` y el endpoint rechaza parámetros de consulta fuera
    del contrato con `TRIAGE_SOLICITUD_INVALIDA` (FR-020).
  - `IncidentCreatedResponse` añade `triage_strategy: Literal["langgraph_agent",
    "heuristic_fallback"]` y `similar_incident_ids: List[str]`, ambos obligatorios;
    `IncidentCreationResult` los transporta desde el resultado del triaje y no se persisten.
  - REST, CLI y MCP serializan el mismo resultado; las diferencias son sólo de sobre.
- **Contratos de 003 y 002**: `specs/003-incident-lifecycle-sla/contracts/incident-created.schema.json`
  y `create-api.md` se actualizan porque el documento de alta cambia de forma aditiva.
  `specs/002-active-incidents-summary/contracts/summary.schema.json` **no cambia**: el resumen no
  publica triaje ni contexto histórico y su forma es idéntica.
- **Errores**: se conservan los códigos estables (`TRIAGE_ID_VACIO`, `TRIAGE_TEXTO_VACIO`,
  `TRIAGE_*_DEMASIADO_LARGO`, `CREATE_*`) y se añade `TRIAGE_SOLICITUD_INVALIDA` (422) para cuerpo
  o parámetros fuera del contrato, que `errors.py` ya resuelve por prefijo de ruta. La degradación
  del proveedor no es un error: HTTP 200, CLI 0 y resultado válido en MCP. La configuración
  inválida sigue siendo `CONFIG_DATABASE_URL_INVALIDA` (422/2).
- **Sólo lectura**: el triaje no escribe el índice, no toca `incidents` y no altera
  `duplicate_group_key` ni `is_duplicate`. En el alta, la única escritura en `incidents` sigue
  siendo el `INSERT` del incidente; la indexación de la proyección derivada `incident_embeddings`
  después del alta se conserva de H005 y no forma parte del triaje ni de la recuperación.

### Trazabilidad de pruebas

| Escenario | Archivo / prueba |
|---|---|
| E-01 paráfrasis P0 por vía agéntica | `tests/test_spec_006_triage_agent.py::test_bdd_e01_triaje_agentico_de_caida_de_cobros_parafraseada` |
| E-02 contexto histórico acotado y ordenado | `::test_bdd_e02_recuperacion_de_incidentes_similares_como_contexto` |
| E-03 respaldo determinista y explícito | `::test_bdd_e03_fallback_determinista_ante_fallo_del_proveedor` |
| E-04 rechazo antes del agente y del almacén | `::test_bdd_e04_rechazo_de_entradas_invalidas_antes_del_agente` |
| E-05 paridad REST/CLI/MCP | `::test_bdd_e05_paridad_de_triaje_entre_rest_cli_y_mcp` (MCP con `create_server(servicio)` y `call_tool`) |
| E-06 alta enriquecida | `::test_bdd_e06_alta_enriquecida_con_triage_strategy` |
| E-07 contratos anteriores intactos | `::test_bdd_e07_compatibilidad_de_los_contratos_anteriores` |
| Recuperación, validación, fallback y prompt | `tests/adapters/test_langgraph_triage_agent.py` |
| Matriz de composición | `tests/adapters/test_factory.py` |
| Contrato único de triaje y rechazo de campos desconocidos | `tests/adapters/test_api.py`, `test_cli.py` y `test_mcp_server.py` |
| Conformidad estructural del puerto | `tests/application/test_ports.py` |
| Delegación del servicio y resultado enriquecido | `tests/application/test_services.py` |

La paridad con MCP no levanta el transporte stdio: usa `create_server(servicio)` y
`await servidor.call_tool(...)`, igual que la suite de H005, de modo que el mismo
`IncidentService` y el mismo LLM falso produzcan el documento comparable. Para que la CLI use ese
mismo servicio, la prueba de paridad parchea `src.adapters.inbound.cli.build_incident_service`
con el servicio compartido (la CLI importa la función por nombre); no se cambia código de
producción para las pruebas. El doble del almacén semántico es en memoria y el LLM falso es
determinista; ninguna prueba abre red, PostgreSQL ni Docker.

## Orden de Implementación

1. **Gobierno**: la Constitución 1.4.0 (ambas copias) y ADR-011 §3.b/§3.d/§4 ya están enmendados en
   este cambio; verificar que `docs/constitution.md` y `.specify/memory/constitution.md` siguen
   idénticos antes de implementar la matriz de composición.
2. **Pruebas primero (TDD)**: crear `tests/test_spec_006_triage_agent.py` (E-01…E-07),
   `tests/adapters/test_langgraph_triage_agent.py` y la fixture autouse de aislamiento; ampliar
   `test_ports.py`, `test_services.py`, `test_factory.py`, `test_mcp_server.py` y las dos
   aserciones de `test_cli.py` y la aserción de forma de `test_spec_003_lifecycle_sla.py`.
3. **Dominio**: añadir los dos campos al final de `TriageResult`; actualizar `__all__` sólo si hace
   falta (ya exporta el tipo). Ejecutar las pruebas de dominio existentes.
4. **Aplicación**: declarar `TriageClassifierPort`; inyectar el clasificador al final del
   constructor; añadir `_clasificar`; usar el clasificador en `triage_incident` y `create_incident`;
   ampliar `IncidentCreationResult` y rellenarlo desde el resultado del triaje.
5. **Salida**: crear `langgraph_triage_agent.py` con `RuleBasedTriageClassifier`,
   `_PropuestaTriaje`, el estado tipado, los tres nodos, la arista condicional, la validación del
   catálogo, el prompt y `_log`. Mantener los imports de LangGraph/LangChain dentro de los métodos.
6. **Composición**: reestructurar `build_incident_service` para construir el almacén solo con
   PostgreSQL + clave y elegir el clasificador por clave; conservar el detector de duplicados, el
   repositorio y el reloj.
7. **Transporte**: crear `src/adapters/inbound/triage_contract.py` y usarlo en `app.py`, `cli.py` y
   `mcp_server.py`; añadir los campos a `IncidentCreatedResponse` y mapearlos en
   `lifecycle_contract.to_incident_created_response`; poner `extra="forbid"` en `TriageRequest` y
   rechazar parámetros de consulta en el endpoint de triaje; actualizar los docstrings detallados
   de las dos herramientas MCP; hacer que el triaje de la CLI salga 1 ante `ValidationError`.
8. **Fronteras**: ampliar `api/ruff.toml` con las prohibiciones de `langgraph`, `langchain`,
   `langchain_core`, `langchain_google_genai`, `pgvector` y `langgraph_triage_agent`; añadir
   `langchain` a `domain/ruff.toml` y `application/ruff.toml`, y `os` a `application/ruff.toml`
   para que §IV sea verificable; comprobar que `inbound/ruff.toml` ya lo prohíbe.
9. **Contratos y documentación**: actualizar el JSON schema y `create-api.md` de 003; crear los
   contratos de 006; documentar la estrategia en `quickstart.md`; actualizar `AGENTS.md`,
   `README.md` y `docs/ROADMAP.md`.
10. **Validación**: `uv run ruff check src/`, `uv run pytest -q`, `uv sync --frozen` y una
    comprobación de que la suite no lee `GEMINI_API_KEY` del entorno ni abre PostgreSQL
    (`GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL` y `DATABASE_URL` neutralizados).

## Seguimiento de Complejidad

| Desviación | Por qué se necesita | Alternativa más simple rechazada |
|---|---|---|
| Agente con clave aunque no haya índice (enmienda 1.4.0 + ADR-011) | FR-025 y el encargo exigen que SQLite/memoria no prohíban el agente; el índice sólo mejora el contexto | Exigir PostgreSQL: contradice FR-025 y deja sin agente a los despliegues locales |
| La CLI de triaje sale 1 ante entrada inválida | E-04/FR-014 lo fijan explícitamente y la spec lo repite en Supuestos | Conservar salida 2: incumple el escenario de aceptación del hito |
| Se actualizan dos pruebas de CLI y una aserción de forma del alta | Los campos son aditivos y la aserción compara el documento completo; ningún campo previo cambia | Duplicar documentos por versión: introduce dos verdades y rompe la paridad |
| `RuleBasedTriageClassifier` en `outbound/` y no en `domain/` | El encargo lo sitúa junto al agente; importa sólo el dominio y no gana aristas; la regla sigue en `triage_rules.py` | Poner la fachada en el dominio: añade un tipo de adaptador al núcleo sin necesidad |
| Grafo con una sola arista condicional | El fallo del almacén no debe degradar la estrategia; sólo la propuesta del LLM o su fallo lo hacen | Degradar también cuando falla la recuperación: contradice FR-005 |
| Recuperación en hilo demonio con plazo de 4 s | SC-007 exige < 20 s incluso si el proveedor no responde; el embedding del índice es también una llamada externa | Llamada síncrona sin plazo: un embedding colgado consume el presupuesto antes del LLM |
| `similar_incident_ids` se normaliza en el adaptador y no en el servicio | Mantiene la regla de presentación fuera de la aplicación y en el único productor | Normalizar en `IncidentService`: mete una regla de negocio en la orquestación |

## Riesgos y Mitigaciones

| Riesgo | Mitigación |
|---|---|
| La suite llama a Gemini porque la máquina tiene `GEMINI_API_KEY`, o a PostgreSQL por `DATABASE_URL` | Fixture autouse de función que retira `GEMINI_API_KEY`, `GEMINI_MODEL` y `GEMINI_EMBEDDING_MODEL` y fija `DATABASE_URL=sqlite:///:memory:`; las pruebas que simulan la clave la fijan con `monkeypatch` dentro del test |
| El prompt copia el catálogo o los criterios del dominio y diverge en silencio | El prompt se genera desde `COMPONENT_TEAM`/`team_for_component` y una prueba compara su catálogo con el del dominio |
| El proveedor tarda y bloquea el canal | `timeout=15`, `max_retries=0`, sin reintentos; el respaldo responde dentro de SC-007 |
| El embedding del índice se cuelga antes de llegar al LLM | La recuperación se acota a 4 s con un hilo demonio; al agotarse, lista vacía y se continúa. 4 s + 15 s = 19 s |
| El modelo impone un componente o equipo fuera del catálogo | Validación explícita contra `get_args(SeverityLevel)`, `COMPONENT_TEAM` y `team_for_component`; cualquier desajuste activa el respaldo |
| Un fallo del índice degrada el triaje | La recuperación se captura, se registra y se continúa con lista vacía y estrategia agéntica |
| Identificadores repetidos, más de tres o el propio incidente | Deduplicación, recorte y exclusión en el adaptador; prueba con un almacén que devuelve duplicados |
| Degradación silenciosa | `strategy` es obligatoria en ambos documentos; prueba de que el respaldo se declara aunque coincida con la vía agéntica |
| Deriva entre REST, CLI y MCP | Contrato único `inbound/triage_contract.py` con `to_triage_response`; prueba de paridad que compara los tres documentos |
| El agente decide duplicados o escribe el índice | El puerto sólo devuelve `TriageResult`; el agente no recibe repositorio ni clave de grupo y sólo llama a `search_similar` |
| La clasificación agéntica cambia qué candidatos entran en la regla de duplicados | La regla de H003/H005 no se toca; el respaldo determinista y el catálogo acotan la variación y el aviso sigue siendo informativo, sin fusionar ni reasignar |
| Ruptura de las pruebas de contrato de 003 por los campos nuevos | Actualización mínima de la aserción de forma y del schema; ninguna prueba de semántica cambia |
| Import de LangGraph en un entorno sin proveedor | Imports perezosos dentro de los métodos; sin clave se inyecta la fachada determinista y no se importa el SDK |
| Frontera rota en el paquete HTTP | `api/ruff.toml` prohíbe el adaptador y los SDK; `ruff check src/` como puerta |
| El alta mantiene el cerrojo durante una llamada de red | La clasificación ocurre antes de `_cerrojo_de_componente`; sólo la detección y la escritura quedan serializadas |
| El alta con clave encadena la llamada del triaje y la del detector de duplicados | Se acepta como trade-off: SC-007 acota el triaje, no el alta; cada llamada tiene su propio `timeout=15` y ningún fallo del proveedor rompe el alta |
| El triaje agéntico tarda más que el determinista | El respaldo acota el peor caso y la recuperación se omite sin almacén; la suite usa LLM falso y no mide latencia real |

## Criterios de Cierre

- `uv run ruff check src/` sin errores, sin `noqa` nuevos y con las fronteras de agentes activas en
  dominio, aplicación, inbound y api.
- `uv run pytest -q` en verde **sin red, sin Gemini, sin PostgreSQL y sin Docker**, con la clave
  retirada por la fixture aunque esté definida en el entorno.
- `tests/test_spec_006_triage_agent.py` cubre E-01…E-07 y compara REST, CLI y MCP con el mismo
  reporte y el mismo historial.
- `tests/adapters/test_langgraph_triage_agent.py` demuestra: recuperación con los límites exactos,
  exclusión del propio incidente, deduplicación y orden, ausencia de almacén sin degradación,
  fallo del almacén sin degradación, plazo de recuperación agotado sin degradación (con un doble
  que bloquea y un plazo inyectado corto), fallo del LLM con respaldo, literal fuera del catálogo
  con respaldo, equipo incoherente con respaldo y prompt con criterios, catálogo y candidatos.
- La matriz de composición se prueba: sin clave → `RuleBasedTriageClassifier`; clave + SQLite o
  memoria → `LangGraphTriageAgent` con almacén `None`; clave + PostgreSQL → agente y almacén
  perezoso; construir el servicio no abre conexiones ni ejecuta DDL.
- El documento de triaje publica `strategy` y `similar_incident_ids` en los tres canales y el de
  alta publica `triage_strategy` y `similar_incident_ids`, sin persistirlos ni añadir columnas.
- Los tres canales usan `inbound/triage_contract.py`; ninguna respuesta publicada contiene
  `"heuristic"` y el transporte rechaza ese literal (SC-010).
- El triaje rechaza cuerpo con campos desconocidos y parámetros de consulta fuera del contrato con
  `422 TRIAGE_SOLICITUD_INVALIDA`.
- `contracts/incident-created.schema.json` de 003 valida el documento enriquecido y
  `specs/002-active-incidents-summary/contracts/summary.schema.json` permanece intacto con
  justificación registrada.
- Constitución 1.4.0 y ADR-011 enmendados en este mismo cambio; `AGENTS.md`, `README.md` y
  `docs/ROADMAP.md` actualizados; las excepciones de FR-017/SC-006 declaradas en la especificación y
  en el contrato de la consola.
