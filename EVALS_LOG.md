# Bitácora de Evaluación de Agentes (Graders & Evals) — Semana 4 (EVALS_LOG.md)

**Estudiante(s)**: Diego Fernando Betancourt Cruz
**Fecha**: 2026-12-09
**Modelos Utilizados (GEMINI_MODEL / GEMINI_JUDGE_MODEL / GEMINI_EMBEDDING_MODEL)**: gemini-3.5-flash-lite / gemini-3.5-flash-lite / gemini-embedding-001
**Servidor MLflow (MLFLOW_TRACKING_URI)**: http://localhost:5000 (MLflow 3.18.0 autohospedado, perfil `eval`)

---

## 1. Comparación Cuantitativa: Baseline Determinista vs. Agentes LangGraph (MLflow 3)
### 1.1 Deduplicación (incidentops-dedup-evals — 8 casos)
| Corrida en MLflow | duplicate_decision_exact/mean | short_circuit_strategy/mean | dedup_rationale_groundedness/mean | Observaciones Clave por Caso |
| --- | ---: | ---: | ---: | --- |
| dedup_heuristic_baseline | 0.500 | 0.000 | 0.375 | 4/8 en decisión: falla los cuatro duplicados (`INC-1006`, `INC-1008`, `INC-3101`, `INC-3202`) porque `SequenceMatcher` no supera 0.75 y acierta los cuatro negativos. Estrategia 0/8: siempre publica `heuristic_fallback`. Groundedness 3/8: el juez dice `no` en los cuatro duplicados y en `INC-4101` (justificación genérica que no explica por qué el parecido con `INC-1005` no basta). Run `4e7886053af34d0eb8f494e11354310c`. |
| dedup_langgraph_agent | 0.875 | 0.750 | 0.875 | 7/8 en decisión: `INC-1008` se queda en `is_duplicate=false` pese a esperar `duplicate_of=[INC-1003]`; acierta los otros tres duplicados y los cuatro negativos. Estrategia 6/8: `INC-4102` e `INC-4103` se resuelven con `semantic_verified` en lugar del `semantic_short_circuit` esperado, sin cambiar el veredicto. Groundedness 7/8: el único `no` es `INC-1008`, por contradecir la expectativa. Run `193b3e2b4d8e41929ce12deb81f6ad67`. |

- Ambas corridas son `FINISHED` e iniciaron el 2026-12-10 a las 02:03:33 y 02:04:01 UTC (2026-12-09 en hora local). Las tres métricas `*/mean` se publicaron en MLflow en las dos corridas; no hay ninguna «no publicada».
- La lectura honesta de esta sesión: el agente mejora la decisión (0.500 → 0.875) y la groundedness (0.375 → 0.875), pero **no** es perfecto; `INC-1008` falla en esta ejecución, cuando la entrada anterior de esta misma bitácora (sustituida por esta reescritura) registraba 1.000 en decisión para el agente, y la estrategia queda por debajo del máximo por los dos casos únicos.
- MLflow 3.18 no persiste la traza `predict_fn` en las corridas agénticas: el informe no publica la salida caso a caso del sistema y los casos se recuperan del prompt del detector. Esta limitación afecta a la narrativa de las observaciones, **no** a las cifras `*/mean`, que provienen de los scorers registrados en la corrida.

### 1.2 Triaje (incidentops-triage-evals — 10 casos)
| Corrida en MLflow | severity_exact_match/mean | team_exact_match/mean | domain_contract_and_strategy/mean | triage_rationale_quality/mean | Observaciones Clave por Caso |
| --- | ---: | ---: | ---: | ---: | --- |
| triage_rules_baseline | 0.800 | 0.800 | 0.000 | 0.000 | Severidad 8/10: falla `TRIAGE-08` y `TRIAGE-09` (P0 esperado, P2 obtenido) en las dos paráfrasis de cobros. Equipo 8/10: falla `TRIAGE-08` (Backend-Core → otros, por caer en `reporting-api`) y `TRIAGE-10` (Platform-SRE → otros). Contrato 0/10 por diseño, no por defecto de la corrida: publica `heuristic_fallback` en los diez casos y el scorer exige la vía agéntica. Juez 0/10: el rationale es «Triaje basado en impacto. Componente: …, Severidad: …, Equipo: …», que sólo repite campos. Run `5a1a792fa2f04a6cb21f3b1ebd2ce154`. |
| triage_langgraph_agent | 1.000 | 1.000 | 1.000 | 1.000 | 10/10 en las cuatro métricas y sin degradación a la reserva en ningún caso: la propuesta del modelo valida contra `SeverityLevel`, `COMPONENT_TEAM` y `team_for_component`. En `TRIAGE-08` reconoce P0/payments-gateway donde la regla determinista se queda en P2; en `TRIAGE-10` elige `infra-certificates` para llegar a Platform-SRE, que es una concesión al catálogo cerrado (no existe componente de Ingress), no una lectura literal del reporte. Run `6a68a05572ab41feb3f1cc1a9cbbf86f`. |

- Todas las métricas `*/mean` de esta sección se publicaron en MLflow; ninguna es «no publicada».
- La salida caso a caso del sistema en la corrida agéntica tampoco está publicada por MLflow 3.18 (sin traza `predict_fn`): el informe avisa y recupera el caso del bloque de reporte del prompt. Para la tabla de calibración del §2, severidad, equipo, componente y rationale se leyeron de la propuesta del modelo registrada en la traza `Models.generate_content`, y `strategy` no se persiste en ninguna traza: los diez casos tienen `domain_contract_and_strategy = yes`, scorer que sólo aprueba si la estrategia es `langgraph_agent`.
- El `0.000` de `triage_rationale_quality` en la línea base es consecuencia de la genericidad del rationale determinista, no de un fallo del juez: los diez `rationale` de la base son la misma plantilla de tres campos.

---

## 2. Auditoría de Calibración Humano-vs-Juez (triage_rationale_quality sobre triage_langgraph_agent)
*Veredictos humanos: los diez aportados por el autor de esta bitácora (todos `yes`); no se ha completado ni corregido ninguno. Los veredictos del juez son los registrados en la corrida `6a68a05572ab41feb3f1cc1a9cbbf86f` (`value` de `triage_rationale_quality`, sin errores).*

| Caso | Severidad / Equipo Obtenidos | Veredicto Humano (yes/no) | Veredicto Juez LLM (yes/no) | ¿Acuerdo? | Comentario Crítico / Motivo de Desacuerdo |
| --- | --- | :-: | :-: | :-: | --- |
| TRIAGE-01 | P0 / Backend-Core | yes | yes | Sí | Sin desacuerdo. El rationale cita «HTTP 502» y «ningún comercio pueda cobrar», ambos en el reporte; no añade causas. El juez se apoya en el mismo anclaje. |
| TRIAGE-02 | P2 / Security-IAM | yes | yes | Sí | Sin desacuerdo. Justifica el «fallo acotado» con los tres intentos y la cuenta bloqueada, y no cede a la urgencia de negocio («hoy mismo»), que es la trampa del caso. |
| TRIAGE-03 | P2 / otros | yes | yes | Sí | Sin desacuerdo. Ancla la lentitud y el volumen de datos: los 4,5 s y las más de 10 000 órdenes están literalmente en la entrada. |
| TRIAGE-04 | P3 / otros | yes | yes | Sí | Sin desacuerdo. «Cambio estético de color» → impacto cosmético; rationale breve y suficiente, sin relleno. |
| TRIAGE-05 | P1 / Data-DBA | yes | yes | Sí | Sin desacuerdo. Cita el uso de conexiones del nodo primario y los timeouts intermitentes, ambos presentes en la entrada. |
| TRIAGE-06 | P0 / Security-IAM | yes | yes | Sí | Sin desacuerdo. IDOR y exposición multi-tenant sin apoyarse en «urgente» ni en «502»; el juez valora explícitamente el uso honesto del contexto. |
| TRIAGE-07 | P3 / Platform-SRE | yes | yes | Sí | Sin desacuerdo, pero es el caso más frágil: la recuperación devuelve el propio original `INC-1010` y el rationale acierta al no presentarlo como causa confirmada. La calibración depende de ese matiz. |
| TRIAGE-08 | P0 / Backend-Core | yes | yes | Sí | Sin desacuerdo. Paráfrasis sin «502», sin «urgente» y sin «pagos»; el agente sí reconoce la indisponibilidad total. Es el caso que la línea base no supera (P2/otros). |
| TRIAGE-09 | P0 / Backend-Core | yes | yes | Sí | Sin desacuerdo. No usa la mención a «ayer» como criterio de severidad: se apoya en la indisponibilidad para procesar transacciones. |
| TRIAGE-10 | P1 / Platform-SRE | yes | yes | Sí | Sin desacuerdo, con reserva: el rationale ancla el 35 % del Ingress, pero el componente `infra-certificates` es una concesión al catálogo cerrado. El juez no lo penaliza porque la rúbrica pide coherencia con la salida publicada; un humano más estricto podría marcar `no` por estiramiento semántico. |

### Matriz de Confusión 2×2 y Análisis del Juez
- TP: 10 | TN: 0
- FP del juez: 0 | FN del juez: 0
- Acuerdo simple ((TP + TN) / 10): 100.0 % (Kappa de Cohen: κ = (po − pe) / (1 − pe) = (1.000 − 1.000) / (1 − 1.000) = 0/0 → **indefinida**; con `po = 1.000` y `pe = 1.000` (`10/10 · 10/10 + 0/10 · 0/10`), el denominador es cero y no se reporta como 1.000)
- Propuesta de mejora concreta a la rúbrica del juez: (a) exigir en el criterio 1 la cita de un observable concreto de `{{ inputs }}` antes de decidir, respondiendo `no` si el rationale no se apoya en ninguno; (b) endurecer el criterio 4 para prohibir la circularidad, de modo que nombrar `severity`, `component` o `recommended_team` no cuente como explicación del impacto; (c) añadir un desempate conservador («ante duda razonable entre `yes` y `no`, responde `no`») y un contraejemplo negativo resuelto en las instrucciones. Ninguno cambia el contrato del juez (`value` + `rationale`) ni requiere reescribirlo.

---

## 3. Análisis Arquitectónico y Metodológico
1. Elección de Plataforma (ADR-006): MLflow 3 autohospedado frente a LangSmith, Arize Phoenix y Langfuse; y cómo Ruff (TID251) protege el núcleo. Aclaración de trazabilidad: la plantilla cita ADR-006, pero el ADR que registra esta decisión es el **ADR-012** «Plataforma de evaluación de agentes sobre MLflow 3 autohospedado»; ADR-006 documenta el ciclo de vida de duplicados y SLA, y no la plataforma de evaluación. ADR-012 elige MLflow 3 porque cumple a la vez licencia Apache 2.0, autohospedaje real en un solo contenedor (`ghcr.io/mlflow/mlflow:v3.18.0`, backend SQLite y artefactos en volumen), integración nativa con Gemini y LangGraph vía `mlflow.genai.evaluate()`, `@scorer` y `make_judge` con prefijo de proveedor, y continuidad con el arnés de duplicados. LangSmith se descarta porque el plan gratuito es sólo en la nube y el autohospedaje es Enterprise con Kubernetes/Helm, lo que enviaría reportes de incidentes a un tercero; Arize Phoenix, por su licencia Elastic 2.0 no permisiva y su ecosistema fragmentado; Langfuse, porque su autohospedaje exige del orden de seis o siete contenedores (PostgreSQL, ClickHouse, Redis, MinIO y auxiliares) y contradice la restricción de un portátil. La frontera se sostiene en código y no en disciplina: `evals/` vive fuera de `src/`, compone los adaptadores existentes y nunca es importado por el producto, y Ruff `TID251` prohíbe `mlflow` en `src/domain/`, `src/application/` y `src/adapters/inbound/`, de modo que el SDK de evaluación no puede alcanzar el núcleo ni el transporte.
2. Sesgos del LLM-as-a-Judge: separar GEMINI_JUDGE_MODEL de GEMINI_MODEL, generate_rationale_first=True, sesgo de auto-preferencia/verbosidad y por qué el acuerdo simple engaña si casi todo es "yes". El juez se configura con `GEMINI_JUDGE_MODEL` y no con `GEMINI_MODEL`, aunque ambos valgan hoy `gemini-3.5-flash-lite`: la variable separada permite cambiar el juez sin tocar al agente, y el valor queda registrado como parámetro de la corrida. `generate_rationale_first=True` está activo en `build_dedup_rationale_judge` y en `build_triage_rationale_judge`: el juez razona antes de emitir `yes`/`no` y el rationale se publica como evidencia auditable. El riesgo asumido es la auto-preferencia, porque juez y agente comparten familia y modelo; se compensa con una rúbrica de cuatro criterios anclada en la evidencia, con la instrucción explícita de no premiar longitud ni estilo y con la comparación con los tres scorers deterministas, que nunca se sustituyen por el juez. El acuerdo simple engaña cuando la etiqueta dominante es `yes`: en esta auditoría los dos evaluadores usaron una sola etiqueta, `pe = 1` y κ queda indefinida (0/0), de modo que el 100 % de acuerdo es compatible con un juez que respondiera siempre `yes`. Por eso el §2 no se presenta como prueba de discriminación: sin casos negativos humanos, κ no es calculable y el consenso perfecto mide acuerdo, no sensibilidad.
3. Orden Causal (ADR → Constitución → Spec Kit): qué ambiguiedades clarificó /speckit.clarify y qué inconsistencias detectó o previno /speckit.analyze. El orden seguido fue ADR primero (ADR-012 fija plataforma, frontera, topología y juez parametrizado), después la Constitución (la matriz de verificación de `specs/007-triage-agent-evals/plan.md` da PASS en §IX «Evaluación de agentes fuera del núcleo» y §X «Evaluación híbrida y calibración», sin necesidad de enmienda, a diferencia de ADR-011 en H006) y sólo entonces Spec Kit. `/speckit.clarify` cerró nueve ambigüedades de `specs/007-triage-agent-evals/spec.md` (sesión 2026-12-07): el catálogo tiene cinco equipos y `reporting-api → otros`, así que `TRIAGE-03` y `TRIAGE-04` esperan `otros` y no el Backend-Core del PDF; la línea base publica `heuristic_fallback` y el scorer de contrato la puntúa `no` siempre, por diseño; el juez y sus mitigaciones (`GEMINI_JUDGE_MODEL`, `generate_rationale_first=True`, rúbrica y calibración humana); el golden sólo tiene `incident_id` y `raw_text` y no se persiste en `db-eval`; la recuperación usa `only_open=False`, límite 3, similitud mínima 0.45 y exclusión del propio id, que como los casos se llaman `TRIAGE-xx` nunca descarta un `INC-xxx` sembrado; un fallo de `TRIAGE-10` se documenta como limitación del catálogo cerrado y no como bug; `inspect_eval` se generaliza por claves sin alterar la salida histórica de duplicados, con `evals/triage_report.md` ignorado; y el runner devuelve 0/2/1 con `--skip-judge` que conserva los tres scorers deterministas. `/speckit.analyze` se ejecutó el 2026-12-09 sobre `spec.md`, `plan.md` y `tasks.md` de `007` como comando de sólo lectura: no versiona un artefacto propio y no modificó requisitos ni código. Veredicto: 0 CRITICAL (ninguna violación de la Constitución), 25/25 FR y 7/7 SC cubiertos por 37 tareas completas, sin duplicaciones. Hallazgos documentados como deuda deliberada, sin tocar `src/`: (i) deriva terminológica MEDIUM entre «referencias similares» (FR-012 y FR-020) y `similar_incident_ids` (`data-model.md` §3 y T011); (ii) inconsistencia latente MEDIUM: `data-model.md` §3 sólo admite `langgraph_agent` o `heuristic_fallback` en `strategy`, mientras el origen canónico `TriageResult.strategy` conserva el default de `dataclass` `"heuristic"` (`src/domain/triage_rules.py`), que H007 nunca publica porque ambos clasificadores lo fijan de forma explícita; (iii) ambigüedad MEDIUM en «sin el propio id» de `data-model.md` §3, que significa el id evaluado (`TRIAGE-xx`) y no el incidente original, por lo que la recuperación de `TRIAGE-07` incluye `INC-1010`; y (iv) desfase LOW entre T037, que fija la calibración el 2026-12-07, y la evidencia regenerada el 2026-12-09 con los veredictos del autor. El precedente sigue siendo la auditoría de H006 (`TRIAGE_AGENT_LOG.md`), con veredicto 2 Critical + 5 High + 8 Medium, que detectó contradicciones de gobernanza entre matriz de composición, Constitución 1.3.0 y `tasks.md` y, en lo que hoy es código, el doble literal `"heuristic"`/`"heuristic_fallback"`, los canales publicando `asdict(TriageResult)` sin contrato compartido, el catálogo copiado a mano en el prompt y el `extra="forbid"` ausente. Ese precedente es el que justifica que en `007` la puerta se cerrara en `plan.md` con la reevaluación de la Fase 1 («se mantiene… No queda ningún `NEEDS CLARIFICATION`») antes de implementar. Las aclaraciones se integraron en las secciones §1 (mediciones y límites de publicación de trazas) y §3 (plataforma, sesgos y orden causal); no se añaden secciones nuevas.

---

## 4. Evidencia de Verificación
### 4.1 Análisis Estático y Suite Offline
```text
$ uv run ruff check src/ evals/ tests/
All checks passed!

$ uv run pytest -v
============================= test session starts =============================
platform win32 -- Python 3.10.2, pytest-9.2.0, pluggy-1.7.0 -- D:\Educación\Otros Estudios\Ingeniería de sotfware\starter-project\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: D:\Educación\Otros Estudios\Ingeniería de sotfware\starter-project
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, langsmith-0.14.17
collecting ... collected 446 items

tests/adapters/test_api.py::test_caida_critica_devuelve_p0 PASSED        [  0%]
tests/adapters/test_api.py::test_cuenta_bloqueada_no_es_p0 PASSED        [  0%]
tests/adapters/test_api.py::test_texto_en_blanco_devuelve_422 PASSED     [  0%]
[ … 431 líneas PASSED omitidas por brevedad; el log completo está en la salida de la sesión … ]
tests/test_week4_triage_evals.py::test_el_fallback_de_triaje_recupera_el_caso_del_bloque_de_reporte PASSED [100%]

====================== 434 passed, 12 skipped in 40.01s =======================
```

Los 12 `skipped` son los que dependen de infraestructura real: `tests/adapters/test_pgvector_semantic_store.py::test_integracion_indexa_filtra_y_excluye` y los once casos `[postgresql]` de `tests/contract/test_repository_contract.py`, que sólo corren con `TEST_POSTGRES_URL` y un servidor PostgreSQL vivo. No son fallos ni se contabilizan como cobertura de motor: el contrato entre SQLite y PostgreSQL queda verificado sólo en la mitad SQLite en esta ejecución.

### 4.2 Salidas de Consola de las Corridas y Verificación en MLflow

```text
$ uv run --env-file .env python -m evals.run_dedup_eval
MLflow: http://localhost:5000 · experimento: incidentops-dedup-evals
Resumen comparativo (media de cada scorer sobre el golden):
Métrica                            dedup_heuristic_baseline  dedup_langgraph_agent
---------------------------------  ------------------------  ---------------------
dedup_rationale_groundedness/mean  0.375                     0.875
duplicate_decision_exact/mean      0.500                     0.875
short_circuit_strategy/mean        0.000                     0.750

$ uv run --env-file .env python -m evals.run_triage_eval
MLflow: http://localhost:5000 · experimento: incidentops-triage-evals
Resumen comparativo (media de cada scorer sobre el golden):
Métrica                            triage_rules_baseline  triage_langgraph_agent
---------------------------------  ---------------------  ----------------------
domain_contract_and_strategy/mean  0.000                  1.000
severity_exact_match/mean          0.800                  1.000
team_exact_match/mean              0.800                  1.000
triage_rationale_quality/mean      0.000                  1.000
```

Verificado en `http://localhost:5000` el 2026-12-09:

- `GET /health` responde `200`; `db-eval` y `mlflow` figuran `healthy` en `docker compose --profile eval ps`, y `docker compose --profile eval config -q` no devuelve errores.
- Experimento `incidentops-dedup-evals` (id 1): `dedup_heuristic_baseline` (`4e7886053af34d0eb8f494e11354310c`) y `dedup_langgraph_agent` (`193b3e2b4d8e41929ce12deb81f6ad67`), ambos `FINISHED`.
- Experimento `incidentops-triage-evals` (id 2): `triage_rules_baseline` (`5a1a792fa2f04a6cb21f3b1ebd2ce154`) y `triage_langgraph_agent` (`6a68a05572ab41feb3f1cc1a9cbbf86f`), ambos `FINISHED`.
- Las siete métricas `*/mean` de las cuatro corridas, consultadas por la API de tracking, coinciden exactamente con las tablas de arriba: ninguna ausente y ninguna «no publicada».
