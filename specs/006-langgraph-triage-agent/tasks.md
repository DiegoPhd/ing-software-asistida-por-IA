---

description: "Lista de tareas ejecutables para el triaje agéntico con contexto histórico (H006)"
---

# Tareas: Triaje agéntico con contexto histórico y respaldo determinista (H006)

**Entrada**: documentos de diseño de `specs/006-langgraph-triage-agent/` (`plan.md`, `spec.md`,
`data-model.md`, `research.md`, `quickstart.md`, `contracts/`).

**Prerrequisitos**: `plan.md` y `spec.md` son obligatorios; `data-model.md` fija las entidades y
restricciones; `contracts/` fija la forma de los documentos de triaje y alta.

**Pruebas**: se piden explícitamente (Constitución §VII y tabla de trazabilidad de `spec.md`). Cada
escenario BDD `E-01`…`E-07` tiene **una** función en `tests/test_spec_006_triage_agent.py`; las
pruebas se escriben **antes** de la implementación de su historia.

**Alcance de trazas**: la spec define siete escenarios (`E-01`…`E-07`); los cinco nucleares son
`E-01`…`E-05` y `E-06`/`E-07` cubren el alta y la compatibilidad. No se silencia ninguno.

**Organización**: dominio y aplicación quedan verdes (Fase 2) antes de tocar cualquier adaptador.
Después, una fase por historia de usuario en orden de prioridad. Las tareas de gobernanza
(Constitución 1.3.1, ADR-011 y `docs/ROADMAP.md`) están cerradas y **no** forman parte de esta lista.

## Formato: `[ID] [P?] [Story] Descripción`

- **[P]**: paralelizable porque toca archivos distintos y no depende de otra tarea incompleta.
- **[Story]**: historia de usuario de `spec.md` (`US1`…`US4`).
- Todas las rutas son relativas a la raíz del repositorio.

## Convenciones de rutas

- Código: `src/` · Pruebas: `tests/` · Contratos: `specs/` · Documentación: `README.md`, `AGENTS.md`.

---

## Fase 1: Setup (infraestructura de pruebas offline)

**Propósito**: dejar la suite determinista y sin dependencias nuevas antes de escribir la primera
prueba de la capacidad.

- [ ] T001 Verificar que no se añade ninguna dependencia: ejecutar `uv sync --frozen` y confirmar que
      `pyproject.toml` y `uv.lock` quedan sin cambios; si el lock cambiara, detenerse y justificarlo
      antes de continuar.
- [ ] T002 [P] Añadir en `tests/conftest.py` una fixture autouse de sesión que retire
      `GEMINI_API_KEY` del entorno (y lo restaure al terminar), para que la suite nunca dependa de la
      máquina del desarrollador (D14, FR-022).

---

## Fase 2: Foundational — dominio y aplicación (bloqueante)

**Propósito**: ampliar el resultado de triaje y declarar el puerto/inyección en la aplicación, con
sus pruebas, **sin** tocar adaptadores. Al terminar esta fase, `src/domain/` y `src/application/`
deben quedar verdes.

**⚠️ CRÍTICO**: ninguna historia puede empezar hasta completar T006–T009.

### Pruebas (primero, deben fallar)

- [ ] T003 [P] Ampliar `tests/domain/test_triage_rules.py`: `TriageResult` conserva los seis campos
      vigentes, acepta construcción posicional con seis argumentos y usa los valores por defecto
      `data-model.md` §1.1 `TriageResult.strategy` y §1.1 `TriageResult.similar_incident_ids`;
      `classify_impact` devuelve `"heuristic"` y tupla vacía sin cambiar su aritmética (FR-001,
      FR-002, FR-009).
- [ ] T004 [P] Ampliar `tests/application/test_ports.py` con un doble que sólo implementa
      `classify(incident_id, raw_text)` y comprobar que satisface `TriageClassifierPort` por
      conformidad estructural (`isinstance` con `runtime_checkable`), según `data-model.md` §2.1.
- [ ] T005 [P] Ampliar `tests/application/test_services.py`: el servicio delega en el clasificador
      inyectado en `triage_incident` y en `create_incident`; sin clasificador usa `classify_impact`;
      la validación de `incident_id`/`raw_text` ocurre **antes** de invocar al clasificador; y el
      resultado del alta transporta `data-model.md` §2.3 `IncidentCreationResult.triage_strategy` y
      §2.3 `IncidentCreationResult.similar_incident_ids` sin escribirlos en el `Incident`.

### Implementación (dominio y aplicación)

- [ ] T006 [P] Añadir al final de `TriageResult` en `src/domain/triage_rules.py` los campos
      `strategy: str = "heuristic"` y `similar_incident_ids: Tuple[str, ...] = ()`, con docstring en
      español; no añadir imports, reloj ni E/S (`data-model.md` §1.1 `TriageResult.strategy`,
      `TriageResult.similar_incident_ids`).
- [ ] T007 [P] Declarar en `src/application/ports.py` el puerto `TriageClassifierPort` como
      `Protocol` `runtime_checkable` con `classify(incident_id: str, raw_text: str) -> TriageResult`;
      la firma no menciona LangGraph, Gemini, Pydantic ni transporte (`data-model.md` §2.1).
- [ ] T008 Estructurar en `src/application/services.py`: parámetro
      `triage_classifier: Optional[TriageClassifierPort] = None` **al final** del constructor, helper
      privado `_clasificar` usado por `triage_incident` y `create_incident`, y los dos campos nuevos
      al final de `IncidentCreationResult` poblados desde el resultado del triaje
      (`data-model.md` §2.2 `IncidentService.triage_classifier`, §2.3
      `IncidentCreationResult.triage_strategy`, `IncidentCreationResult.similar_incident_ids`).
      La clasificación ocurre antes del cerrojo por componente y nunca escribe en `incidents`.
- [ ] T009 **Checkpoint de dominio y aplicación**: ejecutar
      `uv run pytest tests/domain tests/application -v` y
      `uv run ruff check src/domain src/application` sobre `src/domain/triage_rules.py`,
      `src/application/ports.py` y `src/application/services.py`; no pasar a adaptadores hasta que
      ambos estén en verde.

**Checkpoint**: dominio y aplicación verdes y sin adaptadores nuevos.

---

## Fase 3: US1 — Entender un reporte descrito con otras palabras (P1) 🎯 MVP

**Meta**: un reporte parafraseado se clasifica por la vía agéntica (`strategy="langgraph_agent"`),
con una propuesta validada contra el catálogo cerrado y un respaldo estructural como destino del
grafo.

**Prueba independiente**: `POST /api/v1/incidents/triage` con el reporte parafraseado de caída total
de cobros devuelve `200` con `P0`, `payments-gateway`, `Backend-Core`, `strategy="langgraph_agent"`
y `similar_incident_ids` presente (lista vacía sin almacén).

### Pruebas de US1 ⚠️ (escribir primero y verlas fallar)

- [ ] T010 [P] [US1] Crear `tests/test_spec_006_triage_agent.py` con los dobles compartidos (LLM
      falso determinista inyectado por `llm_factory`, almacén semántico en memoria) y la función
      `test_bdd_e01_triaje_agentico_de_caida_de_cobros_parafraseada`: `TestClient(create_app(servicio))`
      con el reporte `INC-6001` de la spec, sin las palabras `"502"` ni `"urgente"` (E-01).
- [ ] T011 [P] [US1] Crear `tests/adapters/test_langgraph_triage_agent.py` con la prueba de propuesta
      válida del LLM falso (severidad, componente, equipo canónico, `rationale` recortado) y la del
      prompt: criterios P0–P3, catálogo cerrado componente→equipo, reporte delimitado y candidatos con
      título, componente, estado, similitud y fragmento ≤ 400 caracteres (FR-007, D15).

### Implementación de US1

- [ ] T012 [P] [US1] Añadir a `TriageResponse` en `src/adapters/inbound/api/schemas.py` los campos
      `strategy: str` y `similar_incident_ids: List[str]`, obligatorios y aditivos
      (`data-model.md` §6.1 `TriageResponse.strategy`, `TriageResponse.similar_incident_ids`).
- [ ] T013 [US1] Crear `src/adapters/outbound/langgraph_triage_agent.py` con: `RuleBasedTriageClassifier`
      como fachada sobre `classify_impact` (`strategy="heuristic_fallback"`), `_PropuestaTriaje`
      (cuatro campos de texto), estado tipado `TypedDict(total=False)`, nodo `retrieve_similar_incidents`
      que de momento devuelve lista vacía, nodo `reason_triage` con
      `ChatGoogleGenerativeAI(temperature=0, timeout=15, max_retries=0)` construido sólo en la
      invocación, `Command(goto=...)` hacia `__end__` o `fallback_rule_based`, imports perezosos de
      LangGraph/LangChain y `_log` a `stderr` (`data-model.md` §3 `LangGraphTriageAgent.candidates`,
      `.llm_failed`, `.result`, `.strategy`; §3.1).

**Checkpoint**: E-01 en verde y el adaptador existe con imports perezosos.

---

## Fase 4: US3 — Responder siempre, aunque falle el servicio de IA (P1)

**Meta**: sin credencial, con error del proveedor, con tiempo agotado o con una propuesta fuera del
catálogo, la operación responde `200` con clasificación válida y `strategy="heuristic_fallback"`; la
composición decide la implementación en un único punto.

**Prueba independiente**: con `GEMINI_API_KEY` ausente y con un `llm_factory` que lanza excepción, el
mismo reporte devuelve `P0`/`payments-gateway`/`Backend-Core` con estrategia de respaldo y sin error
visible.

### Pruebas de US3 ⚠️ (escribir primero y verlas fallar)

- [ ] T014 [US3] Añadir a `tests/test_spec_006_triage_agent.py` la función
      `test_bdd_e03_fallback_determinista_ante_fallo_del_proveedor`: sin clave, con error del
      proveedor, con timeout simulado y con literal fuera del catálogo, respuesta `200` con
      `strategy="heuristic_fallback"` y clasificación válida (E-03, FR-008).
- [ ] T015 [US3] Ampliar `tests/adapters/test_langgraph_triage_agent.py` con: excepción del proveedor,
      severidad/componente/equipo incompletos o fuera del catálogo, `rationale` vacío, equipo
      incoherente con `team_for_component`, y respaldo que **conserva** los IDs recuperados
      (`data-model.md` §3.1 `fallback_rule_based`, §5).
- [ ] T016 [P] [US3] Ampliar `tests/adapters/test_factory.py` con la matriz de composición de
      `data-model.md` §7: sin clave → `RuleBasedTriageClassifier`; clave + memoria/SQLite →
      `LangGraphTriageAgent` con almacén `None`; clave + PostgreSQL → agente y almacén perezoso;
      y que construir el servicio no abre conexiones ni ejecuta DDL.

### Implementación de US3

- [ ] T017 [US3] Reestructurar `build_incident_service` en `src/adapters/outbound/factory.py`: leer
      `GEMINI_API_KEY` una vez, construir el `_AlmacenSemanticoPerezoso` **sólo** con PostgreSQL y
      clave, inyectar `LangGraphTriageAgent` o `RuleBasedTriageClassifier` y conservar sin cambios el
      repositorio, el reloj y las dos reglas del detector de duplicados (`data-model.md` §7).
- [ ] T018 [US3] Completar en `src/adapters/outbound/langgraph_triage_agent.py` la validación de la
      propuesta (severidad contra `get_args(SeverityLevel)`, componente contra `COMPONENT_TEAM`,
      equipo igual a `team_for_component`, `rationale` no vacío, respuesta completa) y la degradación
      ante error, cuota o tiempo agotado del proveedor, registrando el motivo con `_log`
      (`data-model.md` §5).

**Checkpoint**: E-03 y la matriz de composición en verde sin red ni PostgreSQL.

---

## Fase 5: US2 — Usar incidentes pasados parecidos como contexto (P2)

**Meta**: el agente recupera hasta tres incidentes registrados parecidos, abiertos o resueltos, y los
publica como contexto de sólo lectura; un índice ausente o caído no degrada la estrategia.

**Prueba independiente**: con un historial con `INC-4101` e `INC-4102`, el triaje devuelve sus
identificadores ordenados y acotados; sin historial, la lista queda vacía y la estrategia sigue
siendo la agéntica.

### Pruebas de US2 ⚠️ (escribir primero y verlas fallar)

- [ ] T019 [US2] Añadir a `tests/test_spec_006_triage_agent.py` la función
      `test_bdd_e02_recuperacion_de_incidentes_similares_como_contexto`: historial con `INC-4101` e
      `INC-4102`, máximo tres identificadores, sin repetidos, orden de similitud descendente y
      coherencia con `P0`/`payments-gateway` (E-02).
- [ ] T020 [US2] Ampliar `tests/adapters/test_langgraph_triage_agent.py` con: consulta con
      `only_open=False`, `limit=3`, `min_similarity=0.45` y `exclude_incident_id`; deduplicación,
      orden y recorte; exclusión del propio incidente; ausencia de almacén; almacén que lanza; y
      plazo de recuperación agotado con un doble que bloquea y un `retrieval_timeout` corto; en todos
      los casos la estrategia **no** degrada (`data-model.md` §4).

### Implementación de US2

- [ ] T021 [US2] Implementar el nodo `retrieve_similar_incidents` en
      `src/adapters/outbound/langgraph_triage_agent.py`: sin almacén devuelve lista vacía; con
      almacén consulta `search_similar` con los parámetros de `data-model.md` §4 dentro de un hilo
      demonio con `join` de 4 s; captura cualquier fallo o plazo agotado, lo registra con `_log` y
      continúa; normaliza la salida según los invariantes de `data-model.md` §1.1
      `TriageResult.similar_incident_ids` (máximo 3, sin repetidos, sin el propio `incident_id`,
      orden del puerto) sin rutar nunca al respaldo por este motivo (FR-004/FR-005).

**Checkpoint**: E-02 en verde y la degradación del índice no cambia `strategy`.

---

## Fase 6: US4 — Usar el triaje enriquecido desde cualquier canal (P2)

**Meta**: REST, CLI y MCP publican los mismos campos con los mismos valores; el alta añade
`triage_strategy` y `similar_incident_ids`; los contratos anteriores siguen intactos.

**Prueba independiente**: el mismo reporte y el mismo historial producen el mismo documento
comparable en HTTP, consola y MCP; el alta confirma los campos nuevos; los campos y códigos previos
conservan su significado.

### Pruebas de US4 ⚠️ (escribir primero y verlas fallar)

- [ ] T022 [US4] Añadir a `tests/test_spec_006_triage_agent.py` la función
      `test_bdd_e04_rechazo_de_entradas_invalidas_antes_del_agente`: HTTP `422` con
      `TRIAGE_TEXTO_VACIO`, consola con salida `1` y `TRIAGE_ID_VACIO`, y `ToolError` de MCP con el
      mismo código; un clasificador espía demuestra que el agente y el almacén no se invocan
      (E-04, FR-014).
- [ ] T023 [US4] Añadir a `tests/test_spec_006_triage_agent.py` la función
      `test_bdd_e05_paridad_de_triaje_entre_rest_cli_y_mcp`: mismo servicio y mismo LLM falso;
      la CLI se ejecuta parcheando `src.adapters.inbound.cli.build_incident_service` y MCP con
      `create_server(servicio)` + `call_tool`; comparar `severity`, `component`, `recommended_team`,
      `strategy` y `similar_incident_ids` (E-05, FR-016).
- [ ] T024 [US4] Añadir a `tests/test_spec_006_triage_agent.py` la función
      `test_bdd_e06_alta_enriquecida_con_triage_strategy`: REST, CLI y MCP de alta confirman
      `triage_strategy` y `similar_incident_ids` junto a los campos vigentes; verificar que el
      incidente persistido no gana columnas ni guarda esos datos (E-06, FR-011, FR-019).
- [ ] T025 [US4] Añadir a `tests/test_spec_006_triage_agent.py` la función
      `test_bdd_e07_compatibilidad_de_los_contratos_anteriores`: identificador, severidad,
      componente, equipo, justificación, clave de grupo, datos del incidente, aviso de duplicados y
      códigos estables conservan nombre y significado (E-07, FR-017).
- [ ] T026 [P] [US4] Actualizar en `tests/adapters/test_cli.py` las dos aserciones de salida `2` → `1`
      del triaje ante `ValidationError` (`test_texto_en_blanco_sale_con_codigo_2` y
      `test_identificador_ausente_sale_con_codigo_2`); los errores de fuente y de archivo siguen
      saliendo `2` (D13, E-04).
- [ ] T027 [P] [US4] Ampliar `tests/adapters/test_mcp_server.py` con las claves nuevas en
      `triage_incident` y `create_incident`, y mantener la prueba de docstrings detallados y la de
      `stdout` limpio (FR-021).
- [ ] T028 [P] [US4] Ampliar en `tests/test_spec_003_lifecycle_sla.py` la aserción de forma del
      documento de alta (línea ~134) con las dos claves aditivas `triage_strategy` y
      `similar_incident_ids`, sin tocar ninguna aserción de semántica de duplicados o SLA.

### Implementación de US4

- [ ] T029 [P] [US4] Añadir a `IncidentCreatedResponse` en
      `src/adapters/inbound/lifecycle_contract.py` los campos `triage_strategy: str` y
      `similar_incident_ids: List[str]` (obligatorios, aditivos) y mapearlos en
      `to_incident_created_response` desde el resultado del alta (`data-model.md` §6.2
      `IncidentCreatedResponse.triage_strategy`, `IncidentCreatedResponse.similar_incident_ids`).
- [ ] T030 [P] [US4] Ajustar en `src/adapters/inbound/api/app.py` el endpoint de triaje para publicar
      los campos nuevos del `TriageResponse` y actualizar su docstring; el alta ya serializa por
      contrato compartido.
- [ ] T031 [P] [US4] En `src/adapters/inbound/cli.py`, hacer que `triage` salga `1` ante
      `ValidationError` (manteniendo `2` para `--raw-text`/`--file` y errores de archivo) y
      confirmar que el documento JSON incluye `strategy` y `similar_incident_ids` (D13, E-04).
- [ ] T032 [P] [US4] En `src/adapters/inbound/mcp_server.py`, serializar los campos nuevos en
      `triage_incident` y `create_incident` y reescribir sus docstrings detallados: qué hace, valor y
      semántica de `strategy`/`triage_strategy`, regla de `similar_incident_ids`, naturaleza de sólo
      lectura y códigos estables (`contracts/triage-mcp.md`).
- [ ] T033 [P] [US4] Ampliar `src/adapters/inbound/api/ruff.toml` con las prohibiciones de
      `langgraph`, `langchain`, `langchain-google-genai`, `pgvector` y
      `src.adapters.outbound.langgraph_triage_agent`; comprobar que `src/adapters/inbound/ruff.toml`
      ya prohíbe el adaptador del agente.

**Checkpoint**: E-04, E-05, E-06 y E-07 en verde y los tres canales publican los mismos valores.

---

## Fase 7: Pulido y preocupaciones transversales

- [ ] T034 [P] Auditar y ajustar los contratos JSON: `specs/003-incident-lifecycle-sla/contracts/incident-created.schema.json`
      (dos claves obligatorias y aditivas) y `specs/003-incident-lifecycle-sla/contracts/create-api.md`
      (ejemplo y reglas de paridad); confirmar que `specs/006-langgraph-triage-agent/contracts/triage.schema.json`
      y `contracts/creation-delta.md` describen exactamente lo implementado. No se toca
      `specs/002-active-incidents-summary/contracts/summary.schema.json` (D17).
- [ ] T035 [P] Verificar la coherencia de `specs/006-langgraph-triage-agent/contracts/triage-api.md`,
      `contracts/triage-cli.md` y `contracts/triage-mcp.md` con la implementación final (estados,
      códigos y campos), y corregir cualquier desviación documental.
- [ ] T036 [P] Actualizar `README.md` y `AGENTS.md` con la arquitectura de H006 (puerto, agente,
      fachada, composición, fixture offline) y los comandos de validación; no modificar
      `docs/ROADMAP.md`, `docs/adr/011-*.md` ni `docs/constitution.md` (gobierno ya cerrado).
- [ ] T037 Ejecutar y dejar limpio `uv run ruff check src/` (sin `noqa` nuevos) verificando las
      fronteras de `src/domain/ruff.toml`, `src/application/ruff.toml`,
      `src/adapters/inbound/ruff.toml` y `src/adapters/inbound/api/ruff.toml`.
- [ ] T038 Ejecutar `uv run pytest -v` y confirmar la suite completa en verde, incluidos
      `tests/test_spec_006_triage_agent.py` y `tests/adapters/test_langgraph_triage_agent.py`, sin
      red, sin Gemini, sin PostgreSQL y sin Docker.
- [ ] T039 Comprobar el aislamiento de la credencial: definir `GEMINI_API_KEY` en el entorno y
      repetir la suite de `tests/test_spec_006_triage_agent.py`; la fixture de `tests/conftest.py`
      debe impedir cualquier llamada real y la suite debe seguir verde.
- [ ] T040 Ejecutar la validación de `specs/006-langgraph-triage-agent/quickstart.md` (secciones 3 a
      6) con `$env:PYTHONIOENCODING='utf-8'` y confirmar `heuristic_fallback` sin clave, la salida
      `1` de la CLI ante entrada vacía y la paridad del documento en los tres canales.

---

## Dependencias y orden de ejecución

### Dependencias entre fases

- **Fase 1 (Setup)**: sin dependencias; puede empezar de inmediato.
- **Fase 2 (Foundational)**: depende de T001–T002; **bloquea** todas las historias.
- **Fase 3 (US1)**: depende de T006–T009.
- **Fase 4 (US3)**: depende de T013 (módulo del agente) y T008 (campos del resultado del alta).
- **Fase 5 (US2)**: depende de T013 y T017 (el agente ya está compuesto).
- **Fase 6 (US4)**: depende de T006–T009 (dominio/aplicación) y de T012 (DTO de triaje); para la
  paridad real conviene cerrar US1, US3 y US2.
- **Fase 7 (Pulido)**: depende de todas las historias.

### Dependencias entre historias

- **US1 (P1)**: independiente tras la Fase 2.
- **US3 (P1)**: reutiliza el módulo creado por US1 (mismo archivo, sin paralelismo real).
- **US2 (P2)**: reutiliza el grafo de US1; no rompe US3 porque el respaldo conserva los IDs.
- **US4 (P2)**: publica lo que las tres anteriores producen; no introduce reglas nuevas.

### Dentro de cada historia

- Las pruebas se escriben y fallan antes de la implementación.
- Modelo/puerto antes del servicio; servicio antes de los adaptadores; adaptador antes del canal.
- Los archivos compartidos (`tests/test_spec_006_triage_agent.py`,
  `tests/adapters/test_langgraph_triage_agent.py`,
  `src/adapters/outbound/langgraph_triage_agent.py`) impiden marcar `[P]` a tareas que los editan.

### Oportunidades de paralelismo

- Fase 1: T002 en paralelo con T001.
- Fase 2: T003, T004, T005 en paralelo; T006 y T007 en paralelo.
- Fase 3: T010 y T011 en paralelo (archivos nuevos distintos).
- Fase 4: T016 en paralelo con T014/T015 (archivo distinto).
- Fase 6: T026, T027 y T028 en paralelo; T029–T033 en paralelo entre sí (archivos distintos).
- Fase 7: T034, T035 y T036 en paralelo; T037 y T038 son puertas secuenciales.

---

## Ejemplo de ejecución paralela: US4

```text
# Pruebas de forma de canales, en paralelo (archivos distintos):
Tarea: "Ajustar las dos aserciones de salida 2 → 1 en tests/adapters/test_cli.py"
Tarea: "Ampliar tests/adapters/test_mcp_server.py con las claves nuevas"
Tarea: "Añadir las dos claves aditivas en tests/test_spec_003_lifecycle_sla.py"

# Implementación de transporte, en paralelo (archivos distintos):
Tarea: "Añadir triage_strategy y similar_incident_ids en src/adapters/inbound/lifecycle_contract.py"
Tarea: "Publicar los campos nuevos en src/adapters/inbound/api/app.py"
Tarea: "Salida 1 ante ValidationError en src/adapters/inbound/cli.py"
Tarea: "Serializar y documentar en src/adapters/inbound/mcp_server.py"
Tarea: "Prohibir los SDK de agentes en src/adapters/inbound/api/ruff.toml"
```

---

## Estrategia de implementación

### MVP primero (sólo US1)

1. Completar Fase 1 y Fase 2 (dominio y aplicación verdes).
2. Completar Fase 3 (US1).
3. **Parar y validar**: `uv run pytest tests/test_spec_006_triage_agent.py::test_bdd_e01_triaje_agentico_de_caida_de_cobros_parafraseada -v`.
4. Demostrar el triaje agéntico por HTTP con el LLM falso.

### Entrega incremental

1. Fases 1–2 → base determinista intacta y puerto listo.
2. US1 → comprensión del reporte real (MVP).
3. US3 → disponibilidad garantizada sin proveedor.
4. US2 → contexto histórico como mejora de calidad.
5. US4 → paridad de canales y alta enriquecida.
6. Fase 7 → contratos, documentación y puertas de validación.

---

## Trazabilidad de escenarios

| Escenario | Tarea de prueba | Función |
|---|---|---|
| E-01 | T010 | `test_bdd_e01_triaje_agentico_de_caida_de_cobros_parafraseada` |
| E-02 | T019 | `test_bdd_e02_recuperacion_de_incidentes_similares_como_contexto` |
| E-03 | T014 | `test_bdd_e03_fallback_determinista_ante_fallo_del_proveedor` |
| E-04 | T022 (+T026) | `test_bdd_e04_rechazo_de_entradas_invalidas_antes_del_agente` |
| E-05 | T023 | `test_bdd_e05_paridad_de_triaje_entre_rest_cli_y_mcp` |
| E-06 | T024 (+T028) | `test_bdd_e06_alta_enriquecida_con_triage_strategy` |
| E-07 | T025 | `test_bdd_e07_compatibilidad_de_los_contratos_anteriores` |

---

## Notas

- `[P]` significa archivos distintos y sin dependencia de una tarea incompleta; no autoriza a editar
  el mismo archivo desde dos tareas.
- Las pruebas de la capacidad no abren red, proveedor real, PostgreSQL ni Docker (D14, FR-022).
- La estrategia y los identificadores de contexto **no** se persisten ni requieren columnas
  (FR-019); si una tarea los escribiera en `incidents` o en `incident_embeddings`, está mal.
- La única escritura del alta sigue siendo el `INSERT` estricto del incidente; el índice derivado es
  de sólo lectura para el triaje (FR-012/FR-013).
- Los diagnósticos van a `stderr` con `_log`; en MCP `stdout` queda reservado a JSON-RPC (FR-021).
- Commit tras cada tarea o grupo lógico; no se entrega nada sin T037 y T038 en verde.
