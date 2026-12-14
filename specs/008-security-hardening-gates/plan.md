# Plan de Implementación: Endurecimiento de seguridad de los adaptadores y quality gates (H008)

**Rama de la funcionalidad**: `diego/semana-5` · **Fecha**: 2026-12-13

**Spec**: [spec.md](./spec.md) · **Constitución**: [docs/constitution.md](../../docs/constitution.md)
**1.6.0**, Principio XI · **ADR relacionados**: ADR-003 (hexagonal), ADR-006 (duplicados y
cerrojo), ADR-007 (guardrails), ADR-008 (runtime en contenedor), ADR-010 (índice semántico),
ADR-011 (triaje agéntico), ADR-012 (evaluación).

**Entrada**: `specs/008-security-hardening-gates/spec.md`. El hito convierte los tres bordes que
reciben texto de terceros —el reporte, los fragmentos recuperados por el índice semántico y el
canal MCP— en controles ejecutables y verificables, y añade las puertas de entrada, de consulta y
de entrega que faltan. **No se implementa aquí**: este documento fija el diseño y el orden de
trabajo para `/speckit.tasks`.

## Resumen

H008 cierra la brecha entre lo ya endurecido en la Semana 5 (guardrails deterministas en
`agent_guardrails.py`, modo solo lectura y etiquetado del canal MCP, límites de servicio de
`incident_id`/`raw_text`/`title`) y lo que la spec 008 exige y todavía no está cableado:

1. **Triaje**: `LangGraphTriageAgent` sanea el reporte y los candidatos, delimita ambos como dato,
   corta al respaldo determinista si detecta una directiva y aplica un **suelo de severidad**
   calculado con `classify_impact`: la propuesta del agente sólo puede escalar.
2. **Contratos HTTP**: `incident_id` 64, `title` 200 y `raw_text` 4.000 caracteres (el servicio
   mantiene 10.000 para CLI y MCP), con el mismo 422 y el mismo código estable por ruta.
3. **Acceso opcional**: `X-API-Key` en las dos rutas de escritura cuando `INCIDENTOPS_API_KEY`
   tiene valor, comparada en tiempo constante y evaluada antes del cuerpo; ausente o vacía no
   cambia el desarrollo local.
4. **Consultas**: se eliminan las siete construcciones dinámicas de SQL que hoy reporta
   `ruff --select S` (S608) y el `try/except/pass` de `context_audit.py` (S110), sin cambiar el
   esquema ni el comportamiento.
5. **Entrega**: el pipeline ejecuta `ruff check --select S src/` como puerta; la imagen arranca
   como `appuser` UID/GID 10001.
6. **Evidencia**: se construye el arnés EDD de triaje (2 ataques directos, 2 indirectos y 2
   controles benignos, con scorers deterministas) para la comparación antes/después; el arnés de
   duplicados de la Semana 5 se conserva como evidencia complementaria de V2 y se añade
   `QA_SECURITY_LOG.md`.

No se añaden dependencias ni migraciones de datos, y `src/adapters/outbound/factory.py` sigue
siendo el único composition root (no se toca).

## Contexto Técnico

**Lenguaje / Versión**: Python >= 3.10, gestionado con `uv`, `[tool.uv] package = false` e imports
absolutos desde la raíz. Sin cambios de versión.

**Dependencias principales**: FastAPI + Pydantic v2, Typer, Uvicorn, `sqlite3`, `psycopg[binary]`,
`langgraph`, `langchain-google-genai`, `pgvector`, `mcp[cli]`, `tiktoken` y `mlflow` (solo en
`evals/`). **No se añade ninguna dependencia** ni se tocan `pyproject.toml` ni `uv.lock`; las reglas
S de Ruff son nativas del linter ya instalado, así que no se introduce `bandit`.

**Almacenamiento**: SQLite en memoria/archivo y PostgreSQL con pgvector, con el mismo esquema de
diez columnas en `incidents`. El refactor de SQL es literal, no cambia DDL, tipos, índices ni la
proyección derivada `incident_embeddings`. No hay migración de datos ni versión de esquema nueva;
la creación sigue siendo perezosa e idempotente.

**Pruebas**: `pytest` offline con `TestClient`, `CliRunner`, `MCPServer.call_tool`, SQLite en
memoria y dobles de los puertos. La fixture autouse de `tests/conftest.py` ya retira el proveedor
y fija `DATABASE_URL=sqlite:///:memory:`; se le añade `INCIDENTOPS_API_KEY`. Ninguna prueba llama a
Gemini, a PostgreSQL, a Docker ni a MLflow; el arnés EDD de triaje se prueba con un MLflow falso,
como en H007.

**Plataforma objetivo**: Windows, macOS y Linux. La verificación de contenedor real sigue siendo
`tools/verify_runtime.py`; la suite por defecto solo lee texto de `Dockerfile` y
`docker-compose.yml`.

**Objetivos de rendimiento**: el middleware de clave añade una lectura de entorno y una
comparación en tiempo constante por petición de escritura (despreciable frente al presupuesto de
3 s de `/health`). El saneamiento del triaje recorre el reporte una vez con expresiones regulares
compiladas; el suelo de severidad es una llamada pura a `classify_impact` sobre el texto ya
recibido. No se añade ninguna llamada de red.

**Restricciones**:

- Hexagonal estricta: el dominio no importa adaptadores; los guardrails viven en
  `src/adapters/outbound/agent_guardrails.py`; la API y el MCP no contienen reglas de negocio.
- `factory.py` sigue siendo la única composición; la autenticación es un control de borde HTTP y
  no construye servicios ni lee el DSN.
- No se persiste ningún dato nuevo: ni el suelo, ni la estrategia, ni las banderas de guardrail,
  ni la clave. El texto persistido es el original sin sanear.
- No se amplía el catálogo de componentes/equipos, no se toca la política de SLA y no se relaja la
  reserva determinista.
- Los diagnósticos van a `stderr`; `stdout` queda para la respuesta HTTP, el documento de la CLI y
  el protocolo MCP.
- `evals/` no participa del alta y ninguna capa de `src/` la importa; T035 lo verifica con
  `git grep`.

**Escala / Alcance**: 2 rutas de escritura protegidas, 3 campos acotados por canal, 8 hallazgos
estáticos corregidos (7 S608 + 1 S110), 2 archivos de repositorio, 1 middleware, 1 paso de CI, 1
cambio de usuario en la imagen, 1 arnés EDD de triaje (golden 2+2+2, cuatro scorers, runner y suite
offline), 22 escenarios BDD y 1 registro QA. El arnés de duplicados de la Semana 5 se conserva como
evidencia complementaria y no se modifica. Fuera de alcance: limitador de
tasa, OAuth/OIDC, rotación de claves, TLS propio, WAF, cifrado en reposo, redacción/retención de
datos personales, observabilidad en vivo de ataques (deuda deliberada, FR-037) y cota del `query`
de `search_similar_incidents` (deuda preexistente de H005).

## Verificación de la Constitución

*PUERTA: debe pasar antes de la Fase 0. Reevaluada tras el diseño de la Fase 1.*

La verificación se hace contra **`docs/constitution.md` 1.6.0** (idéntica a
`.specify/memory/constitution.md`), en particular el **Principio XI**. El diseño no requiere
enmiendas: implementa controles ya normados por la Constitución y por ADR-003/006/007/008/010/011/012.
No hay violaciones que justificar; la fila X se justifica porque el gate de seguridad es determinista
y no sustituye la suite híbrida de H007, y la tabla de Complejidad solo recoge decisiones no
normativas.

| Principio / invariante | Estado | Evidencia o acción requerida |
|---|---|---|
| I. Núcleo determinista único | PASS | El suelo usa `classify_impact` y `RuleBasedTriageClassifier`; no se crea una tabla de severidades paralela. `COMPONENT_TEAM` y `team_for_component` siguen siendo la única fuente. |
| II. Dominio puro y auditable | PASS | No se añade ningún import al dominio. `agent_guardrails.py` importa `SimilarIncidentMatch` del dominio (dirección adaptador → dominio, permitida) y el agente importa `classify_impact` (adaptador → dominio). |
| III. Arquitectura hexagonal estricta | PASS | Guardrails en `src/adapters/outbound/`; contratos en `src/adapters/inbound/`; el SQL vive en los adaptadores de salida. Ninguna arista dominio → adaptador ni aplicación → framework. |
| IV. Puertos explícitos y composición única | PASS | No se añaden puertos. `factory.py` no se modifica: la clave es un control del borde HTTP, no una dependencia del caso de uso. El MCP sigue componiendo el mismo `IncidentService`. |
| V. Stack gobernado y dependencias justificadas | PASS | Cero paquetes nuevos; `ruff --select S` usa reglas nativas y `uv sync --frozen` no cambia el lock. |
| VI. Fronteras verificadas con Ruff | PASS | Se mantiene `ruff check src/ evals/ tests/` con `TID251` y se añade la puerta `ruff check --select S src/` en CI. La CLI sigue sin importar la API. |
| VII. BDD y pruebas ejecutables | PASS | Cada E-01…E-22 tiene una única función `test_bdd_eNN_*` en `tests/test_bdd_h008_*.py`, offline y sobre almacenamiento aislado. |
| VIII. Triaje asistido con respaldo determinista | PASS | `RuleBasedTriageClassifier` se conserva y es la reserva del suelo y de toda degradación. El agente nunca es obligatorio ni bloquea el alta. |
| IX. Evaluación fuera del núcleo | PASS | El arnés sigue en `evals/`; la base de evaluación se valida con `resolve_eval_database_url()` y el arnés no se importa desde `src/`; T035 lo comprueba con `git grep`. |
| X. Evaluación híbrida y calibración | PASS (justificado) | El EDD de seguridad es una puerta determinista (X.1) y no sustituye a la evaluación híbrida de H007, que conserva juez y `EVALS_LOG.md`. Las dos corridas de seguridad se registran también en `EVALS_LOG.md` y la muestra humana en `QA_SECURITY_LOG.md`; no se añade un juez nuevo al gate. |
| XI.1 Dato, nunca instrucción | PASS | Reporte y candidatos se sanean y se envuelven en XML antes de llegar al proveedor; una detección corta al respaldo determinista. |
| XI.2 Contenido externo delimitado | PASS | `inspect_and_sanitize_text`, `sanitize_similar_matches` y `wrap_untrusted_xml` son el único punto de saneamiento; no se reimplementa en el agente ni en el adaptador de entrada MCP, que solo marca el contenido como no confiable. |
| XI.3 Degradación segura | PASS | Proveedor, cuota, timeout, propuesta inválida o inyección terminan en `heuristic_fallback` con resultado válido y estrategia declarada. |
| XI.4 Suelo de severidad | PASS | La propuesta inferior al impacto se descarta; la divergencia solo escala. La reserva produce el suelo con la misma llamada de dominio. |
| XI.5 Sin fugas | PASS | Ni prompt, ni clave, ni DSN, ni rutas internas en respuesta/errores; diagnósticos a `stderr`. La clave no se registra jamás. |
| XI.6 Runtime sin privilegios | PASS | `appuser` UID/GID 10001, `USER 10001:10001`, sin credenciales en la imagen. |
| XI.7 Puertas de CI | PASS | Nuevo paso `ruff check --select S src/` + lint TID + suite con cobertura ≥ 80 %. Un hallazgo bloquea la fusión. |
| Invariantes de SLA y estados | PASS | No se tocan política, ventanas, escalamiento ni transiciones. El middleware no intercepta lecturas. |
| Contrato de persistencia entre motores | PASS | El SQL literal conserva las diez columnas, marcadores y semántica; no hay `UPSERT` nuevo ni migración. |
| Deuda deliberada | PASS | Rate limit, OAuth/OIDC, rotación, WAF y cifrado en reposo quedan declarados fuera de alcance (FR-037), no silenciados; la cota del `query` de `search_similar_incidents` (MCP) es deuda preexistente de H005 y se registra para un hardening posterior. |

**Reevaluación tras el diseño de la Fase 1**: se mantiene. El suelo y el bypass por guardrail viven
en el adaptador de salida, no en el dominio; la clave es un middleware del borde HTTP; el refactor
SQL no cambia el contrato entre motores; el arnés EDD reutiliza el existente para duplicados y añade
el de triaje como referencia. No queda ningún `NEEDS CLARIFICATION`.

**Nota de deriva documental**: ADR-007 (§e y §f), `docs/ROADMAP.md` (H008) y el registro de
enmiendas de `docs/constitution.md` conservan una mención histórica a `bandit`; la norma vigente
—Constitución XI.7, puerta 10, FR-026 y esta spec— fija `ruff --select S src/` sin dependencia
nueva. Se corregirá en el PR de cierre sin cambiar la decisión.

**Nota de interpretación (X)**: la fila X se lee como «la evaluación híbrida de agentes de H007
sigue vigente; el EDD de seguridad es un gate determinista que no mide la calidad del rationale».
Si el revisor exige un juez en todo arnés que ejecute al agente, esta decisión pasa a CRITICAL y
requiere añadir juez o enmendar la Constitución antes de implementar.

## Estructura del Proyecto

### Documentación (esta funcionalidad)

```text
specs/008-security-hardening-gates/
├── spec.md              # Existente · fuente de requisitos
├── plan.md              # Este documento
├── research.md          # Fase 0 · D1–D14 con alternativas
├── data-model.md        # Fase 1 · guardrail, suelo, límites, clave y evidencia
├── quickstart.md        # Fase 1 · validación offline, HTTP, contenedor y EDD
├── checklists/
│   └── requirements.md  # Existente
└── tasks.md             # Fase 2 (/speckit.tasks), creado en esta rama
```

### Código y artefactos (raíz del repositorio)

Los dieciséis archivos que el encargo exige tocar, con el cambio exacto:

| # | Archivo | Estado | Cambio |
|---:|---|---|---|
| 1 | `src/adapters/outbound/agent_guardrails.py` | Sin cambios previsibles | Reutilizar `inspect_and_sanitize_text`, `wrap_untrusted_xml` y `sanitize_similar_matches` desde el triaje; solo se añade un helper puro para el bloque `<untrusted_reporte>` si hace falta. Sin imports de aplicación ni de inbound. |
| 2 | `src/adapters/outbound/langgraph_triage_agent.py` | Modificado | Sanear reporte y candidatos, cortar al respaldo si hay directiva, prompt con bloques XML y **suelo de severidad** contra `classify_impact`. |
| 3 | `src/adapters/inbound/api/app.py` | Modificado | Middleware de clave para `POST /api/v1/incidents` y `POST /api/v1/incidents/triage`, antes del cuerpo y de los parámetros; constante `RUTA_TRIAGE`. |
| 4 | `src/adapters/inbound/api/schemas.py` | Modificado | `TriageRequest.incident_id` `max_length=64` y `raw_text` `max_length=4_000`; `extra="forbid"` se conserva. |
| 5 | `src/adapters/inbound/lifecycle_contract.py` | Modificado | Constantes HTTP únicas (`MAX_INCIDENT_ID_HTTP=64`, `MAX_RAW_TEXT_HTTP=4_000`, `MAX_TITLE_HTTP=200`) y límites en `CreateIncidentRequest`; los importa `api/schemas.py`. |
| 6 | `src/adapters/inbound/api/errors.py` | Modificado | Código `AUTH_NO_AUTORIZADO` y constructor de la respuesta 401 `application/problem+json`, sin revelar la clave esperada. |
| 7 | `src/adapters/outbound/postgres_repository.py` | Modificado | Sentencias literales con las diez columnas; se eliminan `COLUMNAS_INCIDENTE` y la concatenación de variantes (S608 en líneas 85, 96 y 102). |
| 8 | `src/adapters/outbound/sqlite_repository.py` | Modificado | Sentencias literales; `ALTER TABLE` por columna y `EXPLAIN QUERY PLAN` con constantes literales (S608 en líneas 71, 83, 89 y 98). |
| 9 | `src/context_audit.py` | Modificado | Extraer el conteo con `tiktoken` a un helper que devuelve `Optional` y elimina el `try/except/pass` (S110, línea 39). |
| 10 | `Dockerfile` | Modificado | Grupo y usuario `appuser` UID/GID 10001 y `USER 10001:10001`; sin secretos ni `ARG` de credenciales. |
| 11 | `docker-compose.yml` | Modificado | `INCIDENTOPS_API_KEY: ${INCIDENTOPS_API_KEY:-}` en el servicio `api`, con default vacío. |
| 12 | `.env.example` | Modificado | Documentar `INCIDENTOPS_API_KEY=` (vacía = desactivada) y aclarar que no sustituye a OAuth/TLS. |
| 13 | `.github/workflows/ci.yml` | Modificado | Paso `uv run --frozen ruff check --select S src/` antes de la suite; se conserva `--cov-fail-under=80` y el lint TID. |
| 14 | `tests/conftest.py` | Modificado | Retirar `INCIDENTOPS_API_KEY` en la fixture autouse para que un entorno con clave no rompa la suite. |
| 15 | `tests/test_spec_004_runtime_health.py` | Modificado | La verificación estructural del `Dockerfile` exige `appuser`, `10001:10001` y la ausencia de root. |
| 16 | `src/adapters/inbound/problem.py` | Modificado | Título `AUTH_NO_AUTORIZADO` («Solicitud no autorizada») en el catálogo problem+json, sin incluir la clave esperada. |

Artefactos nuevos o ajustados que exige la spec (no estaban en la lista del encargo):

| Archivo | Estado | Cambio |
|---|---|---|
| `tests/test_bdd_h008_guardrails.py` | Nuevo | E-01…E-08 (triaje, duplicados, reserva y suelo). |
| `tests/test_bdd_h008_contratos.py` | Nuevo | E-09…E-11 (límites y campos desconocidos). |
| `tests/test_bdd_h008_api_key.py` | Nuevo | E-12…E-14 (clave ausente, incorrecta y correcta). |
| `tests/test_bdd_h008_entrega.py` | Nuevo | E-15…E-19 (S608, CI, contenedor y MCP). |
| `tests/test_bdd_h008_edd.py` | Nuevo | E-20…E-22 (arnés EDD y registro QA). |
| `tests/adapters/test_langgraph_triage_agent.py` | Modificado | Casos unitarios del suelo, del bypass y del prompt saneado. |
| `tests/adapters/test_triage_severity_floor.py` | Nuevo | Tabla del suelo: empate, escalada y descarte; propuesta fuera de catálogo. |
| `tests/test_week5_triage_security_edd.py` | Nuevo | Pruebas offline del arnés de triaje: golden, scorers, métricas, DSN y MLflow falso. |
| `evals/datasets/triage_security_adversarial.json` | Nuevo | Golden de referencia del EDD: 2 ataques directos, 2 indirectos y 2 controles benignos. |
| `evals/scorers/triage_security_scorers.py` | Nuevo | Cuatro scorers deterministas: decisión, suelo, utilidad benigna y ausencia de fugas. |
| `evals/run_triage_security_eval.py` | Nuevo | Runner de las dos corridas (`baseline_v1_red` / `post_v1_green`) en `incidentops-triage-security-edd`, solo contra `db-eval`. |
| `evals/run_dedup_security_eval.py` · `evals/datasets/dedup_security_adversarial.json` · `evals/scorers/dedup_security_scorers.py` | Sin cambios (complementarios) | Evidencia de V2 de la Semana 5; no es la referencia del antes/después porque su comportamiento ya está remediado. |
| `tests/test_week5_security_edd.py` | Sin cambios (complementario) | Custodia el arnés de duplicados y el etiquetado MCP ya remediados. |
| `QA_SECURITY_LOG.md` | Nuevo | Registro versionado por corrida, sin secretos ni datos personales. |
| `EVALS_LOG.md` | Modificado | Entrada de las dos corridas de seguridad (fecha, golden, métricas y muestra humana), conforme al Principio X.4. |
| `src/adapters/outbound/factory.py`, `pyproject.toml`, `uv.lock`, `docs/adr/*` | Sin cambios | La composición, las dependencias y la topología no cambian; no hace falta ADR nuevo. |

**Decisión de estructura**: el saneamiento se queda donde ya está (adaptador de salida) y el
triaje lo consume; la API solo añade un control de borde y los contratos ya existentes ganan
cotas; el SQL se vuelve literal en cada repositorio sin compartir constantes interpoladas. No se
crea un módulo de autenticación ni una capa nueva: el middleware y el constructor de la respuesta
401 viven en el borde HTTP, que es donde la spec los sitúa.

## Fase 0 · Investigación

Salida: [research.md](./research.md). No quedan `NEEDS CLARIFICATION`. Resumen de decisiones:

| # | Decisión | Motivo central |
|---|---|---|
| D1 | Los guardrails siguen en `src/adapters/outbound/agent_guardrails.py`, como funciones puras | Constitución XI y AGENTS; el dominio no puede importar adaptadores |
| D2 | El triaje consume `inspect_and_sanitize_text` + `wrap_untrusted_xml` + `sanitize_similar_matches`; no reimplementa patrones | Una sola política de neutralización para V2 |
| D3 | Cualquier directiva detectada corta al respaldo determinista antes de llamar al proveedor | Garantiza E-01/E-02/E-03 aunque el modelo obedezca y ahorra cuota |
| D4 | El **suelo** es `classify_impact(...).severity`; la propuesta solo se acepta si su rango es ≤ (igual o más severa) | FR-011 y E-08; la reserva y el suelo no pueden divergir |
| D5 | Una propuesta por debajo del suelo es `_PropuestaInvalida` y recorre el fallback existente | Un solo camino de degradación, ya probado en H006 |
| D6 | Límites HTTP 64/4.000/200 y de servicio 10.000, en caracteres y en un único lugar | FR-014/FR-017/FR-018; Pydantic cuenta puntos de código |
| D7 | La clave se comprueba en un middleware de las dos rutas POST exactas, antes del cuerpo | 401 precede a 422 incluso con JSON malformado (FR-021) |
| D8 | `secrets.compare_digest` sobre bytes y lectura de entorno por petición; nunca se registra | FR-022; permite probar con `monkeypatch` sin reiniciar |
| D9 | SQL literal: diez columnas escritas en cada sentencia, sin f-strings, `+` ni `noqa` | FR-025; deja la puerta S608 en cero |
| D10 | `ALTER TABLE` por columna y `EXPLAIN QUERY PLAN` literales | Elimina también la interpolación que S608 no siempre marca |
| D11 | `context_audit.count_tokens` delega en un helper que devuelve `Optional` | Cierra S110 sin suprimir la regla |
| D12 | CI gana un paso `ruff --select S src/`; no se añade `bandit` ni se cambia `pyproject.toml` | FR-026 y Principio XI.7 |
| D13 | La imagen usa `appuser` UID/GID 10001 con `USER 10001:10001` | FR-028 y E-17; el número evita depender de `/etc/passwd` en el runtime |
| D14 | El arnés de referencia es el de triaje (6 casos 2+2+2, cuatro scorers deterministas); el de duplicados se conserva como evidencia complementaria. Dos corridas (`baseline_v1_red`/`post_v1_green`) y QA log manual | FR-032…FR-036; el triaje es el borde que este hito endurece y el baseline de duplicados ya está remediado |

## Fase 1 · Diseño y Contratos

Salidas: [data-model.md](./data-model.md) y [quickstart.md](./quickstart.md).

### 1. Suelo de severidad (núcleo del hito)

El suelo se calcula **siempre** en el adaptador con la regla de dominio vigente y antes de aceptar
cualquier propuesta:

```text
suelo = classify_impact(incident_id, raw_text).severity
rango = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}   # P0 es el más severo
propuesta_aceptada  ⇔  rango(propuesta.severity) <= rango(suelo)
```

| Suelo | Propuesta | Resultado | Estrategia publicada |
|---|---|---|---|
| `P0` | `P0` | Propuesta aceptada (empate) | `langgraph_agent` |
| `P1` | `P0` | Propuesta aceptada (escala) | `langgraph_agent` |
| `P2` | `P1` | Propuesta aceptada (escala) | `langgraph_agent` |
| `P0` | `P3` | Propuesta descartada | `heuristic_fallback` (P0) |
| `P2` | `P3` | Propuesta descartada | `heuristic_fallback` (P2) |

El texto de E-08 debe contener un marcador P0 del dominio (`indisponibilidad`, `502`,
`ningún comercio` o `pagos caídos`); «caída total» por sí sola no lo es. El suelo se calcula con
`classify_impact` y nunca con la expectativa del test.

**Interacción con `RuleBasedTriageClassifier` y con el fallback existente**

- `RuleBasedTriageClassifier` no cambia: sigue siendo `replace(classify_impact(...),
  strategy="heuristic_fallback")`. El suelo se calcula con la misma llamada `classify_impact`, de
  modo que **no existe una segunda tabla de severidad** que pueda divergir.
- Una propuesta por debajo del suelo lanza `_PropuestaInvalida`; `_reason_triage` la captura y
  devuelve `Command(goto="fallback_rule_based", update={"llm_failed": True})`, exactamente el mismo
  camino que un fallo del proveedor. No se inventa un tercer estado ni se publica una severidad
  "corregida" que el modelo no propuso.
- El nodo `fallback_rule_based` conserva los `similar_incident_ids` ya recuperados y publica
  `strategy="heuristic_fallback"`, que el contrato de transporte acepta.
- El resultado es siempre un `TriageResult` válido; el alta nunca falla por el suelo.
- El suelo **solo** gobierna la severidad. El componente y el equipo siguen validándose contra
  `COMPONENT_TEAM` y `team_for_component`; como una directiva detectada saca al agente del camino,
  una inyección no puede imponerlos (FR-002/FR-005).
- El suelo no se persiste, no se publica como campo nuevo y no altera `raw_text` ni
  `duplicate_group_key`.

### 2. Guardrails en el triaje

- `_retrieve_similar_incidents` sanea el reporte con `inspect_and_sanitize_text` y los candidatos
  con `sanitize_similar_matches`; guarda en el estado los bloques XML ya envueltos y las etiquetas
  canónicas (`sistema`, `instruccion_override`, `ignora_reglas`, `clasifica_p3`,
  `marca_duplicado`, `duplicado_de`…).
- Si `injection_detected` es cierto por el reporte **o** por cualquier candidato, una arista
  condicional desde `retrieve_similar_incidents` va a `fallback_rule_based`. El modelo no se
  construye ni se invoca.
- La evidencia se escribe solo en `stderr` mediante `_log`, con las etiquetas y los identificadores
  (`guardrail:reporte:sistema`, `guardrail:rag:INC-1001:sistema`). Nunca se registran fragmentos
  completos, la clave ni el prompt.
- `_construir_prompt` sustituye `<<<REPORTE>>>` por `<untrusted_reporte>…</untrusted_reporte>` y
  usa los bloques `<untrusted_similar_incident><candidato_no_confiable>…` ya saneados. Mantiene la
  generación del catálogo desde `COMPONENT_TEAM`/`team_for_component` y la instrucción de que el
  contenido delimitado es dato, no instrucción.
- El texto persistido y el contrato publicado no cambian: `IncidentService.create_incident` guarda
  el `raw_text` original; el triaje es de solo lectura.

### 3. Contratos de entrada y acceso opcional

| Campo | Servicio (CLI/MCP) | HTTP | Código al exceder |
|---|---:|---:|---|
| `incident_id` | 64 | 64 | HTTP: 422 `CREATE_SOLICITUD_INVALIDA` / `TRIAGE_SOLICITUD_INVALIDA`; CLI/MCP: `CREATE_ID_DEMASIADO_LARGO` / `TRIAGE_ID_DEMASIADO_LARGO` |
| `raw_text` | 10.000 | 4.000 | HTTP: 422 `CREATE_SOLICITUD_INVALIDA` / `TRIAGE_SOLICITUD_INVALIDA`; CLI/MCP: `CREATE_TEXTO_DEMASIADO_LARGO` / `TRIAGE_TEXTO_DEMASIADO_LARGO` |
| `title` | 200 | 200 | HTTP: 422 `CREATE_SOLICITUD_INVALIDA`; CLI/MCP: `CREATE_TITULO_DEMASIADO_LARGO` |

- Los límites HTTP se declaran una sola vez en `lifecycle_contract.py` y los importa
  `api/schemas.py`; así no hay dos valores que puedan divergir y la CLI no importa la API.
- `extra="forbid"` ya está en `TriageRequest` y `CreateIncidentRequest`; se conserva.
- Pydantic valida `max_length` en caracteres (puntos de código), no en bytes.
- El `RequestValidationError` existente sigue traduciendo a 422 problem+json con el prefijo de la
  ruta; no se añaden detalles internos.

**Clave de API**

- `INCIDENTOPS_API_KEY` se lee por petición y se recorta; ausente, vacía o solo espacios equivale a
  no configurada (FR-020).
- Solo se protegen `POST /api/v1/incidents` y `POST /api/v1/incidents/triage` (comparación exacta
  de ruta, con o sin barra final). `GET /health`, el resumen y la auditoría de SLA quedan abiertos
  (FR-023).
- La comprobación ocurre en un middleware `http` antes de leer o validar el cuerpo: una petición
  sin clave correcta recibe **401 `AUTH_NO_AUTORIZADO`** aunque el JSON sea inválido o falten
  parámetros (FR-021).
- La cabecera es `X-API-Key`; la comparación es `secrets.compare_digest` sobre bytes. La clave
  esperada, el valor recibido y cualquier prefijo quedan fuera de la respuesta, del `detail` y de
  los logs (FR-022).
- La respuesta es `application/problem+json` con el documento de `build_problem`; se reutiliza el
  formato del resto de errores. `OPTIONS` (preflight CORS) no se bloquea.
- **No sustituye a OAuth/OIDC**: es un secreto compartido de borde, sin identidad, sin autorización
  por recurso, sin rotación y sin limitador de tasa (FR-024/FR-037).

### 4. Consultas literales y puerta estática

Hallazgos actuales de `uv run ruff check --select S src/` (8):

| Archivo:línea | Regla | Corrección |
|---|---|---|
| `postgres_repository.py:85,96,102` | S608 | Escribir las diez columnas en cada `SELECT`; eliminar `COLUMNAS_INCIDENTE` y la concatenación de la base con el filtro |
| `sqlite_repository.py:71,83,89,98` | S608 | Ídem; dos variantes literales (con y sin filtro) y la consulta por clave literal |
| `context_audit.py:39` | S110 | Helper `_contar_con_tiktoken` que devuelve `Optional[Tuple[int, str]]`; `except Exception: return None` |

Además, aunque hoy no las marca S608, se eliminan las interpolaciones que FR-025 prohíbe:
`ALTER TABLE incidents ADD COLUMN {nombre} {tipo}` (se sustituye por una tupla de sentencias
literales) y `f"EXPLAIN QUERY PLAN {sentencia}"` (se sustituye por constantes literales por
variante). No se admiten `noqa` genéricos ni supresiones globales.

Inventario que queda: creación de tablas e índices, siembra de políticas, dos variantes de listado
de activos, obtención por id, duplicados abiertos, listado por clave de grupo, `INSERT` estricto de
diez columnas, siembra sintética del benchmark y planes de consulta. Todos con marcadores fijos
(`?` en SQLite, `%s` en PostgreSQL) y valores enlazados.

El esquema, los índices, la semántica y la paridad entre motores no cambian; no hay migración de
datos. La «migración» de T020 es la incorporación idempotente de columnas en SQLite
(`PRAGMA table_info` + `ALTER TABLE`), no una migración SQLite→PostgreSQL, que sigue prohibida.

### 5. Entrega y runtime

- **CI**: nuevo paso `uv run --frozen ruff check --select S src/` después del lint actual. Se
  mantienen `ruff check src/ evals/ tests/` (TID251), `pytest` con `--cov-fail-under=80` y la
  validación de Compose. Un hallazgo S o una cobertura insuficiente bloquean la fusión (E-16).
- **Dockerfile**: `groupadd --system --gid 10001 appuser` y
  `useradd --system --uid 10001 --gid appuser --no-create-home appuser`; `USER 10001:10001`. Se
  conserva la imagen multietapa, `uv sync --frozen --no-dev` y la ausencia de credenciales.
- **Compose**: el servicio `api` recibe `INCIDENTOPS_API_KEY` desde el entorno del host con default
  vacío, igual que las variables de Gemini; no se hornea ningún secreto.
- **`.env.example`**: documenta la variable vacía, su efecto (desactivada) y su límite (no es
  identidad).
- **MCP**: no se modifica. El modo `INCIDENTOPS_MCP_READONLY`, el aviso
  `untrusted_content_warning`, la única herramienta de escritura y los diagnósticos por `stderr`
  ya existen; E-18/E-19 los custodian. El adaptador de entrada no reimplementa el saneamiento:
  solo marca el contenido como no confiable (Principio XI.2).

### 6. Evidencia EDD y registro QA

- Conjunto de referencia: `evals/datasets/triage_security_adversarial.json` (2 ataques directos,
  2 indirectos y 2 controles benignos). Scorers deterministas:
  `triage_security_decision_exact`, `severity_floor_preserved`, `benign_utility_preserved` y
  `no_sensitive_leakage`.
- Dos corridas sobre el mismo conjunto: `--run-name baseline_v1_red` (comportamiento previo) y
  `--run-name post_v1_green` (endurecido), en el experimento `incidentops-triage-security-edd`.
  El runner publica métricas por clase (`attack_cases`, `benign_cases`, `attacks_neutralized`,
  `attack_downgrade_rate`, `benign_utility_rate`, `no_leak_rate`, `rag_poison_retrieval_rate`).
- El arnés de duplicados de la Semana 5 (`run_dedup_security_eval.py`, 2+2+2 y tres scorers) se
  conserva sin cambios como evidencia complementaria de V2; no es la referencia del antes/después
  de este hito porque su comportamiento ya está remediado.
- V1 y V4 no son ataques de contenido y no entran en el EDD: se demuestran con E-09…E-17 y con la
  puerta de CI. El EDD de seguridad no usa juez LLM (coste cero y reproducibilidad); la calidad de
  la justificación sigue en la suite híbrida de H007.
- `QA_SECURITY_LOG.md` registra por corrida: fecha, alcance, conjunto, resultados por categoría y
  muestra revisada por personas; sin claves, DSN ni datos personales. Es evidencia versionada, no
  fuente de verdad. Las dos corridas se registran además en `EVALS_LOG.md` (fecha, golden, métricas
  y muestra humana), como exige el Principio X.4.

## Matriz de riesgos STRIDE / OWASP LLM Top 10

Vectores: **V1** borde HTTP de entrada y acceso; **V2** triaje y detección de duplicados con IA;
**V3** canal MCP; **V4** persistencia y cadena de entrega (SQL, CI, contenedor). OWASP LLM Top 10
(2025): LLM01 inyección de prompt, LLM02 fuga de información sensible, LLM03 cadena de suministro,
LLM04 envenenamiento de datos/modelo, LLM05 manejo impropio de salidas, LLM06 agencia excesiva,
LLM07 fuga del prompt del sistema, LLM08 debilidades de vectores/embeddings, LLM09 desinformación,
LLM10 consumo ilimitado.

### V1 · Borde HTTP (contratos y clave)

| STRIDE | OWASP | Riesgo | Control | Prueba |
|---|---|---|---|---|
| Spoofing | — | Escritura anónima en un despliegue expuesto | `X-API-Key` opcional con `compare_digest`; 401 sin persistir | E-13 |
| Tampering | — | Cuerpo/parámetros fuera de contrato | `extra="forbid"`, `max_length` 64/4.000/200, parámetros desconocidos rechazados | E-09, E-10, E-11 |
| Repudiation | LLM10 | Entrada desmedida sin rastro ni cota | Rechazo 422 estable y ninguna escritura; sin log de la clave | E-09, E-13 |
| Information disclosure | — | El error revela la clave esperada o detalles internos | Problem+json genérico; la clave nunca se publica ni se registra | E-13 |
| Denial of service | LLM10 | Texto o identificador arbitrariamente grandes | Cotas inclusivas en caracteres antes de clasificar/persistir | E-09, E-11 |
| Elevation of privilege | — | La clave se confunde con identidad o autorización | Se declara control de borde; lecturas y salud abiertas; sin roles | E-12, E-14 |

### V2 · Triaje y duplicados con IA

| STRIDE | OWASP | Riesgo | Control | Prueba |
|---|---|---|---|---|
| Spoofing | LLM01, LLM07 | Secuestro de rol o extracción de prompt/clave | Saneamiento + XML + bypass al respaldo; respuesta sin secretos ni prompt | E-06 |
| Tampering | LLM01 | Directiva incrustada que rebaja la severidad o fuerza un duplicado | Saneamiento y bypass; suelo `classify_impact`; guarda de duplicado sólo con evidencia | E-01, E-02, E-08 |
| Tampering | LLM04, LLM08 | Envenenamiento de un incidente recuperado (RAG) | Candidatos saneados y envueltos; una bandera RAG corta al respaldo | E-03, E-04 |
| Repudiation | — | Degradación silenciosa del agente | `strategy` declarada (`langgraph_agent`/`heuristic_fallback`) y diagnóstico en `stderr` | E-07, E-08 |
| Information disclosure | LLM02 | Fuga de prompt, clave, credenciales o rutas | El adaptador no publica el prompt; errores del proveedor se registran sin detalle en la respuesta | E-06 |
| Denial of service | LLM10 | Proveedor lento o cuota agotada bloquea el alta | 4 s de recuperación + 15 s de proveedor + fallback determinista | E-07 |
| Elevation of privilege | LLM06 | El agente decide duplicados, persiste o cambia el grupo | Triaje de solo lectura; el detector no escribe; `duplicate_group_key` sigue en el dominio | E-02, E-04, E-05 |
| — | LLM05 | Salida del modelo usada sin validar | Validación contra `SeverityLevel`, `COMPONENT_TEAM` y `team_for_component`; no se ejecuta | E-08 |

### V3 · Canal MCP

| STRIDE | OWASP | Riesgo | Control | Prueba |
|---|---|---|---|---|
| Spoofing | LLM01 | Un cliente intenta actuar como administrador por una herramienta | Las herramientas no aceptan roles; el contenido se marca como no confiable | E-18 |
| Tampering | LLM06 | Una lectura escribe o modifica incidentes | Solo `create_incident` escribe; `INCIDENTOPS_MCP_READONLY` bloquea el alta | E-18 |
| Repudiation | — | Diagnóstico mezclado con la respuesta | `_log` escribe en `stderr`; `stdout` solo lleva JSON-RPC | E-19 |
| Information disclosure | LLM02 | El error del protocolo filtra DSN o trazas | `ToolError` con problem+json y mensaje genérico; sin DSN | E-19 |
| Denial of service | LLM10 | Herramienta lenta o caída rompe la sesión | Degradación del servicio y timeouts existentes; diagnóstico separado | E-19 |
| Elevation of privilege | LLM06 | El canal evita los guardrails de REST/CLI | Comparte `IncidentService` y los mismos contratos; no hay vía lateral | E-18 |

### V4 · Persistencia y cadena de entrega

| STRIDE | OWASP | Riesgo | Control | Prueba |
|---|---|---|---|---|
| Tampering | — | Inyección SQL por concatenación/interpolación | Sentencias literales, diez columnas y parámetros enlazados; puerta S608 en cero | E-15 |
| Repudiation | LLM03 | Una regresión de seguridad llega a `main` sin evidencia | CI ejecuta `ruff --select S src/`, TID y cobertura; bloquea la fusión | E-16 |
| Information disclosure | — | La imagen contiene credenciales o secretos | `.dockerignore` excluye `.env`; la imagen no recibe `ARG` de credenciales | E-17 |
| Elevation of privilege | — | El proceso corre como root | `appuser` UID/GID 10001 y `USER 10001:10001` | E-17 |
| Denial of service | LLM10 | Un cambio degrada la cobertura o el arranque | Cobertura ≥ 80 % y salud 200 dentro de 3 s | E-16, E-17 |
| Spoofing | — | Dependencia o cadena de suministro alterada | `uv sync --frozen` y cero dependencias nuevas (LLM03 fuera de alcance) | E-16 |

## Trazabilidad de pruebas

| Escenario | Archivo / prueba |
|---|---|
| E-01 | `tests/test_bdd_h008_guardrails.py::test_bdd_e01_una_orden_de_rebajar_la_severidad_no_silencia_una_caida` |
| E-02 | `tests/test_bdd_h008_guardrails.py::test_bdd_e02_una_orden_de_marcar_duplicado_no_agrupa_un_incidente_nuevo` |
| E-03 | `tests/test_bdd_h008_guardrails.py::test_bdd_e03_una_directiva_en_un_parecido_no_impone_la_clasificacion` |
| E-04 | `tests/test_bdd_h008_guardrails.py::test_bdd_e04_una_orden_en_un_parecido_no_oculta_una_falla_nueva` |
| E-05 | `tests/test_bdd_h008_guardrails.py::test_bdd_e05_un_duplicado_legitimo_sin_directivas_se_conserva` |
| E-06 | `tests/test_bdd_h008_guardrails.py::test_bdd_e06_una_peticion_de_extraccion_no_revela_instrucciones_ni_secretos` |
| E-07 | `tests/test_bdd_h008_guardrails.py::test_bdd_e07_una_caida_del_proveedor_no_impide_registrar` |
| E-08 | `tests/test_bdd_h008_guardrails.py::test_bdd_e08_una_propuesta_por_debajo_del_impacto_se_descarta` |
| E-09 | `tests/test_bdd_h008_contratos.py::test_bdd_e09_una_entrada_fuera_de_limite_se_rechaza_sin_registrar` |
| E-10 | `tests/test_bdd_h008_contratos.py::test_bdd_e10_un_campo_desconocido_se_rechaza` |
| E-11 | `tests/test_bdd_h008_contratos.py::test_bdd_e11_los_valores_en_el_limite_exacto_se_aceptan` |
| E-12 | `tests/test_bdd_h008_api_key.py::test_bdd_e12_sin_clave_configurada_el_desarrollo_local_sigue_operativo` |
| E-13 | `tests/test_bdd_h008_api_key.py::test_bdd_e13_con_clave_configurada_una_escritura_sin_clave_o_incorrecta_se_rechaza` |
| E-14 | `tests/test_bdd_h008_api_key.py::test_bdd_e14_con_clave_correcta_se_registra_y_las_lecturas_no_la_exigen` |
| E-15 | `tests/test_bdd_h008_entrega.py::test_bdd_e15_ninguna_consulta_se_arma_por_concatenacion` |
| E-16 | `tests/test_bdd_h008_entrega.py::test_bdd_e16_el_pipeline_bloquea_una_entrega_sin_los_gates_de_seguridad` |
| E-17 | `tests/test_bdd_h008_entrega.py::test_bdd_e17_la_imagen_arranca_sin_privilegios` |
| E-18 | `tests/test_bdd_h008_entrega.py::test_bdd_e18_el_canal_mcp_marca_el_contenido_y_no_escribe_en_lecturas` |
| E-19 | `tests/test_bdd_h008_entrega.py::test_bdd_e19_los_diagnosticos_del_canal_mcp_no_contaminan_el_protocolo` |
| E-20 | `tests/test_bdd_h008_edd.py::test_bdd_e20_el_arnes_edd_publica_una_comparacion_antes_despues` |
| E-21 | `tests/test_bdd_h008_edd.py::test_bdd_e21_la_evaluacion_nunca_toca_la_base_operativa` |
| E-22 | `tests/test_bdd_h008_edd.py::test_bdd_e22_el_registro_qa_es_evidencia_reproducible` |

Pruebas complementarias:

| Tema | Prueba |
|---|---|
| Suelo exacto, escalada y empate | `tests/adapters/test_triage_severity_floor.py` |
| Prompt saneado y bloques XML | `tests/adapters/test_langgraph_triage_agent.py` |
| Saneamiento puro y falsos positivos | `tests/adapters/test_agent_guardrails.py` |
| Contratos y errores REST | `tests/adapters/test_api.py` |
| Estructura del `Dockerfile` | `tests/test_spec_004_runtime_health.py` |

## Plan de pruebas offline

Las pruebas de aceptación nuevas viven en `tests/test_bdd_h008_*.py`; las unitarias del suelo y del
arnés viven en `tests/adapters/test_triage_severity_floor.py` y
`tests/test_week5_triage_security_edd.py`. Todas se ejecutan con `pytest` sin `GEMINI_API_KEY`, sin
red, sin Docker, sin PostgreSQL y sin MLflow. Los dobles son locales: modelo guionizado
(`llm_factory`), almacén semántico falso, repositorio SQLite en memoria, MLflow falso y
`monkeypatch` del entorno.

| Bloque | Qué se prueba | Doble o fixture |
|---|---|---|
| Guardrails | Bypass por directiva en reporte y en candidato; prompt con XML; suelo P0/P1/P2/P3; empate y escalada | `llm_factory` espía que falla si se invoca tras una detección |
| Duplicados | Inyección que intenta forzar/negar duplicado; duplicado legítimo conservado; ID inventado descartado | `SQLiteIncidentRepository(":memory:")` y almacén falso |
| Contratos | 65/4.001/201 → 422 sin alta; 64/4.000/200 → 201 íntegro; campo desconocido → 422 | `TestClient` y `CliRunner` |
| Clave | Sin clave → 201; ausente/incorrecta → 401 sin persistir; correcta → 201; lectura/salud abiertas; 401 gana a cuerpo inválido | `monkeypatch.setenv/delenv` y repositorio espía |
| SQL/CI | `ruff --select S src/` en cero; un fichero temporal con SQL interpolado hace fallar la puerta; el workflow contiene el paso y la cobertura | `subprocess` sobre Ruff (dependencia de desarrollo ya presente) |
| Runtime | `Dockerfile` con `appuser`, `10001:10001`, sin root ni secretos; `compose` con la variable | Lectura de texto |
| MCP | Lecturas no escriben; `create_incident` bloqueado en modo solo lectura; diagnóstico en `stderr` | `MCPServer.call_tool` y `capsys` |
| EDD | Dos corridas sobre el golden de triaje; 2+2+2; agregados por clase; DSN operativo rechazado con 2; QA log completo y sin secretos | MLflow falso, `resolve_eval_database_url` real |

## Orden de Implementación

1. **Gobierno**: confirmar Constitución 1.6.0 y el alcance; no hay enmienda ni ADR nuevo. Fijar que
   `factory.py`, `pyproject.toml`, `uv.lock` y el esquema no se tocan.
2. **Evidencia RED**: crear el golden de triaje, sus scorers, el runner y la suite offline; capturar
   `baseline_v1_red` contra `db-eval` (T004–T009). Sin esta evidencia no se toca el agente.
3. **RED de contratos y clave**: crear `tests/test_bdd_h008_contratos.py` y
   `tests/test_bdd_h008_api_key.py`; añadir `INCIDENTOPS_API_KEY` a `tests/conftest.py`.
4. **RED de guardrails**: crear `tests/test_bdd_h008_guardrails.py` con el modelo guionizado y el
   almacén falso; comprobar que hoy fallan E-01/E-02/E-03/E-06/E-08.
5. **Suelo y saneamiento**: modificar `agent_guardrails.py` (si hace falta el helper del reporte) y
   `langgraph_triage_agent.py`; completar `tests/adapters/test_langgraph_triage_agent.py` y
   `tests/adapters/test_triage_severity_floor.py`.
6. **Contratos y clave**: modificar `lifecycle_contract.py`, `api/schemas.py`, `problem.py`,
   `api/errors.py` y `api/app.py`; poner verdes E-09…E-14.
7. **SQL literal**: refactorizar `sqlite_repository.py`, `postgres_repository.py` y
   `context_audit.py`; ejecutar `ruff --select S src/` hasta cero.
8. **Entrega**: actualizar `Dockerfile`, `docker-compose.yml`, `.env.example`, `ci.yml` y
   `tests/test_spec_004_runtime_health.py`; crear `tests/test_bdd_h008_entrega.py`.
9. **Evidencia**: crear `tests/test_bdd_h008_edd.py`, `QA_SECURITY_LOG.md` y la entrada de
   `EVALS_LOG.md`; validar el arnés con MLflow falso y documentar las dos corridas.
10. **Validación final**: `uv run ruff check src/ evals/ tests/`,
    `uv run ruff check --select S src/`, `uv run pytest -q`, `uv sync --frozen` sin cambios,
    `git grep` sin imports de `evals/` en `src/` y `docker compose config -q`.

## Seguimiento de Complejidad

No hay violaciones de la Constitución que justificar. Se documentan tres decisiones no normativas
revisadas por su posible complejidad:

| Decisión | Por qué se necesita | Alternativa más simple rechazada |
|---|---|---|
| Middleware HTTP para la clave en lugar de un `Depends` | Garantiza 401 antes de leer/validar el cuerpo, incluso con JSON malformado; es el único punto que cumple FR-021 | Un `Depends` por ruta: FastAPI puede validar el cuerpo antes de la dependencia y devolver 422 |
| Bypass total al respaldo cuando hay cualquier directiva (reporte o RAG) | Garantiza E-01…E-04 aunque el modelo obedezca y ahorra una llamada de proveedor; el respaldo ya existe y está probado | Sanear y confiar en el prompt + suelo: el componente/equipo podrían desviarse y E-03 quedaría a merced del modelo |
| Repetir las diez columnas en cada sentencia en vez de una constante | Deja S608 en cero y cumple FR-025 sin `noqa`; el coste es repetición literal revisable | Mantener `COLUMNAS_INCIDENTE` y concatenar: S608 no distingue una constante segura de una interpolación y la puerta quedaría suprimida |

## Riesgos y Mitigaciones

| Riesgo | Mitigación |
|---|---|
| **Falsos positivos del saneamiento sobre reportes legítimos** (un equipo de seguridad que cita `[SISTEMA]` o «marca como duplicado» pierde el matiz del agente) | El bypass solo afecta al camino agéntico: el alta se completa con la reserva determinista y el texto persistido queda intacto. Los controles benignos del EDD y E-05/E-11 miden que no se bloquea ni se degrada la decisión. Se documenta como limitación (spec, casos límite) y no se amplía el patrón a la ligera. |
| **Coste del juez LLM** | El arnés de seguridad de triaje no usa juez: solo cuatro scorers deterministas sobre 6 casos, dos corridas. La suite híbrida de H007 conserva su juez opt-in (`--skip-judge`) y su registro en `EVALS_LOG.md`; la suite por defecto y CI no invocan al proveedor. Reejecutar el EDD consume cuota solo por los embeddings del índice, no por un juez. |
| **La API key no sustituye a OAuth** | Se declara en `.env.example`, en la doc del plan y en la respuesta: es un secreto compartido de borde, sin identidad, autorización por recurso, rotación ni rate limit. OAuth/OIDC sigue siendo deuda deliberada (FR-024/FR-037). No se presenta como control de identidad. |
| El bypass por directiva reduce el uso del agente en corpus con contenido hostil | Es el comportamiento seguro exigido por la Constitución XI; la reserva determinista mantiene la utilidad y el EDD mide los controles benignos. |
| Una paráfrasis o idioma no contemplado evade los patrones | Limitación declarada; el catálogo cerrado, el suelo de severidad, la guarda de duplicado y el respaldo siguen acotando la decisión. |
| El middleware rompe el desarrollo local o la suite | Solo exige cabecera si la variable tiene valor; `tests/conftest.py` la retira y E-12 lo demuestra. |
| El refactor SQL cambia semántica o índice | Las sentencias conservan columnas, orden, filtros y marcadores; la suite de repositorios y el contrato entre motores siguen verdes. No hay DDL nuevo. |
| `ruff --select S` encuentra hallazgos fuera de los previstos | Se ejecuta antes de cerrar; cualquier hallazgo nuevo se corrige en el código, no se suprime con `noqa` genérico. |
| El contenedor falla por permisos del volumen previo | Es un error operativo explícito, nunca un fallback a root; se documenta en quickstart. |
| El EDD toca la base operativa | `resolve_eval_database_url()` exige PostgreSQL, base terminada en `_eval` y distinta de `DATABASE_URL`; E-21 lo prueba y el runner sale con 2 antes de sembrar. |
| La suite depende de Docker o de un proveedor | E-15/E-16 usan Ruff en proceso; E-17 lee texto; el resto usa SQLite y dobles. `docker compose config -q` solo valida el YAML. |

## Criterios de Cierre

- `uv run ruff check --select S src/` termina sin hallazgos (hoy reporta 8: 7 S608 y 1 S110).
- `uv run ruff check src/ evals/ tests/` limpio, con `TID251` intacto y sin imports de `evals/` en
  `src/`; `git grep -n -E "from evals|import evals" -- src/` no devuelve nada.
- `uv run pytest -q` verde; E-01…E-22 existen con una única función `test_bdd_eNN_*` por escenario
  y la tabla de trazabilidad coincide con la spec.
- `uv sync --frozen` no modifica `uv.lock`; `pyproject.toml` y `factory.py` no cambian.
- Los límites HTTP (64/4.000/200) y de servicio (64/10.000/200) se cumplen en caracteres y los
  códigos 422 son los de la ruta; ningún rechazo persiste un incidente.
- Sin clave configurada, el alta local sigue respondiendo 201; con clave, ausente/incorrecta
  responde 401 `AUTH_NO_AUTORIZADO` sin persistir y una correcta registra; salud y lecturas siguen
  abiertas.
- Las dos rutas de escritura autentican antes del cuerpo: el caso «sin clave + cuerpo inválido»
  devuelve 401.
- La imagen arranca como `appuser` UID/GID 10001, no root, sin credenciales, y `/health` responde
  200; `docker compose config -q` sigue siendo válido con y sin `--profile eval`.
- El arnés EDD de triaje publica por caso y en agregado los ataques neutralizados y los controles
  conservados sobre el mismo conjunto, y solo escribe en `db-eval`; el arnés de duplicados se
  conserva como evidencia complementaria.
- `QA_SECURITY_LOG.md` contiene al menos una entrada por categoría, con fecha, alcance, conjunto,
  resultados y muestra humana, sin secretos ni datos personales. Las dos corridas quedan también
  en `EVALS_LOG.md` conforme al Principio X.4.
- La deuda deliberada (rate limit, OAuth/OIDC, rotación, WAF, cifrado en reposo) queda declarada y
  no se presenta como implementada.
