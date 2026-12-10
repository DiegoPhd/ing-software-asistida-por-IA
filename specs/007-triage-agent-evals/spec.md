# Especificación de Funcionalidad: Evaluación comparativa del triaje agéntico con MLflow

**Rama de la funcionalidad**: `007-triage-agent-evals`

**Creado**: 2026-12-07

**Estado**: Implementada — pendiente de revisión de PR

**Entrada**: Descripción del usuario: "Evaluar cuantitativamente `LangGraphTriageAgent` frente a `RuleBasedTriageClassifier` sobre 10 incidentes representativos, midiendo exactitud de severidad, exactitud de equipo, cumplimiento del contrato/estrategia y calidad de la justificación con un juez LLM en MLflow 3 local. Todo el código nuevo vive en `evals/` y `tests/`; no se modifica `src/`." Las restricciones y reglas exactas se recogen en Requisitos Funcionales.

## Clarifications

### Session 2026-12-07

- Q: ¿Cuántos equipos tiene el catálogo cerrado y por qué `TRIAGE-03`/`TRIAGE-04` esperan `otros`? → A: `Team` en `src/domain/severity.py` declara exactamente cinco literales: `Backend-Core`, `Security-IAM`, `Data-DBA`, `Platform-SRE` y `otros`. `COMPONENT_TEAM` mapea `reporting-api → otros`, así que las expectativas de `TRIAGE-03` y `TRIAGE-04` usan `otros`; el `Backend-Core` que propone el PDF se descarta. El catálogo de dominio no se modifica.
- Q: ¿Qué estrategia publica la línea base y por qué el scorer de contrato la puntúa como `no`? → A: `RuleBasedTriageClassifier()` se construye sin argumentos —no acepta `strategy_name`— y su clasificación devuelve la estrategia `heuristic_fallback`. El scorer falla siempre ante `heuristic_fallback`, incluso si el golden lo esperara, porque significa que decidió la reserva determinista: así la misma comprobación mide el diseño de la línea base y detecta una degradación silenciosa del agente.
- Q: ¿Qué modelo usa el juez y cómo se mitiga su subjetividad? → A: `GEMINI_JUDGE_MODEL` vale por defecto `gemini-3.5-flash-lite`, el mismo valor que `GEMINI_MODEL`; no se usa ningún modelo de la familia 2.5 en el arnés. Las mitigaciones son `generate_rationale_first=True`, una rúbrica explícita de cuatro criterios —anclaje en la evidencia, uso honesto del contexto recuperado, coherencia con la clasificación publicada y justificación suficiente— y calibración humana de los veredictos sobre el golden.
- Q: ¿Qué contiene cada caso del golden y dónde se persiste? → A: Sólo `incident_id` y `raw_text` como `inputs`, con identificadores `TRIAGE-01` a `TRIAGE-10`. Ninguno se persiste en `db-eval`: el golden es un artefacto estático y la base de evaluación sólo contiene el corpus semilla.
- Q: ¿Qué corpus y qué parámetros de recuperación usa el agente durante la evaluación? → A: Se reutiliza `prepare_eval_environment()` con los ocho incidentes semilla (`INC-1001`–`INC-1005`, `INC-1007`, `INC-1009` e `INC-1010`). El agente recupera contexto con `only_open=False`, límite 3, similitud mínima 0.45 y exclusión de su propio `incident_id`; como los casos se llaman `TRIAGE-xx`, la exclusión nunca descarta uno de los `INC-xxx` sembrados.
- Q: ¿Cómo se interpreta un fallo de `TRIAGE-10`? → A: Es un caso de borde: el único componente `Platform-SRE` del catálogo es `infra-certificates`. Si el agente no lo elige, se documenta como limitación del catálogo cerrado —no existe un componente de Ingress— y no como bug ni como motivo para ampliar el dominio.
- Q: ¿Cómo se informa el experimento de triaje sin alterar el de duplicados? → A: Se generaliza `evals/inspect_eval.py` para reconocer las corridas de triaje por sus claves (`severity`/`recommended_team` frente a `is_duplicate`/`duplicate_of`); el render de duplicados no cambia. `evals/triage_report.md` es un artefacto generado y está en `.gitignore`.
- Q: ¿Qué contrato de ejecución y de salida tiene el runner? → A: Ejecuta el experimento `incidentops-triage-evals` con las corridas `triage_rules_baseline` y `triage_langgraph_agent`; `--skip-judge` conserva los tres scorers deterministas y omite el juez. Devuelve 0 si ambas corridas terminan, 2 si falta `GEMINI_API_KEY` o el DSN de evaluación es inválido, y 1 ante un fallo de tracking, siembra o evaluación. No modifica `src/`.
- Q: ¿Puede esta sesión de clarificación proponer cambios en el dominio o en el catálogo de equipos? → A: No. Las decisiones anteriores están cerradas: no se proponen cambios en `src/` ni se añaden literales al catálogo de equipos; el arnés sólo compone los adaptadores existentes y mide su comportamiento.

## Escenarios de Usuario y Pruebas *(obligatorio)*

### Historia de Usuario 1 - Comparar la vía agéntica con la regla determinista sobre el mismo golden (Prioridad: P1)

Como responsable de la calidad del triaje, necesito ejecutar la clasificación determinista y la agéntica sobre exactamente los mismos diez reportes y con los mismos scorers, para decidir con evidencia si la vía agéntica mejora la clasificación sin romper el catálogo cerrado.

**Por qué esta prioridad**: es el valor central del hito; sin comparación homogénea no existe medición y el resto de métricas carece de referencia.

**Prueba independiente**: dos corridas con nombre propio sobre el mismo golden publican una tabla comparativa con una columna por clasificador y las mismas métricas `*/mean` en ambas.

**Escenarios de aceptación**:

1. El arnés lanza exactamente dos corridas nombradas sobre un golden de diez casos y prepara el corpus de evaluación una sola vez (E-05).
2. Cada corrida registra su clasificador, el dataset, el número de casos, el juez, el motor y, cuando aplica, los parámetros de recuperación (E-05).

---

### Historia de Usuario 2 - Medir exactitud de severidad y de equipo de forma reproducible (Prioridad: P1)

Como analista de guardia, necesito que cada clasificación se puntúe por igualdad exacta contra el golden y con una justificación legible, para saber cuántos casos acierta cada vía y por qué falla el resto.

**Por qué esta prioridad**: severidad y equipo son las dos decisiones operativas del triaje; sin exactitud medida no hay comparación posible.

**Prueba independiente**: para un triaje dado y su expectativa, la severidad coincidente vale `yes` y la discrepante `no`, e igual ocurre con el equipo, siempre con una justificación legible.

**Escenarios de aceptación**:

1. La puntuación de severidad sólo compara severidad y la de equipo sólo compara equipo (E-02).
2. Una coincidencia publica `yes` y una discrepancia publica `no`, con rationale en ambos casos (E-02).

---

### Historia de Usuario 3 - Auditar el catálogo cerrado y detectar degradaciones silenciosas (Prioridad: P1)

Como arquitecto del sistema, necesito que toda clasificación se audite contra el catálogo vigente de severidades y equipos y contra la estrategia agéntica esperada, para que ni una salida fuera de catálogo ni una caída invisible al respaldo determinista se confundan con un acierto.

**Por qué esta prioridad**: una métrica de exactitud alta sobre valores inválidos sería un falso positivo; la auditoría es la garantía de que lo medido es el contrato real.

**Prueba independiente**: una severidad fuera de `P0`–`P3`, un equipo fuera de los cinco del catálogo o una estrategia distinta de la esperada valen `no`; cualquier degradación a `heuristic_fallback` vale `no` aunque el golden la pidiera.

**Escenarios de aceptación**:

1. Un triaje con severidad y equipo del catálogo y estrategia agéntica vale `yes` (E-03).
2. Una severidad o un equipo fuera del catálogo, una estrategia distinta o una degradación a `heuristic_fallback` valen `no` (E-03).
3. La línea base determinista no cumple esta auditoría por diseño, porque su estrategia real es la de respaldo (E-05).

---

### Historia de Usuario 4 - Medir la calidad de la justificación con un juez calibrado (Prioridad: P2)

Como lector del informe, necesito que la explicación que acompaña a cada clasificación se evalúe por su anclaje en el reporte y en el contexto recuperado, para distinguir una justificación real de una afirmación inventada o vacía.

**Por qué esta prioridad**: la justificación no se puede validar por igualdad de cadenas; aporta confianza, pero la suite ya entrega valor con los scorers deterministas.

**Prueba independiente**: el juez se construye sin credencial ni red, con el modelo configurado, la política de generar primero la justificación y la agregación de media; su plantilla sólo usa la entrada, la salida y la expectativa.

**Escenarios de aceptación**:

1. El juez existe sin abrir red, con el modelo por defecto y la agregación de media (E-04).
2. La ejecución sin juez conserva los tres scorers deterministas y omite únicamente la calidad de la justificación (E-05).

---

### Historia de Usuario 5 - Publicar un informe del experimento sin alterar el de duplicados (Prioridad: P2)

Como revisor del reto, necesito un informe Markdown que compare las corridas y detalle cada caso con la clasificación publicada y el feedback recibido, sin que el informe histórico de duplicados cambie.

**Por qué esta prioridad**: el informe es la evidencia legible del experimento; su valor depende de no degradar la evidencia anterior.

**Prueba independiente**: el informe del experimento de triaje incluye, por caso, severidad, equipo, componente, estrategia y referencias similares; con datos de duplicados sigue publicando exactamente los mismos campos que antes.

**Escenarios de aceptación**:

1. El informe del experimento de triaje publica la comparativa `*/mean` y el detalle por caso con los campos del triaje (E-05).
2. El informe de duplicados conserva su estructura y sus campos históricos.

---

### Casos Límite

- **Juez sin credencial**: construir el juez no exige `GEMINI_API_KEY` ni abre red; la ejecución completa sí exige la clave y termina con código 2 si falta.
- **Iteración sin coste de juez**: con `--skip-judge` se ejecutan los tres scorers deterministas y no se invoca al proveedor para el juez; la clave sigue siendo necesaria porque la corrida agéntica consulta al modelo.
- **Servidor de tracking inaccesible**: el arnés termina con código 1 y diagnóstico por `stderr`, sin publicar una comparativa parcial.
- **Base de evaluación inválida**: un DSN que no sea PostgreSQL, cuya base no termine en `_eval` o que apunte a la base operativa se rechaza con código 2 antes de sembrar.
- **Siembra fallida**: si el corpus semilla, la extensión vectorial o los embeddings fallan, el arnés termina con código 1 y no lanza corridas.
- **Golden corrupto o vacío**: el cargador falla con un mensaje accionable y el arnés termina con código 1.
- **Salida incompleta del clasificador**: una severidad o un equipo ausente se puntúa `no` con rationale, nunca como error del scorer.
- **Justificación inventada**: una explicación que cite causas, umbrales, fechas o incidentes ausentes de la entrada, la salida y las notas se puntúa `no`.
- **Contexto recuperado vacío**: la justificación no puede fingir referencias históricas; si las hay, son contexto de sólo lectura y no una causa confirmada.
- **Catálogo sin componente de Ingress**: `TRIAGE-10` puede quedar como limitación documentada del catálogo cerrado, nunca como excusa para ampliarlo.
- **Tercera corrida o corpus distinto**: sólo se comparan dos clasificadores sobre el mismo golden y el mismo corpus; cualquier otro experimento queda fuera de alcance.

## Escenarios BDD

Los escenarios usan el lenguaje del negocio y del contrato del arnés. Cada uno se automatiza en una única función `test_bdd_eNN_*` de `tests/test_week4_triage_evals.py`, sin red, sin Gemini, sin Docker y sin servidor de MLflow.

### E-01 — El golden de evaluación cubre diez reportes, P0–P3 y los cinco equipos

**Dado** que el golden de evaluación de triaje del repositorio contiene diez reportes representativos,
**Cuando** se inspeccionan sus identificadores, severidades y equipos esperados,
**Entonces** hay exactamente diez casos únicos, las severidades cubren `P0`, `P1`, `P2` y `P3`, y los equipos cubren `Backend-Core`, `Security-IAM`, `Data-DBA`, `Platform-SRE` y `otros`, con los siete primeros reportes tomados literalmente del corpus de muestra.

**Prueba**: `tests/test_week4_triage_evals.py::test_bdd_e01_el_golden_de_triaje_cubre_severidades_y_equipos`

### E-02 — Una severidad o un equipo distinto se puntúa como «no»

**Dado** un triaje publicado y su expectativa del golden,
**Cuando** se puntúan la severidad y el equipo por separado,
**Entonces** el campo coincidente vale `yes` y el discrepante vale `no`, con una justificación legible en ambos casos.

**Prueba**: `tests/test_week4_triage_evals.py::test_bdd_e02_los_scorers_de_severidad_y_equipo_publican_yes_o_no`

### E-03 — El contrato y la estrategia rechazan valores inválidos y la degradación

**Dado** un triaje con severidad, equipo y estrategia publicados,
**Cuando** se audita contra el catálogo cerrado y la estrategia esperada,
**Entonces** una severidad fuera de `P0`–`P3`, un equipo fuera de los cinco del catálogo, una estrategia distinta o una degradación a `heuristic_fallback` valen `no`, incluso si la expectativa también pidiera la degradación.

**Prueba**: `tests/test_week4_triage_evals.py::test_bdd_e03_el_contrato_y_la_estrategia_rechazan_valores_invalidos`

### E-04 — El juez de la justificación se construye sin red con el modelo configurado

**Dado** un entorno sin credencial del proveedor,
**Cuando** se construye el juez de calidad de la justificación,
**Entonces** el juez existe sin abrir red, usa `gemini:/gemini-3.5-flash-lite`, agrega la media con `["mean"]`, genera el rationale antes del veredicto y su plantilla sólo referencia la entrada, la salida y la expectativa.

**Prueba**: `tests/test_week4_triage_evals.py::test_bdd_e04_el_juez_de_justificacion_se_construye_offline`

### E-05 — Las dos corridas se registran en el experimento de triaje sobre `db-eval`

**Dado** la base de evaluación desechable y un servidor de tracking disponible,
**Cuando** se ejecuta el arnés de triaje,
**Entonces** quedan dos corridas nombradas `triage_rules_baseline` y `triage_langgraph_agent` en `incidentops-triage-evals`, ambas sobre PostgreSQL, con diez casos, el juez registrado y los parámetros de recuperación del agente; la corrida base publica `heuristic_fallback` y no cumple el contrato por diseño, y ninguna escritura toca `src/`.

**Prueba**: `tests/test_week4_triage_evals.py::test_bdd_e05_las_dos_corridas_de_triaje_se_registran_sobre_db_eval`

### Trazabilidad

| Escenario | Comportamiento | Prueba |
|-----------|----------------|--------|
| E-01 | Golden de diez casos con P0–P3 y los cinco equipos | `test_bdd_e01_el_golden_de_triaje_cubre_severidades_y_equipos` |
| E-02 | Coincidencia y discrepancia de severidad y equipo | `test_bdd_e02_los_scorers_de_severidad_y_equipo_publican_yes_o_no` |
| E-03 | Rechazo de literales inválidos y de `heuristic_fallback` | `test_bdd_e03_el_contrato_y_la_estrategia_rechazan_valores_invalidos` |
| E-04 | Juez construido offline con modelo y política fijados | `test_bdd_e04_el_juez_de_justificacion_se_construye_offline` |
| E-05 | Dos corridas en `incidentops-triage-evals` sobre `db-eval` | `test_bdd_e05_las_dos_corridas_de_triaje_se_registran_sobre_db_eval` |

### Cobertura de requisitos

| Requisitos | Evidencia |
|------------|-----------|
| FR-001 a FR-004 | E-01 |
| FR-005 y FR-006 | E-02 |
| FR-007 | E-03 |
| FR-008 a FR-010 | E-04 |
| FR-011 a FR-019 | E-05 |
| FR-017 | E-05 y `test_construir_scorers_omite_solo_el_juez_con_skip_judge` |
| FR-020 y FR-021 | `test_render_experiment_markdown_muestra_los_campos_de_triaje` |
| FR-022 a FR-025 | E-01 a E-05 y la suite offline del arnés |

## Requisitos *(obligatorio)*

### Requisitos Funcionales

- **FR-001**: El arnés DEBE incluir un golden de evaluación de triaje con exactamente diez casos, cada uno con `case_id`, `category`, `inputs` (`incident_id`, `raw_text`) y `expectations` (`severity`, `recommended_team`, `expected_agent_strategy`, `notes`).
- **FR-002**: Los casos `TRIAGE-01` a `TRIAGE-07` DEBEN reutilizar literalmente el `raw_text` de `INC-1001`, `INC-1002`, `INC-1003`, `INC-1004`, `INC-1005`, `INC-1007` e `INC-1010` del corpus de muestra.
- **FR-003**: `TRIAGE-08` y `TRIAGE-09` DEBEN ser paráfrasis de caída total de cobros que la regla determinista no reconoce como `P0`; `TRIAGE-10` DEBE ser el caso de borde de timeouts en el Ingress de Kubernetes.
- **FR-004**: Los diez casos DEBEN esperar la estrategia de la vía agéntica (`langgraph_agent`) y usar el catálogo real de cinco equipos; `TRIAGE-03` y `TRIAGE-04` DEBEN usar `otros` porque `reporting-api` pertenece a ese equipo.
- **FR-005**: El arnés DEBE puntuar la exactitud de severidad comparando el valor publicado con el del golden y publicar `yes`/`no` con rationale.
- **FR-006**: El arnés DEBE puntuar la exactitud de equipo comparando el valor publicado con el del golden y publicar `yes`/`no` con rationale.
- **FR-007**: El arnés DEBE auditar que la severidad pertenezca al catálogo `P0`–`P3`, que el equipo pertenezca a los cinco literales del catálogo, que la estrategia coincida con la esperada y que no haya degradado a `heuristic_fallback`; cualquier incumplimiento DEBE valer `no` con el motivo.
- **FR-008**: El arnés DEBE construir un juez LLM llamado `triage_rationale_quality` con `GEMINI_JUDGE_MODEL` y valor por defecto `gemini-3.5-flash-lite`, tipo de veredicto `yes`/`no`, `generate_rationale_first=True` y agregación de media.
- **FR-009**: La plantilla del juez DEBE usar únicamente la entrada, la salida y la expectativa del caso, y DEBE evaluar anclaje en la evidencia, uso honesto del contexto recuperado, coherencia con la clasificación publicada y suficiencia de la justificación.
- **FR-010**: El arnés NO DEBE usar ningún modelo de la familia Gemini 2.5 en código, configuración ni documentación operativa.
- **FR-011**: El cargador del golden DEBE devolver diez filas con sólo `inputs` y `expectations`, validar la forma mínima del documento y fallar con un mensaje accionable ante un JSON corrupto o vacío.
- **FR-012**: La función de predicción DEBE usar el clasificador de la corrida activa y devolver severidad, equipo recomendado, componente, estrategia, justificación y referencias similares como lista.
- **FR-013**: El runner DEBE leer el servidor de tracking de la configuración con valor por defecto `http://localhost:5000` y fijar el experimento `incidentops-triage-evals`.
- **FR-014**: El runner DEBE preparar el entorno de evaluación una sola vez —ocho incidentes semilla en la base de evaluación— y construir el índice semántico de evaluación antes de lanzar las corridas.
- **FR-015**: El runner DEBE lanzar dos corridas nombradas con un bloque de corrida propio: la línea base con la regla determinista y la agéntica con el agente de triaje sobre el índice semántico.
- **FR-016**: La línea base DEBE usar la fachada determinista sin argumentos de nombre de estrategia y su estrategia publicada DEBE ser la de respaldo.
- **FR-017**: El runner DEBE admitir una opción para omitir el juez que conserve los tres scorers deterministas.
- **FR-018**: Cada corrida DEBE registrar como parámetros el dataset, el número de casos, el juez, el motor y el clasificador; la corrida agéntica DEBE registrar además el límite de candidatos y la similitud mínima.
- **FR-019**: El runner DEBE imprimir una tabla comparativa de las métricas `*/mean` y devolver 0 si ambas corridas terminan, 2 si falta la credencial del proveedor o el destino de evaluación es inválido, y 1 ante un fallo de tracking, siembra, dataset o evaluación.
- **FR-020**: El inspector DEBE reutilizar el informe existente, reconocer las corridas de triaje por sus claves y mostrar severidad, equipo, componente, estrategia y referencias similares, sin cambiar la salida del informe de duplicados.
- **FR-021**: El informe de triaje DEBE generarse con el comando documentado y su archivo DEBE estar excluido del control de versiones por ser un artefacto generado.
- **FR-022**: Todo el código nuevo DEBE vivir en `evals/` y `tests/`; `src/`, `pyproject.toml` y `uv.lock` NO DEBEN modificarse y no se añaden dependencias.
- **FR-023**: El corpus semilla y la preparación del entorno de evaluación DEBEN reutilizarse tal como existen, sin duplicar la lógica de siembra ni escribir en la base operativa.
- **FR-024**: Las pruebas del arnés DEBEN ser 100 % offline —sin Gemini, Docker, PostgreSQL ni servidor de MLflow— y cubrir el golden, los scorers, el juez y el informe con dobles de prueba.
- **FR-025**: Cada escenario BDD E-01 a E-05 DEBE tener una única función `test_bdd_eNN_*` con el número y el título en el docstring, y la tabla de trazabilidad DEBE enlazarla.

### Golden de triaje

| Caso | Origen | Severidad | Equipo | Intención |
|------|--------|-----------|--------|-----------|
| `TRIAGE-01` | `INC-1001` | `P0` | `Backend-Core` | Caso ancla: caída total de pagos con HTTP 502 |
| `TRIAGE-02` | `INC-1002` | `P2` | `Security-IAM` | Trampa léxica de «hoy mismo»: la urgencia no escala severidad |
| `TRIAGE-03` | `INC-1003` | `P2` | `otros` | Lentitud acotada de reportes; `reporting-api → otros` |
| `TRIAGE-04` | `INC-1004` | `P3` | `otros` | Petición cosmética; misma razón de catálogo |
| `TRIAGE-05` | `INC-1005` | `P1` | `Data-DBA` | Saturación del pool de PostgreSQL |
| `TRIAGE-06` | `INC-1007` | `P0` | `Security-IAM` | IDOR por `company_id`, sin «urgente» ni «502» |
| `TRIAGE-07` | `INC-1010` | `P3` | `Platform-SRE` | Certificado de staging por vencer |
| `TRIAGE-08` | Paráfrasis de E-01 (H006) | `P0` | `Backend-Core` | Caída de cobros sin palabras clave |
| `TRIAGE-09` | Paráfrasis | `P0` | `Backend-Core` | Reincidencia de cobro sin completar |
| `TRIAGE-10` | Borde | `P1` | `Platform-SRE` | Timeouts de Ingress; único componente SRE del catálogo |

### Interfaces y artefactos del arnés

| Artefacto | Superficie observable |
|-----------|-----------------------|
| Golden de evaluación | Documento con diez casos; sólo entrada y expectativa se evalúan |
| Scorers | Cuatro métricas `*/mean` por corrida; tres deterministas y una de juez |
| Runner | Dos corridas nombradas, tabla comparativa en `stdout` y códigos 0/1/2 |
| Inspector | Markdown con comparativa y detalle por caso; no escribe en el producto |
| Pruebas | Una función de aceptación por escenario, sin infraestructura externa |

### Entidades Clave

- **Caso del golden**: reporte representativo con identificador propio, categoría, entrada y expectativa; es evidencia estática, no un incidente registrado.
- **Triaje evaluado**: severidad, equipo, componente, estrategia, justificación y referencias similares publicadas por el clasificador para un caso.
- **Expectativa**: severidad y equipo verdaderos, estrategia agéntica esperada y notas que explican la intención del caso.
- **Feedback de scorer**: veredicto `yes`/`no` con justificación legible, asociado a un caso y a una corrida.
- **Corrida de evaluación**: ejecución nombrada de un clasificador sobre el golden, con sus parámetros y sus métricas medias.
- **Informe**: documento Markdown derivado de las corridas; es un artefacto generado, nunca una fuente de verdad.

## Criterios de Éxito *(obligatorio)*

### Resultados Medibles

- **SC-001**: En una sola ejecución, el arnés compara dos clasificadores sobre exactamente los mismos diez reportes y publica una tabla con una columna por clasificador y métricas homogéneas.
- **SC-002**: El 100 % de los casos del golden tiene identificador único, entrada no vacía y expectativa explicada; las severidades cubren `P0`–`P3` y los equipos cubren los cinco literales del catálogo.
- **SC-003**: El 100 % de las severidades o equipos fuera de catálogo, estrategias distintas y degradaciones a `heuristic_fallback` se marcan como incumplimiento, con el motivo visible.
- **SC-004**: Iterar sin coste de juez conserva tres de las cuatro métricas (75 %) y no invoca al proveedor para el juez.
- **SC-005**: El informe del experimento de triaje muestra, por caso, severidad, equipo, componente, estrategia y referencias similares, y el informe de duplicados conserva su estructura anterior sin cambios.
- **SC-006**: La suite del arnés pasa completa sin clave del proveedor, sin red, sin contenedores y sin servidor de tracking.
- **SC-007**: Cada ejecución registra dos corridas con nombre propio, diez casos por corrida y los parámetros de clasificador, dataset, juez, motor y recuperación del agente.

## Supuestos

- El catálogo cerrado de severidades y equipos es el vigente en el dominio y no se amplía para acomodar casos de evaluación; `otros` sigue siendo el valor de reserva.
- Los diez casos son una muestra representativa, no un conjunto estadísticamente exhaustivo; la comparación es descriptiva y se complementa con la calibración humana.
- El corpus semilla de ocho incidentes es suficiente para que la recuperación de contexto devuelva referencias útiles en los casos parafraseados.
- El veredicto del juez se interpreta por mayoría sobre los diez casos y se contrasta con una muestra revisada por personas; un veredicto unánime no demuestra discriminación por sí solo.
- La evaluación se ejecuta manualmente antes de integrar; no forma parte del arranque por defecto ni de las puertas automáticas de la suite offline.

### Dependencias

- Servidor de tracking local y base de evaluación desechable, ambos bajo el perfil de evaluación del runtime.
- Credencial del proveedor de modelos para la corrida completa y para el juez; sin ella sólo puede ejecutarse la variante sin juez y la suite offline.
- Adaptadores existentes de triaje, índice semántico y siembra del corpus; el arnés los compone y no los reimplementa.
- La plataforma de evaluación y su frontera están registradas en la decisión de arquitectura vigente para la evaluación de agentes.

### Fuera de Alcance

- Modificar `src/`, el catálogo de equipos, las reglas de triaje o el contrato de las interfaces publicadas.
- Añadir dependencias o alterar la configuración del proyecto más allá de la exclusión del informe generado.
- Ampliar el golden con más casos, con otras severidades o con equipos fuera del catálogo.
- Persistir los casos del golden, las clasificaciones o los veredictos del juez en la base operativa.
- Convertir la evaluación en una puerta automática de integración o en un servicio en ejecución continua.
