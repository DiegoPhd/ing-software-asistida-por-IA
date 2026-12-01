# ADR-011: Triaje agéntico detrás de un puerto con respaldo determinista

- **Estado**: Aceptado (enmendado el 2026-12-01)
- **Fecha**: 2026-11-30
- **Autor(es)**: Diego Fernando Betancourt Cruz
- **Reemplaza a**: Reemplazo parcial de la restricción de «motor de triaje exclusivamente determinista por reglas», derivada de la Constitución §I («Núcleo determinista único»), §II («Dominio puro y auditable») y la sección «Triaje, lote y duplicados». ADR-003 no la enuncia literalmente: solo fija la topología hexagonal y la regla de dependencia, que este ADR conserva. La enmienda constitucional se tramita en el mismo PR con `/speckit.constitution`.
- **Enmienda (2026-12-01)**: la composición de §3.d y el trade-off «Dependencia de configuración» de §4 se amplían: el agente se inyecta siempre que exista `GEMINI_API_KEY`, con cualquier motor de almacenamiento, y el índice semántico pasa a ser un soporte opcional que sólo habilita la recuperación de contexto. Se corrige además §3.b y el diagrama: la fachada determinista vive en `src/adapters/outbound/`, junto al agente, no en el dominio. La decisión estructural —puerto, adaptador y respaldo determinista— no cambia; la enmienda constitucional es MINOR (1.3.0 → 1.4.0).

---

## 1. Contexto y Problema

El triaje vigente clasifica un reporte comparando subcadenas contra un catálogo
cerrado de marcadores, aplica la precedencia P0 → P1 → P2 → P3 y usa P2 como
valor por defecto. Ese motor es determinista, barato y suficiente para los casos
del catálogo, pero su criterio es léxico: no distingue el impacto real de una
palabra aislada ni reconoce un mismo síntoma descrito con otras palabras. Las
consecuencias conocidas son tres:

- **Paráfrasis no reconocidas**: un reporte que afirma que «toda la facturación
  está caída», sin usar «502» ni «indisponibilidad», se queda en la severidad por
  defecto.
- **Falsos positivos por términos sueltos**: una mención incidental de
  «certificado» basta para enrutar a infra-certificates, y el caso histórico de
  «hoy» —que la Constitución prohíbe como criterio— ilustra el mismo riesgo: una
  palabra aislada que no mide impacto real.
- **Falsos negativos de seguridad**: un acceso a datos de otro tenant que no
  repite la fórmula exacta del catálogo se enruta como reporting-api/otros en
  lugar de security-audit, incluso cuando el impacto real es P0 o P1.

La tentación es sustituir las reglas por un modelo generativo. El problema es de
fronteras, no de prompt: un clasificador con red, cuota y salida variable no
puede vivir en `src/domain/` sin romper la pureza del núcleo, y un dominio que
importe el SDK del proveedor deja de ser auditable y reproducible. Además, el
triaje alimenta REST, CLI y MCP desde el mismo caso de uso, de modo que cualquier
solución debe conservar la paridad entre los tres canales y seguir respondiendo
cuando no hay conexión, cuota o `GEMINI_API_KEY`.

Restricciones vigentes que enmarcan la decisión:

- La Constitución §I declara `src/domain/` como única definición de entidades,
  valores y reglas de negocio, y sitúa la clasificación por impacto y el catálogo
  de componentes y equipos en `triage_rules.py`.
- La Constitución §II prohíbe en el dominio la red, el entorno, la E/S implícita
  y toda dependencia fuera de la biblioteca estándar, y exige que la misma
  entrada produzca la misma salida byte a byte.
- La sección «Triaje, lote y duplicados» fija que el triaje se basa en impacto
  real, nunca en palabras emocionales, y reserva al dominio la tabla exhaustiva
  de palabras y componentes.
- ADR-003 fija la regla de dependencia `adapters → application → domain`, los
  puertos como `typing.Protocol` y una única raíz de composición. No contiene una
  prohibición literal del triaje asistido por modelo; su topología sigue vigente.
- El stack de LangGraph, `langchain-google-genai` y pgvector ya existe desde
  H005 para la detección de duplicados. Esta decisión no lo amplía con un motor
  nuevo, sino que reutiliza el que ya está aprobado.
- `IncidentSemanticSearchPort` es una lectura del índice derivado y no participa
  en la transacción de alta ni decide `duplicate_group_key`.

La restricción que se relaja no aparece con la frase «motor de triaje
exclusivamente determinista» en la Constitución ni en ADR-003. Se deriva de la
combinación de §I y §II: si las reglas de triaje sólo pueden vivir en un dominio
puro y sin red, el motor sólo puede ser determinista. Por eso el reemplazo es
parcial y la enmienda se tramita en la Constitución en el mismo PR, en lugar de
atribuir a ADR-003 un texto que no tiene.

---

## 2. Opciones Consideradas

1. **Opción A — Acoplar LangChain y Gemini al dominio y reemplazar `triage_rules.py`**:
   - *Ventajas*: es el camino más corto para prototipar; el modelo dispone
     directamente de las entidades y del catálogo, sin puertos ni mapeos; hay un
     único lugar donde leer la clasificación y no se añaden indirecciones.
   - *Desventajas*: `src/domain/` importaría LangGraph, el SDK del proveedor y
     Pydantic, y haría red desde el núcleo; se rompen §I, §II y las reglas de Ruff
     de frontera. El triaje dejaría de ser reproducible y las pruebas unitarias
     necesitarían clave y conectividad. CLI, REST y MCP quedarían acoplados al
     ciclo de vida del proveedor, y un cambio de modelo obligaría a editar el
     dominio. El respaldo determinista habría que reconstruirlo fuera del
     dominio, con lo que la decisión no elimina complejidad: sólo la esconde.
   - *Motivo de rechazo*: sacrifica la pureza y la auditabilidad del núcleo para
     ahorrar una indirección, y hace que la indisponibilidad del proveedor sea una
     indisponibilidad del servicio.

2. **Opción B — Puerto de clasificación, respaldo determinista en el dominio y
   agente en un adaptador de salida**:
   - *Ventajas*: `TriageClassifierPort` en la aplicación invierte la dependencia:
     el caso de uso pide una clasificación y no conoce LangGraph ni Gemini. El
     dominio conserva `classify_impact` como baseline y sigue siendo la autoridad
     del catálogo, de modo que el agente propone y el dominio valida. El agente
     vive en `src/adapters/outbound/` y reutiliza `IncidentSemanticSearchPort`
     para enriquecerse con incidentes parecidos sin escribir en el índice. La
     raíz de composición decide qué implementación se inyecta y el resto del
     sistema no cambia. Los tres canales mantienen la misma operación, y sin
     clave, sin cuota o sin red la respuesta sigue existiendo con el baseline.
     Los dobles en memoria permiten probar la aplicación sin proveedor.
   - *Desventajas*: añade un puerto, un adaptador y cableado; `typing.Protocol`
     no verifica la conformidad en tiempo de ejecución, así que la firma del
     baseline y la del puerto pueden divergir sin que nadie lo note. El agente
     introduce latencia, coste por token y variación entre ejecuciones; envía
     texto de incidentes a un proveedor externo y recibe entrada no confiable,
     por lo que la salida debe validarse siempre contra el catálogo cerrado. El
     historial semántico sólo existe con PostgreSQL y clave, así que la calidad
     del agente depende de la configuración. El respaldo puede ocultar una
     degradación si la estrategia no se audita, y las dos señales —agente y
     reglas— pueden discrepar sin reconciliarse.
   - *Motivo de elección*: es la única opción que mejora el recall sin convertir
     al proveedor en requisito de disponibilidad y sin romper la frontera
     hexagonal.

3. **Opción C — Statu quo: mantener únicamente las reglas deterministas**:
   - *Ventajas*: coste operativo nulo, latencia mínima, comportamiento
     reproducible y ya probado, sin datos que salgan del sistema ni dependencia
     de cuota. Es la opción correcta si el recall léxico se considera suficiente
     o si el despliegue no puede permitirse un proveedor externo.
   - *Desventajas*: no resuelve las paráfrasis, mantiene los falsos positivos por
     palabras aisladas y deja pasar los falsos negativos de seguridad; el hueco
     de recall no disminuye con el volumen y el operador sigue corrigiendo a mano.
   - *Motivo de rechazo*: deja intacto el problema que motiva el hito. Aun así,
     sigue siendo el comportamiento por defecto cuando el agente no está
     configurado, de modo que la opción no desaparece: queda como reserva.

---

## 3. Decisión Arquitectónica

Se adopta la **Opción B**: el triaje se desacopla mediante un puerto de
aplicación, el dominio conserva la clasificación determinista como baseline y el
agente LangGraph + Gemini se implementa como adaptador de salida que reutiliza
la búsqueda semántica en modo lectura. La decisión es una sola: **dónde vive la
frontera del clasificador de triaje**.

**a) Puerto en la aplicación.** `src/application/ports.py` declara
`TriageClassifierPort` como `typing.Protocol`. Recibe el identificador y el texto
crudo del reporte y devuelve un `TriageResult`; su firma no menciona LangGraph,
Gemini, Pydantic ni tipos de transporte. `IncidentService` depende del puerto y
no de una implementación, igual que ya ocurre con la persistencia, el reloj y la
búsqueda semántica.

**b) Baseline determinista en el dominio.** `classify_impact` permanece en
`src/domain/triage_rules.py` con su precedencia, su valor por defecto y su orden
de comprobación de componentes. `RuleBasedTriageClassifier` es una fachada pura
sobre esa función: expone un método `classify`, no importa el puerto ni la
aplicación y satisface el `Protocol` de forma estructural. Esa ausencia de
importación es deliberada: el dominio no gana una arista saliente y la
conformidad se comprueba con pruebas, no con herencia. La fachada vive en
`src/adapters/outbound/`, junto al agente, porque es el adaptador determinista que
la composición inyecta cuando no hay clave; la regla de impacto, en cambio, no se
mueve del dominio. `team_for_component` sigue siendo la única autoridad para
resolver el equipo dentro del catálogo cerrado.

**c) Agente en un adaptador de salida.** `LangGraphTriageAgent` vive en
`src/adapters/outbound/`. Recupera incidentes parecidos a través de
`IncidentSemanticSearchPort` —sólo lectura, sin indexar, sin DDL y sin tocar
`incidents`—, pide al modelo una clasificación estructurada y la contrasta con el
catálogo del dominio antes de devolverla. Un componente desconocido, una
severidad fuera del enum, un equipo que no corresponda al componente o una
respuesta incompleta se descartan. Ante cualquier fallo —clave ausente, cuota
agotada, timeout, error de red o salida inválida— el adaptador delega en
`RuleBasedTriageClassifier` y devuelve el resultado con la estrategia aplicada,
de modo que el caso de uso pueda exponerla. El agente nunca decide
`duplicate_group_key`: esa clave sigue siendo responsabilidad del camino de
duplicados de H003 y H005.

**d) Composición única.** `src/adapters/outbound/factory.py` inyecta el agente
siempre que `GEMINI_API_KEY` esté presente, con independencia del motor de
almacenamiento; en cualquier otro caso inyecta el clasificador determinista. La
aplicación no elige, sólo recibe. El índice semántico —que sólo existe con
PostgreSQL— es un soporte opcional: sin él el agente clasifica con el texto y
`similar_incident_ids` queda vacío, sin degradar la estrategia. El arranque no abre
conexiones ni ejecuta DDL por el hecho de construir el clasificador, y el agente
importa LangGraph y LangChain de forma perezosa para que la ausencia del proveedor
no impida importar el módulo.

**e) Gobernanza.** La enmienda no deroga §I ni §II: el núcleo sigue siendo puro
y determinista, y el baseline sigue viviendo en el dominio. Lo que se amplía es
la guía sobre qué puede clasificar el sistema, no la pureza del núcleo.
La enmienda es MINOR y se tramita con `/speckit.constitution` en el mismo PR que
este ADR. ADR-003, ADR-009 y ADR-010 permanecen vigentes; no se renumeran ni se
editan.

```mermaid
flowchart LR
    subgraph Dominio
        T["TriageResult<br/>catálogo cerrado"]
    end
    subgraph Aplicacion["Aplicación"]
        S["IncidentService"]
        P1["TriageClassifierPort"]
        P2["IncidentSemanticSearchPort"]
    end
    subgraph Adaptadores
        F["Raíz de composición"]
        R["RuleBasedTriageClassifier<br/>fachada sobre classify_impact"]
        G["LangGraphTriageAgent"]
        M["LangGraph + Gemini"]
        V["PgVectorIncidentSemanticStore"]
        I["REST · CLI · MCP"]
    end
    I --> S
    S --> P1
    P1 -.-> R
    P1 -.-> G
    G --> P2
    G --> M
    P2 -.-> V
    F --> S
    F --> R
    F --> G
    F --> V
    S --> T
    R --> T
```

Las flechas continuas son dependencias de compilación y las punteadas indican
implementación estructural de un puerto. El dominio no tiene aristas hacia la
aplicación ni hacia los adaptadores: esa ausencia es la garantía de que el agente
no puede infiltrarse en el núcleo. El agente depende de la aplicación a través
del puerto semántico, nunca al revés.

La decisión se justifica contra las restricciones, no por preferencia: mantiene
la disponibilidad porque el baseline siempre responde; conserva la paridad porque
los tres canales comparten el mismo caso de uso; preserva la auditabilidad porque
la propuesta del modelo se valida contra el catálogo del dominio; y reutiliza el
stack y el índice ya aprobados en H005 en lugar de introducir un motor nuevo.

---

## 4. Consecuencias y Trade-offs

- **Positivas**:
  - **Desacoplamiento del proveedor**: la aplicación y el dominio dejan de
    depender de LangGraph, de Gemini y de la forma concreta del prompt; cambiar
    de modelo o de grafo es un cambio localizado en el adaptador y la raíz de
    composición.
  - **Disponibilidad por diseño**: sin red, sin cuota o sin clave, la misma
    operación responde con el baseline determinista; el proveedor es una mejora
    de recall, no un requisito.
  - **Paridad entre canales**: REST, CLI y MCP siguen compartiendo el caso de uso
    y reciben la misma clasificación y la misma estrategia auditada.
  - **Dominio intacto**: el catálogo, la precedencia, el valor por defecto y la
    validación del equipo siguen en `src/domain/`, y el agente no puede saltarse
    ninguna de esas reglas.
  - **Reutilización**: el agente aprovecha el índice semántico y el stack de
    H005 sin escribir en el índice ni alterar la ruta de alta.
  - **Testabilidad**: un doble en memoria del puerto permite probar la
    aplicación sin clave, sin red y sin base de datos.

- **Negativas / Trade-offs**:
  - **Coste y latencia**: cada clasificación asistida añade una llamada al
    proveedor, consumo de tokens y una latencia variable que el baseline no
    tiene; el tiempo de espera debe acotarse para no degradar el canal.
  - **Exposición de datos**: el texto del incidente se envía a un proveedor
    externo. No se define aquí una política de redacción ni de retención; es un
    riesgo asumido que debe revisarse antes de operar con datos reales.
  - **Entrada no confiable**: el reporte puede contener instrucciones dirigidas
    al modelo. El adaptador trata la salida como una propuesta y la valida
    contra el catálogo, pero la defensa es estructural, no semántica.
  - **Conformidad no verificada**: `RuleBasedTriageClassifier` satisface el
    `Protocol` sin heredar de él, y `typing.Protocol` no comprueba la firma en
    tiempo de ejecución. Un cambio en el puerto puede dejar el baseline
    desalineado sin error de importación; hacen falta pruebas de contrato.
  - **Dependencia de configuración**: el agente se compone con `GEMINI_API_KEY` en
    cualquier motor; sin clave el triaje vuelve a ser puramente léxico. El índice
    histórico sólo existe con PostgreSQL, así que en SQLite o memoria el agente
    clasifica sin contexto y `similar_incident_ids` queda vacío. La mejora de recall
    está disponible en todos los despliegues; la de contexto, sólo donde hay
    almacén semántico.
  - **Respaldo opaco**: si la estrategia no se audita, una caída del proveedor
    parece una clasificación normal. La respuesta del caso de uso debe declarar
    qué camino produjo la clasificación y los diagnósticos deben ir a `stderr`,
    nunca a `stdout`.
  - **Señales no reconciliadas**: el agente y las reglas pueden discrepar sobre
    severidad o componente. El ADR no define una votación ni una segunda
    opinión; la discrepancia queda registrada, no resuelta.

- **No resuelto**:
  - No se define una política de redacción de datos personales ni de retención
    en el proveedor.
  - No se calibra un umbral de confianza ni se especifica qué hacer cuando el
    agente y el baseline empatan en severidad pero difieren en componente.
  - No se añade un modelo local ni una ejecución sin red más allá del baseline.
  - No se modifica la detección de duplicados ni la clave de grupo: el agente de
    triaje es ortogonal a ese camino.
  - No se define una migración del catálogo histórico al índice semántico; esa
    deuda sigue siendo la de ADR-010.
