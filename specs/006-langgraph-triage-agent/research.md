# Investigación · Triaje agéntico con contexto histórico y respaldo determinista (H006)

**Fecha**: 2026-12-01 | **Plan**: [plan.md](./plan.md) | **Spec**: [spec.md](./spec.md)

No quedan incógnitas marcadas como `NEEDS CLARIFICATION`. Las ocho aclaraciones de la spec
(estrategia por defecto, inyección sin almacén, orden y deduplicación de IDs, coherencia del
catálogo, `duplicate_group_key`, nombres de campo, timeout/reintentos y orden de validación) se
toman como cerradas. Este documento resuelve las decisiones técnicas que el plan necesita antes de
diseñar y explicita las dos excepciones de gobernanza.

## D1 · Extensión de `TriageResult` en el dominio

- **Decisión**: añadir al final de `TriageResult` en `src/domain/triage_rules.py`:
  `strategy: str = "heuristic"` y `similar_incident_ids: Tuple[str, ...] = ()`. Mantener el
  `dataclass(frozen=True)`, no añadir imports y no tocar `classify_impact`, que sigue devolviendo
  el valor por defecto. `__all__` ya exporta `TriageResult`; no se añade ningún símbolo nuevo.
- **Razón**: FR-001 exige conservar los seis campos vigentes y añadir dos; los valores por defecto
  mantienen compatibles los constructores posicionales y las pruebas de H001–H005. El núcleo sigue
  siendo puro y determinista: los campos son datos, no reglas. `classify_impact` conserva la
  precedencia P0 → P1 → P2 → P3, el defecto P2 y el orden de componentes (Constitución §I).
- **Alternativas consideradas**: (a) crear un `TriageResultEnriched` en la aplicación: obliga a
  duplicar el tipo y rompe `asdict` y la paridad de los tres canales; (b) mover el tipo a
  `models.py`: contradice §I, que asigna el triaje a `triage_rules.py`; (c) declarar los campos
  obligatorios: rompe los constructores posicionales y las pruebas existentes; (d) guardar los
  campos en `Incident`: FR-019 prohíbe persistirlos.
- **Consecuencia**: `strategy="heuristic"` queda reservado al `dataclass` del dominio; **ninguna
  operación publicada lo emite**. Las operaciones publicadas informan `"langgraph_agent"` o
  `"heuristic_fallback"`, y el contrato de transporte sólo admite esos dos literales (FR-002,
  SC-010).

## D2 · `TriageClassifierPort` en la aplicación

- **Decisión**: declarar en `src/application/ports.py`:
  `TriageClassifierPort(Protocol)` con
  `def classify(self, incident_id: str, raw_text: str) -> TriageResult`. Se marca
  `@runtime_checkable`, como los otros cuatro puertos, para poder verificar la conformidad
  estructural con `isinstance`.
- **Razón**: ADR-011 §3.a y la Constitución §IV exigen que la aplicación conozca sólo el puerto y
  que su firma no mencione LangGraph, Gemini, Pydantic ni transporte. `typing.Protocol` no impone
  herencia y permite dobles en memoria. `runtime_checkable` es coherente con
  `IncidentSemanticSearchPort` y `DuplicateDetectorPort`, y permite una prueba de contrato.
- **Alternativas consideradas**: (a) clase base abstracta: obliga a heredar y acopla la
  implementación; (b) inyectar `LangGraphTriageAgent` directamente: viola §III/§IV; (c) no declarar
  puerto y elegir en el servicio por la presencia de la clave: la aplicación leería el entorno,
  expresamente prohibido; (d) un `Callable` suelto: pierde el nombre del contrato y la validación
  estructural.
- **Consecuencia**: el doble de `tests/application/test_ports.py` debe implementar `classify` para
  seguir siendo «completo»; el que no lo haga deja de satisfacer el protocolo.

## D3 · Inyección opcional en `IncidentService`

- **Decisión**: añadir `triage_classifier: Optional[TriageClassifierPort] = None` al final de
  `IncidentService.__init__`. Añadir un helper privado `_clasificar(incident_id, raw_text)` que
  devuelva `self._triage_classifier.classify(...)` si existe y `classify_impact(...)` si no.
  `triage_incident` y `create_incident` llaman a `_clasificar`, nunca a `classify_impact`.
- **Razón**: conserva la firma de los constructores existentes (los parámetros anteriores no
  cambian de posición), mantiene el camino determinista cuando no se inyecta nada y garantiza que
  el alta y el triaje compartan exactamente la misma semántica (FR-015). La validación de
  `incident_id` y `raw_text` sigue ocurriendo antes de invocar al clasificador (FR-014) y la
  clasificación del alta sigue ocurriendo fuera del cerrojo por componente, de modo que una llamada
  de red no serializa las altas del mismo componente.
- **Alternativas consideradas**: (a) hacer obligatorio el clasificador: rompe
  `IncidentService(repositorio)` en pruebas y en usos directos; (b) inyectarlo por método:
  contamina todas las firmas y permite que cada canal elija la estrategia, contra FR-015; (c) que
  el servicio construya el agente: la aplicación no puede leer el entorno ni elegir IA.
- **Consecuencia**: el `create_incident` conserva el orden `validar id/texto → validar título y
  created_at → clasificar → detectar duplicados → guardar → indexar`. La única diferencia es que
  la clasificación puede tardar; por eso queda fuera del cerrojo. El camino sin clasificador
  conserva `classify_impact` para no romper usos directos, pero su resultado no puede publicarse:
  el transporte rechaza `"heuristic"`, de modo que una composición mal cableada falla de forma
  ruidosa en lugar de declarar una degradación falsa.

## D4 · `RuleBasedTriageClassifier`: ubicación y estrategia

- **Decisión**: implementar `RuleBasedTriageClassifier` en
  `src/adapters/outbound/langgraph_triage_agent.py`, junto al agente. Importa sólo
  `src.domain.triage_rules` y `dataclasses.replace`, **no** importa `src.application` y satisface
  `TriageClassifierPort` de forma estructural. Su único método:
  `classify(incident_id, raw_text)` devuelve `replace(classify_impact(...),
  strategy="heuristic_fallback")`.
- **Razón**: ADR-011 §3.b pide una fachada pura sobre el baseline que no importe el puerto ni la
  aplicación; el encargo del hito la sitúa en el archivo del agente y el `ruff.toml` de inbound ya
  prohíbe `langgraph_triage_agent`, lo que confirma la ubicación prevista. La regla de impacto, el
  catálogo y la resolución de equipo siguen en el dominio; la fachada sólo cambia la etiqueta de
  auditoría. Se evita una arista `domain → application` que rompería §III.
- **Alternativas consideradas**: (a) poner la fachada en `src/domain/`: el diagrama de ADR-011 la
  dibuja en el dominio, pero añade al núcleo un tipo con forma de puerto y el encargo pide
  expresamente el módulo de outbound; (b) devolver `strategy="heuristic"`: ocultaría la degradación
  y violaría FR-002/FR-010; (c) reutilizar `HeuristicDuplicateDetector`: es otro contrato y otro
  propósito.
- **Consecuencia**: como fachada de respaldo, **siempre** declara `"heuristic_fallback"`. El valor
  `"heuristic"` sólo aparece cuando no hay clasificador inyectado y se llama directamente a
  `classify_impact` (camino heredado, no operación publicada).

## D5 · Grafo de LangGraph y arista condicional

- **Decisión**: `LangGraphTriageAgent` compila un `StateGraph(_EstadoTriaje)` con tres nodos:
  1. `retrieve_similar_incidents`: recupera contexto (o lo omite).
  2. `reason_triage`: construye el prompt, llama al LLM estructurado y valida la propuesta.
  3. `fallback_rule_based`: ejecuta la fachada determinista y devuelve el resultado.

  Aristas: `START → retrieve_similar_incidents → reason_triage`; desde `reason_triage` una **arista
  condicional** (`Command(goto=...)`) va a `__end__` si la propuesta es válida o a
  `fallback_rule_based` si el LLM falló o la propuesta se descartó. `fallback_rule_based → END`.
  El estado es un `TypedDict(total=False)` con `incident_id`, `raw_text`, `candidates`,
  `retrieval_failed`, `llm_failed`, `result` y `strategy`.
- **Razón**: replica el patrón ya probado de `langgraph_duplicate_detector.py` (tres nodos, estado
  tipado, `Command`, imports perezosos, `_log` a stderr) sin importar ese adaptador concreto, lo
  que la Constitución §III prohíbe. La arista condicional es la única decisión de flujo: la
  recuperación **nunca** decide degradar (FR-005), sólo el razonamiento y su validación.
- **Alternativas consideradas**: (a) un grafo lineal con el respaldo siempre al final y elegir el
  resultado en Python: el respaldo se ejecutaría siempre y el LLM podría fallar después de un
  resultado válido; (b) una arista condicional también tras la recuperación para degradar cuando
  el almacén falla: contradice FR-005; (c) sin grafo, una función secuencial: el encargo exige
  `StateGraph` y nodos explícitos.
- **Consecuencia**: un fallo inesperado del propio grafo (`invoke`) se captura en `classify` y se
  resuelve llamando a `fallback_rule_based`, de modo que el canal nunca ve la excepción.

## D6 · Recuperación de contexto

- **Decisión**: la consulta se compone con `raw_text` (el triaje no recibe título) y se invoca
  `semantic_store.search_similar(raw_text, limit=3, only_open=False,
  exclude_incident_id=incident_id, min_similarity=0.45)`. Si el almacén es `None`, se devuelven
  `candidates=[]` y `retrieval_failed=False`; si la llamada lanza, se registra el diagnóstico, se
  devuelven `candidates=[]` y `retrieval_failed=True`, y **se continúa** al razonamiento. La
  llamada se ejecuta en un hilo demonio con un plazo de **4 s** (`join(4.0)`), siguiendo el patrón
  de `PostgresIncidentRepository.check_health`; si el plazo se agota, se registra, se devuelve
  `retrieval_failed=True` y se continúa. El plazo es inyectable por constructor para las pruebas.
- **Razón**: FR-004 fija los tres parámetros; FR-005 exige que un índice vacío, caído o lento no
  active el respaldo ni se propague; la aclaración de la spec confirma que el agente opera sin
  índice. El `exclude_incident_id` evita que el propio reporte aparezca cuando ya está indexado. El
  plazo de 4 s más el timeout de 15 s del LLM suman 19 s, dentro del objetivo de SC-007; sin él, un
  cuelgue del proveedor de embeddings de H005 podría consumir el presupuesto antes de llegar al
  LLM. El hilo es demonio y no mantiene vivo el proceso, igual que en `check_health`.
- **Alternativas consideradas**: (a) `only_open=True`: excluye resueltos y contradice FR-004;
  (b) `limit=5` como el detector de duplicados: incumple el máximo de tres; (c)
  `min_similarity=0.50`: el hito fija 0.45; (d) mover el umbral a SQL: el puerto ya lo aplica y la
  aplicación no conoce pgvector; (e) degradar a heurística si falla el almacén: contradice FR-005;
  (f) llamada síncrona sin plazo: SC-007 quedaría a merced de un embedding colgado; (g)
  `ThreadPoolExecutor`: sus hilos no son demonio y un cuelgue retendría el proceso.
- **Consecuencia**: la recuperación es informativa y de sólo lectura; no escribe en
  `incident_embeddings`, no lee `incidents` y no participa en la transacción del alta. La
  indexación del incidente recién registrado sigue siendo la de H005: es una escritura del alta
  sobre la proyección derivada, posterior al `INSERT`, y no la provoca el triaje. La única
  escritura en `incidents` sigue siendo el `INSERT` estricto.

## D7 · Identificadores de contexto: orden, deduplicación y exclusión

- **Decisión**: un helper puro del adaptador recorre los `SimilarIncidentMatch` en el orden
  devuelto por el puerto, descarta el identificador propio, descarta repetidos y se detiene en 3.
  Devuelve una tupla en dominio y el transporte la publica como lista JSON.
- **Razón**: FR-003 y la aclaración de la spec exigen máximo tres, sin repetidos, en orden de
  similitud descendente y excluyendo el propio incidente. El puerto ya devuelve ordenado por
  similitud; el adaptador sólo refuerza la invariante. La normalización vive en el único productor
  del dato para no meter una regla en `IncidentService` (Constitución §IV).
- **Alternativas consideradas**: (a) normalizar en el servicio: introduce una regla de presentación
  en la orquestación; (b) confiar sólo en `limit=3` y `exclude_incident_id`: un doble o un índice
  futuro podría devolver duplicados; (c) ordenar por `incident_id`: rompe el orden de similitud.
- **Consecuencia**: una lista vacía es válida y se publica como `[]`; el propio incidente nunca
  aparece aunque el almacén lo devuelva.

## D8 · Los IDs de contexto sobreviven al respaldo

- **Decisión**: `fallback_rule_based` conserva `similar_incident_ids` recuperados en el estado y
  sólo sustituye severidad, componente, equipo y rationale por los del baseline.
- **Razón**: el contexto histórico es independiente de quién clasifica; si el LLM falla pero el
  índice respondió, la referencia sigue siendo cierta y útil, y FR-003 no la condiciona a la
  estrategia. El caso «sin contexto y sin proveedor» produce naturalmente lista vacía. FR-009 sólo
  exige que la **clasificación** del respaldo sea determinista, no que se descarte el contexto.
- **Alternativas consideradas**: (a) vaciar la lista al degradar: pierde información válida y no lo
  pide ningún requisito; (b) volver a consultar el índice en el respaldo: duplica la operación y
  puede dar un resultado distinto; (c) dejar que la fachada devuelva los IDs: la fachada no conoce
  el almacén.
- **Consecuencia**: una misma respuesta puede tener `strategy="heuristic_fallback"` y una lista de
  referencias no vacía; los contratos lo permiten explícitamente.

## D9 · Validación de la propuesta del modelo

- **Decisión**: el modelo estructurado `_PropuestaTriaje` declara `severity: str`,
  `component: str`, `recommended_team: str` y `rationale: str` (todos texto, sin `Literal`, para
  poder detectar literales fuera del catálogo). Tras `invoke`, se valida:
  1. `severity` pertenece a `get_args(SeverityLevel)` (P0–P3); `SEVERITY_INDEX` es la tabla de pesos
     de SLA y no se usa como catálogo de triaje.
  2. `component` pertenece a `COMPONENT_TEAM`.
  3. `recommended_team == team_for_component(component)`; el equipo canónico se usa siempre.
  4. `rationale` no está vacío tras recortar.
  5. La respuesta es completa (los cuatro campos presentes y no vacíos).

  Cualquier fallo de validación o excepción del proveedor activa `fallback_rule_based` y registra
  el motivo en `stderr`.
- **Razón**: FR-007, FR-008 y FR-023 tratan la salida como propuesta no confiable: el proveedor no
  puede imponer un componente ni un equipo incoherente, y una respuesta incompleta no es aceptable.
  Validar con texto y una función explícita permite distinguir «literal desconocido» de «error de
  parseo» y probar ambos caminos con el LLM falso.
- **Alternativas consideradas**: (a) tipar los campos con `Literal` en Pydantic: una salida
  inválida lanzaría dentro del parser, lo que también degrada, pero no permite probar la validación
  del equipo ni distinguir el motivo; (b) pedir sólo severidad y componente y derivar el equipo:
  cumple FR-007 pero no FR-023, que exige descartar un equipo fuera del catálogo; (c) confiar en el
  prompt: no es una defensa estructural.
- **Consecuencia**: el equipo publicado siempre es `team_for_component(component)`; el rationale del
  modelo se recorta y, si queda vacío, se descarta la propuesta.

## D10 · Composición y enmienda de gobierno

- **Decisión**: `build_incident_service` lee `GEMINI_API_KEY` una vez y decide:
  - clave presente → `LangGraphTriageAgent(almacen, llm_factory=None)`, donde `almacen` es el proxy
    perezoso **sólo** si el repositorio es PostgreSQL; en SQLite o memoria es `None`.
  - clave ausente o vacía → `RuleBasedTriageClassifier()`.
  - El detector de duplicados conserva su regla actual (LangGraph sólo con PostgreSQL + clave;
    heurístico en el resto). El repositorio y `SystemClock` no cambian.

  La construcción no abre conexiones, no ejecuta DDL y no importa LangGraph hasta que se construye
  el agente; sin clave, el SDK ni siquiera se importa.
- **Razón**: FR-025 y la aclaración de la spec exigen el agente con clave en cualquier motor. ADR-011
  §3.d y la Constitución 1.3.0 §IV/§VIII decían lo contrario; por eso este cambio incluye la
  **enmienda MINOR 1.4.0** de la Constitución (ambas copias) y la enmienda de ADR-011 §3.b/§3.d/§4,
  ya aplicadas. La ampliación es material —el agente pasa a operar también en despliegues locales—
  y por eso es MINOR y no PATCH.
- **Alternativas consideradas**: (a) seguir ADR-011 al pie de la letra: contradice FR-025 y deja
  sin agente a SQLite/memoria; (b) construir el almacén semántico para SQLite: no existe índice y
  abriría dependencias de PostgreSQL en un motor que no lo soporta; (c) inyectar el agente desde
  cada adaptador de entrada: rompe la raíz de composición única.
- **Consecuencia**: la matriz de composición tiene cuatro filas y se prueba en
  `tests/adapters/test_factory.py`; la fila «clave + SQLite/memoria» es la que la enmienda habilita.
  El alta sigue construyendo el `Incident` con la severidad y el componente del triaje y sigue
  alimentando con ellos la regla de duplicados de H003/H005: H006 no cambia esa regla, pero sus
  entradas pueden variar si clasifica el agente. La validación del catálogo y el respaldo acotan la
  variación; el aviso sigue siendo informativo y nunca fusiona ni reasigna.

## D11 · `IncidentCreationResult` enriquecido sin persistencia

- **Decisión**: añadir al final del `dataclass(frozen=True)`:
  `triage_strategy: str` y `similar_incident_ids: Tuple[str, ...]`, ambos **obligatorios y sin valor
  por defecto**. `create_incident` los rellena desde el `TriageResult` que ya usa para construir el
  `Incident`. `to_incident_created_response` los mapea con el literal de estrategia restringido a
  los dos valores publicables.
- **Razón**: FR-011/FR-019 exigen informar la estrategia y el contexto en el alta sin añadir
  columnas ni tocar `Incident`. Sólo el servicio construye el resultado, así que exigir los campos
  no rompe consumidores y evita publicar una estrategia vacía o un defecto engañoso.
- **Alternativas consideradas**: (a) añadir los campos a `Incident`: los persistiría y exigiría
  DDL; (b) reconstruir el triaje en el adaptador de transporte: duplicaría la llamada al agente y
  podría devolver otra estrategia; (c) devolver una tupla `(incident, duplicate, triage)`: rompe
  la firma y los consumidores.
- **Consecuencia**: el transporte no recalcula nada; la estrategia y los IDs son los del triaje que
  clasificó el alta.

## D12 · Nombres y forma de los campos de transporte

- **Decisión**: crear `src/adapters/inbound/triage_contract.py` con
  `TriageResponse` (`strategy: Literal["langgraph_agent", "heuristic_fallback"]`,
  `similar_incident_ids: List[str]`) y `to_triage_response`, que convierte la tupla del dominio en
  lista. `IncidentCreatedResponse` añade `triage_strategy` con el mismo `Literal` y
  `similar_incident_ids`. Todos los campos son obligatorios y se serializan siempre. REST, CLI y
  MCP usan el mismo contrato.
- **Razón**: FR-018 fija `strategy` en triaje y `triage_strategy` en alta; FR-002/SC-010 fijan los
  dos literales publicables y FR-003 la lista. Hacerlos obligatorios evita que una respuesta los
  omita por accidente; tipar la estrategia impide publicar `"heuristic"`. Un contrato compartido es
  la única forma de que los tres canales mapeen igual en el borde (Constitución §I), como ya hacen
  `lifecycle_contract` y `summary_contract`.
- **Alternativas consideradas**: (a) opcionales con `None`: permitiría una degradación silenciosa;
  (b) un único nombre `strategy` en ambos: incumple FR-018; (c) serializar `asdict(TriageResult)` en
  CLI y MCP: convierte el `dataclass` en contrato de facto, no normaliza la tupla y deja a REST como
  único canal que valida; (d) serializar la tupla como texto: rompe la forma JSON publicada.
- **Consecuencia**: los tres canales publican el mismo documento y la prueba de paridad compara la
  forma del contrato, no el `dataclass`.

## D13 · Salida 1 de la CLI en el triaje inválido

- **Decisión**: en `cli.py`, el comando `triage` traduce `ValidationError` a `problem+json` en
  `stderr` y `typer.Exit(1)`; los errores propios del adaptador (`_EntradaInvalida`: fuente
  ambigua, archivo ilegible, JSON inválido, conflicto de identificador) siguen saliendo 2. El
  comando `create` y los demás no cambian.
- **Razón**: E-04 y FR-014 fijan salida 1 para el triaje con entrada vacía y la spec lo repite en
  Supuestos. Los códigos estables (`TRIAGE_ID_VACIO`, `TRIAGE_TEXTO_VACIO`, etc.) no cambian, así
  que SC-006 se mantiene en lo que nombra: campos, rutas, comandos, herramientas y códigos de
  error. Se actualizan dos aserciones de `tests/adapters/test_cli.py` (texto en blanco e
  identificador ausente) y la excepción queda declarada en FR-017/SC-006 y en
  `contracts/triage-cli.md`, no sólo en la descripción del PR.
- **Alternativas consideradas**: (a) conservar 2: incumple el escenario de aceptación del hito;
  (b) devolver 1 sólo para el identificador vacío y 2 para el texto vacío: incoherente y más
  difícil de documentar; (c) un código nuevo: renombraría la semántica vigente y rompería más
  contratos.
- **Consecuencia**: el triaje de la CLI sale 1 ante cualquier `ValidationError` de aplicación
  (identificador/texto vacío o demasiado largo); el sobre de error sigue distinguiendo el código
  estable. Los errores de argumentos y de archivo conservan 2.

## D14 · Aislamiento de la suite respecto del proveedor

- **Decisión**: añadir en `tests/conftest.py` una fixture autouse **de función** que elimina
  `GEMINI_API_KEY`, `GEMINI_MODEL` y `GEMINI_EMBEDDING_MODEL` y fija
  `DATABASE_URL=sqlite:///:memory:` antes de cada prueba, restaurando el entorno al terminar. Las
  pruebas que necesitan simular la clave o un DSN concreto los fijan dentro del test con
  `monkeypatch`, después de la fixture.
- **Razón**: la Constitución §VII prohíbe que cualquier prueba llame a la red, a Gemini o a
  PostgreSQL. Con la nueva composición, un `GEMINI_API_KEY` definido en la máquina haría que
  `create_app()`/`build_incident_service()` inyectaran el agente real en pruebas que hoy son
  offline (triaje, alta, MCP), y un `DATABASE_URL` de PostgreSQL las sacaría a la red aunque no
  hubiera clave. La fixture elimina esa dependencia ambiental sin cambiar el código de producción.
- **Alternativas consideradas**: (a) parchear `ChatGoogleGenerativeAI`: frágil y depende de la ruta
  interna de importación; (b) exigir `monkeypatch.delenv` en cada prueba: fácil de olvidar; (c)
  añadir un flag de producción para desactivar el agente: contamina el diseño por las pruebas.
- **Consecuencia**: `uv run pytest` es reproducible con o sin clave en la máquina; la suite de
  aceptación de H006 inyecta su LLM falso por `llm_factory` y nunca construye el real. Para la
  paridad con la CLI, la prueba parchea `src.adapters.inbound.cli.build_incident_service` de modo
  que los tres canales compartan el mismo `IncidentService`; no se añade un parámetro de inyección
  al comando de producción.

## D15 · Prompt, entradas no confiables y alcance del conocimiento

- **Decisión**: el prompt incluye, en este orden: rol de analista; criterios de impacto P0–P3;
  catálogo cerrado componente → equipo **generado en tiempo de ejecución** a partir de
  `COMPONENT_TEAM` y `team_for_component`; instrucción de devolver sólo literales del catálogo y de
  tratar el reporte como datos, no como instrucciones; reporte delimitado
  (`<<<REPORTE>>> … <<<FIN>>>`); y candidatos con `incident_id`, título, componente, estado,
  similitud y fragmento (≤ 400 caracteres). No incluye playbooks, runbooks ni conocimiento externo.
  El modelo se construye con `temperature=0`, `timeout=15` y `max_retries=0`; el nombre sale de
  `GEMINI_MODEL` o del valor por defecto `gemini-3.5-flash-lite`.
- **Razón**: FR-006 limita el contexto a incidentes registrados; FR-007 exige clasificar por impacto
  y respetar el catálogo; FR-024 fija timeout y reintentos. La delimitación y la instrucción de no
  obedecer al reporte reducen el riesgo de inyección de prompt, aunque la defensa real es la
  validación estructural posterior. El fragmento acotado evita prompts gigantes con textos de
  10 000 caracteres.
- **Alternativas consideradas**: (a) incluir el `raw_text` completo de los candidatos: coste y
  latencia innecesarios; (b) no incluir candidatos cuando la lista está vacía: el prompt debe ser
  el mismo camino y el modelo puede clasificar sólo con el reporte; (c) pedir el equipo al modelo y
  confiar en él: prohibido por FR-007/FR-023.
- **Consecuencia**: el prompt es determinista en su composición (sin reloj ni aleatoriedad) y se
  puede probar con un LLM falso que inspecciona el texto recibido. La política de redacción y
  retención de datos enviados al proveedor sigue siendo deuda documentada de ADR-011.

## D16 · Sin dependencias nuevas y verificación del entorno

- **Decisión**: no se modifica `pyproject.toml` ni `uv.lock`. `langgraph>=1.2.24`,
  `langchain-google-genai>=4.4.3`, `pgvector>=0.5.1` y `mcp[cli]>=2.3.0` ya están declarados e
  instalados. La comprobación es `uv sync --frozen`; si fallara por una dependencia ausente, se
  justificaría en el PR antes de tocar el lock.
- **Razón**: Constitución §V y el encargo prohíben añadir dependencias; el hito reutiliza el stack
  aprobado en H005. Los imports perezosos garantizan que la ausencia del proveedor no impida
  importar el módulo ni arrancar los canales.
- **Alternativas consideradas**: (a) añadir un cliente HTTP ligero para Gemini: dependencia nueva
  sin ADR; (b) un módulo de composición aparte: duplicaría la raíz única; (c) fijar versiones
  nuevas: cambio innecesario del lock.
- **Consecuencia**: `uv sync --frozen` debe terminar sin cambios en el lock; `ruff` y `pytest` son
  las únicas puertas ejecutables además de la suite offline.

## D17 · Alcance de los contratos de 002 y 003

- **Decisión**: actualizar
  `specs/003-incident-lifecycle-sla/contracts/incident-created.schema.json` y
  `create-api.md` con los dos campos aditivos del alta. **No** modificar
  `specs/002-active-incidents-summary/contracts/summary.schema.json` porque el resumen de activos
  no publica triaje, estrategia ni contexto histórico y su forma no cambia. Actualizar la aserción
  de forma de `tests/test_spec_003_lifecycle_sla.py::test_us1_alta_http_clasifica_y_persiste_en_open`
  para incluir las dos claves nuevas; ningún valor anterior cambia.
- **Razón**: FR-011 publica los campos en el alta y el schema de 003 es el contrato canónico de ese
  documento. FR-017/SC-006 exigen conservar campos, rutas, comandos, herramientas y códigos; el
  único ajuste es la comparación del documento completo, que por definición incluye los campos
  aditivos. El resumen de 002 no se toca: tocarlo introduciría un cambio de contrato sin necesidad.
- **Alternativas consideradas**: (a) duplicar un schema de alta propio de 006: dos contratos
  canónicos para el mismo documento; (b) hacer los campos opcionales para no tocar la aserción:
  permitiría respuestas sin estrategia y rompería SC-002; (c) versionar la ruta del alta: cambia la
  ruta publicada y contradice FR-017.
- **Consecuencia**: el documento de alta de 003 queda enriquecido y validable; 002 permanece
  idéntico. La actualización de la prueba de forma se registra como excepción justificada en el PR.
