# Especificación de Funcionalidad: Triaje agéntico con contexto histórico y respaldo determinista

**Rama de la funcionalidad**: `006-langgraph-triage-agent`

**Creado**: 2026-12-01

**Estado**: Borrador

**Entrada**: Descripción del usuario: "Requerimiento de negocio del Hito 006: cuando llegue un reporte de incidente (para triaje directo o para registro completo), el sistema debe entender el problema real incluso si no usa palabras clave literales, consultar incidentes pasados parecidos como referencia de contexto y nunca dejar de responder aunque falle el servicio de IA." Las restricciones y reglas exactas del requerimiento se recogen en la sección de Requisitos Funcionales.

## Clarifications

### Session 2026-12-01

- Q: ¿Qué valor tiene `strategy` en el camino determinista y qué informa la clasificación por reglas cuando actúa como respaldo? → A: El `dataclass` del dominio conserva `"heuristic"` como valor por defecto por compatibilidad, pero **ninguna operación publicada puede informarlo**: el transporte sólo admite `"langgraph_agent"` o `"heuristic_fallback"`. `RuleBasedTriageClassifier` informa siempre `"heuristic_fallback"` y un resultado con `"heuristic"` se rechaza como contrato incumplido.
- Q: ¿Se inyecta el agente cuando el almacenamiento es SQLite o memoria y existe `GEMINI_API_KEY`? → A: Sí, el agente se inyecta igual; al no existir almacén semántico se omite la recuperación, `similar_incident_ids` queda vacío y el LLM clasifica con el texto. No tener PostgreSQL no prohíbe el agente.
- Q: ¿Cómo se ordenan y deduplican los identificadores de `similar_incident_ids`? → A: Máximo 3, sin identificadores repetidos, en el orden de similitud descendente que devuelve el puerto, excluyendo el propio `incident_id` cuando ya exista.
- Q: ¿Cómo se garantiza la coherencia entre severidad, componente y equipo propuestos por el agente? → A: El agente devuelve un componente del catálogo cerrado y el equipo se deriva con `team_for_component`; si el LLM devuelve un literal fuera de `SeverityLevel`, `Team` o el catálogo de componentes, se descarta su salida y se aplica el fallback determinista.
- Q: ¿El agente de triaje calcula o inventa `duplicate_group_key`? → A: No; sigue siendo responsabilidad del dominio y del detector de duplicados. En el triaje stateless permanece `None`.
- Q: ¿Qué nombres y tipos tienen los campos nuevos en los contratos? → A: En triaje el campo es `strategy` y en el alta `triage_strategy`; `similar_incident_ids` es tupla en dominio y lista en JSON. La estrategia no se persiste y no se añaden columnas.
- Q: ¿Qué tiempo de espera y qué política de reintentos se fijan para el proveedor? → A: 15 segundos y `max_retries=0`, con diagnóstico por `stderr`; un tiempo agotado nunca rompe la operación.
- Q: ¿Cuándo se invoca el agente respecto de la validación de entradas? → A: La validación existente no cambia; el agente sólo se invoca después de validar `incident_id` y `raw_text`.
- Q: ¿Qué plazo tiene la recuperación de contexto? → A: 4 segundos como máximo, ejecutada fuera del hilo del canal; agotado el plazo se trata como historial no disponible: lista vacía, diagnóstico por `stderr` y estrategia sin degradar. Con 15 segundos de proveedor, el presupuesto queda por debajo de los 20 segundos de SC-007.
- Q: ¿Qué ocurre con un campo o parámetro fuera del contrato de triaje? → A: Se rechaza con `422 TRIAGE_SOLICITUD_INVALIDA`, igual que en el alta y el resumen; no se ignora en silencio.
- Q: ¿Qué código de salida usa la consola ante entrada inválida de aplicación en el triaje? → A: `1`, también cuando `--incident-id` se omite y se trata como vacío. Los errores propios del adaptador (fuente ambigua, archivo ilegible, conflicto de identificador) conservan `2`. Es la única excepción registrada al código de salida vigente de H001 y se declara en el contrato de la consola.

## Escenarios de Usuario y Pruebas *(obligatorio)*

### Historia de Usuario 1 - Entender un reporte descrito con otras palabras (Prioridad: P1)

Como persona de guardia que recibe reportes escritos por otras personas, necesito que el sistema comprenda el impacto real del problema aunque no use las palabras exactas del catálogo, para no clasificar como leve una caída que está afectando a los clientes.

**Por qué esta prioridad**: es el valor central del hito; sin comprensión del problema real, el resto de mejoras no aporta nada.

**Prueba independiente**: enviando por triaje un reporte parafraseado —que no contiene "502" ni "urgente"— se obtiene una severidad, un componente y un equipo coherentes con el impacto descrito, y la respuesta indica que la clasificación la produjo la vía agéntica.

**Escenarios de aceptación**:

1. Un reporte de caída total de cobros en el checkout, sin palabras clave literales, se clasifica como `P0`, componente `payments-gateway` y equipo `Backend-Core` (E-01).
2. La respuesta del triaje informa siempre qué estrategia produjo la clasificación y deja constancia cuando no pudo usarse la vía agéntica (E-01, E-03).

---

### Historia de Usuario 2 - Usar incidentes pasados parecidos como contexto (Prioridad: P2)

Como analista de guardia, necesito que el triaje consulte incidentes ya registrados que se parezcan al reporte entrante, abiertos o resueltos, para aprovechar el conocimiento acumulado y reconocer patrones ya vistos.

**Por qué esta prioridad**: mejora la calidad y la confianza de la clasificación, pero el sistema ya entrega valor sin este contexto; por eso no bloquea el resto del hito.

**Prueba independiente**: con un historial que contiene incidentes parecidos al reporte, la respuesta del triaje incluye sus identificadores como referencia; sin historial parecido, la respuesta sigue siendo válida y la lista queda vacía.

**Escenarios de aceptación**:

1. La recuperación de incidentes parecidos devuelve como máximo tres identificadores, sin repetidos y ordenados de mayor a menor similitud (E-02).
2. Si no hay incidentes parecidos o la consulta del historial no está disponible, el triaje continúa con el texto del reporte y no aborta (E-02).
3. Las referencias históricas son sólo contexto: no modifican incidentes, no deciden la clave de duplicados y no se confunden con un aviso de duplicado (E-02).

---

### Historia de Usuario 3 - Responder siempre, aunque falle el servicio de IA (Prioridad: P1)

Como responsable de operaciones, necesito que el triaje siga respondiendo con una clasificación válida cuando no haya credencial del proveedor, el proveedor falle o agote el tiempo, o su respuesta no respete el catálogo, para que la guardia nunca se quede sin triaje.

**Por qué esta prioridad**: la disponibilidad del triaje es una garantía operativa; una degradación silenciosa o un error visible serían peores que no tener la mejora.

**Prueba independiente**: con el servicio de IA no disponible, el mismo reporte se clasifica con las reglas deterministas vigentes y la respuesta declara explícitamente la estrategia de respaldo, sin error ni documento parcial.

**Escenarios de aceptación**:

1. Ante ausencia de credencial, error del proveedor o tiempo agotado, el triaje responde con una clasificación válida y la estrategia de respaldo (E-03).
2. Ante una respuesta del proveedor fuera del catálogo cerrado de severidad, componente o equipo, se descarta esa propuesta y se aplica el respaldo (E-03).
3. La degradación nunca es silenciosa: la respuesta siempre declara la estrategia aplicada (E-03).

---

### Historia de Usuario 4 - Usar el triaje enriquecido desde cualquier canal (Prioridad: P2)

Como ingeniero que opera por HTTP, por consola o desde un asistente conectado, necesito recibir los mismos campos enriquecidos y los mismos valores en los tres canales, para que ninguna interfaz se convierta en una segunda verdad.

**Por qué esta prioridad**: la paridad ya es una obligación del repositorio; esta historia garantiza que los campos nuevos no rompan esa propiedad ni los contratos anteriores.

**Prueba independiente**: para el mismo reporte y el mismo historial, las tres interfaces devuelven la misma estrategia y los mismos identificadores de contexto, y las respuestas anteriores conservan sus campos y códigos.

**Escenarios de aceptación**:

1. El triaje por HTTP, por consola y por la herramienta MCP devuelve la estrategia y los identificadores de contexto con los mismos valores (E-05).
2. El alta informa la estrategia de triaje aplicada en un campo con nombre propio y conserva todos sus campos vigentes (E-06).
3. Los contratos de Semana 1, Semana 2 y Práctica Guiada de Semana 3 siguen funcionando sin cambios para quien los consume (E-07).

---

### Casos Límite

- **Historial vacío**: no hay incidentes parecidos; la respuesta incluye la lista de identificadores vacía y la clasificación sigue siendo la de la vía agéntica, no la de respaldo.
- **Historial no disponible**: la consulta del historial falla o el índice no existe; el triaje continúa con el texto del reporte, deja la lista vacía y no degrada la estrategia por ese motivo.
- **Sin almacén semántico pero con credencial**: con memoria o SQLite y `GEMINI_API_KEY` presente, el agente se invoca igual, la recuperación se omite, `similar_incident_ids` queda vacío y el LLM clasifica con el texto; la estrategia es la de la vía agéntica.
- **Más de tres parecidos**: se conservan únicamente los tres de mayor similitud.
- **Identificadores repetidos**: la lista no repite identificadores aunque la recuperación los entregue duplicados.
- **El propio incidente entre los parecidos**: un identificador igual al del reporte se excluye de la lista de referencias.
- **Parecidos de otro componente**: un incidente histórico de otro componente puede aparecer como referencia, pero nunca cambia por sí mismo la severidad, el componente ni el equipo decididos.
- **Proveedor lento**: el tiempo de espera está acotado; al agotarse se aplica el respaldo y la operación responde con normalidad.
- **Índice lento**: la recuperación se acota a 4 segundos; al agotarse se continúa sin contexto, con lista vacía y la estrategia de la vía agéntica intacta.
- **Proveedor devuelve un literal desconocido**: severidad, componente o equipo fuera del catálogo cerrado, o una respuesta incompleta, se descartan y activan el respaldo completo.
- **Respaldo con el mismo resultado**: aunque el respaldo produzca exactamente la misma clasificación que habría producido la vía agéntica, la estrategia informada sigue siendo la de respaldo.
- **Sin contexto y sin proveedor**: se combinan ambas degradaciones; la respuesta sigue siendo válida, con estrategia de respaldo y lista de referencias vacía.
- **Entrada vacía o con sólo espacios**: se rechaza antes de invocar al proveedor y antes de tocar el almacenamiento; no se emite documento parcial.
- **Campo fuera del contrato**: se rechaza como entrada inválida con `TRIAGE_SOLICITUD_INVALIDA`, igual que en los contratos vigentes, sin ignorarse en silencio; incluye un parámetro de consulta desconocido o repetido.
- **Volumen alto**: con al menos 10.000 incidentes registrados, la consulta de contexto sigue limitada a tres referencias y no degrada la exactitud.

## Escenarios BDD

Los escenarios usan el lenguaje del negocio y del contrato publicado. Cada uno se automatiza en una única función de `tests/test_spec_006_triage_agent.py`.

### E-01 — Un reporte parafraseado de caída de cobros se clasifica por la vía agéntica

**Dado** que la vía agéntica está disponible y el reporte `INC-6001` dice "no podemos cobrar a nadie: el checkout se queda cargando y ningún cliente completa su compra", sin usar "502" ni "urgente",
**Cuando** el reporte se envía al triaje por HTTP,
**Entonces** la respuesta es `200` con severidad `P0`, componente `payments-gateway`, equipo `Backend-Core`, `strategy="langgraph_agent"` y el campo `similar_incident_ids` presente.

**Prueba**: `tests/test_spec_006_triage_agent.py::test_bdd_e01_triaje_agentico_de_caida_de_cobros_parafraseada`

### E-02 — Los incidentes históricos parecidos enriquecen la clasificación

**Dado** un historial con los incidentes `INC-4101` ("el checkout no completa pagos desde esta mañana") e `INC-4102` ("los clientes no pueden finalizar la compra"), ambos parecidos al reporte `INC-6002` sobre cobros en el checkout,
**Cuando** el reporte se envía al triaje,
**Entonces** `similar_incident_ids` contiene como máximo tres identificadores, sin repetir, en orden de similitud descendente e incluyendo a `INC-4101` e `INC-4102`, coherentes con la clasificación `P0` de `payments-gateway`.

**Prueba**: `tests/test_spec_006_triage_agent.py::test_bdd_e02_recuperacion_de_incidentes_similares_como_contexto`

### E-03 — El triaje degrada al respaldo determinista cuando el servicio de IA no responde

**Dado** que el servicio de IA no está disponible para el reporte de caída de cobros, por ausencia de credencial, error del proveedor, tiempo agotado o una respuesta fuera del catálogo cerrado de severidad, componente o equipo,
**Cuando** el reporte se envía al triaje,
**Entonces** la respuesta es `200` con una clasificación válida —`P0`, `payments-gateway` y `Backend-Core`— y `strategy="heuristic_fallback"`, sin error visible ni documento parcial.

**Prueba**: `tests/test_spec_006_triage_agent.py::test_bdd_e03_fallback_determinista_ante_fallo_del_proveedor`

### E-04 — Una entrada vacía o con sólo espacios se rechaza antes de clasificar

| Canal | Entrada inválida | Respuesta esperada |
|-------|------------------|--------------------|
| HTTP | `raw_text` con sólo espacios | `422` con el código estable de texto vacío |
| Consola | `incident_id` vacío | código de salida `1` y el código estable de identificador vacío |
| MCP | `incident_id` vacío | error controlado con el código estable de identificador vacío |

**Dado** un reporte con identificador o texto vacío, compuesto sólo por espacios,
**Cuando** se envía al triaje por cualquiera de los canales de la tabla,
**Entonces** se rechaza con la respuesta esperada de su canal antes de invocar al agente o al almacenamiento.

**Prueba**: `tests/test_spec_006_triage_agent.py::test_bdd_e04_rechazo_de_entradas_invalidas_antes_del_agente`

### E-05 — El triaje enriquecido es equivalente en HTTP, consola y MCP

**Dado** el mismo reporte `INC-6005` y el mismo historial de incidentes parecidos,
**Cuando** el reporte se envía al triaje por HTTP, por consola y por la herramienta MCP,
**Entonces** las tres respuestas contienen `strategy` y `similar_incident_ids` con los mismos valores y coinciden también en severidad, componente y equipo, con diferencias sólo de sobre del canal.

**Prueba**: `tests/test_spec_006_triage_agent.py::test_bdd_e05_paridad_de_triaje_entre_rest_cli_y_mcp`

### E-06 — El alta informa la estrategia de triaje aplicada

**Dado** un reporte válido y un almacenamiento sin incidentes equivalentes,
**Cuando** se registra el incidente `INC-6006` por HTTP, por consola y por la herramienta MCP de alta,
**Entonces** cada canal confirma el alta con `triage_strategy` y `similar_incident_ids` además de todos los campos vigentes, y `duplicate_group_key` conserva su significado actual.

**Prueba**: `tests/test_spec_006_triage_agent.py::test_bdd_e06_alta_enriquecida_con_triage_strategy`

### E-07 — Los contratos anteriores siguen intactos

**Dado** el mismo reporte y el mismo estado que usaban las pruebas de Semana 1, Semana 2 y Práctica Guiada de Semana 3,
**Cuando** se ejecuta el triaje y el alta vigentes,
**Entonces** los campos anteriores —identificador, severidad, componente, equipo recomendado, justificación, clave de grupo, datos del incidente y aviso de duplicados— conservan su nombre, su significado y sus valores, y los códigos de error previos mantienen su semántica.

**Prueba**: `tests/test_spec_006_triage_agent.py::test_bdd_e07_compatibilidad_de_los_contratos_anteriores`

### Trazabilidad

| Escenario | Comportamiento | Prueba |
|-----------|----------------|--------|
| E-01 | Paráfrasis de caída total de cobros clasificada como P0 por la vía agéntica | `test_bdd_e01_triaje_agentico_de_caida_de_cobros_parafraseada` |
| E-02 | Contexto histórico en `similar_incident_ids`, máximo tres y coherente | `test_bdd_e02_recuperacion_de_incidentes_similares_como_contexto` |
| E-03 | Respaldo determinista con `strategy="heuristic_fallback"` | `test_bdd_e03_fallback_determinista_ante_fallo_del_proveedor` |
| E-04 | Rechazo de entradas inválidas antes del agente y del almacenamiento | `test_bdd_e04_rechazo_de_entradas_invalidas_antes_del_agente` |
| E-05 | Paridad de triaje entre HTTP, consola y MCP | `test_bdd_e05_paridad_de_triaje_entre_rest_cli_y_mcp` |
| E-06 | Alta enriquecida con `triage_strategy` | `test_bdd_e06_alta_enriquecida_con_triage_strategy` |
| E-07 | Compatibilidad de los contratos anteriores | `test_bdd_e07_compatibilidad_de_los_contratos_anteriores` |

## Requisitos *(obligatorio)*

### Requisitos Funcionales

- **FR-001**: El resultado del triaje DEBE incorporar dos campos nuevos: `strategy` y `similar_incident_ids`. Los campos vigentes `incident_id`, `severity`, `component`, `recommended_team`, `rationale` y `duplicate_group_key` DEBEN conservar su nombre, su tipo y su significado.
- **FR-002**: `strategy` DEBE declarar el camino que produjo la clasificación. Los **únicos** valores publicables son `"langgraph_agent"`, cuando clasifica la vía agéntica, y `"heuristic_fallback"`, cuando la vía agéntica no pudo usarse y clasificó el respaldo determinista. El valor `"heuristic"` queda reservado al `dataclass` del dominio por compatibilidad con constructores anteriores y NUNCA DEBE publicarse por REST, consola ni MCP: el contrato de transporte lo rechaza. Una operación publicada que devolviera `"heuristic"` es un incumplimiento del contrato, no una degradación aceptable.
- **FR-003**: `similar_incident_ids` DEBE contener los identificadores de los incidentes recuperados como contexto, con un máximo de tres, sin repetidos, ordenados de mayor a menor similitud y excluyendo el identificador del propio reporte cuando ya exista. Una lista vacía es un valor válido.
- **FR-004**: Antes de clasificar, el sistema DEBE consultar el historial de incidentes registrados, tanto abiertos como resueltos, con `only_open=False`, `limit=3` y `min_similarity=0.45`. La consulta forma parte del flujo de razonamiento del agente y no requiere que el reporte esté registrado.
- **FR-005**: Si la consulta del historial devuelve un resultado vacío o falla porque el índice no existe o no está disponible, el triaje DEBE continuar con el texto del reporte, informar `similar_incident_ids` vacío y mantener la estrategia de la vía agéntica. Este fallo no activa por sí mismo el respaldo determinista ni se propaga como error del canal. La consulta DEBE quedar acotada a 4 segundos; agotado el plazo se trata como historial no disponible (lista vacía, diagnóstico por `stderr`, estrategia intacta).
- **FR-006**: El contexto histórico DEBE limitarse a incidentes registrados. No DEBE recuperarse ningún otro material —playbooks, runbooks, manuales o bases de conocimiento— ni usarse como fuente de clasificación.
- **FR-007**: La vía agéntica DEBE clasificar el reporte por su impacto real, incluyendo descripciones parafraseadas que no usen las palabras literales del catálogo, y DEBE devolver una severidad del catálogo cerrado, un componente del catálogo cerrado y un equipo derivado de ese componente con el catálogo canónico; el proveedor no puede imponer un equipo incoherente.
- **FR-008**: El sistema DEBE aplicar automáticamente el respaldo determinista basado en la clasificación por impacto vigente cuando falte `GEMINI_API_KEY`, cuando el proveedor devuelva un error o agote el tiempo, o cuando el grafo produzca un resultado fuera de los literales válidos de severidad, componente o equipo, o una respuesta incompleta. En ese caso `strategy` DEBE ser `"heuristic_fallback"` y el resultado DEBE ser una clasificación válida; el fallo NUNCA DEBE propagarse como error visible del canal.
- **FR-009**: El respaldo DEBE ser determinista y reproducible: para el mismo reporte, el mismo historial y el mismo instante de referencia, DEBE producir la misma clasificación que la regla de impacto vigente del dominio.
- **FR-010**: La degradación NUNCA DEBE ser silenciosa. Toda respuesta de triaje DEBE declarar la estrategia aplicada, incluso cuando el respaldo produzca el mismo resultado que habría producido la vía agéntica.
- **FR-011**: El alta persistente por HTTP (`POST /api/v1/incidents`), por consola (`create`) y por MCP (`create_incident`) DEBE exponer `triage_strategy` —con los mismos valores y semántica de `strategy`— y `similar_incident_ids`, conservando todos los campos vigentes del alta.
- **FR-012**: El triaje y la consulta de contexto DEBEN ser operaciones de sólo lectura: no DEBEN persistir el resultado, no DEBEN modificar ni fusionar incidentes y no DEBEN escribir en el índice histórico. Cuando la vía agéntica y el almacén semántico estén disponibles, el alta DEBE consultar el contexto antes de persistir para poder informarlo; sin clasificador inyectado o sin almacén, `similar_incident_ids` queda vacío y el alta sigue siendo válida. La recuperación no DEBE escribir en el índice y la única escritura de la operación DEBE ser el incidente nuevo.
- **FR-013**: La recuperación de contexto DEBE ser informativa y no DEBE decidir `duplicate_group_key`, marcar `is_duplicate` ni sustituir la detección de duplicados vigente; esa responsabilidad sigue siendo del dominio y del detector de duplicados.
- **FR-014**: El triaje DEBE rechazar `incident_id` o `raw_text` vacíos o compuestos sólo por espacios antes de invocar a la vía agéntica y antes de acceder al almacenamiento. En HTTP responde `422` con el código estable correspondiente; en la consola termina con código de salida `1` (también cuando `--incident-id` se omite y cuenta como vacío); en MCP devuelve un error controlado con el mismo código estable. En ningún caso se emite un resultado parcial.
- **FR-015**: `POST /api/v1/incidents/triage`, `cli triage`, la herramienta MCP de triaje y la herramienta MCP de alta DEBEN invocar el mismo caso de uso y compartir la semántica de clasificación, contexto y respaldo; ningún canal DEBE duplicar reglas ni elegir por su cuenta la estrategia.
- **FR-016**: Para el mismo reporte, el mismo historial y el mismo estado, los tres canales DEBEN informar los mismos valores de `severity`, `component`, `recommended_team`, `strategy` y `similar_incident_ids`. Las diferencias permitidas son las de sobre del canal: estado HTTP, cabeceras, formato de salida, códigos de salida y forma del documento de error.
- **FR-017**: Los contratos publicados de Semana 1, Semana 2 y Práctica Guiada de Semana 3 DEBEN seguir funcionando: no se renombra ni se retira ningún campo, ruta, comando, herramienta o código de error vigente. Los campos nuevos son aditivos. Se admiten dos excepciones, ambas declaradas en este hito: (a) las aserciones de forma que comparan el documento completo incorporan las claves aditivas del alta; (b) el código de salida del triaje de la consola ante entrada inválida de aplicación pasa de `2` a `1` (FR-014), con los códigos estables intactos. Ninguna otra prueba vigente cambia su semántica.
- **FR-018**: En el alta el campo de estrategia se llama `triage_strategy`; en el triaje se llama `strategy`. Ambos DEBEN contener los mismos literales y la misma semántica para el mismo camino de clasificación.
- **FR-019**: La estrategia y los identificadores de contexto NO DEBEN persistirse como datos del incidente ni exigir cambios en el esquema de almacenamiento; son parte de la respuesta observable de la operación.
- **FR-020**: Los tres canales DEBEN rechazar campos, parámetros u opciones fuera de su contrato, en lugar de ignorarlos en silencio, y DEBEN informar qué campo falló con un mensaje comprensible. En el triaje por HTTP, un campo desconocido en el cuerpo o un parámetro de consulta fuera del contrato responde `422 TRIAGE_SOLICITUD_INVALIDA`; el cuerpo del triaje no admite campos adicionales.
- **FR-021**: Los diagnósticos del triaje agéntico —incluidos los fallos del proveedor y las degradaciones— DEBEN registrarse en el canal de diagnóstico, nunca mezclados con la respuesta de negocio; el diagnóstico se emite por `stderr` y en MCP el canal de protocolo DEBE permanecer limpio.
- **FR-022**: La ausencia de `GEMINI_API_KEY` DEBE ser un estado válido y no un error de arranque ni de configuración del servidor.
- **FR-023**: La consulta de contexto y la clasificación DEBEN respetar el catálogo cerrado de componentes y equipos del dominio; un componente o equipo fuera del catálogo en la propuesta del agente DEBE descartarse y activar el respaldo.
- **FR-024**: El tiempo de espera del proveedor DEBE ser de 15 segundos y la política de reintentos DEBE ser `max_retries=0`, es decir, un único intento; agotado el tiempo, la operación responde con el respaldo dentro del objetivo de tiempo de SC-007 y un tiempo agotado NUNCA DEBE romper la operación.
- **FR-025**: El agente DEBE inyectarse siempre que exista `GEMINI_API_KEY`, con independencia del motor de almacenamiento —memoria, SQLite o PostgreSQL—; la ausencia de almacén semántico sólo omite la recuperación de contexto y no prohíbe el uso del agente ni degrada la estrategia.

### Interfaces de los Canales

| Capacidad | Canal HTTP | Canal de consola | Herramienta MCP |
|-----------|------------|------------------|-----------------|
| Triaje enriquecido | `POST /api/v1/incidents/triage` → `200` | `triage` | `triage_incident` |
| Alta enriquecida | `POST /api/v1/incidents` → `201` | `create` | `create_incident` |

- El documento de triaje contiene `incident_id`, `severity`, `component`, `recommended_team`, `rationale`, `duplicate_group_key`, `strategy` y `similar_incident_ids`.
- `strategy` y `triage_strategy` sólo admiten `"langgraph_agent"` o `"heuristic_fallback"`; el contrato rechaza `"heuristic"` y cualquier otro literal (FR-002/SC-010).
- El documento de alta contiene todos los campos vigentes del incidente registrado y el aviso de duplicados, más `triage_strategy` y `similar_incident_ids`.
- `similar_incident_ids` es una tupla en el dominio y una lista en el documento JSON, vacía cuando no hay referencias.
- Una entrada vacía o con sólo espacios responde `422` en HTTP, con código de salida `1` en la consola y con un error controlado en MCP (FR-014).
- Un campo o parámetro fuera del contrato responde `422 TRIAGE_SOLICITUD_INVALIDA` en HTTP (FR-020).
- La degradación del proveedor no cambia el estado de éxito de la operación: `200` en HTTP, código de salida `0` en la consola y resultado válido en MCP; sólo cambia el valor de `strategy`.

### Entidades Clave

- **Reporte de incidente**: identificador y texto original que describen un problema operativo; es la entrada del triaje directo y del alta.
- **Resultado de triaje enriquecido**: severidad, componente, equipo recomendado, justificación, clave de grupo de duplicados, estrategia aplicada e identificadores de contexto; es la unidad que consumen los tres canales.
- **Estrategia de clasificación**: declaración del camino que produjo el resultado —`"langgraph_agent"` o `"heuristic_fallback"` en toda operación publicada; `"heuristic"` es un valor interno del dominio que no se publica—; permite auditar una degradación.
- **Contexto histórico**: hasta tres incidentes registrados, abiertos o resueltos, recuperados por parecido con el reporte y usados sólo como referencia.
- **Respaldo determinista**: clasificación por impacto vigente del dominio, usada cuando la vía agéntica no está disponible o su propuesta no supera la validación del catálogo.
- **Catálogo cerrado**: conjunto canónico de severidades, componentes y equipos; ninguna propuesta fuera de él es aceptable.
- **Alta enriquecida**: incidente persistido que informa además la estrategia de triaje aplicada y las referencias históricas.

## Criterios de Éxito *(obligatorio)*

### Resultados Medibles

- **SC-001**: El 100 % de los reportes del corpus de aceptación que describen una caída total de cobros sin usar palabras clave literales se clasifica como `P0`, `payments-gateway` y `Backend-Core`.
- **SC-002**: El 100 % de las respuestas de triaje y de alta incluye `strategy`/`triage_strategy` y `similar_incident_ids`; el 0 % supera tres identificadores, repite alguno o incluye el propio incidente.
- **SC-003**: El 100 % de los casos sin credencial, con error del proveedor, con tiempo agotado o con un literal fuera del catálogo responde con una clasificación válida y `strategy="heuristic_fallback"`, y el 0 % produce un error visible.
- **SC-004**: El 100 % de las respuestas de los tres canales, para el mismo reporte y el mismo historial, coincide en severidad, componente, equipo, estrategia e identificadores de contexto, y el 0 % presenta discrepancias de valores.
- **SC-005**: El 100 % de las entradas vacías o con sólo espacios se rechaza antes de invocar al agente y antes de escribir en el almacenamiento; el 0 % de esos casos produce clasificación o persistencia.
- **SC-006**: Las suites de pruebas vigentes de Semana 1, Semana 2 y Práctica Guiada de Semana 3 pasan con las únicas excepciones declaradas en FR-017 (aserciones de forma del alta y código de salida `1` del triaje de la consola), y el 0 % de los campos, rutas, comandos, herramientas o códigos de error anteriores se renombra o desaparece.
- **SC-007**: El 100 % de las solicitudes de triaje responde en menos de 20 segundos incluso cuando el proveedor no responde, con un tiempo de espera máximo del proveedor de 15 segundos, una recuperación de contexto acotada a 4 segundos y sin reintentos; una consulta de contexto vacía, fallida o agotada no impide la clasificación.
- **SC-010**: El 100 % de las respuestas publicadas de triaje y alta informa `strategy`/`triage_strategy` con uno de los dos literales publicables; el 0 % informa `"heuristic"` o cualquier otro valor.
- **SC-008**: El 0 % de las operaciones de triaje modifica, fusiona o elimina incidentes, y el 0 % de las recuperaciones de contexto altera `duplicate_group_key` o `is_duplicate`.
- **SC-009**: Con al menos 10.000 incidentes registrados, el contexto recuperado nunca supera las tres referencias y la clasificación conserva la misma exactitud que con un historial pequeño.

## Supuestos

- El valor `"heuristic"` sigue siendo el valor por defecto del `dataclass` del dominio para no romper constructores anteriores, pero **no es publicable**: las operaciones publicadas de triaje y alta informan `"langgraph_agent"` o `"heuristic_fallback"`. La clasificación por reglas usada como respaldo informa `"heuristic_fallback"`, nunca `"heuristic"`, y el contrato de transporte rechaza ese literal.
- La ausencia de credencial del proveedor se trata como degradación del triaje —y por tanto produce `"heuristic_fallback"`—, no como error de configuración ni de arranque.
- La vía agéntica puede operar sin índice histórico: en ese caso la recuperación se omite, `similar_incident_ids` queda vacío y la clasificación se hace con el texto del reporte. La falta de índice no prohíbe el uso del agente ni degrada la estrategia. Con memoria o SQLite y `GEMINI_API_KEY` presente el agente se inyecta igual y sólo se omite la recuperación; no se exige PostgreSQL para usar el agente.
- La recuperación histórica no se filtra por componente: el parecido se mide sobre el texto y las referencias pueden pertenecer a cualquier componente; la clasificación final sigue siendo responsabilidad del agente y del catálogo cerrado.
- El equipo se deriva siempre del componente mediante el catálogo canónico; el proveedor no puede imponer un equipo incoherente.
- `duplicate_group_key` sigue siendo responsabilidad del dominio y del detector de duplicados vigente. En el triaje directo, que no registra el incidente, permanece nulo.
- El alta publica también `similar_incident_ids` además de `triage_strategy`, porque el requerimiento exige que las herramientas MCP de triaje y de alta expongan los campos nuevos.
- La estrategia y los identificadores de contexto no se persisten ni requieren columnas nuevas; se recalculan en cada operación.
- El tiempo de espera del proveedor es de 15 segundos y la política de reintentos es `max_retries=0` (un único intento), fijados en esta aclaración; agotado el tiempo, la operación responde con el respaldo y un tiempo agotado nunca rompe la operación. Los diagnósticos se emiten por `stderr`.
- La paridad entre canales se verifica con las mismas entradas, el mismo estado y un proveedor determinista en las pruebas; las pruebas de la capacidad son totalmente offline: no invocan red, proveedor real ni base de datos real. Una fixture autouse neutraliza `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL` y `DATABASE_URL` para que la suite no dependa de la máquina.
- La validación de entradas vigente se conserva en su causa y en sus códigos estables, sin cambios; el agente sólo se invoca después de validar `incident_id` y `raw_text`. El código de salida `1` de la consola en el triaje con entrada inválida de aplicación es el fijado por este hito y se declara en el contrato de la consola, también cuando `--incident-id` se omite; no se emite documento parcial.
- La referencia de composición es la Constitución 1.4.0 con ADR-011 enmendado: el agente se inyecta con `GEMINI_API_KEY` en cualquier motor y el índice semántico es opcional.
- La política de redacción y retención de los datos enviados al proveedor sigue siendo deuda documentada y no forma parte de este hito; operar con datos reales exige un ADR previo.

### Dependencias

- La clasificación por impacto, el catálogo cerrado de componentes y equipos y la detección de duplicados del núcleo del dominio.
- La recuperación semántica de incidentes parecidos entregada en el hito anterior, incluida su degradación cuando el índice no está disponible.
- La credencial y la disponibilidad del proveedor de IA, que son opcionales por diseño.
- El caso de uso compartido de triaje y alta y los tres adaptadores de entrada vigentes: HTTP, consola y MCP.
- Los contratos publicados de Semana 1, Semana 2 y Práctica Guiada de Semana 3, que deben permanecer compatibles.

### Fuera de Alcance

- Recuperar playbooks, runbooks, manuales o cualquier base de conocimiento distinta del historial de incidentes.
- Persistir la estrategia, los identificadores de contexto o el razonamiento del agente como datos del incidente.
- Reindexar, reconstruir o mantener de forma programada el índice histórico.
- Triaje o alta por lote, reingesta masiva y reprocesamiento de históricos.
- Cambiar la detección de duplicados, la clave de grupo, las reglas de SLA o el resumen de activos.
- Entrenar, afinar o comparar modelos, y definir la selección de proveedor o de modelo como decisión de este hito.
- Notificaciones, escalamiento efectivo, interfaz gráfica o autenticación y autorización adicionales.
- Invocar al proveedor real o a una base de datos real desde las pruebas de la capacidad.
