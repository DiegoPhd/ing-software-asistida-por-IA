# ADR-012: Plataforma de evaluación de agentes sobre MLflow 3 autohospedado

- **Estado**: Aceptado
- **Fecha**: 2026-12-07
- **Autor(es)**: Diego Fernando Betancourt Cruz
- **Reemplaza a**: *(ninguno)*
- **Referencias**: ADR-003, ADR-008 (solo runtime), ADR-010, ADR-011

---

## 1. Contexto y Problema

H007 exige una suite reproducible que compare cuantitativamente los clasificadores
deterministas heredados con los agentes LangGraph de IncidentOps, tanto en métricas
exactas como en calidad de justificación mediante LLM-as-a-Judge. El detector de
duplicados de H005 y el agente de triaje de H006 ya comparten proveedor, grafo y
patrón de degradación determinista, pero todavía no comparten una forma homogénea
de medirse. El arnés de duplicados de la Práctica Guiada demuestra el patrón —golden
de ocho casos, scorers deterministas, juez LLM y dos corridas comparables—, pero la
plataforma que lo sostiene no está formalizada y la suite de triaje no existe.

La decisión pendiente es **qué plataforma ejecuta y registra esas evaluaciones**. No
es una decisión de negocio ni de dominio: es la infraestructura de medición del
ciclo de desarrollo de los agentes. Sin embargo, es estructural y difícil de revertir
porque introduce una dependencia de evaluación, un contenedor con su propio ciclo de
vida, un almacén de resultados y una frontera estática nueva. Cambiarla después
obligaría a reescribir el arnés, perder el historial de corridas y revisar las reglas
de importación que hoy protegen al núcleo.

Restricciones vigentes que enmarcan la decisión:

- `src/domain/` y `src/application/` no pueden importar librerías de evaluación ni
  SDKs de observabilidad: la Constitución §I y §II los mantienen puros, y ADR-003
  fija la regla de dependencia `adapters → application → domain`.
- La base operativa `db` no puede recibir escrituras de evaluación. El producto y el
  arnés deben compartir el mismo código, pero no el mismo almacenamiento.
- El despliegue es local, sobre un solo host y con Docker Compose; no hay plataforma
  de orquestación ni presupuesto para infraestructura gestionada.
- No se aceptan licencias pagas ni cuentas externas nuevas. La única dependencia
  externa que ya existe es la clave de Gemini, compartida por el índice semántico de
  ADR-010 y el triaje de ADR-011.
- La plataforma debe integrarse con LangGraph, Gemini y un juez configurable, y debe
  poder ejecutarse en un portátil de desarrollo sin competir por memoria con el
  producto.
- ADR-008 se cita únicamente por la topología de runtime con Compose; esta decisión
  no reinterpreta su alcance ni añade servicios al perfil por defecto.

---

## 2. Opciones Consideradas

1. **Statu quo — mantener el arnés de duplicados sin formalizar la plataforma**:
   - *Ventajas*: el arnés ya existe y funciona sobre MLflow y `db-eval`; no exige
     nuevas decisiones, contenedores ni reglas, y la suite de duplicados sigue
     disponible con coste inmediato cero. Es la opción correcta si el alcance se
     limitara a conservar lo ya probado.
   - *Desventajas*: la plataforma queda implícita y dependiente de convenciones; no
     hay una frontera estática que impida que `mlflow` se filtre a `src/`, ni un
     contrato común para la suite de triaje; el aislamiento de la base operativa
     depende de la disciplina; duplicados y triaje no se comparan de forma homogénea;
     H007 no se cierra.
   - *Motivo de rechazo*: el arnés actual es un buen punto de partida, pero no
     formaliza la plataforma ni habilita la suite de triaje. Dejar la decisión abierta
     permite que cada suite crezca con su propio criterio y que la frontera se
     degrade sin aviso.

2. **MLflow 3 autohospedado**:
   - *Ventajas*: Apache 2.0, un solo contenedor ligero
     (`ghcr.io/mlflow/mlflow:v3.18.0`), backend SQLite y artefactos en un volumen
     nombrado. Expone `mlflow.genai.evaluate()`, `@scorer` y `make_judge` con prefijo
     de proveedor `gemini:/`, de modo que el juez LLM se integra sin un servicio
     adicional. El arnés de duplicados ya lo usa, así que la suite de triaje hereda
     el mismo modelo de corridas, parámetros, métricas y trazas. Se ejecuta bajo
     `profiles: ["eval"]` junto a `db-eval`, sin tocar el perfil por defecto.
   - *Desventajas*: añade un contenedor y un volumen más; el backend SQLite no ofrece
     alta disponibilidad ni escrituras concurrentes; la interfaz está orientada a
     experimentos y no a observabilidad en vivo; el juez comparte familia con el
     agente y puede favorecerlo; la versión queda fijada y su API de trazas puede
     cambiar entre versiones.
   - *Motivo de elección*: es la única opción que cumple simultáneamente licencia
     permisiva, autohospedaje real, huella de un contenedor, integración nativa con
     Gemini/LangGraph y continuidad con el arnés ya probado.

3. **LangSmith con `openevals` y `agentevals`**:
   - *Ventajas*: es el ecosistema nativo de LangChain, con trazas, datasets,
     experimentos y evaluadores específicos para agentes. La integración con
     LangGraph es la más directa y la curva de adopción para el equipo es baja.
   - *Desventajas*: el plan gratuito solo existe en la nube y el autohospedaje es una
     modalidad Enterprise de pago con Kubernetes/Helm. Usar la nube envía reportes de
     incidentes a un tercero y crea una cuenta externa; autohospedarlo exige una
     plataforma de orquestación que el proyecto no tiene. El acoplamiento al
     ecosistema LangChain es mayor que el de una herramienta independiente.
   - *Motivo de rechazo*: incumple las restricciones de coste, cuentas externas y
     aislamiento local. La ventaja de integración no compensa una dependencia
     comercial para una evaluación offline.

4. **Arize Phoenix**:
   - *Ventajas*: evaluación y trazabilidad sobre OpenTelemetry, un contenedor
     ligero, código abierto y una UI útil para inspeccionar trazas de agentes. El
     enfoque OTel es estándar y facilita instrumentar LangGraph.
   - *Desventajas*: se distribuye bajo Elastic License 2.0, que no es una licencia
     permisiva y restringe ciertos usos del software; el ecosistema está dividido en
     varios paquetes, y la evaluación con Gemini exige más cableado propio que
     `make_judge`. La instrumentación OTel añade una capa que el arnés actual no
     necesita.
   - *Motivo de rechazo*: la licencia y la fragmentación del ecosistema introducen
     riesgo jurídico y operativo sin una ventaja decisiva frente a MLflow para el uso
     local previsto.

5. **Langfuse autohospedado**:
   - *Ventajas*: el núcleo es MIT, la UI es completa y cubre trazas, evaluaciones y
     gestión de datasets. Es una alternativa madura y atractiva si se necesita una
     consola de observabilidad además de la evaluación.
   - *Desventajas*: el despliegue autohospedado requiere del orden de seis o siete
     contenedores —PostgreSQL, ClickHouse, Redis, MinIO y servicios auxiliares—, con
     un consumo de RAM y una superficie operativa pensados para un servidor, no para
     un portátil. Esa complejidad duplica la del producto y excede el alcance de una
     suite offline.
   - *Motivo de rechazo*: la huella operativa contradice la restricción de un solo
     host y de un entorno de desarrollo ligero. Su ventaja en UI no se aprovecha en
     un arnés batch.

---

## 3. Decisión Arquitectónica

Se adopta **MLflow 3 autohospedado como plataforma de evaluación de los agentes
LangGraph de IncidentOps**. La decisión es una sola: **qué plataforma ejecuta y
registra las evaluaciones**. El aislamiento de `evals/`, la topología de contenedores
bajo el perfil `eval` y la configuración del juez son concreciones de esa misma
decisión, no ejes independientes.

**a) Frontera de evaluación.** `evals/` no es una capa de la arquitectura hexagonal:
vive fuera de `src/`, consume los adaptadores ya existentes y nunca es importado por
el producto. `src/domain/`, `src/application/` y `src/adapters/inbound/` prohíben
`mlflow` mediante Ruff `TID251`; los adaptadores de salida no incorporan lógica de
evaluación. Así, el SDK de evaluación no puede alcanzar el núcleo ni el transporte, y
el código evaluado no depende de cómo se evalúa.

**b) Topología aislada.** `db-eval` (:5433) y `mlflow` (:5000) son contenedores
dedicados bajo `profiles: ["eval"]`. La base operativa `db` y la API permanecen en el
perfil por defecto y no conocen el entorno de evaluación. `mlflow` se ejecuta como un
único contenedor con backend SQLite, un solo proceso de escritura y artefactos en un
volumen nombrado. El DSN de evaluación se valida para que use PostgreSQL, termine en
`_eval` y no coincida con `DATABASE_URL`; ninguna corrida escribe en `incidents` de la
base operativa. La ausencia de una arista `db → evals/` es parte de la decisión, no un
detalle de implementación.

**c) Registro homogéneo.** Cada suite publica experimentos y corridas con parámetros,
métricas, trazas y artefactos en el mismo servidor de tracking. Los scorers
deterministas y el juez LLM son componentes del arnés, no reglas del dominio; el
golden y los informes son evidencia de evaluación, no una segunda fuente de verdad
del negocio. El arnés de duplicados es el precedente y la suite de triaje reutiliza el
mismo contrato de corrida.

**d) Juez parametrizado.** El juez se configura con `GEMINI_JUDGE_MODEL` y se fija en
`gemini-3.5-flash-lite` por decisión operativa. Se asume el riesgo de auto-preferencia
al compartir familia con el agente y se compensa con `generate_rationale_first=True`,
una rúbrica explícita de anclaje en la evidencia y calibración humana registrada. La
elección del modelo es un parámetro reversible por entorno, no una segunda decisión
estructural.

**e) Criterio de elección.** MLflow gana porque cumple las restricciones con el menor
coste estructural: licencia Apache 2.0, autohospedaje local, un contenedor, backend
SQLite suficiente para corridas secuenciales e integración directa con Gemini. Las
opciones rechazadas fallan en al menos una restricción dura: LangSmith exige nube o
Enterprise de pago, Phoenix añade una licencia no permisiva y fragmentación, y
Langfuse multiplica la infraestructura para un portátil.

```mermaid
flowchart LR
    subgraph PRODUCTO["Producto · perfil por defecto"]
        DB[("db<br/>PostgreSQL operativa")]
    end

    subgraph HEX["src/ · arquitectura hexagonal"]
        IN["Adaptadores de entrada<br/>REST · CLI · MCP"]
        APP["Aplicación<br/>IncidentService y puertos"]
        DOM["Dominio<br/>reglas puras"]
        OUT["Adaptadores de salida<br/>repositorios · agentes"]
    end

    subgraph EVAL["Evaluación · profiles: eval"]
        EVALS["evals/<br/>golden · scorers · juez"]
        DBEVAL[("db-eval<br/>PostgreSQL desechable")]
        MLFLOW["mlflow<br/>tracking · trazas · artefactos"]
    end

    IN --> APP
    APP --> DOM
    APP -.->|implementado por| OUT
    OUT --> DB
    EVALS --> OUT
    EVALS --> DBEVAL
    EVALS --> MLFLOW
```

El diagrama fija la topología y las fronteras: `evals/` depende de los adaptadores,
nunca al revés; `db` solo recibe tráfico del producto; `db-eval` y `mlflow` viven en el
perfil de evaluación. No existe arista entre `db` y `evals/`, y esa ausencia es la
garantía de que una corrida no puede escribir en la base operativa.

---

## 4. Consecuencias y Trade-offs

- **Positivas**:
  - **Una sola plataforma local**: duplicados y triaje comparten experimentos,
    métricas, trazas y artefactos, de modo que las comparaciones entre baseline y
    agente son homogéneas y acumulativas.
  - **Licencia y coste**: Apache 2.0 y autohospedaje eliminan licencias pagas y
    cuentas externas; el único coste variable sigue siendo la cuota de Gemini que el
    producto ya usa.
  - **Integración con Gemini**: `make_judge` con prefijo `gemini:/` evita un servicio
    de evaluación adicional y permite mantener el juez en el mismo proveedor que el
    agente, con un parámetro de entorno para sustituirlo.
  - **Aislamiento de la base operativa**: el perfil `eval`, el DSN terminado en
    `_eval` y la validación contra `DATABASE_URL` impiden que una corrida escriba en
    `db`; la pérdida de `db-eval` solo afecta a la evaluación.
  - **Frontera verificable**: Ruff `TID251` impide que `mlflow` entre en el dominio,
    la aplicación o los adaptadores de entrada, y `evals/` no se importa desde `src/`.
    La separación no depende solo de disciplina.
  - **Reproducibilidad**: parámetros, métricas y artefactos quedan persistidos en el
    volumen de MLflow, y el informe puede regenerarse desde el servidor de tracking.

- **Negativas / Trade-offs**:
  - **Un contenedor más en el entorno de evaluación**: MLflow suma un servicio, un
    volumen y un ciclo de vida que hay que arrancar y mantener junto a `db-eval`; el
    perfil por defecto no cambia, pero la evaluación pesa más que el producto.
  - **SQLite sin alta disponibilidad**: el backend es un archivo con un solo escritor;
    no soporta corridas concurrentes ni recuperación automática. Es aceptable para un
    investigador local y no para un equipo evaluando en paralelo.
  - **Dependencia de la cuota de Gemini**: el juez, los embeddings y el agente
    comparten proveedor; sin clave o con cuota agotada solo quedan los scorers
    deterministas, y la evaluación de calidad de justificación se degrada.
  - **Juez del mismo modelo que el agente**: la auto-preferencia y la indulgencia son
    un sesgo real. `generate_rationale_first=True`, la rúbrica explícita y la
    calibración humana lo mitigan, pero no lo eliminan.
  - **Sin observabilidad en vivo**: MLflow registra experimentos y trazas de
    evaluación, no monitoriza producción ni alerta sobre degradaciones en tiempo
    real. Es una herramienta de laboratorio, no un sistema de observabilidad.
  - **Acoplamiento a la versión**: la imagen se fija en `v3.18.0` y la API de trazas
    puede cambiar entre versiones; el informe ya requiere adaptaciones por cómo
    MLflow persiste las trazas de `predict_fn`.

- **No resuelto**:
  - No se define aquí el contenido del golden de triaje, sus umbrales de aceptación
    ni la métrica exacta de comparación entre baseline y agente.
  - No se añade alta disponibilidad, ejecución concurrente ni una puerta automática de
    CI que bloquee regresiones; el ADR fija la plataforma, no el proceso de promoción.
  - No se sustituye la calibración humana: el juez LLM sigue siendo una señal que debe
    contrastarse con una muestra revisada por personas.
  - No se incorpora observabilidad en vivo del producto ni se convierte MLflow en una
    dependencia de producción.
