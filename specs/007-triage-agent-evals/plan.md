# Plan de Implementación: Evaluación comparativa del triaje agéntico con MLflow (H007)

**Rama de la funcionalidad**: `007-triage-agent-evals` · **Fecha**: 2026-12-07

**Spec**: [spec.md](./spec.md) · **ADR**: [ADR-012](../../docs/adr/012-plataforma-evaluacion-agentes-mlflow.md)

**Entrada**: `specs/007-triage-agent-evals/spec.md`. El arnés debe comparar
`LangGraphTriageAgent` con `RuleBasedTriageClassifier` sobre los mismos diez reportes, con tres
scorers deterministas y un juez LLM de la justificación, registrando dos corridas homogéneas en
MLflow 3 local y publicando un informe que no altere el de duplicados. Todo el código nuevo vive en
`evals/` y `tests/`; `src/`, `pyproject.toml` y `uv.lock` no se modifican.

## Resumen

H007 añade la segunda suite del arnés de evaluación de agentes: un golden de diez reportes de
triaje, cuatro scorers —exactitud de severidad, exactitud de equipo, cumplimiento del catálogo
cerrado/estrategia y calidad de la justificación—, un runner que lanza dos corridas sobre el mismo
dataset y la extensión del inspector para reconocer el contrato del triaje. La suite reutiliza el
entorno de evaluación de H005 (`prepare_eval_environment()` y `resolve_eval_database_url()` de
`evals/seed_corpus.py`), el clasificador determinista y el agente existentes, y el resolvedor de
modelo del juez ya usado por duplicados.

La comparación es descriptiva y reproducible: la línea base publica siempre
`strategy="heuristic_fallback"` y, por diseño, no supera el scorer de contrato; la corrida agéntica
publica `strategy="langgraph_agent"` cuando la propuesta es válida y cualquier degradación silenciosa
se contabiliza como `no`. El juez nunca sustituye la señal determinista y se contrasta con una
muestra revisada por personas.

## Contexto Técnico

**Lenguaje / Versión**: Python >= 3.10, gestionado con `uv`, `[tool.uv] package = false` e imports
absolutos desde la raíz del repositorio. Sin cambios de versión.

**Dependencias principales**: FastAPI + Pydantic v2, Typer, Uvicorn, `sqlite3`, `psycopg[binary]`,
`langgraph`, `langchain-google-genai`, `pgvector`, `mcp[cli]` y `mlflow>=3.14.0` (la imagen de
evaluación fija `v3.18.0`). **No se añade ninguna dependencia** ni se tocan `pyproject.toml` ni
`uv.lock`; `uv sync --frozen` es la comprobación.

**Almacenamiento**: `db-eval` (`pgvector/pgvector:pg16`, `:5433`, base `incidentops_eval`) para el
corpus semilla y el índice semántico; el servidor `mlflow` (`:5000`) para experimentos, corridas,
parámetros, métricas y trazas. La base operativa `db` y el perfil por defecto no se tocan. El golden
es un archivo estático y **no se persiste** en ninguna base.

**Pruebas**: `pytest` con dobles en memoria y un MLflow falso: `tests/test_week4_triage_evals.py`.
La suite es 100 % offline —sin Gemini, sin Docker, sin PostgreSQL y sin servidor de MLflow— y la
fixture autouse de `tests/conftest.py` ya elimina `GEMINI_API_KEY`, `GEMINI_JUDGE_MODEL`,
`EVAL_DATABASE_URL` y `MLFLOW_TRACKING_URI`, además de fijar `DATABASE_URL=sqlite:///:memory:`.
El juez se construye en proceso y no abre red.

**Plataforma objetivo**: Windows, macOS y Linux. La ejecución completa se hace en local con el
perfil `eval` de Docker Compose; la suite de pruebas no requiere contenedores.

**Tipo de proyecto**: aplicación Python única con arquitectura hexagonal. `evals/` no es una capa de
la arquitectura: es un consumidor de los adaptadores existentes y nunca se importa desde `src/`.

**Objetivos de rendimiento**: la evaluación es batch y no interactiva. La preparación del corpus y la
siembra se ejecutan **una sola vez** por invocación; las dos corridas son secuenciales para que el
MLflow con backend SQLite no compita por el único escritor. El coste dominante es la cuota de
Gemini: el agente invoca al modelo en cada caso y el juez sólo cuando no se usa `--skip-judge`.

**Restricciones**:

- `src/` no se modifica: ni dominio, ni aplicación, ni adaptadores, ni contratos de transporte.
- No se añaden dependencias ni se altera `pyproject.toml`/`uv.lock`.
- `evals/` nunca es importado por `src/`; `mlflow` sigue prohibido por Ruff `TID251` en
  `src/domain/`, `src/application/` y `src/adapters/inbound/`.
- Toda corrida usa `EVAL_DATABASE_URL` validado como PostgreSQL, con base terminada en `_eval` y
  distinta de `DATABASE_URL`; nunca escribe en la base operativa.
- El golden y el informe son evidencia de evaluación, no una segunda fuente de verdad del negocio.
- Los diagnósticos van a `stderr`; `stdout` queda para la tabla comparativa y el Markdown.

**Escala / Alcance**: diez casos de golden, dos corridas nombradas, tres scorers deterministas, un
juez LLM, cuatro métricas `*/mean` por corrida, ocho incidentes semilla, un experimento
(`incidentops-triage-evals`) y un informe generado. Fuera de alcance: modificar el catálogo, añadir
casos, persistir clasificaciones, ejecutar la evaluación como puerta automática de CI o convertirla
en servicio continuo.

## Verificación de la Constitución

*PUERTA: debe pasar antes de la Fase 0. Reevaluada tras el diseño de la Fase 1.*

La verificación se hace contra **`docs/constitution.md` 1.5.0** (idéntica a
`.specify/memory/constitution.md`) y **ADR-012**. El diseño no requiere enmiendas: los principios
IX y X y el ADR ya describen la evaluación fuera del núcleo y el juez parametrizado. No hay
violaciones que justificar; la tabla de Complejidad queda vacía.

| Principio / invariante | Estado | Evidencia o acción requerida |
|---|---|---|
| I. Núcleo determinista único | PASS | No se crean entidades, reglas ni catálogos paralelos. Los scorers importan `SeverityLevel` y `Team` del dominio y comparan contra ellos; el catálogo de equipos sólo se refleja en las expectativas del golden y `classify_impact` no se toca. |
| II. Dominio puro y auditable | PASS | El dominio no gana imports. `evals/` no se importa desde `src/` y el juez sólo vive en el arnés. |
| III. Arquitectura hexagonal estricta | PASS | Las aristas nuevas son `evals/ → src/adapters` y `evals/ → src/domain` (sólo lectura de sus catálogos); no hay arista inversa ni reimplementación de adaptadores. |
| IV. Puertos explícitos y composición única | PASS | El arnés compone `TriageClassifierPort` (`LangGraphTriageAgent`, `RuleBasedTriageClassifier`) y `IncidentSemanticSearchPort` (`PgVectorIncidentSemanticStore`). No se añaden puertos ni se cambia la composición de producción. |
| V. Stack gobernado y dependencias justificadas | PASS | `mlflow` ya está declarado e instalado; no se añaden paquetes ni se modifica el lock. |
| VI. Fronteras verificadas con Ruff | PASS | `mlflow` sigue prohibido en dominio, aplicación e inbound. `uv run ruff check src/ evals/ tests/` es la puerta del entregable y `evals/` no aparece importado en `src/`. |
| VII. BDD y pruebas ejecutables | PASS | E-01…E-05 tienen una única función `test_bdd_eNN_*` en `tests/test_week4_triage_evals.py`. La suite es offline: MLflow falso, almacén semántico falso y juez construido sin red. |
| VIII. Triaje asistido por IA con respaldo determinista | PASS | La fachada determinista se conserva y la auditoría de estrategia se mide. El arnés no persiste el triaje, no escribe el índice y no decide `duplicate_group_key`; una degradación a `heuristic_fallback` se puntúa `no`. |
| IX. Evaluación de agentes fuera del núcleo | PASS | Todo el código nuevo está en `evals/` y `tests/`; se usan `db-eval` y `mlflow` bajo `profiles: ["eval"]`; el perfil por defecto no cambia. |
| X. Evaluación híbrida y calibración | PASS | Tres scorers deterministas bloquean regresiones; el juez se configura con `GEMINI_JUDGE_MODEL`, `generate_rationale_first=True` y rúbrica explícita; la corrida registra la evidencia para calibración humana en `EVALS_LOG.md`. |
| Invariantes de SLA y estados | PASS | No se tocan política, ventana, escalamiento, estados ni transiciones. El arnés no llama a `evaluate_incident_sla`. |
| Contrato de persistencia entre motores | PASS | El arnés no ejecuta DDL, no escribe `incidents` y reutiliza la siembra existente sobre `db-eval`. No hay `UPSERT` nuevo. |
| Deuda deliberada | PASS | No se reintroduce deuda retirada, no se importa `legacy/`, no se amplía el catálogo y el respaldo determinista no se retira. |
| ADR-012 · frontera de evaluación | PASS | `evals/` fuera de `src/`; Ruff `TID251` protege las tres capas; los adaptadores de salida no incorporan lógica de evaluación. |
| ADR-012 · topología aislada | PASS | `db-eval` y `mlflow` bajo el perfil `eval`; `EVAL_DATABASE_URL` validado y distinto de `DATABASE_URL`; ninguna corrida toca `db`. |
| ADR-012 · registro homogéneo | PASS | Mismo experimento, parámetros, métricas y trazas que duplicados; dos corridas con el mismo golden y los mismos scorers. |
| ADR-012 · juez parametrizado | PASS | `GEMINI_JUDGE_MODEL` con default `gemini-3.5-flash-lite`; la mitigación de auto-preferencia se documenta y se contrasta con revisión humana. |

**Reevaluación tras el diseño de la Fase 1**: se mantiene. Los contratos del arnés (golden,
scorers, runner e informe) son artefactos de evaluación y no tipos de dominio; la única dependencia
nueva es de datos, no de código de producción; el inspector generaliza la lectura por claves sin
cambiar la salida histórica de duplicados. No queda ningún `NEEDS CLARIFICATION`.

## Estructura del Proyecto

### Documentación (esta funcionalidad)

```text
specs/007-triage-agent-evals/
├── plan.md                    # Este documento
├── research.md                # Fase 0 · D1–D14 con alternativas
├── data-model.md              # Fase 1 · golden, triaje evaluado, feedback y corrida
├── quickstart.md              # Fase 1 · validación offline y ejecución completa
├── contracts/
│   ├── golden.schema.json     # Contrato del dataset de diez casos
│   ├── scorers.md             # Contrato de los cuatro scorers y del juez
│   ├── runner-cli.md          # Contrato del runner: opciones, corridas y salidas
│   └── inspector-report.md    # Contrato del informe y compatibilidad con duplicados
└── tasks.md                   # Fase 2 (/speckit.tasks), no se crea aquí
```

### Código fuente (raíz del repositorio)

```text
evals/
├── datasets/
│   └── triage_golden.json              # NUEVO · diez casos TRIAGE-01…TRIAGE-10
├── scorers/
│   ├── __init__.py                     # MODIFICADO · reexporta los cuatro scorers
│   └── triage_scorers.py               # NUEVO · tres deterministas + juez + resolvedor
├── run_triage_eval.py                  # NUEVO · golden, predict_fn, dos corridas y exit codes
├── inspect_eval.py                     # MODIFICADO · detección por claves y render de triaje
└── seed_corpus.py                      # REUTILIZADO sin cambios

tests/
└── test_week4_triage_evals.py          # NUEVO · E-01…E-05 + scorers, juez e informe

.gitignore                              # MODIFICADO · evals/triage_report.md
pyproject.toml · uv.lock · src/         # SIN CAMBIOS
```

**Decisión de estructura**: se mantiene un único proyecto Python y una sola suite de evaluación.
`evals/scorers/triage_scorers.py` concentra la lógica de puntuación y el juez; `run_triage_eval.py`
sólo compone, carga el golden, ejecuta las dos corridas y resume; `inspect_eval.py` sigue siendo el
único lector del servidor de tracking y gana una rama de render, no un segundo inspector. El golden
vive junto al de duplicados y el informe generado queda fuera del control de versiones.

## Fase 0 · Investigación

Salida: [research.md](./research.md). No quedan `NEEDS CLARIFICATION`. Resumen de decisiones:

| # | Decisión | Motivo central |
|---|---|---|
| D1 | Golden estático de diez casos en `evals/datasets/triage_golden.json`; sólo `inputs` y `expectations` llegan a `evaluate` | FR-001/FR-011; el caso es evidencia, no un incidente persistido |
| D2 | Siete reportes literales del corpus y tres casos sintéticos (dos paráfrasis de caída y el borde de Ingress) | FR-002/FR-003; mide tanto el caso evidente como la brecha de la regla determinista |
| D3 | Expectativas contra el catálogo real (`otros` para `reporting-api`, `Platform-SRE` sólo vía `infra-certificates`) | FR-004; no se amplía el dominio para acomodar el golden |
| D4 | Cargador que valida lista no vacía, `inputs`/`expectations` y devuelve filas sin `case_id`/`category` | FR-011; un JSON corrupto falla con mensaje accionable y sin red |
| D5 | Tres scorers deterministas: severidad, equipo y contrato/estrategia | FR-005/FR-006/FR-007; la señal que puede bloquear una regresión no usa modelo |
| D6 | El scorer de contrato puntúa `heuristic_fallback` como `no` siempre | Distingue la línea base por diseño y detecta una degradación silenciosa del agente |
| D7 | Juez `triage_rationale_quality` con `make_judge`, `Literal["yes","no"]`, `generate_rationale_first=True` y `aggregations=["mean"]` | FR-008/FR-009; sin `mean` MLflow no publica la métrica del juez categórico |
| D8 | Resolución del modelo con `resolve_judge_model()` del scorer de duplicados; un solo default `gemini-3.5-flash-lite` | FR-008/FR-010; evita una segunda política de modelo y prohíbe la familia 2.5 |
| D9 | `predict_fn` publica severidad, equipo, componente, estrategia, rationale y lista de similares | FR-012; serializa listas y no tuplas, y es de sólo lectura |
| D10 | Runner con clasificador activo en variable de módulo y dos corridas secuenciales | `mlflow.genai.evaluate` sólo inyecta `inputs`; las corridas no comparten estado concurrente |
| D11 | Preparación única con `prepare_eval_environment()` y DSN validado con `resolve_eval_database_url()` | FR-014/FR-023; reutiliza la siembra y aísla `db-eval` sin duplicar lógica |
| D12 | Inspector generalizado por claves (`severity`/`recommended_team` frente a `is_duplicate`/`duplicate_of`) | FR-020/FR-021; un solo informe y salida de duplicados intacta |
| D13 | Suite offline con MLflow falso, almacén falso y juez construido en proceso | FR-024 y Constitución §VII/X; `pytest` pasa sin clave, red, Docker ni PostgreSQL |
| D14 | Sin cambios en `src/`, sin dependencias nuevas y `evals/triage_report.md` ignorado | FR-022/FR-021; el informe es un artefacto generado, no una fuente de verdad |

## Fase 1 · Diseño y Contratos

Salidas: [data-model.md](./data-model.md),
[contracts/golden.schema.json](./contracts/golden.schema.json),
[contracts/scorers.md](./contracts/scorers.md),
[contracts/runner-cli.md](./contracts/runner-cli.md),
[contracts/inspector-report.md](./contracts/inspector-report.md) y
[quickstart.md](./quickstart.md).

Puntos contractuales fijados:

- **Golden**: lista de diez objetos con `case_id`, `category`, `inputs` (`incident_id`, `raw_text`) y
  `expectations` (`severity`, `recommended_team`, `expected_agent_strategy`, `notes`). Los
  identificadores son `TRIAGE-01`…`TRIAGE-10`; `TRIAGE-01`…`TRIAGE-07` reutilizan literalmente el
  `raw_text` de `INC-1001`, `INC-1002`, `INC-1003`, `INC-1004`, `INC-1005`, `INC-1007` e `INC-1010`.
  `TRIAGE-08` y `TRIAGE-09` son paráfrasis de caída total de cobros; `TRIAGE-10` es el borde de
  timeouts de Ingress. Los diez esperan `expected_agent_strategy="langgraph_agent"` y cubren
  `P0`–`P3` y los cinco equipos (`Backend-Core`, `Security-IAM`, `Data-DBA`, `Platform-SRE`,
  `otros`).
- **Cargador**: `load_triage_dataset(dataset_path=None)` devuelve `[{"inputs": ..., "expectations":
  ...}]`, valida la forma mínima y falla con `ValueError` accionable ante JSON corrupto o vacío. No
  publica `case_id` ni `category` como claves de fila; las `notes` viajan en `expectations` para el
  juez.
- **Scorer de severidad** (`severity_exact_match`): compara únicamente `outputs["severity"]` con
  `expectations["severity"]`; publica `yes`/`no` con rationale que cita ambos valores. Una clave
  ausente o vacía es `no`, nunca un error del scorer.
- **Scorer de equipo** (`team_exact_match`): idéntico para `recommended_team`; no mira severidad ni
  componente.
- **Scorer de contrato y estrategia** (`domain_contract_and_strategy`): exige severidad en
  `get_args(SeverityLevel)`, equipo en `get_args(Team)`, estrategia igual a
  `expected_agent_strategy` y no `heuristic_fallback`. Cualquier incumplimiento es `no` con el
  motivo; `heuristic_fallback` es `no` **aunque el golden lo pidiera**.
- **Juez** (`build_triage_rationale_judge`): nombre `triage_rationale_quality`, modelo resuelto por
  `resolve_judge_model()` (argumento, `GEMINI_JUDGE_MODEL` o `gemini-3.5-flash-lite`), proveedor
  `gemini:/`, `feedback_value_type=Literal["yes","no"]`, `generate_rationale_first=True` y
  `aggregations=["mean"]`. La plantilla usa sólo `{{ inputs }}`, `{{ outputs }}` y
  `{{ expectations }}` y evalúa cuatro criterios: anclaje en la evidencia, uso honesto del contexto
  recuperado, coherencia con la clasificación publicada y suficiencia de la justificación.
- **Runner**: experimento `incidentops-triage-evals`; tracking desde `MLFLOW_TRACKING_URI` o
  `http://localhost:5000`; corridas `triage_rules_baseline` (`RuleBasedTriageClassifier()`) y
  `triage_langgraph_agent` (`LangGraphTriageAgent` sobre `PgVectorIncidentSemanticStore`). Prepara
  el entorno una sola vez, carga el golden una sola vez y usa los mismos scorers en ambas corridas.
  Cada corrida registra `dataset`, `dataset_cases`, `judge`, `engine` y `classifier`; la agéntica
  añade `candidate_limit=3` y `min_similarity=0.45`. `--skip-judge` conserva los tres deterministas
  y omite sólo el juez.
- **Función de predicción**: `predict_fn(incident_id, raw_text)` usa el clasificador activo de la
  corrida y devuelve seis claves serializables: `severity`, `recommended_team`, `component`,
  `strategy`, `rationale` y `similar_incident_ids` como lista. No persiste, no indexa y no decide
  `duplicate_group_key`.
- **Códigos de salida del runner**: `0` si ambas corridas terminan; `2` si falta `GEMINI_API_KEY` o
  el DSN de evaluación es inválido; `1` ante fallo de tracking, de siembra, de dataset o de
  evaluación. La tabla comparativa va a `stdout`; el diagnóstico, a `stderr`, y nunca se publica una
  comparativa parcial.
- **Inspector**: `render_experiment_markdown` sigue siendo puro. El detalle detecta el tipo de
  corrida por las claves de salida/expectativa; para triaje publica severidad, equipo, componente,
  estrategia, similares, rationale y feedback. La rama de duplicados conserva exactamente sus
  campos, su orden y su texto. `load_cases` sigue agrupando por `mlflow.eval.requestId` porque
  MLflow 3.18 no persiste la traza de `predict_fn`.
- **Pruebas**: una función por escenario BDD (E-01…E-05) y pruebas complementarias de
  `_construir_scorers` y del render de triaje. El MLflow falso registra nombres de corrida,
  parámetros, número de casos y scorers; `prepare_eval_environment` y el almacén se sustituyen por
  dobles. La prueba de E-05 comprueba que `src/` no cambia byte a byte.

### Trazabilidad de pruebas

| Escenario | Archivo / prueba |
|---|---|
| E-01 golden de diez casos, P0–P3 y cinco equipos | `tests/test_week4_triage_evals.py::test_bdd_e01_el_golden_de_triaje_cubre_severidades_y_equipos` |
| E-02 severidad y equipo coincidentes/discrepantes | `::test_bdd_e02_los_scorers_de_severidad_y_equipo_publican_yes_o_no` |
| E-03 catálogo cerrado y rechazo de la degradación | `::test_bdd_e03_el_contrato_y_la_estrategia_rechazan_valores_invalidos` |
| E-04 juez construido offline con modelo y política fijados | `::test_bdd_e04_el_juez_de_justificacion_se_construye_offline` |
| E-05 dos corridas en `incidentops-triage-evals` sobre `db-eval` | `::test_bdd_e05_las_dos_corridas_de_triaje_se_registran_sobre_db_eval` |
| Variante sin juez | `::test_construir_scorers_omite_solo_el_juez_con_skip_judge` |
| Informe de triaje sin romper duplicados | `::test_render_experiment_markdown_muestra_los_campos_de_triaje` |

### Plan de pruebas offline

Todas las pruebas viven en `tests/test_week4_triage_evals.py` y se ejecutan con `pytest` sin
`GEMINI_API_KEY`, sin red, sin Docker, sin PostgreSQL y sin servidor de MLflow. Los dobles son
locales: MLflow falso por `monkeypatch`, almacén semántico falso y `prepare_eval_environment`
sustituido.

| Bloque | Qué se prueba | Doble o fixture |
|---|---|---|
| Golden | Diez casos, IDs únicos, cobertura P0–P3 y cinco equipos, esquema exacto, siete literales contra `data/sample_incidents.json` y tres sintéticos | Lectura directa del JSON y del corpus de muestra |
| Cargador | Filas con sólo `inputs`/`expectations`; JSON corrupto, lista vacía y caso sin claves fallan con mensaje accionable | Archivo temporal (`tmp_path`) |
| Scorers | Severidad y equipo por separado con `yes`/`no` y rationale; contrato con literales válidos, `P4`, equipo fuera del catálogo, estrategia distinta y `heuristic_fallback` | `@pytest.mark.parametrize` con diccionarios |
| Juez | Construcción sin credencial, `gemini:/gemini-3.5-flash-lite`, `Literal["yes","no"]`, `generate_rationale_first=True`, `aggregations=["mean"]` y plantilla con las tres fuentes | Inspección de `juez.model_dump()` |
| Runner | `main([])` registra dos corridas, diez casos por corrida, los parámetros y el juez; `prepare_eval_environment` se llama una sola vez; `src/` no cambia byte a byte | MLflow falso, almacén falso y `monkeypatch` de la preparación |
| Variante sin juez | `_construir_scorers(True)` devuelve los tres deterministas; `_construir_scorers(False)` añade el juez | Construcción en proceso |
| Inspector | El render de triaje publica severidad, equipo, componente, estrategia y similares; el de duplicados conserva sus campos; los casos sin traza se advierten | Diccionarios normalizados |
| Aislamiento | Cada prueba arranca sin variables del proveedor, del juez, de `db-eval` ni del tracking | Fixture autouse de `tests/conftest.py` |

La prueba de E-05 es la única que simula una configuración completa (`GEMINI_API_KEY`,
`EVAL_DATABASE_URL` y `DATABASE_URL`) y aun así no sale a red: el runner habla con el MLflow falso y
la preparación está doblada. El agente real no se construye en la suite; su comportamiento se cubre
en `tests/adapters/test_langgraph_triage_agent.py`, que ya es offline.

## Orden de Implementación

1. **Contexto y gobierno**: confirmar Constitución 1.5.0 y ADR-012; no hace falta enmienda. Fijar el
   alcance: `evals/` y `tests/`, sin tocar `src/`, `pyproject.toml` ni `uv.lock`.
2. **Golden**: crear `evals/datasets/triage_golden.json` con los diez casos, los siete literales y
   las expectativas del catálogo real; validar la cobertura de severidades y equipos.
3. **Scorers**: crear `evals/scorers/triage_scorers.py` con los tres deterministas, el juez y la
   reutilización de `resolve_judge_model()`; reexportar los símbolos desde
   `evals/scorers/__init__.py` sin romper los de duplicados.
4. **Runner**: crear `evals/run_triage_eval.py` con el cargador, `predict_fn`, los parámetros, las
   dos corridas, la tabla comparativa y los códigos 0/1/2.
5. **Inspector**: generalizar `evals/inspect_eval.py` por claves, añadiendo la rama de triaje y
   conservando la de duplicados sin cambios de texto ni de campos.
6. **Pruebas**: crear `tests/test_week4_triage_evals.py` con E-01…E-05, la variante sin juez y el
   render; usar MLflow falso, almacén falso y juez en proceso.
7. **Higiene**: añadir `evals/triage_report.md` a `.gitignore`; comprobar que no se versiona ningún
   informe generado.
8. **Validación**: `uv run ruff check src/ evals/ tests/`, `uv run pytest -q` y
   `uv sync --frozen` sin cambios en el lock.

## Seguimiento de Complejidad

No hay violaciones de la Constitución que justificar; la tabla de infracciones queda vacía. Se
documentan dos decisiones de diseño que no son violaciones y que se revisaron por su posible
complejidad:

| Decisión | Por qué se necesita | Alternativa más simple rechazada |
|---|---|---|
| El runner publica el clasificador activo en una variable de módulo (`_CLASIFICADOR`) | `mlflow.genai.evaluate` sólo inyecta las claves de `inputs` en `predict_fn`, así que la corrida no puede pasarlo por argumento | Un `predict_fn` distinto por corrida: duplica la función y puede divergir en el contrato de salida |
| El inspector agrupa trazas por `mlflow.eval.requestId` | MLflow 3.18 no persiste la traza de `predict_fn`; las evaluaciones cuelgan de la traza del modelo o del embedding del mismo caso | Un inspector exclusivo de triaje: duplicaría la lectura del servidor y dejaría dos informes que mantener |

## Riesgos y Mitigaciones

| Riesgo | Mitigación |
|---|---|
| **MLflow 3.18 no persiste la traza de `predict_fn`**: las expectativas y el feedback quedan colgados de la traza de la llamada al modelo, junto a la del embedding del mismo caso, y el detalle podría perder la salida o duplicar casos | `load_cases` agrupa por `mlflow.eval.requestId`; si el grupo no tiene traza de evaluación, el informe lo advierte y recupera el `incident_id` del prompt; el render se prueba con diccionarios normalizados, sin depender de la persistencia real |
| **El juez comparte familia y modelo con el agente**: auto-preferencia e indulgencia inflan la calidad percibida | `generate_rationale_first=True`, rúbrica explícita de cuatro criterios anclada en la evidencia, `GEMINI_JUDGE_MODEL` sustituible y calibración humana registrada en `EVALS_LOG.md`; con veredictos casi unánimes se añade Kappa de Cohen. El juez nunca sustituye a los scorers deterministas |
| **`TRIAGE-10` y el catálogo cerrado**: no existe un componente de Ingress y el único componente `Platform-SRE` es `infra-certificates`; el caso puede quedar como limitación | Se documenta como limitación del catálogo, no como bug; la expectativa usa `Platform-SRE` por coherencia con el único componente disponible y el informe lo explica en las notas. No se amplía el dominio ni se añade un componente ad hoc |
| **Posible degradación del agente**: el proveedor falla, agota cuota o devuelve una propuesta inválida y la corrida agéntica cae a `heuristic_fallback` sin que se note | El scorer `domain_contract_and_strategy` puntúa `heuristic_fallback` como `no` siempre; la comparación con la línea base y el rationale del feedback hacen visible la caída; el agente real no se construye en la suite offline, de modo que una regresión de código se detecta con los dobles de `tests/adapters/test_langgraph_triage_agent.py` |
| **La corrida completa exige clave y cuota**: sin `GEMINI_API_KEY` no hay agente ni juez | El runner termina con código 2 y diagnóstico antes de preparar nada; `--skip-judge` permite iterar con los tres scorers deterministas y sin coste de juez; la suite `pytest` es 100 % offline |
| **Servidor de tracking inaccesible**: no se puede registrar la comparativa | El runner falla con código 1 y diagnóstico en `stderr`; no publica una tabla parcial. El inspector también devuelve 1 ante un fallo de lectura y 2 si el experimento o la corrida no existen |
| **DSN de evaluación inválido o apuntando a la base operativa** | `resolve_eval_database_url()` exige PostgreSQL, base terminada en `_eval` y distinta de `DATABASE_URL`; el runner sale con 2 antes de sembrar y los errores no citan credenciales |
| **Siembra o embeddings fallidos** | `prepare_eval_environment()` se ejecuta una vez y cualquier fallo termina con código 1 sin lanzar corridas; el corpus semilla es el de H005 y no se duplica |
| **Golden corrupto o vacío** | `load_triage_dataset()` valida la forma mínima y falla con un `ValueError` accionable; el runner sale con 1 antes de sembrar |
| **El informe de duplicados cambia al generalizar el inspector** | La detección es por claves y la rama de duplicados conserva su texto y sus campos; `tests/test_week4_dedup_evals.py` sigue verde y el render nuevo se prueba por separado |
| **El arnés toca `src/` o la base operativa** | Todo el código vive en `evals/` y `tests/`; E-05 compara los bytes de `src/` antes y después; la siembra y las corridas usan sólo `EVAL_DATABASE_URL` y `MLFLOW_TRACKING_URI` |
| **Se usa un modelo de la familia 2.5** | El resolvedor fija `gemini-3.5-flash-lite` y no hay ningún literal 2.5 en código, configuración ni documentación operativa; una prueba comprueba el modelo del juez |

## Criterios de Cierre

- `uv run pytest tests/test_week4_triage_evals.py -v` en verde, sin `GEMINI_API_KEY`, sin red, sin
  Docker, sin PostgreSQL y sin servidor de MLflow.
- E-01…E-05 cubiertos con una única función `test_bdd_eNN_*` por escenario, más la variante sin juez
  y el render del informe; la tabla de trazabilidad de la spec enlaza las mismas funciones.
- `uv run pytest -q` completo en verde: la suite de duplicados conserva su comportamiento y el
  arnés nuevo no comparte estado entre pruebas.
- `uv run ruff check src/ evals/ tests/` limpio, con `mlflow` todavía prohibido en dominio,
  aplicación e inbound.
- `uv sync --frozen` sin cambios en `uv.lock`; `src/`, `pyproject.toml` y `uv.lock` sin modificaciones.
- El golden contiene diez casos únicos, P0–P3 y los cinco equipos; los siete literales coinciden con
  el corpus de muestra y los tres casos sintéticos no aparecen en él.
- Las dos corridas se registran en `incidentops-triage-evals` con diez casos, los parámetros de
  clasificador, dataset, juez, motor y recuperación, y la línea base publica `heuristic_fallback`.
- `evals/triage_report.md` es un artefacto generado e ignorado por Git; el informe se regenera con el
  comando documentado en [quickstart.md](./quickstart.md).
- La calibración humana de una muestra de veredictos queda registrada en `EVALS_LOG.md` antes de
  presentar el experimento como evidencia de calidad.
