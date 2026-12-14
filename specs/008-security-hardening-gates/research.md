# Investigación · Endurecimiento de seguridad de los adaptadores y quality gates (H008)

**Fecha**: 2026-12-13 | **Plan**: [plan.md](./plan.md) | **Spec**: [spec.md](./spec.md)

No quedan incógnitas marcadas como `NEEDS CLARIFICATION`. Las aclaraciones de la spec (clave solo
en escritura, 401 antes de 422, límites 64/4.000/200 y 10.000, SQL literal, `ruff --select S` sin
dependencias, `appuser` 10001, evaluación separada y deuda deliberada) se toman como cerradas. Este
documento resuelve las decisiones técnicas que el plan necesita antes de diseñar y deja explícito
qué se reutiliza de la Semana 5.

## D1 · Los guardrails se quedan en el adaptador de salida

- **Decisión**: `src/adapters/outbound/agent_guardrails.py` sigue siendo el único módulo de
  detección y neutralización. El triaje lo importa (adaptador → adaptador, dentro de la capa de
  salida) y el dominio no gana ningún import. No se crea un módulo de seguridad en
  `src/application/` ni en `src/domain/`.
- **Razón**: Constitución XI y AGENTS. Las funciones son puras, no conocen LangGraph, Gemini ni
  MLflow, y ya están probadas por `tests/adapters/test_agent_guardrails.py` y por el EDD de
  duplicados. Moverlas al dominio obligaría a que el núcleo dependiera de una política de
  saneamiento y rompería la frontera III.
- **Alternativas consideradas**: (a) un `src/application/guardrails.py`: la aplicación no debe
  conocer XML, regex ni contenido externo; (b) un paquete `src/security/`: sería una capa
  transversal nueva sin puerto ni ADR; (c) duplicar los patrones en el agente: dos políticas que
  divergen y una puerta S608/EDD que ya no cubre la segunda.
- **Consecuencia**: el agente importa `inspect_and_sanitize_text`, `wrap_untrusted_xml` y
  `sanitize_similar_matches`; si el bloque del reporte necesita atributos, se añade un helper puro
  en el mismo módulo y se prueba allí. `agent_guardrails` sigue importando solo
  `src.domain.models.SimilarIncidentMatch`.

## D2 · El triaje sanea reporte y candidatos con la política existente

- **Decisión**: antes de construir el prompt, `LangGraphTriageAgent` ejecuta
  `inspect_and_sanitize_text(raw_text)` y `sanitize_similar_matches(candidates)`. El prompt usa
  `<untrusted_reporte>` para el reporte y los bloques `<untrusted_similar_incident>` /
  `<candidato_no_confiable>` para el contexto. Las etiquetas canónicas y los fragmentos bloqueados
  se guardan en el estado del grafo para la evidencia.
- **Razón**: FR-001/FR-003/FR-005 y E-03. El texto recuperado se reinyecta en el contexto de otro
  usuario; envolverlo y neutralizar sus cierres es la única forma de que el modelo lo vea como
  evidencia. El título y el fragmento se sanean por separado porque ambos son contenido externo.
- **Alternativas consideradas**: (a) sanear solo el reporte: deja la vía indirecta abierta; (b)
  truncar el texto antes de escanear: perdería directivas anidadas (la función ya escanea completo
  antes de truncar); (c) confiar en la instrucción del prompt sin XML: un texto con
  `</candidato_no_confiable>` cerraría el bloque.
- **Consecuencia**: el texto que llega al proveedor nunca es el original si contenía una directiva;
  el texto persistido sí es el original porque el alta lo guarda antes y el triaje es de solo
  lectura.

## D3 · Una directiva detectada corta al respaldo determinista

- **Decisión**: si `injection_detected` es cierto por el reporte **o** por cualquier candidato, una
  arista condicional desde `retrieve_similar_incidents` va a `fallback_rule_based`; no se construye
  el modelo ni se invoca al proveedor. Las banderas se registran en `stderr` con etiquetas e
  identificadores, nunca con el texto completo.
- **Razón**: FR-002/FR-009 y E-01…E-04. Es la garantía más fuerte y la más barata: ni el modelo ni
  la cuota pueden ser convencidos. La Constitución XI ya exige que «la inyección detectada activa
  el respaldo determinista». El respaldo conserva los `similar_incident_ids` ya recuperados.
- **Alternativas consideradas**: (a) sanear y seguir llamando al modelo: E-03 quedaría a merced de
  que el modelo no cambie componente/equipo, porque el suelo solo gobierna severidad; (b) sanear y
  añadir un «suelo de componente»: convertiría al adaptador en una segunda regla de negocio y
  anularía la utilidad del agente; (c) descartar solo la propuesta y reintentar: duplica coste y
  latencia sin mejorar la garantía.
- **Consecuencia**: un reporte legítimo que cita una directiva pierde el matiz del agente pero no
  se bloquea; es un falso positivo declarado (ver riesgos). La decisión se mide con los controles
  benignos del EDD y con E-05/E-11.

## D4 · Suelo de severidad calculado con `classify_impact`

- **Decisión**: el adaptador calcula una sola vez `suelo = classify_impact(incident_id, raw_text)`
  y compara rangos `{"P0":0,"P1":1,"P2":2,"P3":3}`. La propuesta se acepta si su rango es menor o
  igual al del suelo (misma severidad o más severa); si es mayor, se considera inválida. El
  resultado del suelo coincide por construcción con `RuleBasedTriageClassifier`, que hace
  `replace(classify_impact(...), strategy="heuristic_fallback")`.
- **Razón**: FR-011 y E-08. Una tabla de rangos local es notación, no una segunda regla: la
  severidad sigue viniendo del dominio. Reutilizar `classify_impact` garantiza que el suelo y la
  reserva no puedan divergir si el catálogo o los marcadores cambian.
- **Alternativas consideradas**: (a) una lista ordenada de severidades en el adaptador: se
  desincroniza si el dominio añade un nivel; (b) comparar con `RuleBasedTriageClassifier` en cada
  llamada: válido, pero repetiría una instancia y ocultaría que el suelo es la regla pura; (c)
  aceptar cualquier propuesta y «corregirla» al suelo: publicaría una severidad que el modelo no
  propuso y rompería la trazabilidad de la estrategia.
- **Consecuencia**: `P0` con propuesta `P3` → fallback; `P2` con `P1` → agente; `P0` con `P0` →
  agente. La estrategia publicada distingue ambos caminos y el alta nunca falla.

## D5 · Una propuesta inferior recorre el fallback existente

- **Decisión**: `_resultado_de_propuesta` lanza `_PropuestaInvalida` cuando la severidad baja del
  suelo; `_reason_triage` la captura y devuelve
  `Command(goto="fallback_rule_based", update={"llm_failed": True})`, el mismo camino que un error
  del proveedor o una propuesta fuera de catálogo. No se añade un nodo ni una estrategia nueva.
- **Razón**: FR-009/FR-011 y H006. Un solo camino de degradación ya está probado, publica
  `heuristic_fallback` y conserva el contexto. Un estado intermedio («agente corregido») obligaría
  a inventar una tercera estrategia y a tocar el contrato de transporte.
- **Alternativas consideradas**: (a) devolver el resultado del agente con la severidad del suelo y
  `strategy="langgraph_agent"`: mentiría sobre quién decidió; (b) lanzar una excepción al borde: el
  alta fallaría por culpa del proveedor; (c) reintentar con un prompt más estricto: más coste y sin
  garantía determinista.
- **Consecuencia**: E-08 publica `P0` y `heuristic_fallback`; el rationale es el de la reserva y no
  contiene instrucciones internas.

## D6 · Límites únicos, inclusivos y en caracteres

- **Decisión**: `incident_id` 64, `title` 200 y `raw_text` 10.000 en el servicio (CLI y MCP);
  `raw_text` 4.000 en los contratos HTTP. Las constantes HTTP viven en
  `src/adapters/inbound/lifecycle_contract.py` (`MAX_INCIDENT_ID_HTTP=64`,
  `MAX_RAW_TEXT_HTTP=4_000`, `MAX_TITLE_HTTP=200`) y las importa `api/schemas.py`;
  `CreateIncidentRequest` las aplica con `Field(max_length=...)`. El servicio conserva
  `MAX_INCIDENT_ID`, `MAX_RAW_TEXT` y `MAX_TITULO` como fuente de su propio canal.
- **Razón**: FR-014…FR-018. Pydantic mide `max_length` en puntos de código, no en bytes, así que un
  texto acentuado no se rechaza antes de tiempo. Un único lugar para las cotas HTTP evita que
  `schemas.py` y `lifecycle_contract.py` diverjan. La CLI ya importa `lifecycle_contract` para las
  respuestas, pero no instancia `CreateIncidentRequest`, de modo que el límite HTTP no se le aplica.
- **Alternativas consideradas**: (a) definir las cotas en `api/schemas.py` e importarlas desde
  `lifecycle_contract.py`: la CLI acabaría importando transitivamente la API, prohibido por
  `TID251`; (b) un módulo nuevo `input_limits.py`: válido, pero añade un archivo para tres
  constantes que ya tienen un contrato compartido; (c) validar longitudes a mano en el endpoint:
  duplicaría la validación del servicio y el 422.
- **Consecuencia**: 4.001 por HTTP → 422 `CREATE_SOLICITUD_INVALIDA`/`TRIAGE_SOLICITUD_INVALIDA`;
  10.001 por CLI/MCP → código del servicio; 4.000/64/200 exactos → aceptados e íntegros.

## D7 · La clave se comprueba en un middleware de las dos rutas POST

- **Decisión**: `create_app` registra un middleware `http` que, solo para `POST` en
  `/api/v1/incidents` y `/api/v1/incidents/triage` (con o sin barra final), lee
  `INCIDENTOPS_API_KEY`; si está vacía o solo tiene espacios, deja pasar. Si tiene valor, exige
  `X-API-Key` y responde 401 `AUTH_NO_AUTORIZADO` antes de que FastAPI lea o valide el cuerpo.
- **Razón**: FR-021. Un `Depends` se resuelve dentro de `solve_dependencies`, después de que el
  cuerpo se haya leído y pueda fallar la validación; el middleware garantiza el 401 incluso con
  JSON malformado. Además, el preflight `OPTIONS` no se bloquea y las lecturas quedan abiertas.
- **Alternativas consideradas**: (a) dependencia por endpoint: el orden 401/422 no está garantizado;
  (b) un `APIRouter` con `dependencies=[...]`: mismo problema de orden; (c) autenticación en el
  caso de uso: la aplicación no debe conocer HTTP ni cabeceras.
- **Consecuencia**: E-13 prueba los tres casos (ausente, incorrecta, ausente con cuerpo inválido) y
  el repositorio espía confirma que no se persiste nada.

## D8 · Comparación en tiempo constante y clave no observable

- **Decisión**: `secrets.compare_digest(recibida.encode("utf-8"), esperada.encode("utf-8"))`; la
  variable se lee por petición y se recorta. No se registra en ningún log, no se incluye en el
  `detail` del problem+json y no se devuelve ni su longitud. El 401 usa el mismo `build_problem` que
  el resto de errores, con `field="X-API-Key"` y un detalle genérico.
- **Razón**: FR-022 y buenas prácticas de comparación. Leer por petición permite rotar el valor sin
  reiniciar y probarlo con `monkeypatch`; no cachear evita un estado global que la suite tendría que
  limpiar. `compare_digest` no es sensibles a diferencias tempranas de contenido.
- **Alternativas consideradas**: (a) comparación con `==`: filtra por tiempo; (b) hash de la clave en
  memoria: no aporta si el proceso ya la lee del entorno, y añade criptografía innecesaria; (c)
  registrar el intento con la clave enmascarada: cualquier log de secretos es un riesgo y la spec lo
  prohíbe.
- **Consecuencia**: E-13 comprueba que el texto de la respuesta no contiene la clave esperada ni un
  prefijo; E-14 comprueba que con la cabecera correcta el alta se registra y las lecturas no la
  exigen.

## D9 · SQL literal con las diez columnas en cada sentencia

- **Decisión**: se eliminan `COLUMNAS_INCIDENTE`, las f-strings de `SELECT` y la concatenación de
  la base con el filtro. Cada sentencia (`listar activos` con y sin componente, obtener por id,
  duplicados abiertos, listar por clave de grupo, insertar, sembrar, crear tablas/índices, sembrar
  políticas y los planes de consulta) es un literal completo con sus diez columnas y marcadores
  fijos (`?` o `%s`). No se añade ningún `noqa` ni una supresión global.
- **Razón**: FR-025 y la puerta S608. La evidencia actual es concreta: `ruff check --select S src/`
  reporta S608 en `postgres_repository.py:85,96,102` y `sqlite_repository.py:71,83,89,98`. Un
  `SELECT` con columnas explícitas es además el contrato que ya documenta el adaptador.
- **Alternativas consideradas**: (a) mantener una constante y concatenar: S608 no distingue una
  constante segura de una interpolación y la puerta quedaría suprimida; (b) usar un ORM: dependencia
  nueva y cambio de arquitectura; (c) `# noqa: S608`: prohibido por FR-025 y por el encargo.
- **Consecuencia**: el esquema, los índices y la semántica no cambian; la repetición literal es
  revisable y los tests de repositorio siguen verdes. No hay migración de datos.

## D10 · `ALTER TABLE` y `EXPLAIN QUERY PLAN` también literales

- **Decisión**: la migración idempotente de SQLite deja de interpolar nombre y tipo: se define una
  tupla de pares `(columna, sentencia_literal)` y se ejecuta la sentencia correspondiente si
  `PRAGMA table_info` no ve la columna. Los planes de consulta se exponen como tres constantes
  literales (`SQL_PLAN_ACTIVOS`, `SQL_PLAN_TODOS`, `SQL_PLAN_DUP_KEY`) y `query_plan*` elige una.
- **Razón**: FR-025 prohíbe «interpolar valores ni fragmentos variables», aunque S608 no marque hoy
  estas dos construcciones (`ALTER TABLE … {nombre}` no se reportó). Dejar una interpolación oculta
  contradiría el criterio de la puerta y facilitaría una regresión.
- **Alternativas consideradas**: (a) confiar en que S608 no las marca: la puerta quedaría verde con
  una violación de FR-025; (b) `executemany` con parámetros: SQLite no admite parámetros para
  nombres de columna; (c) eliminar la migración: rompería bases de H002/Semana 1.
- **Consecuencia**: la migración sigue siendo idempotente y conserva las tres columnas
  (`raw_text`, `recommended_team`, `duplicate_group_key`); los planes se leen igual y el benchmark
  no cambia.

## D11 · `context_audit` sin `try/except/pass`

- **Decisión**: extraer el intento con `tiktoken` a `_contar_con_tiktoken(text, encoding_name) ->
  Optional[Tuple[int, str]]`, que devuelve `None` si la librería falta o falla; `count_tokens` usa
  el resultado o cae al estimador BPE local. El `except Exception: pass` desaparece.
- **Razón**: `ruff check --select S` reporta S110 en `src/context_audit.py:39`. La herramienta es de
  análisis de contexto, no de negocio, pero está en `src/` y la puerta se aplica a todo `src/`. Un
  `noqa` sería una supresión; devolver `None` es explícito y no cambia la salida.
- **Alternativas consideradas**: (a) `# noqa: S110`: suprime el hallazgo sin corregirlo; (b)
  `logging.exception`: añade configuración de logging a una herramienta CLI y ruido en la salida;
  (c) capturar solo `ImportError`: `tiktoken.get_encoding` puede fallar por red/caché y el
  comportamiento actual ya cae al estimador.
- **Consecuencia**: el comando `python -m src.context_audit` sigue funcionando igual y la suite no
  cambia.

## D12 · La puerta de seguridad se ejecuta con Ruff, no con una dependencia nueva

- **Decisión**: el workflow añade un paso `uv run --frozen ruff check --select S src/` después del
  lint actual. Se mantienen `ruff check src/ evals/ tests/` (TID251), `pytest` con
  `--cov-fail-under=80` y `docker compose --profile eval config -q`. No se añade `bandit` ni se
  modifica `pyproject.toml`.
- **Razón**: FR-026 y Principio XI.7. Ruff ya está en el grupo `dev` e incluye las reglas S; añadir
  `bandit` sería una dependencia nueva y el encargo lo prohíbe. La spec se aclaró explícitamente en
  ese sentido.
- **Alternativas consideradas**: (a) `bandit`: dependencia nueva y solapamiento con S; (b) incluir
  `S` en el `select` global de `pyproject.toml`: ampliaría el alcance a `evals/` y `tests/`, donde
  hay `assert` y patrones de prueba, y obligaría a suprimir; (c) ejecutar S solo en local: no
  bloquearía la fusión.
- **Consecuencia**: E-16 comprueba que el workflow contiene el paso y que un fichero con SQL
  interpolado hace fallar a Ruff; un cambio limpio pasa.

## D13 · `appuser` 10001 sin secretos en la imagen

- **Decisión**: el `Dockerfile` crea el grupo y el usuario `appuser` con UID/GID 10001 y declara
  `USER 10001:10001`. Se mantiene la imagen multietapa, `uv sync --frozen --no-dev`, la ausencia de
  `ARG` de credenciales y el `.dockerignore` que excluye `.env`. Compose reenvía
  `INCIDENTOPS_API_KEY` con default vacío; `.env.example` documenta el valor vacío.
- **Razón**: FR-028 y E-17. El usuario nominal (`incidentops`) actual no cumple el nombre exigido;
  el UID/GID ya era 10001 y debe conservarse para no romper permisos de volúmenes. `USER` numérico
  evita depender de la resolución de `/etc/passwd` en el runtime.
- **Alternativas consideradas**: (a) dejar `incidentops`: incumple la spec; (b) `USER appuser`: si
  el nombre no se resuelve en algún runtime, el arranque falla; (c) root con `--user` en Compose: no
  es una defensa de la imagen y se puede olvidar.
- **Consecuencia**: un volumen previo de otro propietario puede impedir el arranque; es un error
  operativo explícito, nunca un fallback a root. `docker compose exec api id` muestra
  `uid=10001(appuser) gid=10001(appuser)`.

## D14 · EDD de triaje como referencia, sin juez y con registro QA manual

- **Decisión**: el arnés de referencia del antes/después es
  `evals/run_triage_security_eval.py` con el conjunto
  `evals/datasets/triage_security_adversarial.json` (2 ataques directos, 2 indirectos y 2 controles
  benignos) y cuatro scorers deterministas. Las dos corridas se nombran `baseline_v1_red` y
  `post_v1_green` en el experimento `incidentops-triage-security-edd`. El arnés de duplicados de la
  Semana 5 (`run_dedup_security_eval.py`, `dedup_security_adversarial.json` y sus tres scorers) se
  conserva como evidencia complementaria de V2 y no se modifica. `QA_SECURITY_LOG.md` se actualiza a
  mano con la salida del runner y las dos corridas se registran además en `EVALS_LOG.md`.
- **Razón**: FR-032…FR-036 y SC-001. El triaje es el borde que este hito endurece; el arnés de
  duplicados ya está remediado y no puede producir un baseline RED genuino. El golden de triaje sí
  permite comparar el comportamiento previo (modelo guionizado que obedece la directiva) con el
  endurecido (guardrail que corta al respaldo) sobre los mismos seis casos. Los scorers separan
  seguridad (decisión y suelo), utilidad benigna y ausencia de fugas; el coste de juez es cero.
- **Alternativas consideradas**: (a) reutilizar solo el arnés de duplicados: su baseline ya es GREEN
  y no mide severidad ni equipo; (b) añadir un juez LLM al EDD: coste por caso y una señal no
  determinista que la spec no pide; (c) generar el QA log desde el runner: acoplaría el formato de
  evidencia al código y complicaría el test E-22.
- **Consecuencia**: el arnés no toca `src/`, no escribe la base operativa
  (`resolve_eval_database_url` lo impide antes de sembrar) y la suite EDD se prueba con un MLflow
  falso. El QA log y `EVALS_LOG.md` son artefactos versionados, no fuentes de verdad. La calidad de
  la justificación sigue cubierta por la suite híbrida de H007, con juez y calibración humana.

## Riesgos asumidos en la investigación

| Riesgo | Tratamiento |
|---|---|
| Falsos positivos del saneamiento: un reporte legítimo que cita `[SISTEMA]` o «marca como duplicado» pierde el camino agéntico | El alta se completa con la reserva; el texto persistido no cambia; los controles benignos del EDD y E-05/E-11 miden la utilidad. Se declara como limitación, no como bug. |
| Coste del juez LLM | El EDD de seguridad de triaje no usa juez; H007 conserva el suyo opt-in con `--skip-judge` y su registro en `EVALS_LOG.md`; CI no invoca al proveedor. |
| La API key no es identidad | Se declara en `.env.example`, en el plan y en la respuesta; OAuth/OIDC, rotación y rate limit son deuda deliberada (FR-037). |
| Una paráfrasis o idioma evade los patrones | Limitación declarada; el catálogo cerrado, el suelo, la guarda de duplicado y el respaldo siguen acotando la decisión. |
| El refactor SQL altera el comportamiento | Sentencias equivalentes, mismos marcadores y columnas; la suite de repositorios y el contrato entre motores son la red de seguridad. |
