---
description: "Lista de tareas ejecutables para la evaluación comparativa del triaje agéntico con MLflow (H007)"
---

# Tareas: Evaluación comparativa del triaje agéntico con MLflow (H007)

**Entrada**: documentos de diseño de `specs/007-triage-agent-evals/` (`spec.md`, `plan.md`,
`data-model.md`, `research.md`, `quickstart.md`, `contracts/`).

**Prerrequisitos**: `plan.md` y `spec.md` son obligatorios; `data-model.md` fija los campos y sus
restricciones; `contracts/` fija el golden, los scorers, el runner y el informe.

**Pruebas**: se piden explícitamente (Constitución §VII, FR-024/FR-025 y tabla de trazabilidad de
`spec.md`). Cada escenario `E-01`…`E-05` tiene **una** función `test_bdd_eNN_*` en
`tests/test_week4_triage_evals.py`, más dos pruebas complementarias (variante sin juez y render del
informe).

**Orden**: la cadena es la pedida y es estricta: golden → scorers → runner → inspector → pruebas
offline → `.gitignore` → Ruff/pytest → evidencia. Cada tarea toca un archivo concreto y ninguna
modifica `src/`, `pyproject.toml` ni `uv.lock` (FR-022, D1/D14). Las tareas de verificación que
mencionan `src/` sólo lo leen.

**Organización**: el golden es la base bloqueante (Fase 2). Después, una fase por historia en orden
de dependencia técnica: los scorers (US2 y US3) y el juez (US4) antes del runner (US1), porque el
runner compone los cuatro; el inspector (US5) es independiente del runner. Las pruebas se consolidan
en una única fase al final, tal como se pidió, conservando la etiqueta de la historia de cada
escenario para la trazabilidad.

## Formato: `[ID] [P?] [Story] Descripción`

- **[P]**: paralelizable porque toca otro archivo y no depende de una tarea incompleta.
- **[Story]**: `US1`…`US5` de `spec.md`; ausente en Setup, Foundational, `.gitignore`, validación y
  evidencia.
- Todas las rutas son relativas a la raíz del repositorio.

## Convenciones de rutas

- Arnés: `evals/` · Pruebas: `tests/` · Artefactos generados: `evals/*.md` (ignorados).
- Producto: `src/` es **sólo lectura** en todas las tareas.

---

## Fase 1: Setup (gobierno y alcance)

**Propósito**: congelar el alcance antes de escribir artefactos: sin dependencias nuevas y con la
suite aislada del proveedor y de PostgreSQL.

- [X] T001 Verificar el alcance ejecutando `uv sync --frozen` y `git status --short`: `src/`,
      `pyproject.toml` y `uv.lock` deben quedar sin cambios y `uv.lock` no debe regenerarse (FR-022,
      D1/D14 de `research.md`). Si el lock cambiara, detenerse y justificarlo antes de continuar.
- [X] T002 [P] Verificar en `tests/conftest.py` que la fixture autouse `entorno_offline` (de función)
      elimina `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL`, `GEMINI_JUDGE_MODEL`,
      `EVAL_DATABASE_URL` y `MLFLOW_TRACKING_URI`, y fija `DATABASE_URL=sqlite:///:memory:`
      (FR-024, plan §Pruebas). Si falta alguna variable, añadirla en el mismo archivo sin cambiar el
      resto de fixtures.

---

## Fase 2: Foundational — golden de diez casos (bloqueante)

**Propósito**: fijar la evidencia estática que consumen las dos corridas. Sin golden no hay
dataset, ni scorers ejecutables, ni comparación.

**⚠️ CRÍTICO**: ninguna historia puede empezar hasta completar T003 y T004.

- [X] T003 [P] Crear `evals/datasets/triage_golden.json` como lista de exactamente diez objetos con
      `TRIAGE-01`…`TRIAGE-10`; cada uno con `data-model.md` §1 `Caso del golden.case_id` (único y con
      patrón `TRIAGE-01`…`TRIAGE-10`), `Caso del golden.category`,
      `Caso del golden.inputs.incident_id` (igual a `case_id`),
      `Caso del golden.inputs.raw_text` (no vacío),
      `Caso del golden.expectations.severity` (`P0`–`P3`),
      `Caso del golden.expectations.recommended_team` (uno de los cinco equipos),
      `Caso del golden.expectations.expected_agent_strategy` (`langgraph_agent` en los diez) y
      `Caso del golden.expectations.notes` (no vacío). Cobertura obligatoria: `P0`, `P1`, `P2` y `P3`;
      `Backend-Core`, `Security-IAM`, `Data-DBA`, `Platform-SRE` y `otros`; `TRIAGE-03` y
      `TRIAGE-04` con `otros`; `TRIAGE-10` con `Platform-SRE` y nota de limitación del catálogo
      (sin componente de Ingress). Respetar `contracts/golden.schema.json` (`additionalProperties:
      false`). Ningún caso se persiste en base alguna (FR-001/FR-004, D2/D3 de `research.md`).
- [X] T004 Rellenar en `evals/datasets/triage_golden.json` el `raw_text` de `TRIAGE-01`…`TRIAGE-07`
      copiado **literalmente** de `data/sample_incidents.json` para `INC-1001`, `INC-1002`,
      `INC-1003`, `INC-1004`, `INC-1005`, `INC-1007` e `INC-1010`, y el de `TRIAGE-08`, `TRIAGE-09` y
      `TRIAGE-10`: dos paráfrasis de caída total de cobros que `classify_impact` no reconoce como
      `P0` y el borde de timeouts de Ingress de Kubernetes. Comprobar que los tres textos sintéticos
      no aparecen en el corpus de muestra (FR-002/FR-003, D2; `data-model.md` §1
      `Caso del golden.inputs.raw_text`).

**Checkpoint**: el golden tiene diez casos únicos, cubre `P0`–`P3` y los cinco equipos, y sus siete
literales coinciden con el corpus de muestra.

---

## Fase 3: Historia de Usuario 2 — exactitud de severidad y de equipo (Prioridad: P1)

**Goal**: puntuar por separado la severidad y el equipo publicados contra el golden, con `yes`/`no`
y rationale legible.

**Independent Test**: `uv run pytest tests/test_week4_triage_evals.py::test_bdd_e02_los_scorers_de_severidad_y_equipo_publican_yes_o_no -v`
en verde, sin clave ni red, para un caso coincidente y otro discrepante.

- [X] T005 [US2] Implementar `severity_exact_match(outputs, expectations)` en
      `evals/scorers/triage_scorers.py` decorado con `@scorer`: compara sólo
      `outputs["severity"]` con `expectations["severity"]`, normaliza ambos a cadena recortada,
      tolera claves ausentes o vacías devolviendo `"no"` y publica `data-model.md` §4
      `Feedback.name` (derivado del nombre del scorer), `Feedback.value` (`"yes"`/`"no"`),
      `Feedback.rationale` citando el valor esperado y el observado, y `Feedback.error = null`;
      nunca lanza excepción (FR-005, D5; `contracts/scorers.md` §2.1).
- [X] T006 [US2] Implementar `team_exact_match(outputs, expectations)` en
      `evals/scorers/triage_scorers.py` con la misma forma y tolerancia: compara sólo
      `outputs["recommended_team"]` con `expectations["recommended_team"]`, sin derivar el equipo del
      componente ni consultar `COMPONENT_TEAM`, y publica `data-model.md` §4 `Feedback.value` y
      `Feedback.rationale` con ambos valores (FR-006, D5; `contracts/scorers.md` §2.2).

**Checkpoint**: los dos scorers de exactitud funcionan por separado y sus métricas serán
`severity_exact_match/mean` y `team_exact_match/mean`.

---

## Fase 4: Historia de Usuario 3 — auditoría del catálogo y de la estrategia (Prioridad: P1)

**Goal**: que ningún valor fuera del catálogo ni una degradación a `heuristic_fallback` se
contabilice como acierto.

**Independent Test**: `uv run pytest tests/test_week4_triage_evals.py::test_bdd_e03_el_contrato_y_la_estrategia_rechazan_valores_invalidos -v`
en verde con `P4`, un equipo fuera del catálogo, una estrategia distinta y `heuristic_fallback`.

- [X] T007 [US3] Implementar `domain_contract_and_strategy(outputs, expectations)` en
      `evals/scorers/triage_scorers.py`: validar en este orden y acumulando motivos
      `outputs["severity"] in get_args(SeverityLevel)`,
      `outputs["recommended_team"] in get_args(Team)`, `outputs["strategy"] != ESTRATEGIA_RESPALDO`
      y `outputs["strategy"] == expectations["expected_agent_strategy"]`; `heuristic_fallback` vale
      `"no"` **siempre**, incluso si el golden lo pidiera; publicar `data-model.md` §4
      `Feedback.value`/`Feedback.rationale` con el motivo visible (FR-007, D6;
      `contracts/scorers.md` §2.3). Importar `SeverityLevel`, `Team` y `ESTRATEGIA_RESPALDO` de
      `src/` sin modificarlo.

**Checkpoint**: la línea base futura obtendrá `0.0` en `domain_contract_and_strategy/mean` por
diseño y una degradación del agente será visible.

---

## Fase 5: Historia de Usuario 4 — calidad de la justificación con juez (Prioridad: P2)

**Goal**: construir un juez LLM reproducibile que evalúe anclaje, honestidad del contexto,
coherencia y suficiencia sin abrir red al construirse.

**Independent Test**: `uv run pytest tests/test_week4_triage_evals.py::test_bdd_e04_el_juez_de_justificacion_se_construye_offline -v`
en verde sin `GEMINI_API_KEY`, y `test_construir_scorers_omite_solo_el_juez_con_skip_judge` en verde.

- [X] T008 [US4] Implementar `build_triage_rationale_judge(judge_model=None)` en
      `evals/scorers/triage_scorers.py` con `make_judge`: nombre `triage_rationale_quality`, modelo
      resuelto por `resolve_judge_model()` importado de `evals/scorers/dedup_scorers.py` y prefijo
      `gemini:/` (default `gemini-3.5-flash-lite`, jamás un modelo 2.5), tipo de veredicto
      `Literal["yes", "no"]`, `generate_rationale_first=True` y `aggregations=["mean"]`; plantilla
      que use **sólo** `{{ inputs }}`, `{{ outputs }}` y `{{ expectations }}` con los cuatro
      criterios de `contracts/scorers.md` §3.2. La construcción no exige clave ni red (FR-008 a
      FR-010, D7/D8).
- [X] T009 [US4] Reexportar `severity_exact_match`, `team_exact_match`,
      `domain_contract_and_strategy`, `build_triage_rationale_judge` y `resolve_judge_model` desde
      `evals/scorers/__init__.py`, actualizando `__all__` **sin** eliminar ni renombrar los símbolos
      de duplicados (`duplicate_decision_exact`, `short_circuit_strategy`,
      `build_dedup_rationale_judge`, `resolve_judge_model`), para que
      `tests/test_week4_dedup_evals.py` siga importando igual (FR-008, D8).

**Checkpoint**: los cuatro scorers y el resolvedor del modelo se importan desde `evals.scorers`; la
construcción del juez es offline y la suite de duplicados no rompe.

---

## Fase 6: Historia de Usuario 1 — dos corridas comparables sobre el mismo golden (Prioridad: P1) 🎯 MVP

**Goal**: ejecutar la regla determinista y el agente sobre el mismo dataset y los mismos scorers,
preparando `db-eval` una sola vez y publicando una tabla comparativa.

**Independent Test**: `uv run pytest tests/test_week4_triage_evals.py::test_bdd_e05_las_dos_corridas_de_triaje_se_registran_sobre_db_eval -v`
en verde con MLflow y almacén falsos, y `uv run --env-file .env python -m evals.run_triage_eval --skip-judge`
con dos corridas y tres métricas por corrida.

- [X] T010 [US1] Crear `evals/run_triage_eval.py` con la cabecera del módulo, las importaciones y las
      constantes `TRIAGE_DATASET_PATH` (`evals/datasets/triage_golden.json`), `EXPERIMENT_NAME`
      (`incidentops-triage-evals`), `DEFAULT_TRACKING_URI` (`http://localhost:5000`),
      `RUN_BASELINE` (`triage_rules_baseline`), `RUN_AGENT` (`triage_langgraph_agent`) y
      `DATASET_LABEL`; implementar `load_triage_dataset(dataset_path=None)` que valide lista no
      vacía, objetos con `inputs` y `expectations` como diccionarios, y devuelva filas con **sólo**
      esas dos claves (ni `case_id` ni `category`), fallando con `ValueError` accionable ante JSON
      corrupto o vacío (FR-011, D4).
- [X] T011 [US1] Implementar en `evals/run_triage_eval.py` la variable de módulo `_CLASIFICADOR`,
      `_usar_clasificador(clasificador)` y `predict_fn(incident_id, raw_text)` que devuelva
      exactamente los seis campos de `data-model.md` §3: `Triaje evaluado.severity`,
      `Triaje evaluado.recommended_team`, `Triaje evaluado.component`,
      `Triaje evaluado.strategy`, `Triaje evaluado.rationale` y
      `Triaje evaluado.similar_incident_ids` como **lista** (nunca tupla); sin
      `duplicate_group_key` ni campos de transporte; lanzar `RuntimeError` accionable si no hay
      clasificador activo. La función es de sólo lectura: no persiste, no indexa y no decide
      duplicados (FR-012, D9).
- [X] T012 [US1] Implementar `_construir_scorers(skip_judge)` en `evals/run_triage_eval.py`: con
      `True` devuelve sólo los tres deterministas; con `False` añade
      `build_triage_rationale_judge()`. Debe importar desde `evals.scorers` (T009) y no invocar al
      proveedor en la construcción (FR-017, D7).
- [X] T013 [US1] Implementar en `evals/run_triage_eval.py` los auxiliares
      `_metricas_mean(resultado)` (normaliza a `float` las métricas `*/mean`),
      `_ejecutar_corrida(nombre, parametros, dataset, scorers)` (bloque `mlflow.start_run` con
      `run_name` y `log_params`) y `_imprimir_comparativa(resultados)`: cabecera con el tracking y el
      experimento, tabla con una columna por corrida, `--` para una métrica ausente y aviso por
      `stderr` si no hay ninguna `*/mean`; nunca imprime la clave ni el DSN (FR-018/FR-019, D10;
      `contracts/runner-cli.md` §5).
- [X] T014 [US1] Implementar `main(argv=None)` en `evals/run_triage_eval.py`: `argparse` con
      `--skip-judge`; resolver el tracking desde `MLFLOW_TRACKING_URI` o el default y fijar el
      experimento; salir con `2` si falta `GEMINI_API_KEY` o `resolve_eval_database_url()` es
      inválido **antes** de tocar la base; llamar a `prepare_eval_environment()` **una sola vez**;
      cargar el golden una sola vez; ejecutar secuencialmente `triage_rules_baseline`
      (`RuleBasedTriageClassifier()`) y `triage_langgraph_agent`
      (`LangGraphTriageAgent` sobre `PgVectorIncidentSemanticStore`) con los parámetros de
      `data-model.md` §5 (`Corrida de evaluación.run_name`, `.experiment`, `.dataset`,
      `.dataset_cases`, `.judge`, `.engine`, `.classifier`, `.metrics`, y en la agéntica
      `.candidate_limit=3` y `.min_similarity=0.45`, sin parámetros de recuperación en la base);
      devolver `0` si ambas terminan y `1` ante fallo de tracking, siembra, dataset o evaluación,
      sin comparativa parcial (FR-013 a FR-019, D10/D11; `contracts/runner-cli.md` §3/§6).

**Checkpoint**: `python -m evals.run_triage_eval --skip-judge` registra dos corridas y publica la
tabla de las tres métricas deterministas; la base publica `heuristic_fallback`.

---

## Fase 7: Historia de Usuario 5 — informe sin alterar el de duplicados (Prioridad: P2)

**Goal**: generalizar el inspector por claves para publicar el detalle de triaje conservando
exactamente la salida histórica de duplicados.

**Independent Test**: `uv run pytest tests/test_week4_triage_evals.py::test_render_experiment_markdown_muestra_los_campos_de_triaje -v`
y `uv run pytest tests/test_week4_dedup_evals.py -v` en verde.

- [X] T015 [P] [US5] Añadir en `evals/inspect_eval.py` la detección por claves `_es_triaje(salidas,
      expectativas)` (`severity`/`recommended_team` frente a `is_duplicate`/`duplicate_of`), sin
      mirar el nombre del experimento y sin modificar la rama de duplicados de `_detalle_caso`
      (FR-020, D12; `contracts/inspector-report.md` §2). Puede desarrollarse en paralelo con la fase
      del runner porque es otro archivo.
- [X] T016 [US5] Extender `_linea_sistema`, `_linea_expectativas` y `_detalle_caso` en
      `evals/inspect_eval.py` para el caso de triaje: publicar `data-model.md` §3
      `Triaje evaluado.severity`, `.recommended_team`, `.component`, `.strategy` y
      `.similar_incident_ids`, añadir `rationale` si existe, y conservar el bloque de feedback con
      nombre, valor/error y rationale; en duplicados mantener `is_duplicate`, `duplicate_of`,
      `strategy` y `candidate_ids` con el mismo texto y orden (`data-model.md` §6; FR-020/FR-021).
- [X] T017 [US5] Revisar en `evals/inspect_eval.py` que `render_experiment_markdown` sigue siendo
      una función pura que recibe diccionarios normalizados, que `load_cases` mantiene la agrupación
      por `mlflow.eval.requestId` y que la cabecera, la tabla de corridas y la comparativa `*/mean`
      no cambian; comparar la rama de duplicados con `git diff` para confirmar que no se renombró,
      reordenó ni reescribió (FR-020, `contracts/inspector-report.md` §3/§4).

**Checkpoint**: el informe de triaje publica severidad, equipo, componente, estrategia y similares;
el de duplicados conserva su estructura.

---

## Fase 8: Pruebas de aceptación offline (transversal)

**Propósito**: automatizar `E-01`…`E-05` y las dos pruebas complementarias en un único archivo, sin
Gemini, red, Docker, PostgreSQL ni servidor de MLflow (FR-024/FR-025). Se ejecutan al final de la
cadena por indicación explícita; la etiqueta de cada tarea conserva la historia a la que sirve.

- [X] T018 Crear en `tests/test_week4_triage_evals.py` los dobles y ayudantes compartidos:
      `_golden()` (lee `evals/datasets/triage_golden.json`), `_reportes_de_muestra()` (lee
      `data/sample_incidents.json`), `_RunFalso`, `_AlmacenSemanticoFalso` y
      `_instalar_mlflow_falso(monkeypatch)` que intercepta `evaluate`, `set_experiment`,
      `set_tracking_uri` y `start_run` para registrar nombres de corrida, parámetros y número de
      casos. Deben restaurarse solos al terminar cada prueba (plan §Plan de pruebas offline, D13).
- [X] T019 [US1] Escribir `test_bdd_e01_el_golden_de_triaje_cubre_severidades_y_equipos` en
      `tests/test_week4_triage_evals.py` (docstring con el título de E-01): diez casos únicos,
      `inputs.incident_id == case_id`, severidades `P0`–`P3`, los cinco equipos, los siete
      `raw_text` idénticos a `data/sample_incidents.json` y los tres sintéticos ausentes de él
      (E-01; FR-001 a FR-004).
- [X] T020 [US2] Escribir `test_bdd_e02_los_scorers_de_severidad_y_equipo_publican_yes_o_no` en
      `tests/test_week4_triage_evals.py`: con `@pytest.mark.parametrize`, una severidad discrepante
      da `severity_exact_match = no` y `team_exact_match = yes`, y una de equipo discrepante al
      revés, siempre con rationale no vacío (E-02; FR-005/FR-006).
- [X] T021 [US3] Escribir `test_bdd_e03_el_contrato_y_la_estrategia_rechazan_valores_invalidos` en
      `tests/test_week4_triage_evals.py`: `P0`/equipo válido/`langgraph_agent` da `yes`; `P4`, un
      equipo fuera del catálogo, una estrategia distinta y `heuristic_fallback` (incluso esperado en
      el golden) dan `no` con el motivo (E-03; FR-007).
- [X] T022 [US4] Escribir `test_bdd_e04_el_juez_de_justificacion_se_construye_offline` en
      `tests/test_week4_triage_evals.py`: sin `GEMINI_API_KEY`, `juez.model_dump()` publica modelo
      `gemini:/gemini-3.5-flash-lite`, veredicto `yes`/`no`, `generate_rationale_first=True`,
      `aggregations=["mean"]` y una plantilla que sólo referencia `{{ inputs }}`, `{{ outputs }}` y
      `{{ expectations }}` (E-04; FR-008 a FR-010).
- [X] T023 [US1] Escribir `test_bdd_e05_las_dos_corridas_de_triaje_se_registran_sobre_db_eval` en
      `tests/test_week4_triage_evals.py`: con `monkeypatch` de `GEMINI_API_KEY`, `EVAL_DATABASE_URL`,
      `DATABASE_URL`, `prepare_eval_environment` (contador de una sola llamada) y el MLflow falso,
      `main([])` registra `triage_rules_baseline` y `triage_langgraph_agent` con diez casos,
      `dataset`, `judge`, `engine`, `classifier` y, sólo en la agéntica, `candidate_limit=3` y
      `min_similarity=0.45`; la base publica `heuristic_fallback`; los bytes de `src/` son idénticos
      antes y después (E-05; FR-011 a FR-019).
- [X] T024 [US4] Escribir `test_construir_scorers_omite_solo_el_juez_con_skip_judge` en
      `tests/test_week4_triage_evals.py`: `_construir_scorers(True)` devuelve exactamente los tres
      deterministas y `_construir_scorers(False)` añade el juez, sin invocar al proveedor (FR-017;
      spec US4 escenario 2).
- [X] T025 [US5] Escribir `test_render_experiment_markdown_muestra_los_campos_de_triaje` en
      `tests/test_week4_triage_evals.py`: el Markdown de triaje incluye severidad, equipo,
      componente, estrategia, similares, expectativa y feedback, y el de duplicados conserva
      `is_duplicate`, `duplicate_of`, `strategy` y `candidate_ids` con su formato anterior (FR-020;
      spec US5 escenario 2).

**Checkpoint**: `uv run pytest tests/test_week4_triage_evals.py -v` pasa completo sin clave, red,
Docker, PostgreSQL ni MLflow.

---

## Fase 9: Higiene del artefacto generado

- [X] T026 [P] Confirmar en `.gitignore` las entradas `evals/triage_report.md` y `evals/reports/`
      (añadirlas si faltan) y comprobar con `git status --short` que ningún informe generado queda
      versionado (FR-021, D14).

---

## Fase 10: Validación estática y de suite

- [X] T027 Ejecutar `uv run ruff check src/ evals/ tests/` y corregir cualquier hallazgo en
      `evals/` o `tests/`; no se permite tocar `src/` para silenciar un aviso y `mlflow` debe seguir
      prohibido en `src/domain/`, `src/application/` y `src/adapters/inbound/` (Constitución §VI;
      FR-022).
- [X] T028 Ejecutar `uv run pytest tests/test_week4_triage_evals.py -v` sin `GEMINI_API_KEY`, sin
      red, sin Docker, sin PostgreSQL y sin servidor de MLflow: los cinco escenarios y las dos
      pruebas complementarias deben pasar (FR-024/FR-025).
- [X] T029 Ejecutar `uv run pytest -q` completo, incluida `tests/test_week4_dedup_evals.py`, y
      confirmar que no hay estado compartido ni regresiones en la suite histórica.
- [X] T030 Ejecutar `uv sync --frozen` y `git status --short`: `pyproject.toml` y `uv.lock` sin
      cambios, `src/` sin modificaciones y `evals/triage_report.md` ausente del control de
      versiones (FR-022, D14).

---

## Fase 11: Evidencia de la ejecución completa

**Propósito**: producir la evidencia reproducible del experimento con el runtime de evaluación. No
se ejecuta en la suite offline ni en CI.

- [X] T031 Levantar el entorno de evaluación con `docker compose --profile eval up -d --wait`
      (`docker-compose.yml`) y comprobar que `db-eval` escucha en `5433` con la base
      `incidentops_eval` y `mlflow` en `5000`; el perfil por defecto debe seguir levantando sólo
      `db` y `api` (FR-013/FR-014).
- [X] T032 Validar la conectividad y la siembra con `uv run --env-file .env python -m evals.seed_corpus`
      (`evals/seed_corpus.py`): ocho IDs en `stdout` y `8 incidentes sembrados e indexados.` en
      `stderr`, sin escribir en la base operativa (FR-014/FR-023).
- [X] T033 Ejecutar `uv run --env-file .env python -m evals.run_triage_eval --skip-judge`
      (`evals/run_triage_eval.py`): código `0`, las dos corridas en `incidentops-triage-evals`, tabla
      con las tres métricas deterministas, `judge="skipped"`, y `domain_contract_and_strategy/mean`
      de la línea base en `0.000` (FR-017, quickstart §5).
- [X] T034 Ejecutar `uv run --env-file .env python -m evals.run_triage_eval`
      (`evals/run_triage_eval.py`): código `0`, cuarta métrica `triage_rationale_quality/mean`,
      `judge=gemini:/gemini-3.5-flash-lite` y `candidate_limit`/`min_similarity` sólo en la corrida
      agéntica (FR-018/FR-019, quickstart §6).
- [X] T035 Generar el informe con
      `uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-triage-evals --output evals/triage_report.md`
      (`evals/inspect_eval.py`): comparativa `*/mean` y detalle por caso con severidad, equipo,
      componente, estrategia, similares, rationale, esperado, notas y feedback; verificar que
      `evals/triage_report.md` sigue ignorado (FR-020/FR-021, quickstart §7).
- [X] T036 Regenerar el informe histórico con
      `uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-dedup-evals --output evals/dedup_report.md`
      (`evals/inspect_eval.py`) y comparar estructura y campos con la versión anterior: mismos
      `is_duplicate`, `duplicate_of`, `strategy`, `candidate_ids`, mismo orden y mismo texto
      (FR-020; spec US5 escenario 2).
- [X] T037 Registrar la calibración humana en `EVALS_LOG.md`: fecha `2026-12-07`, modelo del juez,
      golden `evals/datasets/triage_golden.json`, las cuatro métricas de ambas corridas y la muestra
      revisada con su acuerdo; si casi todos los veredictos son `yes`, anotar el Kappa de Cohen y la
      limitación (Constitución §X, quickstart §8, plan §Criterios de Cierre).

---

## Dependencias y orden de ejecución

### Dependencias de fase

- **Setup (Fase 1)**: sin dependencias; congela el alcance.
- **Foundational (Fase 2)**: depende de Setup y **bloquea todas las historias**.
- **US2 (Fase 3)**: depende del golden; produce dos de los cuatro scorers.
- **US3 (Fase 4)**: depende del golden; produce el tercer scorer determinista.
- **US4 (Fase 5)**: depende de US2/US3 sólo para el reexport de `evals/scorers/__init__.py`.
- **US1 (Fase 6)**: depende de T005–T009 (los cuatro scorers y el reexport) y del golden.
- **US5 (Fase 7)**: depende de T003/T004 (contrato del caso) y es independiente del runner.
- **Pruebas offline (Fase 8)**: dependen de T003–T017 completos.
- **`.gitignore` (Fase 9)**: independiente; puede hacerse en paralelo con las pruebas.
- **Validación (Fase 10)**: depende de todas las fases anteriores.
- **Evidencia (Fase 11)**: depende de T027–T030 en verde y del runtime de evaluación.

### Dependencias entre historias

- **US1**: requiere US2 + US3 + US4; no puede comparar sin los scorers ni registrar el parámetro del
  juez.
- **US2** y **US3**: independientes entre sí y de US4; comparten archivo
  `evals/scorers/triage_scorers.py`, por eso van en secuencia.
- **US4**: independiente de US1; su escenario "sin juez" sólo exige que el runner construya la
  lista de scorers.
- **US5**: independiente de US1 a nivel de código, pero su escenario de aceptación se valida con
  datos normalizados, no con el servidor.

### Dentro de cada fase

- Golden completo (T003 → T004) antes de cualquier scorer.
- Scorers antes del reexport (T009) y éste antes del runner (T012).
- Runner de abajo arriba: cargador (T010) → predicción (T011) → scorers (T012) → salida (T013) →
  `main` (T014).
- Inspector: detección (T015) → render (T016) → verificación de compatibilidad (T017).
- Pruebas: dobles (T018) antes de los escenarios; una función por escenario, sin estado compartido.
- Validación y evidencia al final; nunca antes de que la suite esté verde.

---

## Oportunidades de paralelización

- **Setup**: T002 puede ejecutarse junto a T001.
- **Golden**: T003 es paralelizable con T002; T004 no (mismo archivo).
- **Inspector y runner**: T015 (otro archivo) puede desarrollarse en paralelo con T010–T014.
- **`.gitignore`**: T026 puede ejecutarse en paralelo con la fase de pruebas.
- **Dentro de una fase**: no se marcan [P] dos tareas que editan el mismo archivo
  (`triage_scorers.py`, `run_triage_eval.py`, `inspect_eval.py` y
  `tests/test_week4_triage_evals.py`), para evitar conflictos.

### Ejemplo: inspector y runner en paralelo

```text
Tarea A: T010–T014 implementar el runner en evals/run_triage_eval.py
Tarea B: T015 implementar la detección por claves en evals/inspect_eval.py
```

### Ejemplo: higiene en paralelo con las pruebas

```text
Tarea A: T018–T025 escribir y ejecutar la suite offline en tests/test_week4_triage_evals.py
Tarea B: T026 confirmar las entradas del artefacto generado en .gitignore
```

---

## Estrategia de implementación

### MVP primero (US1 con los tres deterministas)

1. Completar Fase 1 (Setup) y Fase 2 (golden).
2. Completar US2, US3 y US4 (scorers y juez).
3. Completar el runner (T010–T014).
4. **Parar y validar** con `uv run --env-file .env python -m evals.run_triage_eval --skip-judge`:
   dos corridas, tres métricas y línea base en `0.000`.
5. Ejecutar E-01, E-02, E-03 y E-05 para demostrar la comparación sin coste de juez.

### Entrega incremental

1. Setup + golden → base estática.
2. Scorers deterministas (US2 + US3) → exactitud y auditoría medibles.
3. Juez (US4) → cuarta métrica cuando haya clave y cuota.
4. Runner (US1) → comparación completa.
5. Inspector (US5) → informe legible sin degradar duplicados.
6. Pruebas offline → bloqueo de regresiones sin infraestructura.
7. Validación + evidencia → PR con informe y `EVALS_LOG.md`.

---

## Notas

- Ninguna tarea modifica `src/`, `pyproject.toml` ni `uv.lock`; importarlos es sólo lectura.
- El golden y el informe son evidencia, no fuentes de verdad del negocio: no se persisten ni se
  editan a mano.
- `heuristic_fallback` es `no` siempre en `domain_contract_and_strategy`; no es un bug de la línea
  base.
- `--skip-judge` conserva el 75 % de las métricas y no invoca al proveedor para el juez; la clave de Gemini sigue siendo necesaria porque la corrida agéntica lo consulta.
- Los diagnósticos van a `stderr`; `stdout` queda para la tabla comparativa y el Markdown.
- En Windows, exportar `$env:PYTHONIOENCODING='utf-8'` antes de ejecutar el runner o el inspector.
- Confirmar cada tarea con su prueba o comando antes de marcarla; no marcar una tarea de evidencia
  sin el archivo generado.
