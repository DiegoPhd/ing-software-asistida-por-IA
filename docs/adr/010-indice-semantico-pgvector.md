# ADR-010: Índice semántico de incidentes sobre pgvector detrás de un puerto

- **Estado**: Aceptado
- **Fecha**: 2026-11-30
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: *(ninguno)*

---

## 1. Contexto y Problema

La detección de duplicados de H003 compara candidatos activos del mismo
componente con una regla estructural determinista sobre el texto. Esa regla no
reconoce paráfrasis, sinónimos ni reportes que describen el mismo síntoma con
otras palabras, y el operador no dispone de una consulta de «incidentes
parecidos» para incidentes ya registrados. El problema es estructural: la
similitud léxica vive en el dominio, pero el volumen y la recuperación
aproximada por significado exigen un índice que el almacenamiento relacional
convencional no ofrece.

La restricción vigente es que la recuperación no puede acoplar el dominio ni la
capa de aplicación a un proveedor de embeddings ni a una extensión de base de
datos. PostgreSQL ya es el motor aprobado para H004 y la topología de referencia
lo comparte entre la API y el servidor MCP local. La decisión debe preservar la
frontera hexagonal, el `INSERT` estricto sobre `incidents` y la paridad entre los
adaptadores de entrada.

Una vez aceptado el índice, aparece una segunda mitad del mismo problema: el
caso de uso necesita invocarlo sin convertir la aplicación en dependiente de
pgvector, de LangGraph ni de Gemini, y sin que un fallo del proveedor externo
impida registrar incidentes. La detección asistida por modelo debe ser una
mejora de recall, nunca un requisito de disponibilidad del alta; además, la
consulta de incidentes parecidos debe seguir siendo posible cuando el operador
la solicite de forma explícita.

---

## 2. Opciones Consideradas

1. **Statu quo — solo duplicados estructurales**:
   - *Ventajas*: sin dependencias nuevas, sin infraestructura adicional y con
     comportamiento determinista ya probado.
   - *Desventajas*: no recupera paráfrasis ni sinónimos; el operador no puede
     consultar incidentes parecidos; la deuda de recall crece con el volumen.
   - *Motivo de rechazo*: no resuelve la necesidad que motiva la decisión.

2. **Búsqueda léxica en el motor relacional (`tsvector`/FTS)**:
   - *Ventajas*: usa la base ya presente, sin proveedor externo ni extensión
     vectorial; indexación y consulta son locales y deterministas.
   - *Desventajas*: sigue dependiendo de coincidencias de términos, no de
     significado; el stemming por idioma añade configuración y no cubre
     paráfrasis entre reportes; no habilita un umbral de similitud semántica.
   - *Motivo de rechazo*: no mejora el recall semántico que se busca.

3. **Índice vectorial en memoria (FAISS o similar)**:
   - *Ventajas*: control total del índice, sin privilegios de base de datos ni
     extensión; latencia baja para un proceso único.
   - *Desventajas*: el índice se pierde al reiniciar y debe reconstruirse desde
     el almacenamiento; no se comparte entre procesos ni réplicas (la API en
     contenedor y el MCP local dejarían de ver el mismo índice); consume memoria
     proporcional al catálogo.
   - *Motivo de rechazo*: rompe la fuente de verdad compartida y añade un estado
     efímero que el despliegue no puede recuperar.

4. **pgvector con índice HNSW en el PostgreSQL existente**:
   - *Ventajas*: el índice vive en la misma base que ya comparten API y MCP;
     persiste con el volumen; la distancia coseno y HNSW son nativos; el
     adaptador queda detrás de un puerto y el dominio sigue puro.
   - *Desventajas*: requiere la extensión `vector` y privilegios para crearla;
     la generación de embeddings depende de un proveedor externo y de su clave;
     HNSW es aproximado y los filtros por estado o umbral se aplican después del
     recorrido del índice, por lo que el número de resultados puede ser menor
     que el límite; el índice derivado debe reindexarse cuando cambian título,
     texto o estado.

5. **Invocar pgvector y el modelo directamente desde `IncidentService`**:
   - *Ventajas*: menos clases y un camino único y explícito para el alta y la
     búsqueda.
   - *Desventajas*: la capa de aplicación importaría el cliente de Gemini y el
     contrato del modelo; el dominio dejaría de ser independiente del proveedor
     y cualquier cambio de modelo o de grafo tocaría el caso de uso; el alta
     quedaría acoplada a la disponibilidad del proveedor.
   - *Motivo de rechazo*: rompe la frontera hexagonal que el resto del proyecto
     mantiene y hace imposible sustituir el verificador sin editar la aplicación.

6. **Detección solo heurística y búsqueda semántica únicamente manual**:
   - *Ventajas*: el alta no depende de ningún servicio externo y conserva la
     regla determinista de H003.
   - *Desventajas*: el recall semántico no mejora la detección automática; el
     operador tendría que buscar manualmente cada reporte antes de darlo de alta.
   - *Motivo de rechazo*: deja sin usar el índice para el caso que más lo
     necesita y no cumple el objetivo de detectar paráfrasis en el alta.

---

## 3. Decisión Arquitectónica

Se adopta un índice semántico de incidentes sobre pgvector, en una tabla
auxiliar, expuesto mediante un puerto de aplicación y aislado en un adaptador de
salida. El índice no sustituye a `incidents` ni participa en la transacción de
alta: es una proyección derivada que se actualiza de forma idempotente y cuya
pérdida solo degrada la recuperación semántica, nunca la verdad persistida.

La invocación también queda detrás de puertos. `IncidentService` recibe un
`IncidentSemanticSearchPort` y un `DuplicateDetectorPort` opcionales; la
aplicación orquesta y decide, pero no conoce LangGraph, Gemini ni pgvector. La
selección concreta ocurre únicamente en la raíz de composición.

```mermaid
flowchart LR
    subgraph Dominio
        M["SimilarIncidentMatch<br/>DuplicateDetectionResult<br/>DuplicateAssessment"]
    end
    subgraph Aplicacion["Aplicación"]
        S["IncidentService"]
        P1["IncidentSemanticSearchPort"]
        P2["DuplicateDetectorPort"]
        P3["IncidentRepositoryPort"]
    end
    subgraph Adaptadores
        F["Raíz de composición"]
        L["LangGraphDuplicateDetector"]
        H["HeuristicDuplicateDetector"]
        V["PgVectorIncidentSemanticStore"]
        R["PostgreSQL / SQLite"]
        E["Proveedor de embeddings"]
        G["Gemini"]
    end
    subgraph Datos
        DB["PostgreSQL + pgvector<br/>incident_embeddings"]
    end
    S --> P1
    S --> P2
    S --> P3
    P1 -.-> V
    P2 -.-> L
    P2 -.-> H
    L --> P1
    L --> H
    L --> G
    H --> P3
    V --> E
    V --> DB
    P3 -.-> R
    F --> S
    F --> L
    F --> H
    F --> V
    S --> M
```

El adaptador semántico se compone solo para PostgreSQL con `GEMINI_API_KEY`
presente. En SQLite, en memoria o sin clave, la raíz inyecta
`HeuristicDuplicateDetector`, que ejecuta la regla estructural de H003 con el
`Incident` completo y conserva la semántica de `created_at`, componente,
severidad y orden canónico. El índice pgvector se construye a través de un proxy
perezoso: la composición no abre conexiones ni ejecuta DDL, de modo que
`check_health` mantiene su contrato de solo conectividad y el arranque no
depende de que la base o la extensión estén listas.

El flujo de detección en el alta es una degradación en cascada, no una
dependencia dura:

1. `IncidentService.create_incident` calcula una vez la evaluación estructural
   clásica para sembrar la clave de grupo y, si no hay detector inyectado,
   conserva exactamente el camino H003.
2. Con un detector inyectado, su veredicto es la autoridad. El grafo de
   `LangGraphDuplicateDetector` recupera hasta cinco candidatos abiertos por
   similitud coseno (`≥ 0.50`, excluyendo el propio incidente).
3. Sin candidatos, el grafo termina con `strategy="semantic_short_circuit"` y
   sin invocar al modelo. Con candidatos, pide un veredicto estructurado a Gemini
   y descarta identificadores que no pertenezcan a la lista recuperada.
4. Si el índice falla, el modelo no responde, se agota el tiempo o falta la
   clave, el grafo delega en `HeuristicDuplicateDetector` y marca
   `strategy="heuristic_fallback"`. Un fallo del proveedor nunca aborta el alta.
5. Si el veredicto es duplicado, el servicio resuelve la clave de grupo desde el
   original más antiguo y persiste con el `INSERT` estricto de siempre. El aviso
   sigue siendo informativo: no fusiona ni modifica incidentes previos.

La búsqueda explícita de incidentes parecidos se expone como caso de uso de solo
lectura, `search_similar_incidents`. Valida la consulta y el límite, delega en el
puerto cuando está configurado y publica `SEARCH_ALMACEN_NO_DISPONIBLE` (503)
cuando no existe o no responde, sin reinterpretar la regla en el adaptador de
entrada.

`ON CONFLICT DO UPDATE` se limita a la tabla auxiliar del índice: el alta de
incidentes mantiene su `INSERT` estricto y su rechazo de identificadores
duplicados. La indexación posterior al `save_incident` es tolerante: un fallo de
cuota o de red se registra en `stderr` y no revierte el incidente ya persistido.

---

## 4. Consecuencias y Trade-offs

- **Positivas**: la recuperación semántica comparte la misma base que la API y
  el MCP; el puerto mantiene el dominio y la aplicación libres de pgvector, de
  LangGraph y del proveedor de embeddings; la indexación es idempotente y no
  altera incidentes previos; la extensión y el índice son idempotentes y no
  introducen un motor adicional; el alta conserva la regla determinista como
  reserva y sigue funcionando con el proveedor caído; la composición perezosa
  evita DDL y latencia de arranque en `cli health`.
- **Negativas / Trade-offs**: se asume dependencia operativa de la extensión
  `vector` y de la clave del proveedor de embeddings; el índice es aproximado y
  los filtros posteriores pueden reducir el número de resultados; la
  reindexación no es automática y queda como deuda explícita; la ruta SQLite no
  ofrece búsqueda semántica; la generación de embeddings ocurre fuera de la
  transacción de alta, por lo que un fallo del proveedor no revierte el
  incidente; la verificación con el modelo ocurre dentro del cerrojo por
  componente y por eso se acota con un tiempo máximo de espera.
- **No resuelto**: no se define una migración masiva del catálogo histórico ni
  una política de reconstrucción programada; tampoco se añade un bloqueo
  distribuido para la indexación. El corto circuito semántico puede declarar
  «no duplicado» aunque la regla estructural hubiera encontrado equivalentes:
  el veredicto y su estrategia quedan auditados en `DuplicateDetectionResult`,
  pero no se reconcilian ambas señales. La búsqueda semántica se expone solo por
  MCP; REST y CLI conservan sus contratos actuales.
