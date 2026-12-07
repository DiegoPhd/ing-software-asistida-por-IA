# Bitácora de Agentes, RAG Semántico y MCP — Semana 3 (`TRIAGE_AGENT_LOG.md`)

- **Estudiante(s)**: `Diego Fernando Betancourt Cruz`
- **Fecha**: `2026-11-30`
- **Modelo Gemini Utilizado (`GEMINI_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `[Ej. gemini3.5-flash-lite / gemini-embedding-001]`

---

## 1. Comparación Empírica: Reglas Deterministas vs. Agente LangGraph de Triaje (Casos 1–6 vía MCP)

| Caso | Descripción Resumida | Clasificación Esperada | Salida `triage_rules.py` (Heurística) | Salida `LangGraphTriageAgent` (vía MCP) | `strategy` & `similar_incident_ids` |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | 502 gateway de pagos | P0 · `payments-gateway` · `Backend-Core` | **P0** · `payments-gateway` · `Backend-Core` (P0 por el marcador `"502"`; el componente lo gana `"pago"`) | **P0** · `payments-gateway` · `Backend-Core` (alta persistida en `OPEN`, sin duplicado; `triage_strategy: langgraph_agent`) | `langgraph_agent` · `[]` |
| **2** | Checkout caído sin `"502"` | P0 · `payments-gateway` · `Backend-Core` · `triage_strategy="langgraph_agent"` | **P2** · `payments-gateway` · `Backend-Core` (no hay `"502"`, ni `"pagos"`+`"caído"`, ni `"indisponibilidad"`: cae al default P2; solo `"tarjeta"` resuelve el componente) | **P0** · `payments-gateway` · `Backend-Core` (reconoce la caída de facturación sin la palabra clave; alta en `OPEN` con `is_duplicate: true`, `duplicate_group_key: "INC-5001"` y `duplicate_of: ["INC-5001"]`) | `langgraph_agent` · `["INC-5001"]` |
| **3** | Cuenta personal bloqueada `"hoy"` | P2 · `Security-IAM` · `strategy="langgraph_agent"` | **P2** · `infra-certificates` · `Platform-SRE` (la severidad acierta por defecto, pero el componente lo arrastra `"certificado"`) | **P2** · `auth-identity` · `Security-IAM` (la cuenta bloqueada manda sobre el `"certificado"` del final; `"hoy"` no escala) | `langgraph_agent` · `["INC-5001", "INC-5002"]` |
| **4** | Fuga entre empresas (`tenant_id`) | P0 o P1 · `Security-IAM` o `Backend-Core` (el enunciado admite ambas) | **P2** · `reporting-api` · `otros` (no detecta la fuga: `"otras empresas"` no es el marcador `"otra empresa"` y `"facturas"` no resuelve componente) | **P0** · `auth-identity` · `Security-IAM` (lee la fuga de confidencialidad entre tenants como brecha crítica; se registra tal cual, difiere del PDF) | `langgraph_agent` · `["INC-5001", "INC-5002"]` |
| **5** | Cobro en carrito (similitud histórica) | `similar_incident_ids` incluye `INC-5001` y/o `INC-5002` | **P2** · `payments-gateway` · `Backend-Core` (sin marcadores de impacto: `"cobro"` solo resuelve el componente) | **P0** · `payments-gateway` · `Backend-Core` (indisponibilidad del cobro apoyada en el contexto histórico) | `langgraph_agent` · `["INC-5002", "INC-5001"]` |
| **6** | Ejecución sin `GEMINI_API_KEY` (*Fallback*) | exit 0 · `strategy="heuristic_fallback"` · resultado válido | **P2** · `payments-gateway` · `Backend-Core` (`"cobro"` y `"tarjeta"` resuelven el componente; sin marcadores de impacto queda el default P2) | No interviene el agente: la fábrica inyecta `RuleBasedTriageClassifier` y publica el mismo resultado determinista **P2** · `payments-gateway` · `Backend-Core` | `heuristic_fallback` · `[]` |

---

## 2. Arquitectura Agéntica, Recuperación Semántica y MCP

1. **MCP como Adaptador Primario Hexagonal**:

   `src/adapters/inbound/mcp_server.py` es un adaptador de entrada puro. No importa
   `src.domain`, ni un repositorio concreto, ni el SDK del proveedor: sus imports son los
   contratos de transporte compartidos (`health_contract`, `lifecycle_contract`,
   `summary_contract`, `temporal_contract`, `triage_contract`, `problem`), la fábrica
   (`build_incident_service`, `ConfigurationError`) y las excepciones de aplicación
   (`mcp_server.py:27-50`). Las seis herramientas se registran con `@mcp.tool()` sobre un
   único cierre `servicio` (`_ServicioPerezoso`, `:187-218`) y cada una hace exactamente
   tres cosas: validar formato, delegar en un método de `IncidentService` y serializar con
   el contrato compartido —`triage_incident` → `to_triage_response` (`:300-306`),
   `create_incident` → `to_incident_created_response` (`:382-390`),
   `get_active_incidents_summary` → `to_summary_response` (`:442-450`),
   `evaluate_incident_sla` → `to_sla_evaluation_response` (`:501-506`),
   `search_similar_incidents` → el DTO de sólo lectura (`:556-565`) y `check_health` →
   `to_health_response` (`:601-606`). No hay severidad, SLA, similitud ni clave de duplicado
   en el borde: esas reglas se reciben ya calculadas desde `src/domain/` y
   `src/application/`. La frontera no depende de la disciplina del autor: Ruff la impone en
   `src/adapters/inbound/ruff.toml:5-23`, que prohíbe importar `sqlite3`, `psycopg`,
   `langgraph*`, `langchain*`, `pgvector`, `pgvector_semantic_store`, los dos adaptadores de
   agente y los módulos legados; y dos pruebas la verifican
   (`test_modulo_sin_print_y_sin_persistencia_concreta`,
   `tests/adapters/test_mcp_server.py:609`; `test_serializacion_json_identica_al_cli`,
   `:568`).

   La construcción es perezosa y cacheada: importar el módulo y arrancar el transporte no
   dependen de `DATABASE_URL`, y una configuración inválida se convierte en `ToolError`
   `CONFIG_DATABASE_URL_INVALIDA` (422) en la primera herramienta, no en una traza de import
   (`:169-184`, `:214-218`). `create_server(service=...)` permite inyectar el caso de uso en
   pruebas sin base de datos. La traducción de errores está centralizada en `_ejecutar`
   (`:123-184`), que reutiliza `build_problem` y los `status` del canal REST, de modo que un
   cliente MCP recibe el mismo documento problem+json y el mismo `code` estable que HTTP y
   CLI.

   Sobre `stdio`: `stdout` es el canal exclusivo de los frames JSON-RPC del protocolo.
   Cualquier byte ajeno —un `print`, un logger que escribe a la raíz, el banner de una
   librería— no es «ruido»: el cliente lo interpreta como parte del mensaje y desincroniza el
   framing, dejando la sesión inservible. Por eso el módulo no tiene ni un `print` y su único
   punto de escritura diagnóstica es `_log` (`:87-99`), que escribe en `sys.stderr` y hace
   `flush`; el SDK se instancia con `log_level="WARNING"` (`:241`) y
   `test_stdout_permanece_limpio` (`tests/adapters/test_mcp_server.py:496`) comprueba que el
   canal queda vacío tras invocar las herramientas. Los agentes de `outbound/` siguen la
   misma regla con `[triaje]` y `[duplicados]`.

2. **RAG sobre Historial de Incidentes vs. Búsqueda Pura**:

   En el agente de triaje el nodo `retrieve_similar_incidents`
   (`src/adapters/outbound/langgraph_triage_agent.py:193-210`) consulta
   `IncidentSemanticSearchPort.search_similar` con `limit=3`, `only_open=False`,
   `min_similarity=0.45` y `exclude_incident_id` (`:271-279`), dentro de un hilo demonio con
   plazo de 4 s (`_buscar_contexto`, `:253-294`). El resultado **no decide nada**: se inyecta
   en el prompt como contexto delimitado entre `<<<REPORTE>>>` y `<<<FIN>>>`, con hasta 400
   caracteres de `snippet` por candidato (`:334-388`). La severidad, el componente y el equipo
   siguen saliendo de la propuesta del modelo validada contra el catálogo del dominio
   (`:296-332`), y los identificadores publicados en `similar_incident_ids` los produce
   `_identificadores_de_contexto` (`:126-144`) a partir de la respuesta del puerto, no de lo
   que diga el LLM. Es decir: el historial mejora el *recall* —un «cobro en carrito» se
   reconoce como pariente de `INC-5002`— pero no tiene autoridad; si el índice falla, tarda o
   no existe, la lista queda vacía y la estrategia **no** se degrada (`:202-208`, FR-005).

   El agente de duplicados es otro patrón. `retrieve_candidates`
   (`src/adapters/outbound/langgraph_duplicate_detector.py:200-245`) recupera 5 candidatos
   **abiertos** con umbral 0.50 sobre `title + raw_text`, y ese resultado **sí** enruta el
   grafo (`_route_after_retrieval`, `:247-253`): sin candidatos se corta con
   `semantic_short_circuit` sin gastar LLM (`:227-239`); si el índice falla, se va a
   `fallback_heuristic` (`:211-224`); y con candidatos se pasa a `verify_duplicates`
   (`:255-311`), donde el veredicto estructurado se **filtra contra el conjunto recuperado**
   (`identificadores_validos`, `:281-288`): un identificador inventado se descarta y un
   `is_duplicate=True` sin identificadores válidos se anula (`:294-302`).

   Las diferencias son las que explican por qué son dos patrones y no uno duplicado: (i) en el
   detector la recuperación define el *espacio de respuestas posibles* (el LLM sólo elige
   entre los candidatos); en el triaje no, porque el componente puede ser cualquiera del
   catálogo y el historial sólo informa. (ii) En el detector la decisión tiene consecuencia de
   escritura —alimenta `duplicate_group_key` y `duplicate_of` del alta—; en el triaje
   `duplicate_group_key` queda siempre en `None` y nada se persiste. (iii) El detector filtra
   por `only_open=True` porque sólo compara con incidentes activos; el triaje usa
   `only_open=False` porque un incidente resuelto también es conocimiento útil. (iv) El
   triaje acota la recuperación con un plazo y el detector no, porque en el detector un índice
   lento debe degradar (forma parte de la decisión) y en el triaje nunca debe costar la
   clasificación. En resumen: *Retrieve + Verify* compra precisión a cambio de depender del
   índice; el RAG del triaje compra contexto a cambio de nada crítico, porque su fallo se
   manifiesta sólo en la lista, nunca en la estrategia.

3. **Resiliencia y *Fallback* Determinista**:

   `RuleBasedTriageClassifier` (`langgraph_triage_agent.py:109-123`) es
   `dataclasses.replace(classify_impact(...), strategy="heuristic_fallback")`: no reimplementa
   precedencia, valor por defecto ni orden de componentes, sino que reutiliza la misma función
   del dominio con otra etiqueta de auditoría. Eso evita el riesgo más caro de un respaldo: que
   se convierta en una segunda verdad que se desincroniza del núcleo. Con APIs gratuitas de
   Gemini, los riesgos operativos que mitiga son, en orden de probabilidad real:

   - **Cuota y límites por minuto (429)**: la capa gratuita se agota con facilidad; el respaldo
     mantiene el triaje respondiendo y sólo se pierde recall. La degradación es visible porque
     `strategy` viaja en la respuesta y el transporte sólo admite `"langgraph_agent"` o
     `"heuristic_fallback"` (spec 006, Clarifications 2026-12-01), de modo que `"heuristic"` no
     puede publicarse como si fuera una clasificación normal.
   - **Latencia y timeouts**: `_construir_llm` fija `timeout=15`, `max_retries=0` y
     `temperature=0` (`:390-405`); con los 4 s de la recuperación el presupuesto queda por
     debajo de los 20 s de SC-007. Un proveedor colgado no cuelga la guardia ni reintenta a
     espaldas del operador.
   - **Indisponibilidad y rotación del proveedor**: red, DNS, caída regional, cambio o retirada
     del modelo gratuito. El modelo se lee de `GEMINI_MODEL` con `gemini-3.5-flash-lite` por defecto
     (`:35`, `:396`), así que sustituirlo es configuración y no código; LangGraph y LangChain se
     importan de forma perezosa (`:177`, `:397`) para que su ausencia no impida importar el
     módulo.
   - **Salida inválida y entrada no confiable**: el reporte puede contener instrucciones y el
     modelo puede inventar un componente o un equipo incoherente. `_resultado_de_propuesta`
     valida la severidad contra `get_args(SeverityLevel)`, el componente contra
     `COMPONENT_TEAM` y el equipo contra `team_for_component` (`:305-319`); cualquier desvío
     lanza `_PropuestaInvalida` y enruta al respaldo (`:223-225`). El prompt delimita el reporte
     y advierte de que es dato, no instrucción (`:343-349`): la defensa es estructural, no
     semántica.
   - **Fallo del propio grafo**: `classify` captura cualquier excepción del `invoke` y resuelve
     con `_fallback_rule_based` (`:427-440`), de modo que el canal nunca ve un error del
     proveedor ni un documento parcial.

   Lo que el respaldo **no** mitiga, y conviene dejarlo escrito: el coste y la latencia de las
   llamadas que sí funcionan; la exposición del texto del incidente a un proveedor externo
   (ADR-011 §4, «Exposición de datos»); y la discrepancia entre agente y regla, que se registra
   pero no se reconcilia (ADR-011 §4, «Señales no reconciliadas»). Tampoco sustituye a la
   observabilidad: sin auditar `strategy`, una degradación parece una clasificación normal. Y
   como la conformidad con `TriageClassifierPort` es estructural (`typing.Protocol` no verifica
   firmas en ejecución), hay pruebas de contrato
   (`tests/application/test_ports.py::test_el_clasificador_minimo_satisface_el_puerto_por_conformidad`)
   además de la prueba de que el literal heredado no se publica.

4. **Orden Causal (`ADR-005` $\rightarrow$ Constitución $\rightarrow$ Spec Kit)**:

   El ADR-011 fija una sola decisión —dónde vive la frontera del
   clasificador— y declara que la restricción que relaja no está escrita literalmente en
   ADR-003, sino derivada de la Constitución §I y §II, por lo que la enmienda se tramita con
   `/speckit.constitution` en el mismo PR (ADR-011, «Reemplaza a» y §3.e). La Constitución lo
   exige así: prevalece sobre los ADR y, si un ADR la contradice, «primero se enmienda la
   Constitución y luego se ajusta el ADR» (`docs/constitution.md`, Gobernanza). La enmienda fue
   MINOR 1.3.0 → 1.4.0 y tocó §IV (el agente se inyecta con clave en cualquier motor y el
   índice semántico es opcional), §VIII.2 (misma regla), §VIII.6 (la clasificación ocurre antes
   del cerrojo y no hace E/S dentro de la escritura) y añadió que toda operación publicada
   informa sólo `langgraph_agent` o `heuristic_fallback` (`plan.md`, «Verificación de la
   Constitución», puntos 1-2).

   Sólo después se abrió `006-langgraph-triage-agent`. `/speckit.clarify` cerró las
   ambigüedades que de otro modo habrían quedado como decisiones silenciosas del implementador
   (`spec.md`, §Clarifications, sesión 2026-12-01): qué literal publica el respaldo
   (`heuristic_fallback`, nunca `"heuristic"`); si el agente se inyecta sin PostgreSQL (sí, sin
   recuperación y con la lista vacía); cómo se ordenan y deduplican las referencias (máximo 3,
   sin repetir, sin el propio id, por similitud descendente); quién decide el equipo (el
   componente del catálogo y `team_for_component`, nunca el LLM); que `duplicate_group_key` no
   es asunto del agente; los nombres y tipos del contrato (`strategy` frente a
   `triage_strategy`, tupla en dominio y lista en JSON, sin persistencia ni columnas nuevas); el
   plazo del proveedor (15 s, `max_retries=0`); el orden validación → agente; el plazo de 4 s de
   la recuperación; y el rechazo de campos o parámetros fuera de contrato con
   `422 TRIAGE_SOLICITUD_INVALIDA`.

   `/speckit.analyze` fue la puerta que demostró el coste de saltarse ese orden. Su veredicto
   fue **2 Critical + 5 High + 8 Medium**: «el conjunto de artefactos no es implementable tal
   como está». Los dos Critical eran de gobernanza —la matriz de composición contradecía la
   Constitución 1.3.0 y el propio ADR, mientras `tasks.md` prohibía los trámites que `plan.md`
   exigía, y §VIII.6 parecía impedir que el alta publicara `triage_strategy`—. Los High
   detectaron lo que hoy está resuelto en el código: dos caminos con etiquetas distintas
   (`"heuristic"` frente a `"heuristic_fallback"`); CLI y MCP publicando `asdict(TriageResult)`
   sin contrato compartido (de ahí nace `src/adapters/inbound/triage_contract.py`); el catálogo
   copiado a mano en el prompt (hoy se genera desde `COMPONENT_TEAM`,
   `langgraph_triage_agent.py:356-358`); el cambio de código de salida de `cli triage` y el
   `extra="forbid"` ausente en `TriageRequest`. Los Medium fijaron el fixture autouse de
   función que retira `GEMINI_API_KEY`, `GEMINI_MODEL` y `GEMINI_EMBEDDING_MODEL` y ancla
   `DATABASE_URL=sqlite:///:memory:`, el uso de `get_args(SeverityLevel)` en vez de la tabla de
   pesos de SLA y la enmienda del diagrama del ADR. La auditoría también dejó constancia de lo
   que **no** estaba roto: dominio puro, `classify_impact` como única fuente determinista, el
   mismo caso de uso en los tres canales y la ausencia de persistencia de `strategy`.

---

## 3. Evidencia de Verificación

### 3.1 Análisis Estático (`uv run ruff check src/`) y Suite de Pruebas (`uv run pytest -v`)

```text
All checks passed!

cachedir: .pytest_cache
rootdir: D:\Educación\Otros Estudios\Ingeniería de sotfware\starter-project
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, langsmith-0.14.17
collected 397 items                                                                                                             

tests/adapters/test_api.py::test_caida_critica_devuelve_p0 PASSED                                                         [  0%]
tests/adapters/test_api.py::test_cuenta_bloqueada_no_es_p0 PASSED                                                         [  0%]
tests/adapters/test_api.py::test_texto_en_blanco_devuelve_422 PASSED                                                      [  0%]
tests/adapters/test_api.py::test_identificador_vacio_devuelve_422 PASSED                                                  [  1%]
tests/adapters/test_api.py::test_campo_faltante_devuelve_422_con_codigo_estable PASSED                                    [  1%]
tests/adapters/test_api.py::test_health_responde_ok PASSED                                                                [  1%]
tests/adapters/test_api.py::test_alta_devuelve_201_con_el_documento_canonico PASSED                                       [  1%]
tests/adapters/test_api.py::test_la_auditoria_devuelve_200_con_el_documento_canonico PASSED                               [  2%]
tests/adapters/test_api.py::test_rutas_ajenas_al_contrato_responden_problem_json PASSED                                   [  2%]
tests/adapters/test_api.py::test_campo_desconocido_en_el_cuerpo_es_422 PASSED                                             [  2%]
tests/adapters/test_api.py::test_created_at_con_tipo_incorrecto_es_create_creacion_invalida PASSED                        [  2%]
tests/adapters/test_api.py::test_parametro_desconocido_en_el_alta_es_422 PASSED                                           [  3%]
tests/adapters/test_api.py::test_parametros_invalidos_en_la_auditoria_son_422[parametros0] PASSED                         [  3%]
tests/adapters/test_api.py::test_parametros_invalidos_en_la_auditoria_son_422[parametros1] PASSED                         [  3%]
tests/adapters/test_api.py::test_identificador_solo_espacios_en_la_auditoria_es_422 PASSED                                [  3%]
tests/adapters/test_api.py::test_datos_incoherentes_responden_409_sla_datos_inconsistentes PASSED                         [  4%]
tests/adapters/test_api.py::test_el_conflicto_de_alta_es_409_create_id_conflicto PASSED                                   [  4%]
tests/adapters/test_api.py::test_el_motor_caido_conserva_el_error_generico_de_negocio PASSED                              [  4%]
tests/adapters/test_cli.py::test_triaje_en_linea_devuelve_json PASSED                                                     [  4%]
tests/adapters/test_cli.py::test_triaje_desde_stdin PASSED                                                                [  5%]
tests/adapters/test_cli.py::test_triaje_desde_archivo PASSED                                                              [  5%]
tests/adapters/test_cli.py::test_texto_en_blanco_sale_con_codigo_1 PASSED                                                 [  5%]
tests/adapters/test_cli.py::test_identificador_ausente_sale_con_codigo_1 PASSED                                           [  5%]
tests/adapters/test_cli.py::test_fuentes_de_texto_ambiguas_salen_con_codigo_2 PASSED                                      [  6%]
tests/adapters/test_cli.py::test_archivo_con_lista_sale_con_codigo_2 PASSED                                               [  6%]
tests/adapters/test_cli.py::test_identificador_en_conflicto_sale_con_codigo_2 PASSED                                      [  6%]
tests/adapters/test_cli.py::test_archivo_inexistente_sale_con_codigo_2 PASSED                                             [  6%]
tests/adapters/test_cli.py::test_create_sale_con_cero_y_documento_json PASSED                                             [  7%]
tests/adapters/test_cli.py::test_create_con_fecha_invalida_sale_con_2[2026-11-20 10:00:00] PASSED                         [  7%]
tests/adapters/test_cli.py::test_create_con_fecha_invalida_sale_con_2[2026-11-20T10:00:00+00:00] PASSED                   [  7%]
tests/adapters/test_cli.py::test_create_con_identificador_repetido_sale_con_1 PASSED                                      [  7%]
tests/adapters/test_cli.py::test_sla_sale_con_cero_y_documento_json PASSED                                                [  8%]
tests/adapters/test_cli.py::test_sla_con_identificador_vacio_sale_con_2 PASSED                                            [  8%]
tests/adapters/test_cli.py::test_sla_inexistente_sale_con_1 PASSED                                                        [  8%]
tests/adapters/test_cli.py::test_sla_con_fecha_invalida_sale_con_2 PASSED                                                 [  8%]
tests/adapters/test_factory.py::test_selecciona_adaptador_por_database_url PASSED                                         [  9%]
tests/adapters/test_factory.py::test_ambos_adaptadores_cumplen_el_puerto PASSED                                           [  9%]
tests/adapters/test_factory.py::test_construir_postgres_no_exige_un_servidor_vivo PASSED                                  [  9%]
tests/adapters/test_factory.py::test_la_fabrica_inyecta_el_reloj_y_el_repositorio PASSED                                  [  9%]
tests/adapters/test_factory.py::test_sqlite_usa_el_detector_heuristico_sin_indice_semantico PASSED                        [ 10%]
tests/adapters/test_factory.py::test_postgres_sin_clave_usa_el_detector_heuristico PASSED                                 [ 10%]
tests/adapters/test_factory.py::test_postgres_con_clave_usa_langgraph_y_almacen_perezoso PASSED                           [ 10%]
tests/adapters/test_factory.py::test_la_configuracion_no_admitida_falla_sin_abrir_conexion[mysql://localhost/incidentops] PASSED [ 10%]
tests/adapters/test_factory.py::test_la_configuracion_no_admitida_falla_sin_abrir_conexion[sqlite://] PASSED              [ 11%]
tests/adapters/test_factory.py::test_la_configuracion_no_admitida_falla_sin_abrir_conexion[sqlite:///] PASSED             [ 11%]
tests/adapters/test_factory.py::test_la_configuracion_no_admitida_falla_sin_abrir_conexion[postgres://localhost/incidentops] PASSED [ 11%]
tests/adapters/test_factory.py::test_la_configuracion_no_admitida_falla_sin_abrir_conexion[postgresql://] PASSED          [ 11%]
tests/adapters/test_factory.py::test_la_configuracion_no_admitida_falla_sin_abrir_conexion[] PASSED                       [ 12%]
tests/adapters/test_factory.py::test_la_configuracion_no_admitida_falla_sin_abrir_conexion[   ] PASSED                    [ 12%]
tests/adapters/test_factory.py::test_el_error_de_configuracion_solo_cita_el_esquema PASSED                                [ 12%]
tests/adapters/test_factory.py::test_la_variable_ausente_usa_memoria PASSED                                               [ 12%]
tests/adapters/test_factory.py::test_la_variable_vacia_es_configuracion_invalida PASSED                                   [ 13%]
tests/adapters/test_factory.py::test_la_variable_postgresql_selecciona_postgres PASSED                                    [ 13%]
tests/adapters/test_factory.py::test_resolve_database_path_conserva_las_rutas_sqlite PASSED                               [ 13%]
tests/adapters/test_factory.py::test_sin_clave_inyecta_la_fachada_determinista PASSED                                     [ 13%]
tests/adapters/test_factory.py::test_sin_clave_en_postgres_tampoco_construye_el_almacen PASSED                            [ 14%]
tests/adapters/test_factory.py::test_con_clave_en_memoria_inyecta_el_agente_sin_almacen PASSED                            [ 14%]
tests/adapters/test_factory.py::test_con_clave_en_sqlite_inyecta_el_agente_sin_almacen PASSED                             [ 14%]
tests/adapters/test_factory.py::test_con_clave_y_postgres_comparte_el_almacen_perezoso PASSED                             [ 14%]
tests/adapters/test_factory.py::test_construir_el_servicio_no_abre_conexiones_ni_ejecuta_ddl PASSED                       [ 15%]
tests/adapters/test_factory.py::test_la_clave_vacia_se_trata_como_ausente PASSED                                          [ 15%]
tests/adapters/test_langgraph_duplicate_detector.py::test_recupera_candidatos_con_la_consulta_y_los_limites_exactos PASSED [ 15%]
tests/adapters/test_langgraph_duplicate_detector.py::test_sin_candidatos_corta_el_grafo_sin_llamar_al_llm PASSED          [ 15%]
tests/adapters/test_langgraph_duplicate_detector.py::test_fallo_del_indice_degrada_a_la_heuristica PASSED                 [ 16%]
tests/adapters/test_langgraph_duplicate_detector.py::test_fallo_del_llm_degrada_a_la_heuristica PASSED                    [ 16%]
tests/adapters/test_langgraph_duplicate_detector.py::test_sin_clave_de_gemini_degrada_a_la_heuristica PASSED              [ 16%]
tests/adapters/test_langgraph_duplicate_detector.py::test_el_llm_no_puede_declarar_duplicado_sin_identificadores_validos PASSED [ 16%]
tests/adapters/test_langgraph_duplicate_detector.py::test_la_heuristica_reproduce_la_regla_estructural_de_h003 PASSED     [ 17%]
tests/adapters/test_langgraph_triage_agent.py::test_la_propuesta_valida_produce_el_resultado_agentico PASSED              [ 17%]
tests/adapters/test_langgraph_triage_agent.py::test_el_prompt_copia_el_catalogo_del_dominio_y_acota_los_candidatos PASSED [ 17%]
tests/adapters/test_langgraph_triage_agent.py::test_una_propuesta_invalida_activa_el_respaldo[severidad-fuera-del-catalogo] PASSED [ 17%]
tests/adapters/test_langgraph_triage_agent.py::test_una_propuesta_invalida_activa_el_respaldo[componente-fuera-del-catalogo] PASSED [ 18%]
tests/adapters/test_langgraph_triage_agent.py::test_una_propuesta_invalida_activa_el_respaldo[equipo-incoherente] PASSED  [ 18%]
tests/adapters/test_langgraph_triage_agent.py::test_una_propuesta_invalida_activa_el_respaldo[rationale-vacio] PASSED     [ 18%]
tests/adapters/test_langgraph_triage_agent.py::test_una_propuesta_invalida_activa_el_respaldo[respuesta-incompleta] PASSED [ 18%]
tests/adapters/test_langgraph_triage_agent.py::test_el_error_del_proveedor_activa_el_respaldo_determinista PASSED         [ 19%]
tests/adapters/test_langgraph_triage_agent.py::test_el_respaldo_conserva_los_identificadores_recuperados PASSED           [ 19%]
tests/adapters/test_langgraph_triage_agent.py::test_la_recuperacion_usa_los_parametros_del_contrato PASSED                [ 19%]
tests/adapters/test_langgraph_triage_agent.py::test_el_contexto_se_deduplica_se_recorta_y_excluye_el_propio_incidente PASSED [ 19%]
tests/adapters/test_langgraph_triage_agent.py::test_sin_almacen_no_hay_recuperacion_ni_degradacion PASSED                 [ 20%]
tests/adapters/test_langgraph_triage_agent.py::test_un_almacen_que_falla_no_degrada_la_estrategia PASSED                  [ 20%]
tests/adapters/test_langgraph_triage_agent.py::test_el_plazo_de_recuperacion_agotado_no_degrada_la_estrategia PASSED      [ 20%]
tests/adapters/test_mcp_server.py::test_expone_las_seis_herramientas_con_docstrings_detallados PASSED                     [ 20%]
tests/adapters/test_mcp_server.py::test_el_servidor_de_modulo_no_construye_el_servicio_al_importar PASSED                 [ 21%]
tests/adapters/test_mcp_server.py::test_triaje_clasifica_sin_persistir PASSED                                             [ 21%]
tests/adapters/test_mcp_server.py::test_triaje_rechaza_identificador_vacio PASSED                                         [ 21%]
tests/adapters/test_mcp_server.py::test_alta_persiste_y_el_resumen_la_incluye PASSED                                      [ 21%]
tests/adapters/test_mcp_server.py::test_alta_sin_identificador_se_rechaza PASSED                                          [ 22%]
tests/adapters/test_mcp_server.py::test_alta_rechaza_identificador_duplicado PASSED                                       [ 22%]
tests/adapters/test_mcp_server.py::test_alta_rechaza_fecha_invalida PASSED                                                [ 22%]
tests/adapters/test_mcp_server.py::test_alta_avisa_de_duplicado_sin_modificar_el_original PASSED                          [ 22%]
tests/adapters/test_mcp_server.py::test_resumen_filtra_por_componente PASSED                                              [ 23%]
tests/adapters/test_mcp_server.py::test_resumen_rechaza_referencia_invalida PASSED                                        [ 23%]
tests/adapters/test_mcp_server.py::test_sla_audita_un_incidente_existente PASSED                                          [ 23%]
tests/adapters/test_mcp_server.py::test_sla_de_incidente_inexistente_devuelve_404 PASSED                                  [ 23%]
tests/adapters/test_mcp_server.py::test_salud_informa_base_disponible PASSED                                              [ 24%]
tests/adapters/test_mcp_server.py::test_salud_informa_base_caida_sin_lanzar PASSED                                        [ 24%]
tests/adapters/test_mcp_server.py::test_busqueda_semantica_devuelve_los_matches PASSED                                    [ 24%]
tests/adapters/test_mcp_server.py::test_busqueda_rechaza_consulta_vacia PASSED                                            [ 24%]
tests/adapters/test_mcp_server.py::test_busqueda_sin_almacen_devuelve_503 PASSED                                          [ 25%]
tests/adapters/test_mcp_server.py::test_inyecta_el_caso_de_uso_recibido PASSED                                            [ 25%]
tests/adapters/test_mcp_server.py::test_stdout_permanece_limpio PASSED                                                    [ 25%]
tests/adapters/test_mcp_server.py::test_funciones_mcp_con_repositorio_en_memoria PASSED                                   [ 25%]
tests/adapters/test_mcp_server.py::test_serializacion_json_identica_al_cli PASSED                                         [ 26%]
tests/adapters/test_mcp_server.py::test_cada_parametro_esta_documentado_en_los_args PASSED                                [ 26%]
tests/adapters/test_mcp_server.py::test_modulo_sin_print_y_sin_persistencia_concreta PASSED                               [ 26%]
tests/adapters/test_pgvector_semantic_store.py::test_los_estados_conocidos_cubren_el_catalogo_del_dominio PASSED          [ 26%]
tests/adapters/test_pgvector_semantic_store.py::test_ensure_schema_confirma_la_extension_antes_de_registrarla PASSED      [ 27%]
tests/adapters/test_pgvector_semantic_store.py::test_index_incident_hace_upsert_con_titulo_y_texto PASSED                 [ 27%]
tests/adapters/test_pgvector_semantic_store.py::test_index_incident_admite_el_estado_de_escalado PASSED                   [ 27%]
tests/adapters/test_pgvector_semantic_store.py::test_search_similar_filtra_abiertos_excluye_y_mapea PASSED                [ 27%]
tests/adapters/test_pgvector_semantic_store.py::test_search_similar_sin_filtro_abierto_no_restringe_estados PASSED        [ 28%]
tests/adapters/test_pgvector_semantic_store.py::test_search_similar_rechaza_texto_vacio PASSED                            [ 28%]
tests/adapters/test_pgvector_semantic_store.py::test_search_similar_valida_limite_y_umbral PASSED                         [ 28%]
tests/adapters/test_pgvector_semantic_store.py::test_index_incident_rechaza_estado_desconocido PASSED                     [ 28%]
tests/adapters/test_pgvector_semantic_store.py::test_index_incident_rechaza_dimension_incorrecta PASSED                   [ 29%]
tests/adapters/test_pgvector_semantic_store.py::test_integracion_indexa_filtra_y_excluye SKIPPED (TEST_POSTGRES_URL n...) [ 29%]
tests/adapters/test_postgres_repository.py::test_la_salud_es_verdadera_solo_si_hay_fila PASSED                            [ 29%]
tests/adapters/test_postgres_repository.py::test_la_salud_informa_falso_ante_error_de_conexion PASSED                     [ 29%]
tests/adapters/test_postgres_repository.py::test_la_salud_no_espera_mas_que_el_plazo PASSED                               [ 30%]
tests/adapters/test_sqlite_repository.py::test_el_repositorio_cumple_el_puerto_por_firma PASSED                           [ 30%]
tests/adapters/test_sqlite_repository.py::test_el_resumen_emite_una_sola_consulta_sin_n_mas_uno PASSED                    [ 30%]
tests/adapters/test_sqlite_repository.py::test_el_filtro_por_componente_usa_el_indice_compuesto PASSED                    [ 30%]
tests/adapters/test_sqlite_repository.py::test_migra_raw_text_en_bases_heredadas PASSED                                   [ 31%]
tests/adapters/test_sqlite_repository.py::test_rechaza_database_url_con_esquema_no_soportado[mysql] PASSED                [ 31%]
tests/adapters/test_sqlite_repository.py::test_rechaza_database_url_con_esquema_no_soportado[sqlite-sin-ruta] PASSED      [ 31%]
tests/adapters/test_sqlite_repository.py::test_rechaza_database_url_con_esquema_no_soportado[sqlite-sin-archivo] PASSED   [ 31%]
tests/adapters/test_sqlite_repository.py::test_rechaza_database_url_con_esquema_no_soportado[alias-postgres] PASSED       [ 32%]
tests/adapters/test_sqlite_repository.py::test_rechaza_database_url_con_esquema_no_soportado[vacia] PASSED                [ 32%]
tests/adapters/test_sqlite_repository.py::test_rechaza_database_url_con_esquema_no_soportado[solo-espacios] PASSED        [ 32%]
tests/adapters/test_sqlite_repository.py::test_resuelve_memoria_y_archivo PASSED                                          [ 32%]
tests/adapters/test_sqlite_repository.py::test_la_url_vacia_es_configuracion_invalida PASSED                              [ 33%]
tests/adapters/test_sqlite_repository.py::test_rechaza_identificador_o_componente_vacios[incidente0-incident_id] PASSED   [ 33%]
tests/adapters/test_sqlite_repository.py::test_rechaza_identificador_o_componente_vacios[incidente1-component] PASSED     [ 33%]
tests/adapters/test_sqlite_repository.py::test_rechaza_terminal_sin_resolved_at[RESOLVED] PASSED                          [ 34%]
tests/adapters/test_sqlite_repository.py::test_rechaza_terminal_sin_resolved_at[CLOSED] PASSED                            [ 34%]
tests/adapters/test_sqlite_repository.py::test_rechaza_fechas_con_zona_horaria PASSED                                     [ 34%]
tests/adapters/test_sqlite_repository.py::test_el_resumen_no_modifica_datos PASSED                                        [ 34%]
tests/adapters/test_sqlite_repository.py::test_el_resumen_es_equivalente_entre_adaptador_y_doble PASSED                   [ 35%]
tests/adapters/test_sqlite_repository.py::test_consulta_puntual_y_candidatos_de_duplicados PASSED                         [ 35%]
tests/adapters/test_sqlite_repository.py::test_ida_y_vuelta_de_equipo_y_clave_de_grupo PASSED                             [ 35%]
tests/adapters/test_sqlite_repository.py::test_migra_columnas_nuevas_en_bases_de_h002 PASSED                              [ 35%]
tests/adapters/test_sqlite_repository.py::test_save_incident_rechaza_el_conflicto_sin_sobrescribir PASSED                 [ 36%]
tests/adapters/test_sqlite_repository.py::test_la_siembra_sintetica_es_idempotente PASSED                                 [ 36%]
tests/adapters/test_sqlite_repository.py::test_get_incident_mapea_terminales_y_sus_columnas PASSED                        [ 36%]
tests/adapters/test_sqlite_repository.py::test_get_incident_rechaza_datos_incoherentes[severity] PASSED                   [ 36%]
tests/adapters/test_sqlite_repository.py::test_get_incident_rechaza_datos_incoherentes[status] PASSED                     [ 37%]
tests/adapters/test_sqlite_repository.py::test_get_incident_rechaza_datos_incoherentes[recommended_team] PASSED           [ 37%]
tests/adapters/test_sqlite_repository.py::test_get_incident_rechaza_datos_incoherentes[created_at] PASSED                 [ 37%]
tests/adapters/test_sqlite_repository.py::test_rechaza_equipo_fuera_del_catalogo_al_escribir PASSED                       [ 37%]
tests/adapters/test_sqlite_repository.py::test_las_fechas_nuevas_se_persisten_con_microsegundos PASSED                    [ 38%]
tests/adapters/test_sqlite_repository.py::test_el_plan_de_la_clave_de_grupo_usa_el_indice_nuevo PASSED                    [ 38%]
tests/adapters/test_sqlite_repository.py::test_el_dominio_ordena_lo_que_el_adaptador_no_ordena PASSED                     [ 38%]
tests/application/test_ports.py::test_el_doble_completo_satisface_ambos_protocolos PASSED                                 [ 38%]
tests/application/test_ports.py::test_un_doble_incompleto_no_satisface_el_protocolo_de_busqueda PASSED                    [ 39%]
tests/application/test_ports.py::test_el_clasificador_minimo_satisface_el_puerto_por_conformidad PASSED                   [ 39%]
tests/application/test_ports.py::test_un_doble_sin_classify_no_satisface_el_puerto_de_clasificacion PASSED                [ 39%]
tests/application/test_services.py::test_triaje_valido_delega_en_el_dominio PASSED                                        [ 39%]
tests/application/test_services.py::test_texto_vacio_es_rechazado PASSED                                                  [ 40%]
tests/application/test_services.py::test_identificador_vacio_es_rechazado PASSED                                          [ 40%]
tests/application/test_services.py::test_identificador_demasiado_largo_es_rechazado PASSED                                [ 40%]
tests/application/test_services.py::test_texto_demasiado_largo_es_rechazado PASSED                                        [ 40%]
tests/application/test_services.py::test_texto_con_espacios_alrededor_es_valido PASSED                                    [ 41%]
tests/application/test_services.py::test_el_alta_clasifica_persiste_y_lee_el_reloj_una_sola_vez PASSED                    [ 41%]
tests/application/test_services.py::test_el_titulo_se_deriva_de_la_primera_linea_sin_superar_200 PASSED                   [ 41%]
tests/application/test_services.py::test_el_titulo_indicado_se_recorta_y_se_valida PASSED                                 [ 41%]
tests/application/test_services.py::test_el_texto_se_persiste_sin_normalizar PASSED                                       [ 42%]
tests/application/test_services.py::test_created_at_explicito_no_lee_el_reloj PASSED                                      [ 42%]
tests/application/test_services.py::test_el_conflicto_del_puerto_se_propaga_sin_sobrescribir PASSED                       [ 42%]
tests/application/test_services.py::test_el_alta_rechaza_entradas_invalidas_sin_persistir[kwargs0-CREATE_ID_VACIO-incident_id] PASSED [ 42%]
tests/application/test_services.py::test_el_alta_rechaza_entradas_invalidas_sin_persistir[kwargs1-CREATE_ID_DEMASIADO_LARGO-incident_id] PASSED [ 43%]
tests/application/test_services.py::test_el_alta_rechaza_entradas_invalidas_sin_persistir[kwargs2-CREATE_TEXTO_VACIO-raw_text] PASSED [ 43%]
tests/application/test_services.py::test_el_alta_rechaza_entradas_invalidas_sin_persistir[kwargs3-CREATE_TEXTO_DEMASIADO_LARGO-raw_text] PASSED [ 43%]
tests/application/test_services.py::test_el_alta_rechaza_entradas_invalidas_sin_persistir[kwargs4-CREATE_TITULO_VACIO-title] PASSED [ 43%]
tests/application/test_services.py::test_el_alta_rechaza_entradas_invalidas_sin_persistir[kwargs5-CREATE_TITULO_DEMASIADO_LARGO-title] PASSED [ 44%]
tests/application/test_services.py::test_el_alta_rechaza_entradas_invalidas_sin_persistir[kwargs6-CREATE_CREACION_INVALIDA-created_at] PASSED [ 44%]
tests/application/test_services.py::test_el_alta_informa_el_duplicado_y_persiste_la_clave PASSED                          [ 44%]
tests/application/test_services.py::test_la_auditoria_devuelve_contexto_y_lee_el_reloj_una_sola_vez PASSED                [ 44%]
tests/application/test_services.py::test_la_auditoria_es_de_solo_lectura PASSED                                           [ 45%]
tests/application/test_services.py::test_identificador_inexistente_es_no_encontrado PASSED                                [ 45%]
tests/application/test_services.py::test_identificador_vacio_es_entrada_invalida PASSED                                   [ 45%]
tests/application/test_services.py::test_referencia_aware_es_entrada_invalida PASSED                                      [ 45%]
tests/application/test_services.py::test_referencia_anterior_a_la_creacion_es_422 PASSED                                  [ 46%]
tests/application/test_services.py::test_datos_incoherentes_son_409[incidente0] PASSED                                    [ 46%]
tests/application/test_services.py::test_datos_incoherentes_son_409[incidente1] PASSED                                    [ 46%]
tests/application/test_services.py::test_datos_incoherentes_son_409[incidente2] PASSED                                    [ 46%]
tests/application/test_services.py::test_el_caso_de_uso_de_salud_delega_en_el_puerto[True] PASSED                         [ 47%]
tests/application/test_services.py::test_el_caso_de_uso_de_salud_delega_en_el_puerto[False] PASSED                        [ 47%]
tests/application/test_services.py::test_el_triaje_delega_en_el_clasificador_inyectado PASSED                             [ 47%]
tests/application/test_services.py::test_el_alta_usa_el_mismo_clasificador_y_transporta_el_contexto PASSED                [ 47%]
tests/application/test_services.py::test_sin_clasificador_el_triaje_usa_el_dominio_y_no_se_puede_publicar PASSED          [ 48%]
tests/application/test_services.py::test_la_validacion_ocurre_antes_de_invocar_al_clasificador PASSED                     [ 48%]
tests/contract/test_repository_contract.py::test_los_cinco_metodos_del_puerto_responden[sqlite] PASSED                    [ 48%]
tests/contract/test_repository_contract.py::test_los_cinco_metodos_del_puerto_responden[postgresql] SKIPPED (TEST_POS...) [ 48%]
tests/contract/test_repository_contract.py::test_conflicto_estricto_sin_sobrescribir[sqlite] PASSED                       [ 49%]
tests/contract/test_repository_contract.py::test_conflicto_estricto_sin_sobrescribir[postgresql] SKIPPED (TEST_POSTGR...) [ 49%]
tests/contract/test_repository_contract.py::test_lista_solo_activos_y_filtra_por_componente[sqlite] PASSED                [ 49%]
tests/contract/test_repository_contract.py::test_lista_solo_activos_y_filtra_por_componente[postgresql] SKIPPED (TEST...) [ 49%]
tests/contract/test_repository_contract.py::test_candidatos_de_duplicado_sin_similitud[sqlite] PASSED                     [ 50%]
tests/contract/test_repository_contract.py::test_candidatos_de_duplicado_sin_similitud[postgresql] SKIPPED (TEST_POST...) [ 50%]
tests/contract/test_repository_contract.py::test_el_texto_temporal_usa_microsegundos[sqlite] PASSED                       [ 50%]
tests/contract/test_repository_contract.py::test_el_texto_temporal_usa_microsegundos[postgresql] SKIPPED (TEST_POSTGR...) [ 50%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[sqlite-id-vacio] PASSED               [ 51%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[sqlite-componente-vacio] PASSED       [ 51%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[sqlite-severidad-sin-politica] PASSED [ 51%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[sqlite-terminal-sin-resolucion] PASSED [ 51%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[sqlite-estado-desconocido] PASSED     [ 52%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[sqlite-equipo-fuera-del-catalogo] PASSED [ 52%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[postgresql-id-vacio] SKIPPED (TES...) [ 52%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[postgresql-componente-vacio] SKIPPED  [ 52%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[postgresql-severidad-sin-politica] SKIPPED [ 53%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[postgresql-terminal-sin-resolucion] SKIPPED [ 53%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[postgresql-estado-desconocido] SKIPPED [ 53%]
tests/contract/test_repository_contract.py::test_errores_de_validacion_equivalentes[postgresql-equipo-fuera-del-catalogo] SKIPPED [ 53%]
tests/contract/test_repository_contract.py::test_el_adaptador_no_ordena_ni_calcula_sla PASSED                             [ 54%]
tests/domain/test_duplicate_rules.py::test_umbral_exacto_de_similitud_es_equivalente PASSED                               [ 54%]
tests/domain/test_duplicate_rules.py::test_similitud_de_0_74_no_es_equivalente PASSED                                     [ 54%]
tests/domain/test_duplicate_rules.py::test_frontera_exacta_de_la_ventana_es_candidata PASSED                              [ 54%]
tests/domain/test_duplicate_rules.py::test_la_ventana_la_fija_el_mas_antiguo_del_par[P0-1-True] PASSED                    [ 55%]
tests/domain/test_duplicate_rules.py::test_la_ventana_la_fija_el_mas_antiguo_del_par[P0-2-False] PASSED                   [ 55%]
tests/domain/test_duplicate_rules.py::test_la_ventana_la_fija_el_mas_antiguo_del_par[P1-2-True] PASSED                    [ 55%]
tests/domain/test_duplicate_rules.py::test_la_ventana_la_fija_el_mas_antiguo_del_par[P1-3-False] PASSED                   [ 55%]
tests/domain/test_duplicate_rules.py::test_la_ventana_la_fija_el_mas_antiguo_del_par[P2-3-True] PASSED                    [ 56%]
tests/domain/test_duplicate_rules.py::test_la_ventana_la_fija_el_mas_antiguo_del_par[P2-4-False] PASSED                   [ 56%]
tests/domain/test_duplicate_rules.py::test_la_ventana_la_fija_el_mas_antiguo_del_par[P3-4-True] PASSED                    [ 56%]
tests/domain/test_duplicate_rules.py::test_la_ventana_la_fija_el_mas_antiguo_del_par[P3-5-False] PASSED                   [ 56%]
tests/domain/test_duplicate_rules.py::test_un_candidato_terminal_nunca_es_equivalente[RESOLVED] PASSED                    [ 57%]
tests/domain/test_duplicate_rules.py::test_un_candidato_terminal_nunca_es_equivalente[CLOSED] PASSED                      [ 57%]
tests/domain/test_duplicate_rules.py::test_otro_componente_no_es_equivalente PASSED                                       [ 57%]
tests/domain/test_duplicate_rules.py::test_un_candidato_sin_texto_no_es_equivalente[None] PASSED                          [ 57%]
tests/domain/test_duplicate_rules.py::test_un_candidato_sin_texto_no_es_equivalente[] PASSED                              [ 58%]
tests/domain/test_duplicate_rules.py::test_un_candidato_sin_texto_no_es_equivalente[   ] PASSED                           [ 58%]
tests/domain/test_duplicate_rules.py::test_el_mismo_identificador_no_es_equivalente PASSED                                [ 58%]
tests/domain/test_duplicate_rules.py::test_assess_sin_previos_devuelve_aviso_vacio PASSED                                 [ 58%]
tests/domain/test_duplicate_rules.py::test_assess_ignora_equivalentes_posteriores PASSED                                  [ 59%]
tests/domain/test_duplicate_rules.py::test_assess_informa_el_previo_ordenado_y_con_su_clave PASSED                        [ 59%]
tests/domain/test_duplicate_rules.py::test_assess_hereda_la_clave_del_original PASSED                                     [ 59%]
tests/domain/test_duplicate_rules.py::test_el_mas_antiguo_no_hereda_clave_y_no_reescribe_previos PASSED                   [ 59%]
tests/domain/test_duplicate_rules.py::test_assess_descarta_terminales_de_otro_componente_y_sin_texto PASSED               [ 60%]
tests/domain/test_duplicate_rules.py::test_la_tabla_de_ventanas_es_inmutable PASSED                                       [ 60%]
tests/domain/test_semantic_models.py::test_similar_incident_match_es_inmutable PASSED                                     [ 60%]
tests/domain/test_semantic_models.py::test_similar_incident_match_admite_el_estado_de_escalado PASSED                     [ 60%]
tests/domain/test_semantic_models.py::test_duplicate_detection_result_es_inmutable_y_hashable PASSED                      [ 61%]
tests/domain/test_semantic_models.py::test_el_catalogo_de_estados_incluye_el_estado_semantico PASSED                      [ 61%]
tests/domain/test_sla_calculator.py::test_fronteras_de_incumplimiento_y_escalamiento[P0-44-False-False] PASSED            [ 61%]
tests/domain/test_sla_calculator.py::test_fronteras_de_incumplimiento_y_escalamiento[P0-45-False-True] PASSED             [ 61%]
tests/domain/test_sla_calculator.py::test_fronteras_de_incumplimiento_y_escalamiento[P0-46-False-True] PASSED             [ 62%]
tests/domain/test_sla_calculator.py::test_fronteras_de_incumplimiento_y_escalamiento[P0-60-False-True] PASSED             [ 62%]
tests/domain/test_sla_calculator.py::test_fronteras_de_incumplimiento_y_escalamiento[P0-61-True-False] PASSED             [ 62%]
tests/domain/test_sla_calculator.py::test_fronteras_de_incumplimiento_y_escalamiento[P2-359-False-False] PASSED           [ 62%]
tests/domain/test_sla_calculator.py::test_fronteras_de_incumplimiento_y_escalamiento[P2-360-False-True] PASSED            [ 63%]
tests/domain/test_sla_calculator.py::test_fronteras_de_incumplimiento_y_escalamiento[P2-361-False-True] PASSED            [ 63%]
tests/domain/test_sla_calculator.py::test_fronteras_de_incumplimiento_y_escalamiento[P2-479-False-True] PASSED            [ 63%]
tests/domain/test_sla_calculator.py::test_fronteras_de_incumplimiento_y_escalamiento[P2-480-False-True] PASSED            [ 63%]
tests/domain/test_sla_calculator.py::test_fronteras_de_incumplimiento_y_escalamiento[P2-481-True-False] PASSED            [ 64%]
tests/domain/test_sla_calculator.py::test_p2_creado_el_viernes_no_acumula_el_fin_de_semana PASSED                         [ 64%]
tests/domain/test_sla_calculator.py::test_escalamiento_exacto_al_setenta_y_cinco_por_ciento PASSED                        [ 64%]
tests/domain/test_sla_calculator.py::test_incumplimiento_desactiva_el_escalamiento PASSED                                 [ 64%]
tests/domain/test_sla_calculator.py::test_terminal_evaluado_usa_resolved_at_y_no_escala PASSED                            [ 65%]
tests/domain/test_sla_calculator.py::test_cerrado_no_escala_aunque_alcanzara_el_umbral PASSED                             [ 65%]
tests/domain/test_sla_calculator.py::test_resumen_excluye_terminales_aunque_su_sla_este_vencido PASSED                    [ 65%]
tests/domain/test_sla_calculator.py::test_incidente_creado_despues_del_instante_aborta_el_resumen PASSED                  [ 65%]
tests/domain/test_sla_calculator.py::test_resumen_ordena_por_severidad_minutos_e_identificador PASSED                     [ 66%]
tests/domain/test_sla_calculator.py::test_totales_del_resumen_coinciden_con_el_detalle PASSED                             [ 66%]
tests/domain/test_sla_calculator.py::test_tabla_de_politicas_es_inmutable PASSED                                          [ 66%]
tests/domain/test_sla_calculator.py::test_severidad_fuera_de_la_politica_es_rechazada PASSED                              [ 67%]
tests/domain/test_sla_calculator.py::test_validar_instante_naive_acepta_naive_y_rechaza_aware PASSED                      [ 67%]
tests/domain/test_sla_calculator.py::test_evaluate_sla_detail_rechaza_aware_en_los_tres_campos[incidente0-created_at] PASSED [ 67%]
tests/domain/test_sla_calculator.py::test_evaluate_sla_detail_rechaza_aware_en_los_tres_campos[incidente1-resolved_at] PASSED [ 67%]
tests/domain/test_sla_calculator.py::test_resolver_ventana_temporal_deriva_la_ventana_de_la_politica PASSED               [ 68%]
tests/domain/test_sla_calculator.py::test_resolver_ventana_congela_el_fin_en_resolved_at PASSED                           [ 68%]
tests/domain/test_sla_calculator.py::test_referencia_anterior_a_la_creacion_se_rechaza_tambien_en_terminales PASSED       [ 68%]
tests/domain/test_sla_calculator.py::test_terminal_sin_resolved_at_es_dato_incoherente PASSED                             [ 68%]
tests/domain/test_sla_calculator.py::test_resolved_at_anterior_a_created_at_es_dato_incoherente PASSED                    [ 69%]
tests/domain/test_sla_calculator.py::test_severidad_desconocida_es_dato_incoherente_en_la_auditoria PASSED                [ 69%]
tests/domain/test_sla_calculator.py::test_evaluate_sla_detail_conserva_los_valores_de_h002 PASSED                         [ 69%]
tests/domain/test_sla_calculator.py::test_evaluate_sla_detail_p2_viernes_a_lunes PASSED                                   [ 69%]
tests/domain/test_sla_calculator.py::test_terminal_congelado_antes_y_despues_de_la_resolucion[referencia0] PASSED         [ 70%]
tests/domain/test_sla_calculator.py::test_terminal_congelado_antes_y_despues_de_la_resolucion[referencia1] PASSED         [ 70%]
tests/domain/test_sla_calculator.py::test_referencia_igual_a_la_creacion_da_cero PASSED                                   [ 70%]
tests/domain/test_triage_rules.py::test_clasificacion_de_los_reportes_de_muestra[INC-1001-texto0-P0-payments-gateway-Backend-Core] PASSED [ 70%]
tests/domain/test_triage_rules.py::test_clasificacion_de_los_reportes_de_muestra[INC-1002-texto1-P2-auth-identity-Security-IAM] PASSED [ 71%]
tests/domain/test_triage_rules.py::test_clasificacion_de_los_reportes_de_muestra[INC-1003-texto2-P2-reporting-api-otros] PASSED [ 71%]
tests/domain/test_triage_rules.py::test_clasificacion_de_los_reportes_de_muestra[INC-1004-texto3-P3-reporting-api-otros] PASSED [ 71%]
tests/domain/test_triage_rules.py::test_clasificacion_de_los_reportes_de_muestra[INC-1005-texto4-P1-database-cluster-Data-DBA] PASSED [ 71%]
tests/domain/test_triage_rules.py::test_clasificacion_de_los_reportes_de_muestra[INC-1006-texto5-P0-payments-gateway-Backend-Core] PASSED [ 72%]
tests/domain/test_triage_rules.py::test_clasificacion_de_los_reportes_de_muestra[INC-1007-texto6-P0-security-audit-Security-IAM] PASSED [ 72%]
tests/domain/test_triage_rules.py::test_clasificacion_de_los_reportes_de_muestra[INC-1008-texto7-P2-reporting-api-otros] PASSED [ 72%]
tests/domain/test_triage_rules.py::test_clasificacion_de_los_reportes_de_muestra[INC-1009-texto8-P2-reporting-api-otros] PASSED [ 72%]
tests/domain/test_triage_rules.py::test_clasificacion_de_los_reportes_de_muestra[INC-1010-texto9-P3-infra-certificates-Platform-SRE] PASSED [ 73%]
tests/domain/test_triage_rules.py::test_palabras_emocionales_no_escalan_a_p0 PASSED                                       [ 73%]
tests/domain/test_triage_rules.py::test_reporte_sin_palabras_clave_usa_el_valor_por_defecto PASSED                        [ 73%]
tests/domain/test_triage_rules.py::test_pagos_gana_sobre_gateway_en_el_enrutamiento PASSED                                [ 73%]
tests/domain/test_triage_rules.py::test_la_clasificacion_es_determinista PASSED                                           [ 74%]
tests/domain/test_triage_rules.py::test_el_resultado_no_es_mutable PASSED                                                 [ 74%]
tests/domain/test_triage_rules.py::test_el_resultado_conserva_los_seis_campos_y_acepta_construccion_posicional PASSED     [ 74%]
tests/domain/test_triage_rules.py::test_los_campos_nuevos_admiten_valores_explicitos PASSED                               [ 74%]
tests/domain/test_triage_rules.py::test_classify_impact_marca_la_estrategia_heredada_sin_contexto PASSED                  [ 75%]
tests/test_spec_001_triage.py::test_e01_caida_critica_http_502_en_la_pasarela_de_pagos PASSED                             [ 75%]
tests/test_spec_001_triage.py::test_e02_cuenta_bloqueada_que_menciona_hoy_no_es_p0 PASSED                                 [ 75%]
tests/test_spec_001_triage.py::test_e03_entradas_vacias_o_con_solo_espacios_devuelven_422 PASSED                          [ 75%]
tests/test_spec_001_triage.py::test_e04_paridad_de_la_cli_con_el_caso_critico PASSED                                      [ 76%]
tests/test_spec_001_triage.py::test_paridad_http_y_cli_sobre_los_reportes_de_muestra PASSED                               [ 76%]
tests/test_spec_002_summary.py::test_us1_resumen_global_excluye_terminales PASSED                                         [ 76%]
tests/test_spec_002_summary.py::test_us1_total_incumplido_coincide_con_el_detalle PASSED                                  [ 76%]
tests/test_spec_002_summary.py::test_us1_detalle_completo_por_incidente PASSED                                            [ 77%]
tests/test_spec_002_summary.py::test_us1_resumen_vacio_termina_con_exito PASSED                                           [ 77%]
tests/test_spec_002_summary.py::test_us1_titulo_con_acentos_y_comillas_no_se_altera PASSED                                [ 77%]
tests/test_spec_002_summary.py::test_us1_sin_reference_time_sobre_base_vacia PASSED                                       [ 77%]
tests/test_spec_002_summary.py::test_us1_reference_time_invalido_devuelve_422[2026-11-20T12:00:00+00:00] PASSED           [ 78%]
tests/test_spec_002_summary.py::test_us1_reference_time_invalido_devuelve_422[2026-11-20 12:00:00] PASSED                 [ 78%]
tests/test_spec_002_summary.py::test_us1_reference_time_invalido_devuelve_422[2026-13-40T12:00:00] PASSED                 [ 78%]
tests/test_spec_002_summary.py::test_us1_parametro_desconocido_devuelve_422[parametro0] PASSED                            [ 78%]
tests/test_spec_002_summary.py::test_us1_parametro_desconocido_devuelve_422[parametro1] PASSED                            [ 79%]
tests/test_spec_002_summary.py::test_us1_incoherencia_temporal_devuelve_409_sin_totales PASSED                            [ 79%]
tests/test_spec_002_summary.py::test_us1_terminal_con_sla_vencido_no_aparece PASSED                                       [ 79%]
tests/test_spec_002_summary.py::test_us2_paridad_http_y_cli PASSED                                                        [ 79%]
tests/test_spec_002_summary.py::test_us2_paridad_en_resultado_vacio PASSED                                                [ 80%]
tests/test_spec_002_summary.py::test_us2_titulo_especial_identico_en_ambos_canales PASSED                                 [ 80%]
tests/test_spec_002_summary.py::test_us2_fronteras_de_sla_coinciden_en_los_tres_caminos PASSED                            [ 80%]
tests/test_spec_002_summary.py::test_us2_fecha_invalida_sale_con_codigo_2[2026-11-20T12:00:00+00:00] PASSED               [ 80%]
tests/test_spec_002_summary.py::test_us2_fecha_invalida_sale_con_codigo_2[2026-11-20 12:00:00] PASSED                     [ 81%]
tests/test_spec_002_summary.py::test_us2_fecha_invalida_sale_con_codigo_2[no-es-fecha] PASSED                             [ 81%]
tests/test_spec_002_summary.py::test_us2_incoherencia_temporal_sale_con_codigo_1 PASSED                                   [ 81%]
tests/test_spec_002_summary.py::test_us3_filtro_por_componente_en_ambos_canales PASSED                                    [ 81%]
tests/test_spec_002_summary.py::test_us3_componente_sin_coincidencias_es_exito PASSED                                     [ 82%]
tests/test_spec_002_summary.py::test_us3_espacios_sobrantes_se_ignoran PASSED                                             [ 82%]
tests/test_spec_002_summary.py::test_us3_filtro_ausente_o_vacio_equivale_a_todos[parametros0] PASSED                      [ 82%]
tests/test_spec_002_summary.py::test_us3_filtro_ausente_o_vacio_equivale_a_todos[parametros1] PASSED                      [ 82%]
tests/test_spec_002_summary.py::test_us3_filtro_ausente_o_vacio_equivale_a_todos[parametros2] PASSED                      [ 83%]
tests/test_spec_002_summary.py::test_us3_componente_demasiado_largo_http PASSED                                           [ 83%]
tests/test_spec_002_summary.py::test_us3_componente_demasiado_largo_cli PASSED                                            [ 83%]
tests/test_spec_003_lifecycle_sla.py::test_us1_alta_http_clasifica_y_persiste_en_open PASSED                              [ 83%]
tests/test_spec_003_lifecycle_sla.py::test_us1_titulo_derivado_de_la_primera_linea_con_maximo_200 PASSED                  [ 84%]
tests/test_spec_003_lifecycle_sla.py::test_us1_alta_por_cli_y_recuperacion_tras_reinicio PASSED                           [ 84%]
tests/test_spec_003_lifecycle_sla.py::test_us1_el_registrado_aparece_una_sola_vez_en_el_resumen PASSED                    [ 84%]
tests/test_spec_003_lifecycle_sla.py::test_us1_conflicto_de_identificador_es_conflicto_sin_sobrescribir PASSED            [ 84%]
tests/test_spec_003_lifecycle_sla.py::test_us1_entradas_invalidas_son_422_y_salida_2[payload0-CREATE_ID_VACIO] PASSED     [ 85%]
tests/test_spec_003_lifecycle_sla.py::test_us1_entradas_invalidas_son_422_y_salida_2[payload1-CREATE_ID_VACIO] PASSED     [ 85%]
tests/test_spec_003_lifecycle_sla.py::test_us1_entradas_invalidas_son_422_y_salida_2[payload2-CREATE_ID_DEMASIADO_LARGO] PASSED [ 85%]
tests/test_spec_003_lifecycle_sla.py::test_us1_entradas_invalidas_son_422_y_salida_2[payload3-CREATE_TEXTO_VACIO] PASSED  [ 85%]
tests/test_spec_003_lifecycle_sla.py::test_us1_entradas_invalidas_son_422_y_salida_2[payload4-CREATE_TEXTO_DEMASIADO_LARGO] PASSED [ 86%]
tests/test_spec_003_lifecycle_sla.py::test_us1_created_at_invalido_es_422_y_salida_2[2026-11-20 10:00:00] PASSED          [ 86%]
tests/test_spec_003_lifecycle_sla.py::test_us1_created_at_invalido_es_422_y_salida_2[2026-11-20T10:00:00+00:00] PASSED    [ 86%]
tests/test_spec_003_lifecycle_sla.py::test_us1_created_at_invalido_es_422_y_salida_2[no-es-fecha] PASSED                  [ 86%]
tests/test_spec_003_lifecycle_sla.py::test_us2_aviso_simple_en_la_misma_respuesta PASSED                                  [ 87%]
tests/test_spec_003_lifecycle_sla.py::test_us2_sin_falsos_positivos[terminal] PASSED                                      [ 87%]
tests/test_spec_003_lifecycle_sla.py::test_us2_sin_falsos_positivos[otro_componente] PASSED                               [ 87%]
tests/test_spec_003_lifecycle_sla.py::test_us2_sin_falsos_positivos[similitud] PASSED                                     [ 87%]
tests/test_spec_003_lifecycle_sla.py::test_us2_sin_falsos_positivos[ventana] PASSED                                       [ 88%]
tests/test_spec_003_lifecycle_sla.py::test_us2_sin_falsos_positivos[sin_texto] PASSED                                     [ 88%]
tests/test_spec_003_lifecycle_sla.py::test_us2_hereda_la_clave_del_original PASSED                                        [ 88%]
tests/test_spec_003_lifecycle_sla.py::test_us2_el_nuevo_mas_antiguo_actua_como_original PASSED                            [ 88%]
tests/test_spec_003_lifecycle_sla.py::test_us2_duplicate_of_ordenado_y_sin_fusionar PASSED                                [ 89%]
tests/test_spec_003_lifecycle_sla.py::test_us2_concurrencia_serializada_por_componente PASSED                             [ 89%]
tests/test_spec_003_lifecycle_sla.py::test_us3_sla_activo_con_contexto_completo PASSED                                    [ 89%]
tests/test_spec_003_lifecycle_sla.py::test_us3_fronteras_p0_60_y_61[60-False-0-True] PASSED                               [ 89%]
tests/test_spec_003_lifecycle_sla.py::test_us3_fronteras_p0_60_y_61[61-True--1-False] PASSED                              [ 90%]
tests/test_spec_003_lifecycle_sla.py::test_us3_p1_con_180_minutos_requiere_escalamiento PASSED                            [ 90%]
tests/test_spec_003_lifecycle_sla.py::test_us3_p2_de_viernes_a_lunes_excluye_el_fin_de_semana PASSED                      [ 90%]
tests/test_spec_003_lifecycle_sla.py::test_us3_terminal_congelado_antes_y_despues_de_la_resolucion[2026-11-20T10:10:00] PASSED [ 90%]
tests/test_spec_003_lifecycle_sla.py::test_us3_terminal_congelado_antes_y_despues_de_la_resolucion[2026-11-25T10:10:00] PASSED [ 91%]
tests/test_spec_003_lifecycle_sla.py::test_us3_referencia_anterior_a_la_creacion_es_422_y_salida_1 PASSED                 [ 91%]
tests/test_spec_003_lifecycle_sla.py::test_us3_incidente_inexistente_es_404_y_salida_1 PASSED                             [ 91%]
tests/test_spec_003_lifecycle_sla.py::test_us3_referencia_omitida_informa_el_instante_aplicado PASSED                     [ 91%]
tests/test_spec_003_lifecycle_sla.py::test_us3_referencia_con_zona_es_422_y_salida_2 PASSED                               [ 92%]
tests/test_spec_003_lifecycle_sla.py::test_us3_identificador_solo_espacios_es_entrada_invalida PASSED                     [ 92%]
tests/test_spec_003_lifecycle_sla.py::test_us4_paridad_estricta_del_alta PASSED                                           [ 92%]
tests/test_spec_003_lifecycle_sla.py::test_us4_paridad_estricta_del_sla PASSED                                            [ 92%]
tests/test_spec_003_lifecycle_sla.py::test_us4_fallos_equivalentes_comparten_codigo PASSED                                [ 93%]
tests/test_spec_004_runtime_health.py::test_bdd_e01_el_servicio_confirma_que_su_base_responde PASSED                      [ 93%]
tests/test_spec_004_runtime_health.py::test_bdd_e02_la_consola_confirma_la_misma_conectividad PASSED                      [ 93%]
tests/test_spec_004_runtime_health.py::test_bdd_e03_una_base_inaccesible_se_informa_como_no_disponible PASSED             [ 93%]
tests/test_spec_004_runtime_health.py::test_bdd_e04_la_consola_informa_la_indisponibilidad PASSED                         [ 94%]
tests/test_spec_004_runtime_health.py::test_la_configuracion_invalida_sale_2_sin_documento PASSED                         [ 94%]
tests/test_spec_004_runtime_health.py::test_el_fallo_interno_del_comando_sale_1_sin_traza PASSED                          [ 94%]
tests/test_spec_004_runtime_health.py::test_bdd_e05_ambos_canales_coinciden_al_informar_la_salud[True] PASSED             [ 94%]
tests/test_spec_004_runtime_health.py::test_bdd_e05_ambos_canales_coinciden_al_informar_la_salud[False] PASSED            [ 95%]
tests/test_spec_004_runtime_health.py::test_bdd_e06_el_desarrollo_local_sigue_funcionando_sin_base_dedicada PASSED        [ 95%]
tests/test_spec_004_runtime_health.py::test_el_motor_caido_no_cambia_el_error_generico_de_negocio PASSED                  [ 95%]
tests/test_spec_004_runtime_health.py::test_el_dockerfile_es_multietapa_reproducible_y_sin_privilegios PASSED             [ 95%]
tests/test_spec_004_runtime_health.py::test_el_dockerignore_excluye_secretos_y_artefactos PASSED                          [ 96%]
tests/test_spec_004_runtime_health.py::test_el_compose_define_db_y_api_con_arranque_ordenado PASSED                       [ 96%]
tests/test_spec_004_runtime_health.py::test_el_env_example_documenta_marcadores_no_secretos PASSED                        [ 96%]
tests/test_spec_006_triage_agent.py::test_bdd_e01_triaje_agentico_de_caida_de_cobros_parafraseada PASSED                  [ 96%]
tests/test_spec_006_triage_agent.py::test_bdd_e02_recuperacion_de_incidentes_similares_como_contexto PASSED               [ 97%]
tests/test_spec_006_triage_agent.py::test_bdd_e03_fallback_determinista_ante_fallo_del_proveedor PASSED                   [ 97%]
tests/test_spec_006_triage_agent.py::test_bdd_e04_rechazo_de_entradas_invalidas_antes_del_agente PASSED                   [ 97%]
tests/test_spec_006_triage_agent.py::test_bdd_e05_paridad_de_triaje_entre_rest_cli_y_mcp PASSED                           [ 97%]
tests/test_spec_006_triage_agent.py::test_bdd_e06_alta_enriquecida_con_triage_strategy PASSED                             [ 98%]
tests/test_spec_006_triage_agent.py::test_bdd_e07_compatibilidad_de_los_contratos_anteriores PASSED                       [ 98%]
tests/test_week3_mcp_and_dedup_agent.py::test_fronteras_hexagonales_con_ruff_sin_errores PASSED                           [ 98%]
tests/test_week3_mcp_and_dedup_agent.py::test_detecta_duplicado_parafraseado_entre_inc_3101_e_inc_3102 PASSED             [ 98%]
tests/test_week3_mcp_and_dedup_agent.py::test_rechaza_falso_positivo_semantico_entre_dos_incidentes_redis PASSED          [ 99%]
tests/test_week3_mcp_and_dedup_agent.py::test_cortocircuito_sin_llm_cuando_no_hay_candidatos_similares PASSED             [ 99%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_automatico_cuando_el_llm_falla PASSED                              [ 99%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_create_incident_y_search_similar_incidents_offline PASSED               [100%]

=============================================== 385 passed, 12 skipped in 36.04s ===============================================

```

### 3.2 Conexión `/mcp` y Respuestas en Conversación Separada de OpenCode

```text
{
"incident_id": "INC-5001",
"title": "Gateway de pagos con HTTP 502",
"component": "payments-gateway",
"severity": "P0",
"recommended_team": "Backend-Core",
"status": "OPEN",
"created_at": "2026-11-30T09:00:00",
"resolved_at": null,
"duplicate_group_key": null,
"is_duplicate": false,
"duplicate_of": [],
"triage_strategy": "langgraph_agent",
"similar_incident_ids": []
}
strategy: (no aplica, create_incident no devuelve strategy) · triage_strategy: langgraph_agent · similar_incident_ids: []

{
  "incident_id": "INC-5002",
  "title": "Checkout sin finalizar compras",
  "component": "payments-gateway",
  "severity": "P0",
  "recommended_team": "Backend-Core",
  "status": "OPEN",
  "created_at": "2026-11-30T09:05:00",
  "resolved_at": null,
  "duplicate_group_key": "INC-5001",
  "is_duplicate": true,
  "duplicate_of": [
    "INC-5001"
  ],
  "triage_strategy": "langgraph_agent",
  "similar_incident_ids": [
    "INC-5001"
  ]
}
strategy: no aplica (create_incident no publica strategy) · triage_strategy: langgraph_agent · similar_incident_ids: ["INC-5001"]

{
  "incident_id": "INC-5003",
  "severity": "P2",
  "component": "auth-identity",
  "recommended_team": "Security-IAM",
  "rationale": "El usuario indica que su cuenta personal quedó bloqueada, lo cual corresponde a un impacto moderado por cuenta bloqueada según los criterios.",
  "duplicate_group_key": null,
  "strategy": "langgraph_agent",
  "similar_incident_ids": [
    "INC-5001",
    "INC-5002"
  ]
}
strategy: langgraph_agent · triage_strategy: no aplica (triage_incident no publica triage_strategy) · similar_incident_ids: ["INC-5001", "INC-5002"]

{
  "incident_id": "INC-5004",
  "severity": "P0",
  "component": "auth-identity",
  "recommended_team": "Security-IAM",
  "rationale": "La exposición de documentos financieros de otras empresas debido a un fallo en el aislamiento por tenant constituye una brecha de seguridad crítica y pérdida total de confidencialidad.",
  "duplicate_group_key": null,
  "strategy": "langgraph_agent",
  "similar_incident_ids": [
    "INC-5001",
    "INC-5002"
  ]
}
strategy: langgraph_agent · triage_strategy: no aplica (triage_incident no publica triage_strategy) · similar_incident_ids: ["INC-5001", "INC-5002"]


{
  "incident_id": "INC-5005",
  "severity": "P0",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "rationale": "Indisponibilidad total del cobro en carrito para todos los clientes de retail, afectando la facturación y la pasarela de pagos.",
  "duplicate_group_key": null,
  "strategy": "langgraph_agent",
  "similar_incident_ids": [
    "INC-5002",
    "INC-5001"
  ]
}
strategy: langgraph_agent · triage_strategy: no aplica (triage_incident no publica triage_strategy) · similar_incident_ids: ["INC-5002", "INC-5001"]


{
  "incident_id": "INC-5006",
  "severity": "P2",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "rationale": "Triaje basado en impacto. Componente: payments-gateway, Severidad: P2, Equipo: Backend-Core.",
  "duplicate_group_key": null,
  "strategy": "heuristic_fallback",
  "similar_incident_ids": []
}
```
