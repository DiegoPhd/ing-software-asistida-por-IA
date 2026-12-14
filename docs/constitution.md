# Constitución de IncidentOps

- **Estado**: Vigente
- **Ámbito**: todo el repositorio `IncidentOps` (dominio, aplicación, adaptadores,
  documentación y pruebas)
- **Precedencia**: Constitución → ADR → código. `AGENTS.md` es guía operativa,
  `ROADMAP.md` define capacidades y `CONTEXT_LOG.md` es bitácora; ninguno puede
  contradecir esta Constitución.

## Principios Fundamentales

### I. Núcleo determinista único

`src/domain/` es la única definición de entidades, objetos de valor y reglas de
negocio de IncidentOps, y se organiza en tres módulos canónicos:

- `models.py`: `Incident`, `SLARule`, `SLAEvaluation`, `SeverityLevel`,
  `IncidentStatus` y `Team`.
- `triage_rules.py`: clasificación por impacto, catálogo de componentes/equipos y
  detección de duplicados.
- `sla_calculator.py`: política y cálculo de SLA.

Ninguna otra capa DEBE redeclarar esos tipos ni sus reglas. DTOs de transporte,
esquemas Pydantic, filas SQL y modelos de CLI se mapean explícitamente en el borde
y SÓLO PUEDEN contener lo necesario para el transporte.

La clasificación por impacto DEBE seguir residiendo en `src/domain/triage_rules.py`.
`classify_impact` es, a la vez, el baseline del triaje y el mecanismo de respaldo
obligatorio: ninguna capacidad, incluido el triaje asistido por IA (Principio VIII),
PUEDE retirarlo, reemplazarlo ni reimplementar su precedencia, su valor por defecto
o el orden de comprobación de componentes fuera del dominio. El dominio sigue siendo
la autoridad del catálogo cerrado y de la resolución de equipo.

Mientras dure la migración, `src/models.py`, `legacy/triage_rules.py` y
`src/sla_calculator.py` son legado transitorio: NO DEBEN recibir reglas nuevas ni
convertirse en fuente de verdad alternativa. Cada reto migra su capacidad a
`src/domain/` y retira el punto de entrada anterior en el mismo PR.

**Razón**: una sola definición elimina la divergencia histórica entre
`models.py` y `sla_calculator.py` y garantiza que REST, CLI, MCP y persistencia
evalúen exactamente las mismas reglas. Conservar `classify_impact` como baseline
asegura que toda mejora de recall siga siendo opcional y reversible.

### II. Dominio puro y auditable

`src/domain/` NO DEBE importar nada fuera de la biblioteca estándar de Python ni
módulos de `src` ajenos a `src.domain`. En particular, están prohibidos `sqlite3`,
`psycopg`, `psycopg2`, `json`, `argparse`, `os.environ`, `fastapi`, `typer`,
`pydantic`, ORMs, `print`, logging, red, sistema de archivos, `datetime.now()` y
`random`.

La prohibición es explícita y no admite excepciones para IA:

- NO DEBE importarse ningún SDK de LLM, cliente de proveedor, `langgraph`,
  `langchain`, `langchain-google-genai` ni ninguna abstracción equivalente.
- NO DEBE importarse el SDK de MCP ni ningún servidor o cliente de protocolo.
- NO DEBE realizarse E/S de red de ningún tipo, ni directa ni a través de una
  dependencia transitiva.
- NO DEBE leerse el entorno (`os.environ`, `os.getenv`, ficheros `.env`) ni
  detectarse la presencia de claves como `GEMINI_API_KEY`.
- NO DEBE abrirse una conexión a PostgreSQL, a un índice vectorial o a cualquier
  servicio externo.

El tiempo de referencia DEBE entrar como argumento explícito o mediante
`ClockPort`. El dominio NO DEBE mantener estado global mutable ni producir efectos
observables fuera de su valor de retorno. Misma entrada, mismo historial y mismo
`reference_time` DEBEN producir la misma salida, byte a byte en los valores
devueltos.

**Razón**: sin reloj, entorno ni E/S implícitos, las reglas son reproducibles y
verificables con pruebas unitarias sin infraestructura. Un clasificador con red,
cuota y salida variable no puede vivir en el núcleo sin destruir esa propiedad.

### III. Arquitectura Hexagonal estricta

La dependencia es unidireccional y no negociable:
`src/adapters/ → src/application/ → src/domain/`.

| Ruta | Responsabilidad |
|------|-----------------|
| `src/domain/` | Entidades, valores y reglas puras |
| `src/application/` | Casos de uso, puertos y transacciones |
| `src/adapters/inbound/` | REST (FastAPI), CLI (Typer) y futuro MCP |
| `src/adapters/outbound/` | Persistencia, fuentes de datos y clasificadores con IA; intercambiables |
| `src/adapters/outbound/factory.py` | Único punto que construye clases concretas y selecciona el repositorio por `DATABASE_URL` |

Reglas obligatorias:

- `src/application/` NO DEBE importar frameworks web, `sqlite3`, `psycopg`,
  `psycopg2`, SQL ni módulos de `src.adapters`.
- `src/adapters/` NO DEBE importar otro adaptador concreto para reutilizar lógica;
  comparte casos de uso, no implementaciones.
- MCP, cuando exista, DEBE ser un adaptador de entrada sobre los mismos casos de
  uso. NO PUEDE duplicar reglas ni obligar a modificar el dominio; si requiere una
  capacidad nueva, se añade un caso de uso.
- El dominio NO DEBE conocer la existencia de ningún adaptador.
- Todo clasificador con IA DEBE vivir en `src/adapters/outbound/`; la aplicación
  sólo conoce su puerto (Principio VIII).

**Razón**: es la decisión de ADR-003, enmendada por ADR-009 en el contrato de
interfaces (FastAPI y Typer desde H001) y completada por ADR-004 (persistencia
dual sin ORM), ADR-008 (runtime en contenedores) y ADR-011 (triaje agéntico detrás
de un puerto). Fijar la frontera permite añadir MCP, PostgreSQL, contenedores o
modelos de lenguaje sin reescribir reglas.

### IV. Puertos explícitos y composición única

`src/application/ports.py` DEBE declarar los puertos secundarios con
`typing.Protocol`, sin herencia obligatoria ni dependencias externas. Los puertos
vigentes son `IncidentRepositoryPort`, `ClockPort`, `IncidentSemanticSearchPort` y
`TriageClassifierPort`; `SlaPolicyPort` se incorporará cuando un caso de uso lo
requiera, con implementación y prueba reales.

`TriageClassifierPort` recibe el identificador y el texto crudo del reporte y
devuelve un resultado de triaje con la estrategia aplicada. Su firma NO DEBE
mencionar LangGraph, Gemini, Pydantic ni tipos de transporte. `IncidentService`
depende del puerto y NUNCA de una implementación concreta, igual que ya ocurre con
la persistencia, el reloj y la búsqueda semántica; la aplicación NO DEBE elegir si
usa IA, ni consultar el entorno para decidirlo.

`src/application/services.py` DEBE contener `IncidentService` y los casos de uso
vigentes en cada hito. En H003: triaje individual, resumen de activos, alta
persistente y auditoría de SLA. El triaje por lote queda en el ROADMAP y DEBE
añadirse como caso de uso cuando su hito lo requiera. El servicio SÓLO PUEDE
secuenciar, transaccionar y traducir entre puertos; NO DEBE contener reglas de
negocio, SQL ni detalles de transporte.

Los adaptadores de salida DEBEN ser intercambiables mediante `DATABASE_URL` sin
tocar dominio ni casos de uso. SQLite es el valor por defecto; PostgreSQL es un
motor aprobado por ADR-004 para H004. `src/adapters/outbound/factory.py` es el único
lugar que interpreta el DSN (`sqlite:///:memory:`, `sqlite:///ruta` o
`postgresql://`), instancia la clase concreta y la inyecta; ningún adaptador DEBE
autoconstruir sus dependencias de persistencia. Todo el SQL, DDL, siembra de
políticas y mapeo fila → entidad vive exclusivamente en
`src/adapters/outbound/`.

La misma composición DEBE decidir qué implementación de `TriageClassifierPort` se
inyecta: el agente con IA siempre que exista clave del proveedor, con independencia
del motor de almacenamiento; el índice semántico es un soporte opcional que sólo
habilita la recuperación de contexto y no condiciona la inyección. En cualquier otro
caso se inyecta el clasificador determinista del dominio. La construcción del
clasificador NO DEBE abrir conexiones, ejecutar DDL ni leer la clave en el dominio.

**Razón**: `typing.Protocol` mantiene el acoplamiento estructural y permite dobles
en memoria; una raíz de composición única hace que cambiar de motor, de modelo o de
proveedor sea un cambio localizado y auditable.

### V. Stack gobernado y dependencias justificadas

- Python >= 3.10 gestionado con `uv`; `[tool.uv] package = false` e imports
  absolutos (`from src...`) resueltos desde la raíz del repositorio.
- REST: FastAPI + Pydantic v2. CLI: Typer. Servidor: Uvicorn.
- Persistencia: `sqlite3` de la biblioteca estándar como motor por defecto y
  `psycopg[binary]` para PostgreSQL, ambos sin ORM, conforme a ADR-001
  (parcialmente reemplazado por ADR-004). La selección se resuelve exclusivamente
  por `DATABASE_URL`; cualquier motor adicional DEBE tener un ADR aprobado antes
  de introducir su dependencia.
- Clasificación con IA: `langgraph` y `langchain-google-genai`, aprobados por
  ADR-010 y ADR-011 y confinados a `src/adapters/outbound/`. NO DEBEN importarse
  desde `src/domain/` ni desde `src/application/`, y su importación DEBE ser
  perezosa para que la ausencia del proveedor no impida importar el módulo.
- Runtime: topología de referencia multi-contenedor con Docker Compose (`api` y
  `db: postgres:16-alpine`), conforme a ADR-008. La imagen de la API no contiene
  credenciales ni estado persistente; la base usa un volumen nombrado y un
  healthcheck real.
- La biblioteca estándar es la opción por defecto. Una dependencia nueva DEBE
  justificarse en el PR indicando qué problema resuelve y por qué no basta la
  estándar.
- Las versiones de Python y de las dependencias se fijan en `pyproject.toml` y
  `uv.lock`; no se instalan paquetes fuera de `uv`.

**Razón**: un stack pequeño y explícito mantiene el repositorio reproducible y
evita que el framework, el ORM o el proveedor de modelos se conviertan en el centro
del sistema.

### VI. Fronteras verificadas estáticamente con Ruff

La verificación estática de fronteras es obligatoria y ejecutable:

```bash
uv run ruff check src/
```

El comando DEBE terminar sin errores antes de integrar. La configuración vive en
`pyproject.toml` (`[tool.ruff]` y `[tool.ruff.lint]`) y DEBE incluir reglas que
detecten, como mínimo:

1. Importaciones prohibidas en `src/domain/` (frameworks, persistencia, CLI,
   `pydantic`, `os.environ`, SDK de LLM, `langgraph`, `langchain` y MCP).
2. Importaciones de `src.adapters` dentro de `src/application/`.
3. Importaciones de `src.adapters.outbound` o `src.adapters.inbound` concretos
   entre adaptadores cuando exista un puerto o caso de uso equivalente.
4. Importaciones de SDK de LLM, `langgraph`, `langchain` o MCP fuera de
   `src/adapters/outbound/`.

Desactivar una regla de frontera exige justificación en el PR y, si cambia la
topología, un ADR. La revisión manual sigue siendo obligatoria: Ruff complementa,
no sustituye, la regla de dependencia.

**Razón**: `typing.Protocol` no impone nada en tiempo de ejecución; sin una
verificación automática, la frontera hexagonal depende sólo de disciplina.

### VII. BDD obligatorio y pruebas ejecutables

Cada capacidad DEBE especificarse en español con escenarios `Given / When / Then`
y automatizarse con `pytest`. La verificación obligatoria es:

```bash
uv run pytest -v
```

Reglas:

- Las pruebas de aceptación atraviesan el adaptador de entrada o el caso de uso
  con dobles en memoria de los puertos.
- Las reglas de dominio tienen pruebas unitarias table-driven que cubren los
  límites exactos de las tablas de SLA y triaje.
- El tiempo es fijo e inyectado; NO se permite `sleep`, red, base de datos real ni
  `datetime.now()` en pruebas de dominio.
- Toda capacidad nueva o modificada DEBE traer sus escenarios; una capacidad sin
  pruebas ejecutadas y en verde NO se considera terminada.
- Los escenarios BDD son el contrato de aceptación: si el código y el escenario
  discrepan, se corrige el código o se enmienda el escenario con justificación,
  nunca se silencia la prueba.
- Las pruebas de cualquier clasificador con IA son 100 % offline: usan dobles de
  prueba del puerto y del proveedor, y NO DEBEN invocar la red, a Gemini ni a
  PostgreSQL. Esta regla aplica a pruebas unitarias, de aceptación y de contrato.

**Razón**: el comportamiento operativo de IncidentOps (clasificación, SLA,
duplicados) es exactamente lo que se degrada en silencio; los escenarios
ejecutables son la única evidencia de que las interfaces comparten semántica. Un
proveedor externo en la suite haría que el resultado dependiera de la clave, la
cuota y la red.

### VIII. Triaje asistido por IA con respaldo determinista

El triaje PUEDE apoyarse en un clasificador con IA, pero esa capacidad es siempre
opcional, está confinada a un adaptador de salida y NUNCA es requisito de
disponibilidad. Reglas no negociables:

1. **Pureza del dominio**: `src/domain/` permanece 100 % puro y determinista y
   conserva `classify_impact` como baseline y mecanismo de fallback (Principios I
   y II). El dominio NO DEBE importar SDK de LLM, LangGraph, LangChain, MCP, ni
   realizar red o lectura de entorno.
2. **Puerto único**: todo clasificador con IA reside en `src/adapters/outbound/` e
   implementa `TriageClassifierPort`. La aplicación sólo conoce el puerto y no
   elige la implementación ni consulta el entorno (Principio IV).
3. **Respaldo garantizado**: si falta `GEMINI_API_KEY`, el proveedor falla o agota
   el tiempo, o el grafo devuelve un literal inválido, la operación DEBE responder
   con `strategy="heuristic_fallback"` y un resultado de triaje válido, producido
   por el baseline determinista del dominio. El error NUNCA se propaga como fallo
   del caso de uso.
4. **Validación de la propuesta**: la salida del modelo se trata como propuesta y
   DEBE validarse contra el catálogo cerrado del dominio; un componente
   desconocido, una severidad fuera del enum, un equipo incoherente con el
   componente o una respuesta incompleta se descartan y activan el respaldo.
5. **Auditoría de la estrategia**: la respuesta del caso de uso DEBE declarar qué
   camino produjo la clasificación. Una degradación silenciosa está prohibida.
6. **Alcance**: el clasificador de triaje NO DEBE decidir `duplicate_group_key`,
   escribir en el índice semántico ni ejecutar E/S dentro del cerrojo de alta. La
   clasificación ocurre antes del cerrojo y su resultado sólo es una entrada de la
   operación: la única escritura en `incidents` sigue siendo el `INSERT` estricto y
   la estrategia y el contexto histórico sólo se publican en la respuesta, nunca se
   persisten como datos del incidente.

**Razón**: ADR-011 relaja la restricción derivada de §I y §II —triaje
exclusivamente determinista— sin tocar la pureza del núcleo. El proveedor mejora
el recall, pero la disponibilidad y la reproducibilidad siguen descansando en las
reglas del dominio.

### IX. Evaluación de agentes fuera del núcleo

El código que mide a los agentes —datasets dorados, scorers, jueces, informes—
NO PERTENECE a la arquitectura hexagonal: reside en `evals/`, fuera de `src/`, y
es un consumidor de los adaptadores existentes. Reglas no negociables:

1. **Frontera de dependencia**: la arista es `evals/ → src/`, nunca al revés.
   Ninguna capa de `src/` (`domain`, `application`, `adapters/inbound` y
   `adapters/outbound`) DEBE importar `evals/`; los adaptadores de salida NO
   incorporan lógica de evaluación. `evals/` no es un puerto, ni un caso de uso,
   ni una fuente de verdad del negocio.
2. **Prohibición estática**: `mlflow` está prohibido por Ruff `TID251` en
   `src/domain/`, `src/application/` y `src/adapters/inbound/` (Principio VI).
   Una suite nueva NO DEBE relajar esa regla ni introducir un import equivalente
   fuera de `evals/`.
3. **Composición, no reimplementación**: el arnés DEBE componer las clases ya
   existentes (casos de uso, repositorios, agentes y clasificadores) y NO DEBE
   reimplementar reglas de dominio, de duplicados, de SLA ni de triaje. El golden,
   las rúbricas y los umbrales son evidencia de evaluación, no una segunda
   definición.
4. **Aislamiento del almacenamiento**: toda corrida usa contenedores dedicados
   bajo `profiles: ["eval"]` —`db-eval` (:5433) y `mlflow` (:5000)— y NUNCA
   escribe en la base operativa `db`. El DSN de evaluación DEBE validarse como
   PostgreSQL, con base terminada en `_eval` y distinta de `DATABASE_URL`.
5. **Perfil por defecto intacto**: el arranque por defecto sigue levantando sólo
   el producto; la evaluación no añade servicios obligatorios ni altera la
   topología del runtime (Principio V, ADR-008 y ADR-012).

**Razón**: medir un agente exige su propio ciclo de vida, dependencias, almacén y
credenciales, que no deben convivir con el núcleo determinista (Principios I y
II). Mantener el arnés en `evals/` permite cambiar de plataforma de evaluación sin
tocar el producto; revertir esa frontera haría que el código medido dependiera de
cómo se mide.

### X. Evaluación híbrida y calibración

Toda evaluación de agentes DEBE combinar señal determinista y juicio de modelo, y
ninguna de las dos se acepta sin calibración:

1. **Scorers deterministas primero**: cada suite DEBE puntuar los contratos
   estructurados (veredicto, estrategia, severidad, componente e identificadores)
   con scorers deterministas y reproducibles, sin red ni modelo. Esa señal es la
   única que puede bloquear una regresión por sí sola.
2. **Juez parametrizado**: la calidad de la justificación se mide con un
   LLM-as-a-Judge configurado por `GEMINI_JUDGE_MODEL` y construido con
   `generate_rationale_first=True` y una rúbrica explícita anclada en la
   evidencia. El juez es un componente del arnés, NO una regla de dominio, y su
   veredicto NUNCA sustituye a un scorer determinista.
3. **Pruebas 100 % offline**: las pruebas unitarias del arnés viven en `tests/` y
   NO DEBEN invocar Gemini, Docker ni un servidor MLflow; usan dobles de prueba y
   fixtures. `uv run pytest` DEBE pasar sin clave, sin red y sin contenedores
   (Principio VII).
4. **Auditoría humana periódica**: la señal del juez DEBE contrastarse con una
   muestra revisada por personas. Cada corrida registra su evidencia en
   `EVALS_LOG.md` —fecha, modelo del juez, golden, métricas y muestra revisada—;
   el acuerdo simple se complementa con Kappa de Cohen cuando casi todos los
   veredictos son `"yes"`, porque un acuerdo alto sobre una clase dominante no
   demuestra discriminación.

**Razón**: el juez comparte familia con el agente y tiende a la indulgencia y a la
auto-preferencia, mientras que un golden pequeño con veredictos casi unánimes
infla el acuerdo simple. La combinación de scorers exactos, juez con rúbrica y
calibración humana es lo que distingue una mejora real de una coincidencia
(ADR-012).

### XI. Seguridad y fronteras de confianza

Todo contenido externo es no confiable y el producto DEBE degradarse de forma
segura antes que fallar. Reglas no negociables:

1. **Dato, nunca instrucción**: todo texto que proviene de un canal no confiable
   —`raw_text`, resultados de búsqueda semántica y contenido devuelto por
   herramientas MCP— se trata como DATO. Ninguna instrucción contenida en ese texto
   PUEDE alterar el prompt del sistema, el catálogo cerrado de componentes y
   equipos, la política de SLA, la severidad ni la decisión de duplicado.
2. **Sanitización en el borde**: la sanitización, el escapado y el envoltorio XML
   del contenido no confiable ocurren en los adaptadores de salida, en
   `src/adapters/outbound/agent_guardrails.py`. El dominio permanece puro
   (Principio II) y los adaptadores de entrada NO DEBEN reimplementar esa política.
3. **Suelo determinista de severidad**: la severidad calculada por
   `src/domain/triage_rules.py` es un suelo. Ningún agente, modelo o proveedor
   PUEDE degradarla por debajo del impacto calculado; la divergencia SÓLO PUEDE
   escalar. Una propuesta inferior al suelo se descarta y se responde con
   `classify_impact` (Principio VIII).
4. **Degradación segura**: ante cualquier fallo del proveedor, timeout, cuota
   agotada, propuesta inválida o inyección detectada, la operación responde con el
   clasificador determinista y `strategy="heuristic_fallback"`. La operación NUNCA
   falla por causa del proveedor ni del contenido no confiable.
5. **Contratos acotados**: los contratos de entrada acotan la longitud de todo
   campo de texto y rechazan campos desconocidos (`extra="forbid"`). Un contrato
   nuevo sin cota de longitud o sin rechazo de campos desconocidos NO se integra.
6. **Runtime sin privilegios**: la imagen de la API corre con usuario sin
   privilegios (UID/GID 10001) y NO contiene credenciales; los secretos se inyectan
   en tiempo de ejecución desde el entorno (Principio V, ADR-008).
7. **Puertas de seguridad en CI**: el pipeline ejecuta el análisis estático de
   seguridad (`ruff check --select S src/`) y la suite con cobertura mínima del
   80 % en `src/domain/` y `src/application/`. Un hallazgo o una cobertura por
   debajo del umbral bloquea la fusión.

**Razón**: el agente, el índice semántico y el servidor MCP amplían la superficie
de ataque con contenido que controla un tercero. Tratar ese contenido como
instrucción permitiría manipular la severidad, el equipo o la decisión de
duplicado; sin un suelo determinista, el modelo podría silenciar un P0 y publicar
una degradación silenciosa. Sanitizar en el borde mantiene el núcleo auditable
(Principio II), la degradación segura preserva la disponibilidad bajo abuso y la
combinación cubre las amenazas de OWASP LLM Top 10 (LLM01, LLM06 y LLM07) y de
STRIDE propias de esta arquitectura.

## Restricciones Adicionales

### Invariantes de SLA

| Severidad | Minutos permitidos | Ventana | Escalamiento (75 %) |
|-----------|-------------------:|---------|--------------------:|
| P0        | 60                 | 24x7    | 45                  |
| P1        | 240                | 24x7    | 180                 |
| P2        | 480                | L-V 08:00-18:00 | 360        |
| P3        | 1440               | L-V 08:00-18:00 | 1080       |

- P2 y P3 SÓLO acumulan minutos dentro de la ventana hábil de lunes a viernes,
  08:00-18:00. Sábados, domingos y horas fuera de ventana no acumulan.
- Los días festivos no se contabilizan todavía: es deuda explícita (`TODO`) y
  exige un ADR y un puerto de calendario antes de implementarse.
- `elapsed_minutes` se trunca a minutos enteros.
- Incumplimiento estricto: `elapsed_minutes > allowed_minutes`; en el límite
  exacto no hay incumplimiento.
- Escalamiento: `status` activo, sin incumplimiento y
  `elapsed_minutes >= int(allowed_minutes * 0.75)`.
- `end_time = resolved_at or reference_time`. Si `reference_time < created_at`, es
  un error de dominio.
- Las fechas son naive consistentes; NO se mezclan `datetime` aware y naive.

### Estados del incidente

Estados canónicos: `OPEN`, `IN_PROGRESS`, `RESOLVED`, `CLOSED`.

- Activos: `OPEN`, `IN_PROGRESS`; son los únicos que aparecen en el resumen de
  activos.
- Terminales: `RESOLVED`, `CLOSED`; detienen el reloj de SLA y no escalan.
- `RESOLVED` y `CLOSED` exigen `resolved_at`.
- `INVESTIGATING` queda fuera del modelo; `IN_PROGRESS` es el único estado de
  trabajo en curso.

### Triaje, lote y duplicados

El triaje se basa en impacto real, nunca en palabras emocionales como "urgente" o
"hoy". La precedencia es P0 → P1 → P2 → P3; si ninguna regla aplica, el valor por
defecto es P2.

| Severidad | Criterio de impacto |
|-----------|---------------------|
| P0 | Indisponibilidad total/global/multi-tenant, pagos caídos, fuga de datos entre organizaciones |
| P1 | Saturación o timeouts de conexiones/pool, degradación severa del servicio |
| P2 | Lentitud medible, cuenta bloqueada, degradación acotada |
| P3 | Cosmética, staging, sin impacto operativo |

- El lote se procesa en orden ascendente de `created_at`; ante empate, por
  `incident_id` ascendente. El primero es el original.
- Duplicados: similitud `SequenceMatcher` sobre texto en minúsculas >= 0.75 dentro
  de la ventana de la severidad (P0 1 día, P1 2 días, P2 3 días, P3 4 días). Sólo
  cuentan candidatos con `0 <= created_at - prev_created_at <= ventana`.
- `duplicate_group_key` es el `incident_id` del original más antiguo, nunca el de
  otro duplicado; si el candidato ya es duplicado, se hereda su clave.
- La tabla exhaustiva de palabras y componentes es responsabilidad exclusiva de
  `src/domain/` y cambiarla exige pruebas de aceptación.
- El triaje asistido por IA SÓLO PUEDE refinar severidad y componente dentro del
  catálogo cerrado; su propuesta se valida en el adaptador y, ante cualquier
  descarte, se responde con `classify_impact` y `strategy="heuristic_fallback"`.

### Triaje asistido por IA y respaldo determinista

- `TriageClassifierPort` es el único contrato que la aplicación conoce; el agente
  con IA (`src/adapters/outbound/`) y el clasificador determinista lo satisfacen
  de forma estructural.
- La raíz de composición inyecta el agente siempre que disponga de
  `GEMINI_API_KEY`, con independencia del motor de almacenamiento, y el índice
  semántico es un soporte opcional que sólo habilita la recuperación de contexto;
  en cualquier otro escenario inyecta el clasificador determinista sin abrir
  conexiones ni ejecutar DDL.
- La ausencia de `GEMINI_API_KEY` es un estado válido y no un error de arranque.
- El contenido no confiable —`raw_text`, resultados del índice semántico y salida de
  herramientas MCP— se envuelve como DATO delimitado en
  `src/adapters/outbound/agent_guardrails.py`; la inyección detectada activa el
  respaldo determinista y nunca se propaga como instrucción (Principio XI).
- Un fallo del proveedor, un timeout, un error de red, una cuota agotada o una
  salida inválida se degradan a `strategy="heuristic_fallback"` con resultado
  válido; jamás a un error visible para el canal.
- La estrategia aplicada (`heuristic_fallback` o la del camino asistido) DEBE
  formar parte de la respuesta auditable y los diagnósticos van a `stderr`, nunca
  a `stdout`.
- Una operación publicada (REST, CLI o MCP) informa únicamente
  `strategy="langgraph_agent"` o `strategy="heuristic_fallback"`; el valor heredado
  `"heuristic"` es interno del dominio y NO PUEDE publicarse, ni como clasificación
  asistida ni para ocultar una degradación. Los contratos de transporte rechazan
  cualquier otro literal.
- Ninguna prueba unitaria, de aceptación o de contrato del clasificador con IA
  llama a la red, a Gemini ni a PostgreSQL; se usan dobles de prueba del puerto y
  del proveedor.
- Las políticas de redacción y retención de datos enviados al proveedor no están
  definidas y son deuda explícita: operar con datos reales exige un ADR previo.

### Catálogo cerrado de equipos

| Componente | Equipo |
|------------|--------|
| `payments-gateway` | `Backend-Core` |
| `auth-identity` | `Security-IAM` |
| `database-cluster` | `Data-DBA` |
| `infra-certificates` | `Platform-SRE` |
| `security-audit` | `Security-IAM` |
| `reporting-api` | `otros` |

`otros` es el único valor de reserva; no es un equipo con guardia ni una vía para
evadir el catálogo. Añadir o retirar un equipo exige ADR y pruebas de aceptación.

### Contrato de persistencia entre motores

- Ambos motores DEBEN implementar el mismo `IncidentRepositoryPort` y compartir
  la semántica de errores y de escritura; ningún adaptador DEBE calcular SLA,
  similitud, claves de duplicado ni ordenar resultados.
- `created_at` y `resolved_at` se persisten como texto ISO 8601 naive normalizado
  a microsegundos (`YYYY-MM-DDTHH:MM:SS.ffffff`) en ambos motores. NO se usan
  `TIMESTAMP`, `TIMESTAMPTZ`, épocas numéricas ni zonas horarias del servidor.
- La ruta de alta de `incidents` usa `INSERT` estricto; `REPLACE`, `UPSERT` y
  `ON CONFLICT DO UPDATE` están prohibidos **en esa ruta**. La violación de unicidad
  se traduce al mismo error de aplicación en ambos motores.
- La siembra idempotente de tablas de referencia (`sla_policies`) queda fuera de esa
  prohibición: puede usar `INSERT OR REPLACE` (SQLite) o
  `INSERT ... ON CONFLICT (severity) DO UPDATE` (PostgreSQL) para mantener ambas
  copias sincronizadas con `SLA_POLICY_TABLE`, siempre que nunca se aplique a
  `incidents`.
- El DDL y los índices son idempotentes y equivalentes por motor; las consultas
  nuevas usan columnas explícitas y su plan se verifica con el motor real.
- El cerrojo por componente es de proceso. La topología de referencia mantiene una
  sola réplica de la API; escalar a varias réplicas exige un ADR de bloqueo
  distribuido.
- Un ORM o una herramienta de migración automática DEBE justificarse en un ADR.

### Deuda deliberada

- La deuda pedagógica de la Semana 1 (`SELECT *`, filtrado en Python y N+1 en
  `get_active_incidents_summary`) quedó retirada en H002. NO DEBE reintroducirse
  en los adaptadores ni replicarse en el dominio.
- `legacy/triage_rules.py` es una copia histórica congelada: NO DEBE importarse ni
  tratarse como fuente de verdad.
- `CONTEXT_LOG.md` es la bitácora calificada de ingeniería de prompts: NO DEBE
  reescribirse como relleno ni regenerarse de forma automática.
- El respaldo determinista del triaje NO DEBE retirarse cuando exista un
  clasificador con IA: es la garantía de disponibilidad, no una etapa transitoria.
- El suelo determinista de severidad (Principio XI) y los guardrails de contenido
  no confiable son deliberados: NO DEBEN relajarse, desactivarse ni convertirse en
  deuda pendiente. Un modelo que quiera bajar la severidad por debajo del impacto
  calculado se rechaza, no se negocia.

## Flujo de Desarrollo y Puertas de Calidad

Un PR NO se integra si incumple cualquiera de estas condiciones:

1. `uv run ruff check src/` termina sin errores y las reglas de frontera siguen
   activas.
2. `uv run pytest -v` pasa completo, incluidos los escenarios BDD de la capacidad
   tocada.
3. El dominio no importa frameworks, persistencia, CLI, `pydantic` ni relojes
   implícitos.
4. No hay tipos ni reglas de negocio duplicados fuera de `src/domain/`.
5. REST, CLI y el futuro MCP comparten el mismo caso de uso.
6. Toda decisión estructural tiene ADR en `docs/adr/` con diagrama Mermaid cuando
   aclare fronteras; si el ADR contradice esta Constitución, primero se enmienda
   la Constitución.
7. La documentación afectada (`AGENTS.md`, `README.md`, `ROADMAP.md`) se actualiza
   en el mismo PR.
8. Código, docstrings y documentación se mantienen en español.
9. Ningún clasificador con IA importa fuera de `src/adapters/outbound/`, y ninguna
   prueba unitaria o de aceptación llama a la red, a Gemini ni a PostgreSQL.
10. `uv run ruff check --select S src/` termina sin hallazgos y la cobertura de
    `src/domain/` y `src/application/` no baja del 80 % (Principio XI).

Los cambios se desarrollan en la rama actual y se integran por PR
a `main`. No se dejan dos formas competidoras de invocar una capacidad: al migrar
un módulo legado se retira o reemplaza su punto de entrada en el mismo PR.

## Gobernanza

Esta Constitución prevalece sobre ADRs, código, `AGENTS.md`, `README.md`,
`ROADMAP.md` y `CONTEXT_LOG.md`. Si una práctica vigente la contradice, la
práctica se corrige; no se interpreta la Constitución para acomodarla.

**Procedimiento de enmienda**:

1. Abrir un PR con la propuesta y, si cambia una frontera o una decisión
   estructural, un ADR que la justifique.
2. Si un ADR en conflicto ya existe, enmendar primero la Constitución y luego
   ajustar el ADR.
3. Actualizar el bloque de versión y las fechas; generar el Sync Impact Report
   temporal y retirarlo antes de fusionar.
4. Revisión y aprobación por el mantenedor del repositorio. No hay enmiendas por
   commit directo a `main`.

**Política de versionado** (semántica `MAJOR.MINOR.PATCH`):

- **MAJOR**: eliminación o redefinición incompatible de un principio, sección o
  invariante de negocio.
- **MINOR**: principio o sección nueva, o ampliación material de una guía
  existente.
- **PATCH**: aclaraciones, correcciones de redacción o refinamientos que no
  cambian obligaciones.

**Revisión de cumplimiento**:

- Cada PR DEBE declarar cómo cumple las puertas de calidad y adjuntar la evidencia
  de los comandos ejecutados.
- La revisión verifica los diez puntos de "Flujo de Desarrollo y Puertas de
  Calidad"; una violación bloquea la fusión, no se registra como deuda.
- Una capacidad nueva no se acepta sin escenarios BDD en verde y sin ADR cuando
  corresponda.
- La Constitución se revisa al cerrar cada reto del ROADMAP; si el reto cambió el
  stack, las fronteras o los invariantes, la revisión termina en enmienda.

**Guía operativa**: `AGENTS.md` describe comandos y convenciones de ejecución;
esta Constitución describe obligaciones. Ante conflicto, prevalece la
Constitución.

**Registro de enmiendas**:

| Versión | Fecha | Motivo | Cambio |
|---------|-------|--------|--------|
| 1.6.0 | 2026-12-13 | Endurecimiento de Semana 5 | Nuevo Principio XI "Seguridad y fronteras de confianza"; invariante de guardrails en "Triaje asistido por IA"; puerta de calidad 10 (bandit y cobertura); viñeta de deuda deliberada sobre suelo de severidad |

El registro se inicia en 1.6.0; las enmiendas anteriores no se reconstruyen aquí.

**Version**: 1.6.0 | **Ratified**: 2026-11-22 | **Last Amended**: 2026-12-13
