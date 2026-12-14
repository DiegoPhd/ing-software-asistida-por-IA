---
name: qa-testauditor
description: Aplica TDD guiado por contratos en IncidentOps (casos borde en fase RED derivados de la especificación, los ADR y los puertos, antes de tocar la implementación) y audita la suite generada contra las cuatro señales de prueba engañosa o reward hacking (aserciones vacías, mocks que sustituyen la lógica bajo prueba, ausencia de límites y pruebas que sobreviven a la inversión de una condición de negocio). Úsala al escribir pruebas nuevas, al revisar una suite antes de un PR o al decidir si la cobertura demuestra el contrato.
---

# TDD por contratos y auditoría de pruebas en IncidentOps

## Cuándo usar esta skill

- Vas a implementar o modificar una regla en `src/domain/` o un caso de uso en
  `src/application/` y necesitas escribir primero las pruebas que lo demuestren.
- Revisas una suite antes de integrar un PR: quieres saber si las pruebas prueban
  de verdad o solo acompañan al código.
- Sospechas de aserciones vacías, mocks que sustituyen la lógica, caminos de error
  sin cubrir o pruebas que seguirían en verde si se invierte una condición.
- Necesitas justificar con evidencia (rojo inicial, mutaciones, cobertura por
  ramas) que una capacidad está terminada.
- Alguien afirma "está cubierto" y quieres comprobar qué se está midiendo.

No la uses para redactar escenarios BDD de aceptación (skill `bdd-acceptance`), para
verificar fronteras de imports (skill `hexagonalarchitecture`), para redactar un ADR
(skill `adr-writer`) ni para auditar seguridad (skill `securityauditor`). Esta skill
gobierna la calidad de las pruebas unitarias y de aplicación; la aceptación por el
borde REST/CLI/MCP sigue el mapeo 1:1 de `bdd-acceptance`.

La fuente de verdad es `docs/constitution.md` §VII (BDD y pruebas ejecutables), la
especificación del hito y los ADR que fijan cada regla. `AGENTS.md` recoge los
invariantes que la implementación no puede romper.

## 1. Principio: el contrato manda, la prueba es la evidencia

```text
contrato (spec · ADR · Protocol · tabla de códigos)
        │  se lee antes de escribir código
        ▼
matriz de fronteras (válido · límite · inválido · error · orden)
        │  fase RED: la prueba falla por la razón correcta
        ▼
implementación mínima  ──►  GREEN  ──►  mutación  ──►  cobertura por ramas
        │                                   │
        └────────── sin debilitar pruebas ──┘
```

Reglas duras:

1. **La prueba se escribe desde el contrato, no desde el código.** Si para saber
   qué esperar hay que leer la implementación, el contrato está incompleto: se
   corrige la especificación o el ADR antes de escribir la prueba.
2. **RED significa rojo por la razón correcta.** El fallo debe ser un
   `AssertionError` con el valor esperado del contrato, nunca un `ImportError`,
   `NameError`, `AttributeError` por firma inventada ni un error de sintaxis.
3. **Una prueba, una frontera o un comportamiento.** Si una función necesita cinco
   valores del mismo límite, se parametriza; si necesita cinco comportamientos
   distintos, son cinco pruebas.
4. **No se toca la implementación antes de tener el rojo.** En un reto ya
   implementado, el rojo se reconstruye con una mutación controlada (§4.4); no se
   borra código que funciona para simular TDD.
5. **No se debilita una prueba para que pase.** Se corrige la implementación o se
   enmienda el contrato con justificación; nunca se cambia la expectativa a la
   salida observada.
6. **Determinismo y aislamiento.** Tiempo fijo e inyectado, sin red, sin
   PostgreSQL real y sin `sleep`. Los dobles van solo en los puertos de salida
   (§3). `tests/conftest.py` ya aísla `GEMINI_*`, `DATABASE_URL` y el resto del
   entorno.
7. **Sin dependencias nuevas para el ciclo.** No se añade `mutmut`, `hypothesis`,
   `freezegun` ni un framework de snapshots sin aprobación explícita; la mutación
   es manual y reversible y `pytest-cov` ya está en el grupo `dev`.

## 2. Derivar casos borde del contrato (fase RED)

Antes de escribir una línea de prueba, construye la **matriz de fronteras** de la
capacidad. Cada fila se convierte en una prueba o en una fila de `parametrize`.

| Dimensión | Pregunta de contrato | Ejemplo real en IncidentOps |
|-----------|----------------------|-----------------------------|
| Ausencia y vacío | ¿Qué pasa con `None`, `""`, `"   "`, lista vacía, campo ausente? | `TRIAGE_TEXTO_VACIO`, `CREATE_ID_VACIO`, candidato sin `raw_text`. |
| Forma y longitud | ¿Cuál es el máximo exacto y qué ocurre en máximo + 1? | `TRIAGE_TEXTO_DEMASIADO_LARGO`, `CREATE_TITULO_DEMASIADO_LARGO`. |
| Frontera numérica | ¿Se cumple en el límite exacto? | SLA: 60 permitido, 61 incumplido; escalamiento en 45 para P0. |
| Umbral proporcional | ¿Qué valor produce el límite y qué pasa un paso antes y después? | `int(allowed * 0.75)`; similitud 0.74 / 0.75 / 0.76. |
| Ventana temporal | ¿Delta negativo, cero, ventana exacta, ventana + 1 s? | Duplicados: `0 <= delta <= ventana(severidad del más antiguo)`. |
| Calendario y reloj | ¿Fin de semana, fuera de 08:00-18:00, 07:59, 08:00, 18:00, 18:01? | P2/P3 solo lun-vie 08:00-18:00; P0/P1 24x7. |
| Estado | ¿Qué estados son válidos y cuáles deben excluirse? | Solo activos para duplicados y resumen; `RESOLVED`/`CLOSED` nunca equivalen. |
| Orden y empate | ¿Qué orden fija el contrato? ¿Y si empatan? | `(created_at, incident_id)`; el original es el más antiguo. |
| Identidad | ¿Mismo id, otro componente, id distinto? | Mismo `incident_id` no es duplicado; estricto `INSERT` rechaza repetido. |
| Herencia de clave | ¿El duplicado hereda la clave del original más antiguo? | `duplicate_group_key = original.duplicate_group_key or original.incident_id`. |
| Catálogo cerrado | ¿Qué valor queda fuera del catálogo y cómo se rechaza? | Severidad/componente/equipo fuera de `SeverityLevel`, `COMPONENT_TEAM`. |
| Prioridad y precedencia | Si dos señales compiten, ¿cuál gana? | Severidad P0 → P1 → P2 → P3 con P2 por defecto; `payments` antes que `gateway`. |
| Errores y códigos | ¿Código estable, estado HTTP y código de salida por caso? | `TRIAGE_*`, `CREATE_ID_CONFLICTO` 409, `SLA_INCIDENTE_NO_ENCONTRADO` 404. |
| Entrada no admitida | Campo desconocido, parámetro repetido, tipo incorrecto. | `extra="forbid"` y `TRIAGE_SOLICITUD_INVALIDA` 422. |
| Idempotencia y repetición | ¿Repetir la misma operación crea estado duplicado? | Alta repetida → conflicto, nunca `REPLACE`. |
| Degradación | ¿Qué ocurre si el proveedor, el índice o la red fallan? | `heuristic_fallback`, IDs recuperados conservados, sin excepción visible. |
| Inmutabilidad | ¿El resultado es `frozen`? ¿La tabla es inmutable? | `SLA_POLICY_TABLE` con `MappingProxyType`; dataclasses `frozen=True`. |
| Paridad | ¿La misma semántica se publica en REST, CLI y MCP? | Mismo `code` y mismo `status`; la forma puede cambiar, la decisión no. |

Reglas de la matriz:

- **Todo límite se prueba por los dos lados**: justo antes, justo en el límite y
  justo después. Un único caso "en el límite" no distingue `>` de `>=`.
- **Todo camino de error tiene su prueba**: si el contrato nombra un código, la
  prueba afirma ese código, no "algún error".
- **Toda rama de una regla de negocio necesita un caso que la haga falsa**. Una
  función con `if` sin prueba del `else`/rama negativa no está cubierta aunque la
  línea aparezca en verde.
- **Los valores esperados son literales del contrato**, no calculados con la
  función bajo prueba. `assert evaluacion.allowed_minutes == 60`, no
  `== SLA_POLICY_TABLE[...].max_resolution_minutes` si el contrato ya fija 60.
- **Preferir `parametrize` con `ids` legibles**, citando el caso del contrato:

```python
@pytest.mark.parametrize(
    ("minutos", "incumplido", "escala"),
    [(44, False, False), (45, False, True), (60, False, True), (61, True, False)],
    ids=["antes-del-escalamiento", "escalamiento-exacto", "limite-exacto", "un-minuto-despues"],
)
def test_fronteras_de_incumplimiento_y_escalamiento(
    minutos: int, incumplido: bool, escala: bool
) -> None:
    ...
```

- **Una fila = un comportamiento distinto**. Repetir el mismo caso con otro id no
  añade cobertura: infla el conteo y es una señal de reward hacking (§5.3).

### 2.1 Plantilla de la prueba

```python
def test_<comportamiento>_<frontera>(<entrada>) -> None:
    """<Regla del contrato>: <qué se espera y por qué>."""
    # Dado <estado del contrato, con valores literales>
    # Cuando <una acción sobre el dominio o el caso de uso>
    # Entonces <valor observable exacto, código de error exacto>
    assert resultado.campo == <valor literal del contrato>
```

- El nombre declara el comportamiento y la frontera (`test_similitud_de_0_74_no_es_equivalente`),
  no el nombre de la función (`test_is_equivalent_2`).
- El docstring cita la regla o el escenario del contrato; en pruebas de aceptación
  lleva el `E-NN` (§3 de `bdd-acceptance`).
- Las aserciones llevan mensaje solo cuando el fallo no es autoexplicativo; en BDD
  el `E-NN` es obligatorio.

## 3. Dónde vive cada prueba y qué se puede doblar

| Ubicación | Qué se prueba | Dobles permitidos | Prohibido |
|-----------|---------------|-------------------|-----------|
| `tests/domain/` | Reglas puras: SLA, duplicados, triaje, modelos. | Ninguno (el reloj se pasa como `datetime`). | Repositorios, red, `datetime.now()`, `sleep`, mock del módulo bajo prueba. |
| `tests/application/` | `IncidentService`: secuencia, validación, errores, composición de puertos. | Fakes en memoria de `IncidentRepositoryPort`, `ClockPort`, `IncidentSemanticSearchPort`, `DuplicateDetectorPort`, `TriageClassifierPort`. | Mockear `IncidentService` o la regla de dominio que el servicio invoca. |
| `tests/contract/` | Misma semántica entre repositorios. | SQLite en memoria real; PostgreSQL solo con `TEST_POSTGRES_URL`. | Un doble que oculte la diferencia de motor que el contrato quiere detectar. |
| `tests/adapters/` | Traducción del borde y de la salida. | Proveedor LLM inyectable (`llm_factory`), psycopg simulado para fallos de conexión. | Mockear el parseo/validación que es objeto de la prueba. |

Reglas de doblaje:

- **El doble se coloca en la frontera, no en el centro.** Se sustituye el reloj, la
  base de datos, el proveedor o el índice; nunca la regla que se está demostrando.
- **Un doble no puede ser la respuesta.** Si el fake devuelve el valor que la
  prueba afirma, la prueba demuestra el fake, no el código. Para orquestación,
  combina un fake de entrada con una aserción sobre la **transformación o
  decisión** que produce el servicio.
- **Nada de dobles sin `spec`.** Un `MagicMock()` acepta cualquier atributo y
  convierte un error de contrato en un falso verde.
- **El reloj es un puerto.** No se parchea `datetime.now` ni el módulo `datetime`;
  se inyecta un `ClockPort` fijo o se pasa un `datetime` explícito.
- **El fallo también se dobla.** Un fake que siempre responde bien no prueba la
  degradación: añade el fake que lanza, tarda o devuelve una propuesta inválida.

## 4. Las cuatro señales de prueba engañosa (reward hacking)

La auditoría recorre las cuatro señales en este orden. Cada hallazgo se identifica
`RT-N` y se corrige antes de aprobar el cambio.

### 4.1 RT-1 · Aserciones vacías o triviales

Síntomas que se buscan en la suite:

```python
assert resultado is not None          # no dice qué se espera
assert resultado                       # truthiness, no contrato
assert len(filas) >= 0                 # siempre cierto
assert isinstance(resultado, dict)     # forma, no comportamiento
assert respuesta.status_code == 200    # único assert cuando el contrato fija cuerpo
assert True                            # relleno
assert x == x                          # tautología
```

Otros casos, menos obvios y más peligrosos:

- `pytest.raises(Exception)` o `pytest.raises(ValueError)` cuando el contrato
  exige `ValidationError` con `TRIAGE_TEXTO_VACIO`: atrapa el error equivocado.
- `assert all(condicion(x) for x in [])`: verdadero por vacío.
- `if condicion: assert ...` sin `else`, o un `assert` dentro de un bucle que no
  itera nunca.
- `try: ... except Exception: pass` alrededor de la llamada: convierte un fallo en
  verde.
- Esperado calculado con la función bajo prueba:
  `esperado = evaluar(i, t); assert evaluar(i, t) == esperado`.
- Comparar solo un fragmento de `str(exc)` o de un JSON, o usar un `in` que
  también pasaría con el mensaje de otro error.
- `pytest.skip`, `xfail` o `# pragma: no cover` sobre una regla de negocio.

**Corrección**: afirmar el valor exacto del contrato, el código de error y el
estado del borde. Si el contrato fija `allowed_minutes == 60`, se escribe `60`;
si fija `TRIAGE_TEXTO_VACIO`, se afirma el `code` y el `status`, no "hubo error".

### 4.2 RT-2 · Mocks que reemplazan la propia lógica bajo prueba

Es la señal más grave: el test pasa porque el doble hace el trabajo.

- Parchear el símbolo que se está probando:
  `monkeypatch.setattr("src.domain.sla_calculator.evaluate_sla_status", fake)` y
  luego llamar a `evaluate_sla_status`.
- Parchear helpers privados del módulo bajo prueba (`_calcular_ventana`,
  `_normalizar`, `_ratio`) para que devuelvan el resultado esperado.
- Sustituir `SequenceMatcher` o la regla de similitud al probar duplicados.
- Mockear `IncidentService` para probar el router, o el router para probar el
  servicio.
- Prueba de solo interacción: `repositorio.save_incident.assert_called_once()` es
  la única aserción y no se comprueba el contenido guardado.
- Fake que devuelve exactamente lo que la prueba afirma, sin que el servicio
  transforme nada.
- Mockear reloj, repositorio, detector y clasificador a la vez: no queda lógica
  real en el camino.

**Corrección**: deja real el dominio y el caso de uso; dobla solo el puerto de
salida. Afirma el efecto observable (incidente persistido, severidad, clave de
duplicado, error) además de la interacción, y conserva al menos un camino con la
regla real.

### 4.3 RT-3 · Ausencia de casos límite o inválidos

Una suite es engañosa si solo recorre el camino feliz. Para cada contrato
publicado en `src/domain/` o `src/application/` debe existir, como mínimo:

| Contrato | Mínimo exigible |
|----------|-----------------|
| Función pura con umbral | Valor por debajo, en el límite y por encima. |
| Ventana temporal | Delta negativo, cero, límite exacto y límite + 1. |
| Estado | Estado activo y estado terminal. |
| Catálogo cerrado | Valor válido, valor fuera del catálogo y valor por defecto. |
| Entrada de texto | Vacío, solo espacios, máximo permitido y máximo + 1. |
| Identificador | Válido, vacío, demasiado largo y repetido. |
| Caso de uso con puertos | Camino feliz, error de validación, error del puerto y degradación. |
| Contrato de transporte | Cuerpo válido, campo desconocido y parámetro repetido. |
| Orden | Orden canónico y empate. |
| Inmutabilidad | Intento de mutación rechazado o estructura inmutable. |

Si un `if` de negocio no tiene una prueba que lo haga falso, es RT-3. Si un código
de error del contrato no aparece en ninguna aserción, es RT-3. Si una rama de
`except` o de fallback no se ejecuta en ninguna prueba, es RT-3.

### 4.4 RT-4 · Pruebas que sobrevivirían a la inversión de una condición

Una prueba que pasa con la condición original y con la invertida no verifica la
regla: solo ejecuta la línea. La comprobación es **mutación manual**: se invierte
una condición de negocio, se ejecuta la prueba dirigida y se exige rojo.

Procedimiento seguro:

```powershell
git status --short                       # debe estar limpio antes de mutar
# 1. invierte UNA condición en src/ (por ejemplo >= por >)
uv run pytest tests/domain/test_duplicate_rules.py -q
# 2. exige FAILED en la prueba de frontera, no en otra
# 3. revierte la mutación a mano o con el editor; nunca con git checkout
#    sobre un archivo con cambios sin confirmar
git diff --stat                          # debe quedar vacío
```

Mutaciones obligatorias por regla del repositorio:

| Mutación | Regla que debe romper | Prueba que debe fallar |
|----------|-----------------------|------------------------|
| `>=` → `>` en la similitud | Umbral exacto 0.75 | `test_umbral_exacto_de_similitud_es_equivalente` |
| Quitar `0 <=` del delta | Un candidato posterior no es duplicado | `test_assess_ignora_equivalentes_posteriores` |
| `elapsed > allowed` → `>=` | Incumplimiento estricto | Frontera 60/61 de SLA |
| `int(allowed * 0.75)` → `round`/`ceil` | Escalamiento exacto | Frontera 44/45 de P0 |
| Aplicar horario hábil a P0/P1 | 24x7 | Incidente P0 de madrugada o en fin de semana |
| Mover 08:00-18:00 a 09:00-17:00 | Ventana hábil | Casos 07:59/08:00/18:00/18:01 |
| Quitar el filtro de estado activo | Solo candidatos activos | `test_un_candidato_terminal_nunca_es_equivalente` |
| Comparar cualquier componente | Mismo componente | `test_otro_componente_no_es_equivalente` |
| Permitir el mismo `incident_id` | Identidad distinta | `test_el_mismo_identificador_no_es_equivalente` |
| Clave del más reciente o propia | Herencia del original más antiguo | `test_assess_hereda_la_clave_del_original` |
| Invertir `payments`/`gateway` | Orden del catálogo | Texto que menciona ambos |
| Cambiar la precedencia P0→P1→P2→P3 | Severidad por impacto | Triaje con señales mezcladas |
| P2 por defecto → P3 | Valor por defecto | Reporte sin señales |
| `INSERT` estricto → `UPSERT`/`REPLACE` | Alta repetida | `CREATE_ID_CONFLICTO` |
| Quitar la degradación al heurístico | Fallo del proveedor | Estrategia `heuristic_fallback` |
| Aceptar `"heuristic"` en el transporte | Literal publicado | Contrato rechaza el valor heredado |

Reglas de la mutación:

- **Una mutación, una prueba dirigida, un rojo esperado.** Si falla una prueba no
  relacionada, la mutación tocó más de lo que se quería.
- **Mutación superviviente = hallazgo RT-4** con severidad Alta si afecta a una
  regla de negocio. No se aprueba el cambio con una condición invertible sin
  prueba.
- **No se muta la implementación entregada**: se hace en local, se revierte y se
  deja `git diff` limpio. La evidencia es la salida del rojo, no un cambio en el
  PR.
- Si el código ya existía, esta es la forma legítima de reconstruir la evidencia
  RED: el rojo se obtiene invirtiendo la condición que la prueba debía fijar.

## 5. Cobertura real sobre `src/domain/` y `src/application/`

La cobertura es un **piso**, no el objetivo. Mide líneas y ramas ejecutadas, no
decisiones verificadas: una suite con 100 % de línea y aserciones RT-1 sigue siendo
engañosa.

### 5.1 Medición por ramas

`pytest-cov` está en el grupo `dev` y `pyproject.toml` fija `testpaths = ["tests"]`.
Comandos de auditoría:

```powershell
uv run pytest --cov=src/domain --cov-branch --cov-report=term-missing --cov-fail-under=95 tests/domain
uv run pytest --cov=src/application --cov-branch --cov-report=term-missing --cov-fail-under=90 tests/application
```

- `--cov-branch` es obligatorio: sin él, un `if` con una sola rama probada puede
  aparecer como cubierto.
- `term-missing` muestra las líneas y ramas ausentes; revísalas una a una.
- No se versionan artefactos de cobertura (`.coverage`, `htmlcov/`). Si se generan,
  no se añaden al PR.

### 5.2 Umbrales y exclusiones

| Ámbito | Línea | Rama | Condición |
|--------|-------|------|-----------|
| `src/domain/` | ≥ 95 % | ≥ 90 % | Toda rama nueva de una regla debe probarse en ambos sentidos. |
| `src/application/` | ≥ 90 % | ≥ 85 % | Todo código de error y camino de degradación probado. |
| Código nuevo del cambio | 100 % de sus ramas | 100 % | No se admite deuda nueva sin justificación. |

- Un umbral no se compensa con líneas triviales: un `dataclass`, un getter o un
  `__repr__` no sustituyen la prueba de una regla.
- `# pragma: no cover` solo se admite en código defensivo inalcanzable, con
  comentario que explique por qué y sin aplicarlo nunca a una condición de
  negocio. Cada exclusión se cuenta en el informe.
- Si una línea ausente es el `else` de una regla de negocio, falta una prueba, no
  cobertura.

### 5.3 Prohibido inflar la suite

- Repetir la misma prueba con otro nombre, otro id o una fila `parametrize`
  idéntica para subir el conteo.
- Probar el mismo camino desde tres capas cuando la regla vive en una: la prueba
  de dominio es la que fija la regla; la de aplicación prueba la secuencia; la de
  aceptación prueba el contrato publicado. No se duplica la misma aserción.
- Añadir pruebas de detalles internos (helpers privados, orden de llamadas) solo
  para cubrir líneas.
- Usar snapshots o comparar el JSON completo como sustituto de aserciones
  semánticas.
- Declarar "cubierto" por el porcentaje global sin mirar `term-missing` ni las
  mutaciones.

## 6. Procedimiento completo

1. **Localiza el contrato**: escenario `E-NN` de la especificación, tabla de
   códigos, Protocol de `src/application/ports.py`, constante o ADR de la regla.
2. **Escribe la matriz de fronteras** (§2) en el docstring del archivo de prueba o
   en la descripción del PR.
3. **Escribe la prueba en RED** en `tests/domain/` o `tests/application/`, con
   nombre de comportamiento, valores literales y `parametrize` con `ids`.
4. **Ejecuta solo la prueba nueva** y captura el rojo:
   `uv run pytest tests/domain/test_<archivo>.py -k <nombre> -q`.
   El fallo debe ser `AssertionError` con el valor esperado del contrato. Si es un
   error de importación, de firma o de sintaxis, la prueba no está en RED: está
   rota.
5. **Implementa lo mínimo** para el verde, sin tocar otras pruebas ni relajar el
   contrato.
6. **GREEN y lint**: `uv run pytest -q` y `uv run ruff check src/ evals/ tests/`.
7. **Muta** cada condición de la tabla §4.4 que toque el cambio; exige rojo y
   revierte. Registra `RT-MUT-NN` con la prueba que falló.
8. **Mide cobertura por ramas** (§5) y revisa `term-missing`.
9. **Audita RT-1 a RT-4** con la plantilla §7 y corrige los hallazgos.
10. **Deja evidencia en el PR**: rojo inicial, verde, mutaciones y cobertura. Sin
    esa evidencia, "está probado" es una opinión.

Evidencia RED esperada:

```text
RT-RED-01 · test_similitud_de_0_74_no_es_equivalente
uv run pytest tests/domain/test_duplicate_rules.py -k 0_74 -q
FAILED ... AssertionError: 0.74 no debe ser equivalente
Motivo: el umbral se aplica con > en lugar de >=
```

Si el código ya existía y no hubo rojo real, no se declara TDD: se declara
"prueba de caracterización + mutación" y se aporta el rojo de la mutación.

## 7. Informe de auditoría

### 7.1 Cabecera y veredicto

```markdown
# Auditoría de pruebas — <capacidad o módulo> — <fecha>

- **Alcance**: archivos de `src/domain/`, `src/application/` y su suite.
- **Método**: revisión estática de RT-1..RT-4, mutación manual y cobertura por ramas.
- **Veredicto**: APTO | APTO CON RESERVAS | NO APTO
- **Cobertura**: dominio XX % línea / XX % rama; aplicación XX % / XX %.
```

Criterio del veredicto:

- **NO APTO** si hay un hallazgo RT-2 o RT-4 de severidad Alta sobre una regla de
  negocio, o si falta por completo un camino inválido del contrato (RT-3).
- **APTO CON RESERVAS** si solo hay hallazgos Medios o Bajos con plan y prueba de
  corrección.
- **APTO** si no quedan hallazgos abiertos y la cobertura cumple los umbrales.

### 7.2 Plantilla de hallazgo

```markdown
#### QA-NN — Título corto y accionable

- **Señal**: RT-1 | RT-2 | RT-3 | RT-4
- **Severidad**: Alta | Media | Baja
- **Ubicación**: `tests/...py:línea` (y `src/...py:línea` si aplica)
- **Evidencia**: nombre de la prueba, comando y salida relevante
- **Por qué es engañosa**: qué demuestra en realidad y qué deja sin probar
- **Corrección**: prueba concreta que se añade o se reescribe
- **Verificación**: mutación que debe hacerla fallar y cobertura esperada
- **Estado**: abierto | corregido | aceptado (con justificación)
```

Severidad:

| Severidad | Criterio |
|-----------|----------|
| **Alta** | La prueba no detecta la inversión de una regla de negocio, o un mock sustituye la lógica que se dice probar. |
| **Media** | Aserción débil en un camino de error, límite sin probar o cobertura de rama insuficiente en una regla. |
| **Baja** | Duplicación, nombre engañoso, `parametrize` redundante o estilo de aserción mejorable. |

### 7.3 Tabla resumen

| ID | Señal | Severidad | Ubicación | Estado |
|----|-------|-----------|-----------|--------|
| QA-01 | RT-4 | Alta | `tests/domain/test_sla_calculator.py:NN` | abierto |

## 8. Checklist antes de cerrar

- [ ] Cada prueba nace de un contrato identificable (escenario, tabla, Protocol o
      ADR) y su nombre declara el comportamiento.
- [ ] Existe evidencia de RED: `AssertionError` esperado, no error de importación.
- [ ] Los límites se prueban antes, en el límite y después, y ambos lados de cada
      condición de negocio.
- [ ] Los caminos inválidos y los códigos de error del contrato tienen prueba
      propia.
- [ ] RT-1: ninguna aserción vacía, tautológica, `is not None` como única prueba,
      `raises(Exception)` genérico ni bucle vacío.
- [ ] RT-2: ningún mock sustituye el dominio, el caso de uso o el helper bajo
      prueba; los dobles están solo en puertos de salida y tienen `spec` cuando
      son mocks.
- [ ] RT-3: no queda ninguna rama de negocio sin un caso que la haga falsa.
- [ ] RT-4: cada mutación de la tabla §4.4 aplicable produce al menos un fallo y la
      mutación se revirtió (`git diff` limpio).
- [ ] Cobertura por ramas medida: dominio ≥ 95 %/90 %, aplicación ≥ 90 %/85 %;
      código nuevo al 100 % de sus ramas.
- [ ] `term-missing` revisado; ninguna exclusión de cobertura oculta una regla.
- [ ] La suite no tiene pruebas infladas ni duplicadas; `parametrize` no repite
      casos.
- [ ] `uv run pytest -q` y `uv run ruff check src/ evals/ tests/` en verde.
- [ ] Pruebas offline: sin red, sin Gemini, sin PostgreSQL real y sin `sleep`.
- [ ] Código, docstrings y documentación en español; `CONTEXT_LOG.md` no se
      reescribe.

## 9. Referencias del repositorio

- `docs/constitution.md` §VII (BDD y pruebas ejecutables) y los invariantes de
  dominio y arquitectura que las pruebas deben respetar.
- `docs/adr/006-ciclo-vida-duplicados-sla.md` (umbral, ventana, herencia de clave,
  `INSERT` estricto y lock por componente).
- `docs/adr/002-calculo-sla-horario-habil.md` (P0/P1 24x7, P2/P3 hábil,
  escalamiento y festivos como deuda).
- `docs/adr/011-agente-triaje-langgraph-con-fallback.md` (degradación y estrategia
  publicada).
- `specs/h001-triaje-multi-interfaz.md` §9 (plan de pruebas) y las tablas de
  contrato de `specs/002-active-incidents-summary/`, `003-incident-lifecycle-sla/`
  y `006-langgraph-triage-agent/`.
- `src/application/ports.py` (Protocols que delimitan qué se puede doblar).
- `src/domain/triage_rules.py`, `src/domain/sla_calculator.py` y
  `src/domain/severity.py` (reglas y catálogo cerrado).
- `tests/conftest.py` (aislamiento del entorno y pinzas).
- `tests/domain/test_duplicate_rules.py` y `tests/domain/test_sla_calculator.py`
  (ejemplos de tabla de fronteras y mutaciones esperadas).
- `tests/application/test_services.py` (fakes de puertos y caminos de error).
- Skills relacionadas: `bdd-acceptance` (aceptación por el borde),
  `hexagonalarchitecture` (fronteras y lint de imports), `adr-writer` (enmienda
  del contrato) y `securityauditor` (pruebas de abuso y regresión de seguridad).
