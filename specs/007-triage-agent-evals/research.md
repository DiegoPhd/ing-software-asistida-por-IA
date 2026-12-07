# Investigación · Evaluación comparativa del triaje agéntico con MLflow (H007)

**Fecha**: 2026-12-07 | **Plan**: [plan.md](./plan.md) | **Spec**: [spec.md](./spec.md)

No quedan incógnitas marcadas como `NEEDS CLARIFICATION`. Las nueve aclaraciones de la spec
(catálogo de equipos, estrategia de la línea base, modelo del juez, contenido del golden, corpus y
parámetros de recuperación, interpretación de `TRIAGE-10`, generalización del inspector, contrato
del runner y límites de la sesión) se toman como cerradas. Este documento resuelve las decisiones
técnicas que el plan necesita antes de diseñar y explicita la reutilización del arnés existente.

## D1 · Frontera de la suite: `evals/` fuera de la arquitectura

- **Decisión**: todo el código nuevo vive en `evals/` y `tests/`. `evals/` consume los adaptadores
  existentes (`LangGraphTriageAgent`, `RuleBasedTriageClassifier`,
  `PgVectorIncidentSemanticStore`, `factory.create_repository`) pero ninguna capa de `src/` importa
  `evals/`. `mlflow` se importa sólo en el arnés y sigue prohibido por Ruff `TID251` en
  `src/domain/`, `src/application/` y `src/adapters/inbound/`.
- **Razón**: Constitución §IX.1–§IX.2 y ADR-012 §3.a. La arista es `evals/ → src/`, nunca al revés.
  Medir un agente no puede cambiar el comportamiento del agente ni convertir el SDK de evaluación
  en una dependencia del producto.
- **Alternativas consideradas**: (a) un módulo `src/evaluation/`: convertiría la evaluación en una
  capa hexagonal y permitiría que `mlflow` alcanzara el núcleo; (b) un paquete separado del
  repositorio: rompe `[tool.uv] package = false` y la ejecución desde la raíz; (c) usar el arnés de
  duplicados como módulo común: mezcla dos experimentos y sus datasets.
- **Consecuencia**: la suite puede cambiar de plataforma sin tocar el producto; el golden y los
  informes son evidencia, no reglas de dominio. La verificación es
  `uv run ruff check src/ evals/ tests/` y la prohibición de importar `evals` desde `src/`.

## D2 · Golden de diez casos, siete literales y tres sintéticos

- **Decisión**: `evals/datasets/triage_golden.json` es una lista de diez objetos con `case_id`,
  `category`, `inputs` (`incident_id`, `raw_text`) y `expectations` (`severity`,
  `recommended_team`, `expected_agent_strategy`, `notes`). `TRIAGE-01`…`TRIAGE-07` reutilizan
  literalmente el `raw_text` de `INC-1001`, `INC-1002`, `INC-1003`, `INC-1004`, `INC-1005`,
  `INC-1007` e `INC-1010` del corpus de muestra. `TRIAGE-08` y `TRIAGE-09` son paráfrasis de caída
  total de cobros que la regla determinista no reconoce como `P0`; `TRIAGE-10` es el borde de
  timeouts de Ingress de Kubernetes. Los diez esperan `expected_agent_strategy="langgraph_agent"`.
- **Razón**: FR-001 a FR-003 y la aclaración de la spec. Siete casos literales permiten comparar
  ambas vías sobre el mismo texto que ya usa H005; los tres sintéticos introducen la brecha real
  del agente —paráfrasis sin palabras clave y un componente que el catálogo no nombra— sin
  convertir el golden en una colección arbitraria. Diez casos cubren P0, P1, P2 y P3 y los cinco
  equipos con una muestra legible.
- **Alternativas consideradas**: (a) diez literales del corpus: no mide la mejora de recall que
  justifica el agente; (b) sólo casos sintéticos: pierde la comparación con el corpus sembrado y la
  recuperación de contexto; (c) catorce o veinte casos: aumenta coste y tiempo sin mejorar la
  cobertura de categorías; (d) persistir los casos en `db-eval`: el golden dejaría de ser estático y
  la evaluación dependería del estado de la base.
- **Consecuencia**: el golden es un archivo versionado, no una tabla. La suite comprueba que los
  siete literales coinciden byte a byte con `data/sample_incidents.json` y que los tres sintéticos
  no aparecen en él.

## D3 · Catálogo cerrado: `otros` y `Platform-SRE`

- **Decisión**: las expectativas usan el catálogo real de `src/domain/severity.py`: `TRIAGE-03` y
  `TRIAGE-04` esperan `otros` porque `reporting-api` pertenece a ese equipo; `TRIAGE-10` espera
  `Platform-SRE` porque el único componente de ese equipo es `infra-certificates`. No se añade un
  componente de Ingress ni se cambia `Team`.
- **Razón**: FR-004 y la aclaración de la spec. El catálogo es un invariante de dominio
  (Constitución §I y §VIII) y el golden no puede acomodarlo a una expectativa del PDF. `otros` sigue
  siendo el valor de reserva y `Platform-SRE` sólo es alcanzable por `infra-certificates`; inventar
  un componente para el caso de borde sería una segunda fuente de verdad.
- **Alternativas consideradas**: (a) esperar `Backend-Core` para `reporting-api`: contradice
  `COMPONENT_TEAM` y las pruebas de dominio; (b) añadir `ingress-kubernetes` al catálogo: exige ADR,
  pruebas de aceptación y tocar `src/`, expresamente fuera de alcance; (c) eliminar `TRIAGE-10`: la
  spec lo exige como caso de borde.
- **Consecuencia**: `TRIAGE-10` puede fallar por una limitación documentada del catálogo y no por un
  bug del agente. El informe lo explica en las notas y el plan no promete ampliar el dominio.

## D4 · Cargador del golden

- **Decisión**: `load_triage_dataset(dataset_path: Optional[Path] = None)` lee el JSON, exige una
  lista no vacía, valida que cada caso sea un objeto con `inputs` y `expectations` de tipo
  diccionario y devuelve filas `[{"inputs": ..., "expectations": ...}]`. No publica `case_id` ni
  `category` como claves de fila; las `notes` permanecen dentro de `expectations` porque el juez las
  usa. Ante JSON corrupto, lista vacía o forma inválida lanza `ValueError` con la ruta y la posición
  del caso.
- **Razón**: FR-011. `mlflow.genai.evaluate` sólo inyecta las claves de `inputs` en `predict_fn`, de
  modo que el contrato de fila es exactamente `incident_id` y `raw_text`. El cargador es puro: no
  abre red, no toca la base y se puede probar con un archivo temporal.
- **Alternativas consideradas**: (a) publicar `case_id` como input: `predict_fn` no lo necesita y el
  incidente debe seguir siendo `TRIAGE-xx`; (b) cargar con pandas: dependencia innecesaria y no
  declarada; (c) validar con Pydantic: el arnés no necesita un modelo de transporte y el error de
  `json`/`dict` ya es accionable; (d) ignorar filas inválidas: ocultaría un golden incompleto.
- **Consecuencia**: un golden corrupto termina con código 1 antes de sembrar y el mensaje indica qué
  caso corregir.

## D5 · Scorer de severidad exacta

- **Decisión**: `severity_exact_match(outputs, expectations) -> Feedback` compara únicamente
  `outputs["severity"]` con `expectations["severity"]`, ambos normalizados a cadena y recortados.
  Devuelve `yes` sólo si la expectativa no está vacía y coincide; en cualquier otro caso devuelve
  `no` con un rationale que cita el valor esperado y el observado. No lanza si falta una clave.
- **Razón**: FR-005 y E-02. La severidad es una decisión operativa del triaje y se mide por igualdad
  exacta contra el golden; tolerar claves ausentes convierte una salida incompleta en un `no`
  informativo, no en un `SCORER_ERROR` de MLflow. El scorer no debe mirar equipo, componente ni
  estrategia.
- **Alternativas consideradas**: (a) comparar contra el índice numérico de severidad: una severidad
  inválida no tendría índice y el error sería ambiguo; (b) puntuar parcialmente una severidad
  cercana: infla la métrica y oculta el fallo; (c) lanzar `ValueError`: MLflow lo registra como
  error del scorer y pierde el veredicto del caso.
- **Consecuencia**: la métrica `severity_exact_match/mean` es la proporción de aciertos exactos
  sobre los diez casos, en ambas corridas.

## D6 · Scorer de equipo exacto

- **Decisión**: `team_exact_match(outputs, expectations) -> Feedback` compara únicamente
  `outputs["recommended_team"]` con `expectations["recommended_team"]`, con la misma tolerancia a
  claves ausentes y el mismo formato de rationale. No deriva el equipo del componente ni consulta
  `COMPONENT_TEAM`.
- **Razón**: FR-006 y E-02. El equipo publicado es el que el clasificador decidió; si se derivara
  del componente en el scorer se ocultaría una incoherencia del agente. La coherencia
  componente → equipo es una regla del adaptador y se audita en el scorer de contrato, no aquí.
- **Alternativas consideradas**: (a) comparar `component` y derivar el equipo: duplica la
  validación del adaptador y mide otra cosa; (b) aceptar `otros` como comodín: el golden espera
  `otros` literalmente donde corresponde y un comodín ocultaría fallos; (c) una sola métrica
  combinada severidad+equipo: impide saber qué dimensión falló.
- **Consecuencia**: `team_exact_match/mean` es independiente de `severity_exact_match/mean`; un caso
  puede acertar una y fallar la otra, y el informe muestra ambos veredictos.

## D7 · Scorer de contrato cerrado y estrategia

- **Decisión**: `domain_contract_and_strategy(outputs, expectations) -> Feedback` valida cuatro
  condiciones y devuelve `no` con todos los motivos aplicables:
  1. `severity` pertenece a `get_args(SeverityLevel)`.
  2. `recommended_team` pertenece a `get_args(Team)`.
  3. `strategy` no es `heuristic_fallback`.
  4. `strategy` coincide con `expectations["expected_agent_strategy"]`.

  `heuristic_fallback` se rechaza **antes** de comparar con la expectativa, incluso si el golden
  pidiera explícitamente ese valor.
- **Razón**: FR-007 y E-03. Una exactitud alta sobre literales fuera del catálogo sería un falso
  positivo; la auditoría garantiza que lo medido es el contrato real. La línea base
  (`RuleBasedTriageClassifier`) publica siempre la estrategia de respaldo, así que este scorer la
  distingue por diseño y, a la vez, detecta una degradación silenciosa de la corrida agéntica.
- **Alternativas consideradas**: (a) comparar la estrategia esperada sin el veto de
  `heuristic_fallback`: una corrida agéntica degradada podría puntuar `yes` si el golden pidiera la
  degradación, que es precisamente lo que se quiere impedir; (b) validar sólo la severidad: no
  audita el catálogo de equipos ni la estrategia; (c) consultar `COMPONENT_TEAM` para comprobar la
  coherencia componente → equipo: el contrato publicado por el transporte ya garantiza esa
  coherencia y el scorer no debe reimplementar la validación del adaptador.
- **Consecuencia**: `domain_contract_and_strategy/mean` es `0.0` en la línea base por construcción y
  mide la proporción de casos en que el agente respetó catálogo y estrategia. Un `no` siempre lleva
  el motivo legible.

## D8 · Juez LLM de la justificación

- **Decisión**: `build_triage_rationale_judge(judge_model=None)` construye con `make_judge` un juez
  llamado `triage_rationale_quality`, con modelo resuelto por `resolve_judge_model()`, proveedor
  `gemini:/`, `feedback_value_type=Literal["yes", "no"]`, `generate_rationale_first=True` y
  `aggregations=["mean"]`. La plantilla usa sólo `{{ inputs }}`, `{{ outputs }}` y
  `{{ expectations }}` y exige cuatro criterios: anclaje en la evidencia, uso honesto del contexto
  recuperado, coherencia con la clasificación publicada y justificación suficiente. No premia
  longitud ni estilo.
- **Razón**: FR-008 y FR-009, Constitución §X.2 y ADR-012 §3.d. La calidad de la justificación no se
  puede validar por igualdad de cadenas y el juez aporta la única señal semántica de la suite. Sin
  `aggregations=["mean"]`, MLflow deja la lista vacía para un valor categórico y no publica
  `triage_rationale_quality/mean`; declarar la media convierte `yes`/`no` en 1/0 y publica la
  proporción de justificaciones aceptadas.
- **Alternativas consideradas**: (a) un scorer determinista de longitud o palabras clave: no
  distingue una justificación anclada de una inventada; (b) un juez con `Literal` y sin
  `aggregations`: no aparece la métrica media en la comparativa; (c) un modelo de la familia 2.5:
  prohibido por FR-010; (d) pedir al juez que repita severidad y equipo: duplica los scorers
  deterministas y contamina la señal.
- **Consecuencia**: la construcción del juez no exige `GEMINI_API_KEY`, no abre red y se puede probar
  en proceso; el proveedor se invoca sólo cuando MLflow ejecuta el juez. `--skip-judge` omite esta
  métrica y conserva las tres deterministas.

## D9 · Fuente única del modelo del juez

- **Decisión**: el arnés reutiliza `resolve_judge_model()` de
  `evals/scorers/dedup_scorers.py`. Esa función prioriza el argumento explícito, después
  `GEMINI_JUDGE_MODEL` y por último `gemini-3.5-flash-lite`, y respeta un valor que ya traiga prefijo
  `proveedor:/`. `triage_scorers.py` importa y reexporta el resolvedor y siempre construye el juez a
  través de él; la resolución efectiva del default y del prefijo ocurre en un solo lugar y no se
  vuelve a implementar en la suite de triaje.
- **Razón**: FR-008 y FR-010. Dos resolutores podrían divergir y permitir que una suite usara un
  modelo distinto del configurado; un solo default garantiza que `GEMINI_JUDGE_MODEL` se interpreta
  igual en duplicados y triaje. Reutilizar el resolvedor evita duplicar la lógica de prefijo, que es
  fácil de romper produciendo `gemini:/gemini:/...`.
- **Alternativas consideradas**: (a) un `evals/scorers/judge_model.py` nuevo: es una alternativa
  válida si crecen las suites, pero hoy añade un módulo para una función de tres líneas; (b) copiar
  la función en `triage_scorers.py`: duplica el default y la regla del prefijo; (c) leer
  `GEMINI_MODEL` como el agente: el juez debe ser sustituible de forma independiente.
- **Consecuencia**: cambiar el modelo del juez es un cambio en un solo lugar y ambas suites lo
  heredan. La prueba E-04 comprueba `gemini:/gemini-3.5-flash-lite` sin credencial.

## D10 · Función de predicción y variable de módulo

- **Decisión**: `predict_fn(incident_id: str, raw_text: str) -> dict` invoca el clasificador activo y
  devuelve `severity`, `recommended_team`, `component`, `strategy`, `rationale` y
  `similar_incident_ids` como lista. El clasificador de la corrida se publica en `_CLASIFICADOR`
  mediante `_usar_clasificador()` antes de `mlflow.genai.evaluate`. Si no hay clasificador, lanza
  `RuntimeError` con un mensaje que remite a `main()`.
- **Razón**: FR-012 y el patrón ya probado en `run_dedup_eval.py`. `mlflow.genai.evaluate` sólo
  inyecta las claves de `inputs` en `predict_fn`, así que no hay forma de pasar el clasificador por
  argumento sin cambiar la firma o duplicar la función. Las corridas son secuenciales: cada una
  reemplaza la variable antes de evaluar. La salida usa listas, no tuplas, para que MLflow la
  serialice sin conversiones inesperadas. El triaje es de sólo lectura: no persiste, no indexa y no
  decide `duplicate_group_key`.
- **Alternativas consideradas**: (a) un `predict_fn` por corrida: duplica el contrato y puede
  divergir; (b) un `functools.partial`: MLflow inspecciona la firma y no está garantizado que
  inyecte los inputs; (c) pasar el clasificador por `inputs`: contaminaría el golden y la fila
  evaluable; (d) devolver el `TriageResult` completo: incluye `duplicate_group_key` y tuplas que no
  forman parte del contrato del arnés.
- **Consecuencia**: una prueba puede llamar a `predict_fn` directamente tras
  `_usar_clasificador(RuleBasedTriageClassifier())` y comprobar que la estrategia publicada es
  `heuristic_fallback`; el runner real nunca mezcla clasificadores porque las corridas son
  secuenciales.

## D11 · Runner, experimento y parámetros

- **Decisión**: `evals/run_triage_eval.py` fija el experimento `incidentops-triage-evals`, lee
  `MLFLOW_TRACKING_URI` o usa `http://localhost:5000` y lanza dos corridas secuenciales con nombre
  propio:
  - `triage_rules_baseline` con `RuleBasedTriageClassifier()` —sin argumentos de nombre de
    estrategia— y parámetros comunes más `classifier="RuleBasedTriageClassifier"`.
  - `triage_langgraph_agent` con `LangGraphTriageAgent(almacen)` sobre
    `PgVectorIncidentSemanticStore`, parámetros comunes más `classifier="LangGraphTriageAgent"`,
    `candidate_limit=3` y `min_similarity=0.45`.

  Los parámetros comunes son `dataset`, `dataset_cases`, `judge` y `engine="postgresql"`. El
  runner prepara el entorno una sola vez, carga el golden una vez y usa los mismos scorers en ambas
  corridas. `--skip-judge` construye sólo los tres deterministas y registra `judge="skipped"`.
- **Razón**: FR-013 a FR-018 y SC-001/SC-007. Dos corridas sobre el mismo dataset y los mismos
  scorers producen métricas homogéneas; los parámetros permiten auditar qué se midió. La línea base
  no registra parámetros de recuperación para no sugerir que influyen en ella. La preparación única
  evita sembrar dos veces y mantiene el corpus estable entre corridas.
- **Alternativas consideradas**: (a) una sola corrida con dos clasificadores: MLflow no compara
  columnas de forma nativa y el informe perdería la separación; (b) preparar el entorno por corrida:
  duplica la siembra y puede cambiar el corpus entre baseline y agente; (c) usar el repositorio de
  `DATABASE_URL`: violaría el aislamiento de la base operativa; (d) registrar el DSN o la clave:
  expone credenciales en el tracking.
- **Consecuencia**: el runner imprime la tabla de métricas `*/mean` en `stdout` y devuelve 0 si ambas
  corridas terminan, 2 si falta `GEMINI_API_KEY` o el DSN es inválido, y 1 ante fallo de tracking,
  siembra, dataset o evaluación. Nunca publica una comparativa parcial.

## D12 · Reutilización de la preparación del entorno de evaluación

- **Decisión**: el runner llama a `resolve_eval_database_url()` para validar el DSN antes de nada y
  a `prepare_eval_environment()` una sola vez para resetear y sembrar los ocho incidentes en
  `db-eval`. No reimplementa `load_seed_corpus`, `reset_eval_tables` ni `seed_eval_corpus`, y no
  escribe en la base operativa.
- **Razón**: FR-014 y FR-023. `prepare_eval_environment()` ya construye el repositorio y el índice,
  resetea las tablas de evaluación y siembra el corpus con la indexación semántica. Duplicar esa
  lógica introduciría una segunda definición de la siembra y podría desincronizar el corpus entre
  duplicados y triaje. `resolve_eval_database_url()` ya exige PostgreSQL, base terminada en `_eval`
  y distinta de `DATABASE_URL`.
- **Alternativas consideradas**: (a) sembrar sólo el corpus de triaje: rompería la recuperación de
  contexto y duplicaría la lista blanca; (b) usar `DATABASE_URL`: riesgo de escribir en producción;
  (c) construir el índice en el runner: duplica la lógica de H005 y puede olvidar la extensión
  vectorial; (d) no resetear: una segunda ejecución acumularía incidentes y alteraría la
  recuperación.
- **Consecuencia**: un DSN inválido o una siembra fallida terminan con código 2 o 1,
  respectivamente, antes de lanzar corridas. El corpus sigue siendo el de H005, con
  `INC-1001`–`INC-1005`, `INC-1007`, `INC-1009` e `INC-1010`.

## D13 · Inspector generalizado sin romper duplicados

- **Decisión**: `evals/inspect_eval.py` reconoce una corrida de triaje por la presencia de
  `severity`/`recommended_team` en la salida o en las expectativas, y una de duplicados por
  `is_duplicate`/`duplicate_of`. El detalle de triaje publica severidad, equipo, componente,
  estrategia, referencias similares, rationale y feedback; el de duplicados conserva exactamente sus
  campos, su orden y su texto. `render_experiment_markdown` sigue siendo una función pura que recibe
  diccionarios normalizados.
- **Razón**: FR-020/FR-021 y SC-005. Un segundo inspector duplicaría la lectura de trazas y el
  formato del informe; generalizar por claves evita depender del nombre del experimento y mantiene
  la compatibilidad histórica. La detección por claves es robusta porque los dos contratos son
  disjuntos: el triaje nunca publica `is_duplicate` y los duplicados nunca publican `severity`.
- **Alternativas consideradas**: (a) un `inspect_triage_eval.py`: dos lectores del mismo servidor y
  dos formatos que mantener; (b) discriminar por `--experiment`: el nombre es configuración, no
  contrato, y una corrida antigua podría quedar mal clasificada; (c) cambiar el render de duplicados
  para unificar: rompería SC-005 y la evidencia histórica; (d) leer sólo la traza de `predict_fn`:
  MLflow 3.18 no la persiste.
- **Consecuencia**: el informe de triaje se genera con `--experiment incidentops-triage-evals` y el
  de duplicados sigue funcionando sin cambios. La prueba de render de triaje y la suite de duplicados
  cubren ambos caminos.

## D14 · Estrategia de pruebas 100 % offline

- **Decisión**: `tests/test_week4_triage_evals.py` usa un MLflow falso (`set_tracking_uri`,
  `set_experiment`, `start_run`, `log_params` y `genai.evaluate` con `monkeypatch`), un almacén
  semántico falso que sólo registra el DSN y un `prepare_eval_environment` sustituido por una lista
  de IDs. El juez se construye en proceso y se comprueba con `juez.model_dump()`. La prueba de E-05
  fija `GEMINI_API_KEY`, `EVAL_DATABASE_URL` y `DATABASE_URL` con `monkeypatch`, pero nunca sale a
  red porque el runner habla con el MLflow falso y la preparación está doblada. La fixture autouse de
  `tests/conftest.py` elimina las variables del proveedor, del juez, de la base de evaluación y del
  tracking antes de cada prueba.
- **Razón**: FR-024 y Constitución §VII/§X.3. La suite debe pasar en un portátil sin clave, sin
  Docker, sin PostgreSQL y sin servidor de MLflow, y no puede depender de la cuota ni de la
  latencia. Los dobles permiten comprobar los nombres de las corridas, los parámetros, los casos y
  los scorers sin levantar infraestructura.
- **Alternativas consideradas**: (a) `pytest.mark.integration` con Docker: no es la suite por
  defecto y no cumple «100 % offline»; (b) construir el agente real con un `llm_factory` falso: la
  prueba de aceptación no necesita el grafo y añadiría una dependencia de LangGraph; (c) parchear
  `mlflow` a nivel de módulo importado: el runner importa `mlflow` en el módulo y `monkeypatch` sobre
  `run_triage_eval.mlflow` es suficiente; (d) no comprobar `src/`: E-05 debe demostrar que el arnés
  no escribe el producto.
- **Consecuencia**: `uv run pytest` pasa sin credencial y sin red; la prueba de E-05 compara los
  bytes de todos los `.py` de `src/` antes y después de `main([])`.

## D15 · Sin dependencias nuevas y sin cambios en `src/`

- **Decisión**: no se modifica `pyproject.toml` ni `uv.lock`. `mlflow>=3.14.0` ya está declarado y
  la imagen de evaluación fija `v3.18.0`; `pytest`, `ruff` y los adaptadores existentes cubren el
  resto. No se toca `src/`, ni siquiera para añadir un helper de serialización.
- **Razón**: FR-022 y Constitución §V. La evaluación compone lo que ya existe; una dependencia nueva
  exigiría justificación en el PR y, si cambia la topología, un ADR. Mantener `src/` intacto es
  también la garantía de que la suite mide el producto real y no una variante preparada para la
  prueba.
- **Alternativas consideradas**: (a) añadir `pandas` para el informe: MLflow ya devuelve un
  DataFrame y el render trabaja con diccionarios; (b) añadir `jsonschema` para validar el golden:
  el cargador ya valida la forma mínima y la suite compara las claves; (c) añadir un helper de
  serialización en `src/adapters/inbound/`: sería lógica de evaluación en el producto.
- **Consecuencia**: `uv sync --frozen` no cambia el lock; `ruff` y `pytest` son las puertas
  ejecutables. El contrato del golden se documenta en `contracts/golden.schema.json` como evidencia,
  no como una dependencia de validación en tiempo de ejecución.
