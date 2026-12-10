# Modelo de Datos · Evaluación comparativa del triaje agéntico (H007)

**Fecha**: 2026-12-07 | **Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) |
**Contratos**: [contracts/](./contracts/)

H007 **no añade tablas, columnas ni migraciones**. El golden es un archivo estático, las
clasificaciones y los veredictos viven en las trazas de MLflow y el informe es un artefacto
generado. Este documento describe los objetos que atraviesan el arnés y la forma observable de sus
contratos; no son entidades de dominio ni se persisten en `incidents`.

```mermaid
flowchart LR
    G["Caso del golden<br/>TRIAGE-01…10"] -->|inputs| P["predict_fn<br/>clasificador activo"]
    P -->|outputs| T["Triaje evaluado"]
    G -->|expectations| E["Expectativa"]
    T --> S["Scorers deterministas<br/>+ juez LLM"]
    E --> S
    S -->|feedback yes/no| R["Corrida de evaluación"]
    R -->|métricas */mean y trazas| I["Informe Markdown"]
```

## 1. Caso del golden

Unidad estática de `evals/datasets/triage_golden.json`. Es evidencia de evaluación, no un incidente
registrado.

| Campo | Tipo | Obligatorio | Regla |
|---|---|---:|---|
| `case_id` | string | Sí | `TRIAGE-01`…`TRIAGE-10`, único y no vacío |
| `category` | string | Sí | Etiqueta legible de la intención del caso; no se publica como input |
| `inputs` | object | Sí | Sólo `incident_id` y `raw_text` llegan a `predict_fn` |
| `inputs.incident_id` | string | Sí | Igual a `case_id`; no vacío |
| `inputs.raw_text` | string | Sí | Texto no vacío; el de `TRIAGE-01`…`07` es literal del corpus de muestra |
| `expectations` | object | Sí | Ver §2 |
| `expectations.severity` | `"P0"` \| `"P1"` \| `"P2"` \| `"P3"` | Sí | Catálogo cerrado del dominio |
| `expectations.recommended_team` | string | Sí | Uno de los cinco equipos del catálogo |
| `expectations.expected_agent_strategy` | string | Sí | `"langgraph_agent"` en los diez casos |
| `expectations.notes` | string | Sí | Explica la intención; el juez puede usarla como evidencia |

**Invariantes**

- Hay exactamente diez casos y diez `incident_id` únicos.
- Las severidades cubren `P0`, `P1`, `P2` y `P3`; los equipos cubren `Backend-Core`,
  `Security-IAM`, `Data-DBA`, `Platform-SRE` y `otros`.
- Los siete primeros `raw_text` coinciden literalmente con `INC-1001`, `INC-1002`, `INC-1003`,
  `INC-1004`, `INC-1005`, `INC-1007` e `INC-1010` de `data/sample_incidents.json`.
- `TRIAGE-08` y `TRIAGE-09` no aparecen en el corpus de muestra; `TRIAGE-10` es el borde de Ingress.
- `TRIAGE-03` y `TRIAGE-04` esperan `otros` porque `reporting-api` pertenece a ese equipo;
  `TRIAGE-10` espera `Platform-SRE` porque el único componente de ese equipo es
  `infra-certificates`.
- Ningún caso se persiste en `db-eval` ni en la base operativa.

## 2. Expectativa

Subdocumento de `expectations`. Es la verdad de referencia del caso y la única fuente que el juez
puede citar además de la entrada y la salida.

| Campo | Tipo | Significado |
|---|---|---|
| `severity` | `SeverityLevel` | Severidad verdadera por impacto |
| `recommended_team` | `Team` | Equipo responsable según el catálogo real |
| `expected_agent_strategy` | string | Estrategia que debe publicar la vía agéntica; `langgraph_agent` |
| `notes` | string | Justificación de la expectativa y limitaciones conocidas |

`notes` no se publica como clave de fila, pero viaja dentro de `expectations` y el juez la recibe.
Una expectativa vacía o ausente invalida el caso en el cargador.

## 3. Triaje evaluado

Salida de `predict_fn` para un caso. Es el documento que consume cada scorer y que el inspector
publica en el detalle.

| Campo | Tipo JSON | Obligatorio | Origen | Regla |
|---|---|---:|---|---|
| `severity` | string | Sí | `TriageResult.severity` | `P0`–`P3` |
| `recommended_team` | string | Sí | `TriageResult.recommended_team` | Cinco equipos del catálogo |
| `component` | string | Sí | `TriageResult.component` | Clave de `COMPONENT_TEAM` |
| `strategy` | string | Sí | `TriageResult.strategy` | `langgraph_agent` o `heuristic_fallback` |
| `rationale` | string | Sí | `TriageResult.rationale` | Texto legible; puede ser vacío sólo si el clasificador lo devuelve así |
| `similar_incident_ids` | array de string | Sí | `TriageResult.similar_incident_ids` | Lista, no tupla; ≤ 3, sin repetir, sin el propio id |

**Invariantes**

- El documento se construye con el clasificador de la corrida activa, nunca con uno nuevo por caso.
- No incluye `duplicate_group_key`: el triaje evaluado no decide duplicados.
- `similar_incident_ids` se serializa como lista para que MLflow la registre sin conversiones.
- Una salida incompleta se puntúa `no` con rationale; no se convierte en un error del scorer.

## 4. Feedback de scorer

Resultado de un scorer para un caso y una corrida. En MLflow es un `Feedback` con valor `"yes"` o
`"no"` y un rationale legible.

| Campo | Tipo | Regla |
|---|---|---|
| `name` | string | `severity_exact_match`, `team_exact_match`, `domain_contract_and_strategy` o `triage_rationale_quality` |
| `value` | `"yes"` \| `"no"` | Veredicto; MLflow lo agrega como 1/0 |
| `rationale` | string | Explica el veredicto y cita los valores comparados; nunca vacío en los deterministas |
| `error` | string \| null | Sólo si MLflow marca un error del juez; el arnés no lo produce por claves ausentes |

### 4.1 Matriz de veredictos

| Situación | Severidad | Equipo | Contrato | Juez |
|---|---|---|---|---|
| Severidad y equipo coinciden, catálogo y estrategia válidos, rationale anclado | `yes` | `yes` | `yes` | `yes` |
| Severidad distinta, resto correcto | `no` | `yes` | `yes` | según rationale |
| Equipo distinto, resto correcto | `yes` | `no` | `yes` | según rationale |
| Severidad o equipo fuera del catálogo | `no` | `no` | `no` | según rationale |
| Estrategia distinta de `langgraph_agent` | — | — | `no` | según rationale |
| `strategy="heuristic_fallback"` | — | — | `no` siempre | según rationale |
| Salida incompleta | `no` | `no` | `no` | `no` si la justificación falta |
| Rationale inventado o vacío | — | — | — | `no` |

Un guion significa que el scorer no opina sobre ese campo; la métrica es independiente.

### 4.2 Agregación

| Métrica publicada | Scorer | Significado |
|---|---|---|
| `severity_exact_match/mean` | `severity_exact_match` | Proporción de severidades exactas |
| `team_exact_match/mean` | `team_exact_match` | Proporción de equipos exactos |
| `domain_contract_and_strategy/mean` | `domain_contract_and_strategy` | Proporción de casos con catálogo y estrategia válidos; `0.0` en la línea base por diseño |
| `triage_rationale_quality/mean` | juez | Proporción de justificaciones aceptadas; ausente con `--skip-judge` |

La media se calcula sobre los diez casos. MLflow convierte `"yes"`/`"no"` en 1/0 y el runner
normaliza los valores a `float` para imprimir la tabla.

## 5. Corrida de evaluación

Ejecución nombrada de un clasificador sobre el golden. Vive en MLflow, no en una tabla propia.

| Campo | Tipo | Regla |
|---|---|---|
| `run_name` | string | `triage_rules_baseline` o `triage_langgraph_agent`, único por ejecución |
| `experiment` | string | `incidentops-triage-evals` |
| `dataset` | string | `evals/datasets/triage_golden.json` |
| `dataset_cases` | int | `10` |
| `judge` | string | `gemini:/gemini-3.5-flash-lite` o `skipped` |
| `engine` | string | `postgresql` |
| `classifier` | string | `RuleBasedTriageClassifier` o `LangGraphTriageAgent` |
| `candidate_limit` | int | `3`; sólo en la corrida agéntica |
| `min_similarity` | float | `0.45`; sólo en la corrida agéntica |
| `metrics` | map | Métricas `*/mean` de §4.2 |

**Invariantes**

- Las dos corridas usan el mismo golden, el mismo corpus sembrado y los mismos scorers.
- La corrida base no registra parámetros de recuperación.
- La preparación de `db-eval` ocurre una sola vez por invocación, antes de ambas corridas.
- Ninguna corrida escribe en `incidents` de la base operativa.
- Una corrida fallida no produce una comparativa parcial: el runner termina con código 1.

## 6. Informe

Documento Markdown derivado de las corridas. Es un artefacto generado, nunca una fuente de verdad.

| Sección | Contenido | Regla |
|---|---|---|
| Cabecera | `# Experimento \`incidentops-triage-evals\`` | Nombre del experimento |
| Corridas | Tabla con `run_name`, `run_id`, inicio y estado | La más reciente de cada nombre |
| Comparativa | Tabla de métricas `*/mean` con una columna por corrida | Celdas `--` si falta la métrica |
| Detalle | Un bloque por caso con sistema, rationale, esperado, notas y feedback | Ordenado por `incident_id` |

En el detalle de triaje, la línea de sistema publica `severity`, `recommended_team`, `component`,
`strategy` y `similar_incident_ids`. En el de duplicados se conservan `is_duplicate`,
`duplicate_of`, `strategy` y `candidate_ids`, sin cambios de texto ni de orden.

**Trazas**

MLflow 3.18 no persiste la traza de `predict_fn`; las evaluaciones cuelgan de la traza de la llamada
al modelo o del embedding del mismo caso. El informe agrupa por `mlflow.eval.requestId`, usa la
traza del caso si existe y, si no, advierte y recupera el `incident_id` del prompt. La ausencia de
traza no invalida la tabla de métricas.

## 7. Persistencia y ciclo de vida

| Dato | ¿Se persiste? | Dónde |
|---|---|---|
| Casos del golden | No (archivo versionado) | `evals/datasets/triage_golden.json` |
| Corpus semilla | Sí, en la base desechable | `incidents` de `db-eval` |
| Índice semántico | Sí, proyección derivada | `incident_embeddings` de `db-eval` |
| Triaje evaluado | No en tablas; queda en trazas | MLflow |
| Feedback y expectativas | No en tablas; quedan en trazas | MLflow |
| Métricas y parámetros | Sí | MLflow (SQLite del contenedor) |
| Informe | No (artefacto generado) | `evals/triage_report.md`, ignorado por Git |

### 7.1 Transiciones de una ejecución

```mermaid
stateDiagram-v2
    [*] --> Validando
    Validando --> ErrorConfiguracion: falta clave o DSN inválido
    Validando --> Preparando: configuración válida
    Preparando --> ErrorPreparacion: siembra o índice fallan
    Preparando --> Evaluando: corpus listo
    Evaluando --> CorridaBase
    CorridaBase --> CorridaAgente: métricas registradas
    CorridaAgente --> Resumen: métricas registradas
    CorridaAgente --> ErrorEvaluacion: fallo de tracking o de scorer
    Resumen --> [*]: exit 0
    ErrorConfiguracion --> [*]: exit 2
    ErrorPreparacion --> [*]: exit 1
    ErrorEvaluacion --> [*]: exit 1
```

- **Validando**: lee `GEMINI_API_KEY` y valida `EVAL_DATABASE_URL`; no abre conexiones.
- **Preparando**: resetea y siembra `db-eval` una vez; no lanza corridas si falla.
- **Evaluando**: ejecuta la línea base y después la agéntica, en secuencia.
- **Resumen**: imprime la tabla comparativa; el informe se genera aparte con el inspector.

## 8. Relación con los tipos del producto

| Tipo del arnés | Origen en `src/` | Relación |
|---|---|---|
| Triaje evaluado | `TriageResult` de `src/domain/triage_rules.py` | Proyección de seis campos; no incluye `duplicate_group_key` |
| Severidad esperada | `SeverityLevel` de `src/domain/severity.py` | Mismo literal del catálogo |
| Equipo esperado | `Team` y `COMPONENT_TEAM` de `src/domain/severity.py` | Mismo catálogo cerrado |
| Estrategia | `ESTRATEGIA_AGENTE`/`ESTRATEGIA_RESPALDO` de `langgraph_triage_agent.py` | `langgraph_agent`/`heuristic_fallback` |
| Clasificador base | `RuleBasedTriageClassifier` | Fachada determinista existente |
| Clasificador agéntico | `LangGraphTriageAgent` | Agente existente con recuperación |
| Corpus semilla | `evals/seed_corpus.py` | Reutilizado sin cambios |

El arnés **no** declara entidades de dominio paralelas: importa los literales y las clases del
producto y se limita a comparar sus salidas. Cualquier cambio de catálogo o de estrategia se refleja
automáticamente en los scorers y en el golden debe revisarse en el mismo PR.
