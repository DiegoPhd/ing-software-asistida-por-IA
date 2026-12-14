# ROADMAP — IncidentOps

Hoja de ruta de producto y operaciones. Define **qué capacidad** entrega cada hito, no cómo se
implementa. El orden es intencional: cada hito habilita al siguiente.

---

## H001 · Triaje multi-interfaz

Clasificar y enrutar reportes de forma determinista y sin persistencia, con consumo inmediato
desde web y terminal.

- **Valor**: el reporte obtiene categoría y destino en el momento, sin depender de almacenamiento.
- **Listo cuando**: un mismo reporte produce la misma clasificación y enrutamiento en ambas interfaces.

## H002 · Resumen de incidentes activos — **Entregado (2026-11-22)**

Consultar los incidentes activos, los incumplimientos de SLA y el filtrado por componente desde
web y terminal.

- **Valor**: visibilidad operativa inmediata del estado del servicio.
- **Listo cuando**: ambas interfaces muestran el mismo resumen consistente para el mismo estado.
- **Entregado**: `GET /api/v1/incidents/summary` y `cli summary` comparten
  `IncidentService.get_active_incidents_summary` y el contrato
  `inbound/summary_contract.py`. El cálculo de SLA vive en
  `src/domain/sla_calculator.py`, la persistencia en
  `src/adapters/outbound/sqlite_repository.py` (una sola consulta e índice
  compuesto) y la composición en `src/adapters/outbound/factory.py`. Evidencia en
  [ADR-005](adr/005-resumen-activos-hexagonal.md).

### Deuda que habilitó H003 — **cerrada**

- `find_open_duplicates` entregaba solo candidatos activos del mismo componente; H003 añadió la
  similitud de texto y la ventana por severidad (P0 1 día, P1 2 días, P2 3 días, P3 4 días) en el
  dominio y resolvió `duplicate_group_key` con la clave del original más antiguo.
- Los días festivos locales siguen sin descontarse del cómputo hábil (ADR-002).

## H003 · Ciclo de vida, duplicados y SLA — **Entregado (2026-11-22)**

Registrar incidentes entrantes de forma persistente, alertar cuando ya existe otro equivalente
abierto y auditar su SLA en cualquier instante de referencia.

- **Valor**: trazabilidad del incidente, menos trabajo duplicado y SLA auditable a posteriori.
- **Listo cuando**: un incidente registrado conserva su historial, detecta duplicados abiertos y su
  estado de SLA puede reevaluarse en cualquier momento.
- **Entregado**: `POST /api/v1/incidents` y `cli create` comparten
  `IncidentService.create_incident` y `inbound/lifecycle_contract.py`; `GET
  /api/v1/incidents/{incident_id}/sla` y `cli sla` comparten
  `IncidentService.evaluate_incident_sla`. La equivalencia, la ventana por severidad y la ventana
  de cómputo viven en `src/domain/`; el reloj entra por `ClockPort`/`SystemClock` desde
  `factory.py`; la persistencia usa `INSERT` estricto, migración idempotente e
  `idx_incidents_dup_key`. Evidencia en [ADR-006](adr/006-ciclo-vida-duplicados-sla.md).

## H004 · Persistencia relacional dedicada y runtime en contenedores — **Entregado (2026-11-23)**

Preparar el servicio para ejecución reproducible en contenedores, con base de datos relacional
dedicada y verificación real de conectividad operativa.

- **Valor**: entorno reproducible y dependencia de datos explícita y verificable.
- **Listo cuando**: el servicio arranca en contenedor y confirma conectividad efectiva con su base
  de datos dedicada.
- **Entregado**: `GET /health` y `cli health` comparten `inbound/health_contract.py` y
  `IncidentService.check_health`; `src/adapters/outbound/postgres_repository.py` implementa el
  puerto completo con `psycopg`, DDL idempotente y `INSERT` estricto; `factory.py` selecciona
  SQLite o PostgreSQL por `DATABASE_URL` y distingue ausencia de vacío. El despliegue de referencia
  vive en `Dockerfile`, `docker-compose.yml`, `.dockerignore` y `.env.example`, y se verifica con
  `tools/verify_runtime.py --compose --resiliencia`. Evidencia en
  [ADR-004](adr/004-persistencia-postgresql-y-runtime-contenedores.md) y
  [ADR-008](adr/008-runtime-contenedores-docker-compose.md).
- **Deuda deliberada**: el bloqueo por componente sigue siendo de proceso; no hay migraciones
  versionadas ni pooler y los datos SQLite no se migran automáticamente.

## H005 · Recuperación semántica, duplicados asistidos y canal MCP — **Entregado (2026-11-30)**

Encontrar incidentes parecidos por significado, avisar de duplicados abiertos más allá de la
similitud léxica y operar los mismos casos de uso desde un cliente LLM.

- **Valor**: el alta reconoce paráfrasis y sinónimos sin dejar de funcionar cuando el proveedor
  externo falla, y el operador puede consultar antecedentes parecidos antes de registrar.
- **Listo cuando**: el alta produce un veredicto de duplicados con su estrategia auditada, la
  consulta de incidentes parecidos responde sobre el índice y una caída del proveedor degrada a la
  regla determinista sin impedir el registro.
- **Entregado**: `src/adapters/outbound/pgvector_semantic_store.py` implementa
  `IncidentSemanticSearchPort` sobre la tabla derivada `incident_embeddings`;
  `src/adapters/outbound/langgraph_duplicate_detector.py` aporta el grafo con verificación
  estructurada y `HeuristicDuplicateDetector` como reserva determinista de H003;
  `IncidentService.search_similar_incidents` publica la consulta de parecidos;
  `src/adapters/outbound/factory.py` compone índice y detector solo para PostgreSQL con
  `GEMINI_API_KEY`; `src/adapters/inbound/mcp_server.py` es el tercer adaptador de entrada, con seis
  herramientas sobre el mismo `IncidentService`. Los puertos `IncidentSemanticSearchPort` y
  `DuplicateDetectorPort` viven en `src/application/ports.py`. Evidencia en
  [ADR-010](adr/010-indice-semantico-pgvector.md) y en el registro de trazabilidad
  [`specs/005-semantic-incident-index/`](../specs/005-semantic-incident-index/README.md).
- **Deuda deliberada**: el índice es una proyección derivada y no se reconstruye ni migra de forma
  automática; la búsqueda semántica solo se publica por MCP (REST y CLI conservan sus contratos);
  si el rol de base no puede crear la extensión `vector`, hay que habilitarla a mano en el volumen;
  el corto circuito semántico puede declarar «no duplicado» aunque la regla estructural encontrara
  equivalentes y ambas señales no se reconcilian; el canal MCP no tiene ADR propio y ADR-010 solo lo
  trata como consumidor del índice.

## H006 — Triaje agéntico con respaldo determinista

Clasificar severidad, componente, equipo y clave de correlación con un agente inteligente que use el
historial de incidentes parecidos como referencia, conservando el motor determinista como respaldo
automático en REST, CLI y MCP.

- **Valor**: el sistema entiende reportes parafraseados y sigue respondiendo aunque falle el
  proveedor de IA.
- **Listo cuando**: un reporte parafraseado se clasifica correctamente por el agente, el historial
  enriquece la respuesta y, sin credenciales o ante un fallo del LLM, la misma operación responde
  con `strategy="heuristic_fallback"` en los tres canales.
- **Estado**: pendiente de entrega; el hito aún no se ha cerrado.

## H007 · Evaluación sistemática de agentes (Graders & Evals) — Entregado (2026-12-09)

Disponer de una suite reproducible que compare cuantitativamente los clasificadores deterministas
heredados frente a los agentes LangGraph en métricas exactas y calidad de justificación
(LLM-as-a-Judge) sobre una plataforma de evaluación autohospedada en contenedores.

- **Valor**: medir regresiones y comparar baseline vs. agente sin tocar la base operativa.
- **Listo cuando**: el perfil `eval` (`db-eval` + `mlflow`) está operativo, las suites de duplicados
  y triaje corren contra `db-eval`, los scorers deterministas y el juez publican métricas
  comparables, y `EVALS_LOG.md` registra la calibración humano-vs-juez.
- **Entregado**: ADR-012, la feature 007 y `EVALS_LOG.md`, con las suites de duplicados y triaje
  corriendo sobre `db-eval`.
- **Deuda deliberada**: backend SQLite de MLflow sin alta disponibilidad; juez con el mismo modelo
  que el agente; sin observabilidad en vivo.

## H008 · Endurecimiento de seguridad en adaptadores y quality gates — En curso

Defender las fronteras de confianza del sistema con controles ejecutables y deterministas: que el
contenido externo —reportes y fragmentos recuperados— se trate siempre como dato y nunca como
instrucción, que las consultas dinámicas dejen de construirse por concatenación, que las entradas
tengan límites explícitos y que la cadena de entrega verifique el endurecimiento en cada PR.

- **Valor**: el sistema sigue prestando el mismo servicio cuando el proveedor de IA falla o recibe
  texto manipulado, y la seguridad deja de depender de la disciplina del prompt o de la revisión
  manual.
- **Listo cuando**: los guardrails deterministas neutralizan directivas incrustadas en el reporte y
  en los candidatos del índice sin bloquear el alta, el veredicto de duplicado solo se declara
  positivo con evidencia anclada, las consultas SQL dinámicas quedan parametrizadas y auditadas
  (`S608`), los contratos rechazan entradas fuera de límite, la API puede exigir API key cuando se
  configure, el contenedor corre como usuario no-root `appuser` y el pipeline ejecuta `ruff --select
  S`/`bandit` junto con el resto de gates.
- **Deuda deliberada**: los guardrails son heurísticas deterministas y no resuelven la inyección de
  prompts de forma general; no hay rate limiting, rotación de claves, TLS propio ni redacción de
  datos personales antes de enviarlos al proveedor; la autenticación por API key es opcional y no
  sustituye a un gateway de identidad.
- **Evidencia**: [ADR-007](adr/007-estrategia-seguridad-y-guardrails-en-adaptadores.md).

Nota de trazabilidad: este hito corresponde al «Hito 007» del taller de la Semana 5; en este
repositorio el número 007 ya está ocupado por la evaluación de agentes.

---

## Criterios del roadmap

- Cada hito se cierra con su ADR en `docs/adr/` cuando implique una decisión arquitectónica.
- Rutas, contratos de interfaz, librerías y topología de despliegue se definen dentro de cada hito,
  no en este documento.
- Sin fechas ni estimaciones comprometidas: el orden refleja dependencias.
