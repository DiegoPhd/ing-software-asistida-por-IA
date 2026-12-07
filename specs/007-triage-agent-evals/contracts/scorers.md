# Contrato de scorers · Triaje

**Módulo**: `evals/scorers/triage_scorers.py` · **Reexportados por**: `evals/scorers/__init__.py`

**Naturaleza**: componentes del arnés, no reglas de dominio. Cada scorer recibe la salida del
clasificador y la expectativa del golden y devuelve un `Feedback` de MLflow con `"yes"` o `"no"`.
Los tres deterministas no usan red ni modelo; el juez sólo se invoca cuando MLflow lo ejecuta.

## 1. Firma común

```text
scorer(outputs: dict, expectations: dict) -> Feedback
```

- `outputs` es el documento de [data-model.md §3](../data-model.md#3-triaje-evaluado).
- `expectations` es el subdocumento de [data-model.md §2](../data-model.md#2-expectativa).
- `Feedback.value` es `"yes"` o `"no"`.
- `Feedback.rationale` es texto legible en español y nunca vacío en los deterministas.
- Una clave ausente o un valor vacío produce `"no"` con rationale; **no** lanza una excepción ni se
  convierte en `SCORER_ERROR`.

## 2. Scorers deterministas

| Nombre | Compara | `yes` | `no` |
|---|---|---|---|
| `severity_exact_match` | `outputs["severity"]` con `expectations["severity"]` | Ambos no vacíos e iguales | Cualquier otro caso |
| `team_exact_match` | `outputs["recommended_team"]` con `expectations["recommended_team"]` | Ambos no vacíos e iguales | Cualquier otro caso |
| `domain_contract_and_strategy` | Catálogo de severidad y equipo, y `outputs["strategy"]` con `expectations["expected_agent_strategy"]` | Severidad en `P0`–`P3`, equipo en los cinco literales, estrategia igual a la esperada y distinta de `heuristic_fallback` | Cualquier incumplimiento |

### 2.1 `severity_exact_match`

- Sólo mira severidad. No deriva ni valida el equipo.
- Normaliza ambos valores a cadena recortada.
- El rationale cita el valor esperado y el observado.
- Métrica: `severity_exact_match/mean`.

### 2.2 `team_exact_match`

- Sólo mira `recommended_team`. No deriva el equipo del componente ni consulta `COMPONENT_TEAM`.
- Misma tolerancia a claves ausentes y mismo formato de rationale.
- Métrica: `team_exact_match/mean`.

### 2.3 `domain_contract_and_strategy`

Valida, en este orden, y acumula todos los motivos aplicables:

1. `severity` pertenece a `get_args(SeverityLevel)` (`P0`, `P1`, `P2`, `P3`).
2. `recommended_team` pertenece a `get_args(Team)` (`Backend-Core`, `Security-IAM`, `Data-DBA`,
   `Platform-SRE`, `otros`).
3. `strategy` **no** es `heuristic_fallback`. Se rechaza antes de comparar con la expectativa,
   incluso si el golden la pidiera.
4. `strategy` coincide con `expectations["expected_agent_strategy"]`.

**Regla de oro**: `heuristic_fallback` vale siempre `no`. La línea base lo publica por diseño y una
corrida agéntica que lo publique está degradada; ambas deben ser visibles. Métrica:
`domain_contract_and_strategy/mean`; la línea base obtiene `0.0`.

## 3. Juez LLM

### 3.1 Construcción

```text
build_triage_rationale_judge(judge_model: Optional[str] = None) -> Judge
```

| Aspecto | Valor |
|---|---|
| Nombre | `triage_rationale_quality` |
| Modelo | `resolve_judge_model(judge_model)` |
| Resolución | Argumento explícito → `GEMINI_JUDGE_MODEL` → `gemini-3.5-flash-lite`; prefijo `gemini:/` |
| Tipo de veredicto | `Literal["yes", "no"]` |
| Política | `generate_rationale_first=True` |
| Agregación | `aggregations = ["mean"]` |
| Red en construcción | Ninguna; no exige `GEMINI_API_KEY` |

`resolve_judge_model()` se reutiliza de `evals/scorers/dedup_scorers.py`; es la fuente única de la
regla del default y del prefijo. `triage_scorers.py` lo importa y reexporta, y la construcción del
juez siempre pasa por él.

### 3.2 Plantilla

La plantilla usa **sólo** `{{ inputs }}`, `{{ outputs }}` y `{{ expectations }}`. Evalúa cuatro
criterios; devuelve `"yes"` sólo si se cumplen todos:

1. **Anclaje en la evidencia**: todo síntoma, código, componente, métrica o identificador citado
   aparece en la entrada, la salida o las notas de la expectativa. Una causa raíz, umbral, fecha o
   incidente inventado es `"no"`.
2. **Uso honesto del contexto recuperado**: si `similar_incident_ids` no está vacío, puede apoyarse
   en él como contexto de sólo lectura, pero no presentarlo como causa confirmada; si está vacío,
   no puede fingir referencias históricas.
3. **Coherencia con la clasificación publicada**: explica por qué el impacto corresponde a
   `severity` y por qué `component` y `recommended_team` son los publicados; no los contradice.
4. **Justificación suficiente**: una justificación vacía, genérica o que sólo repite la severidad
   no basta.

No premia longitud ni estilo. Métrica: `triage_rationale_quality/mean`; MLflow convierte
`"yes"`/`"no"` en 1/0, así que la media es la proporción de justificaciones aceptadas.

### 3.3 Sin juez

`--skip-judge` construye sólo los tres deterministas. La comparativa conserva
`severity_exact_match/mean`, `team_exact_match/mean` y `domain_contract_and_strategy/mean` (75 % de
las métricas) y registra `judge="skipped"`. No se invoca al proveedor.

## 4. Prohibiciones

- Ningún scorer escribe en `src/`, en `incidents`, en `incident_embeddings` ni en la base operativa.
- Ningún scorer decide `duplicate_group_key` ni consulta el detector de duplicados.
- El juez no sustituye a un scorer determinista ni se usa como puerta automática.
- No se usa ningún modelo de la familia Gemini 2.5 en código, configuración ni documentación
  operativa.
- `mlflow` no se importa desde `src/`; los scorers viven en `evals/`.
