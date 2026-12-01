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

---

## 3. Decisión Arquitectónica

Se adopta un índice semántico de incidentes sobre pgvector, en una tabla
auxiliar, expuesto mediante un puerto de aplicación y aislado en un adaptador de
salida. El índice no sustituye a `incidents` ni participa en la transacción de
alta: es una proyección derivada que se actualiza de forma idempotente y cuya
pérdida solo degrada la recuperación semántica, nunca la verdad persistida.

```mermaid
flowchart LR
    subgraph Dominio
        M["SimilarIncidentMatch<br/>DuplicateDetectionResult"]
    end
    subgraph Aplicacion["Aplicación"]
        S["IncidentService"]
        P1["IncidentSemanticSearchPort"]
        P2["DuplicateDetectorPort"]
    end
    subgraph Adaptadores
        F["Raíz de composición"]
        V["PgVectorIncidentSemanticStore"]
        E["Proveedor de embeddings"]
    end
    subgraph Datos
        DB["PostgreSQL + pgvector<br/>incident_embeddings"]
    end
    S --> P1
    S --> P2
    P1 -.-> V
    P2 -.-> V
    V --> E
    V --> DB
    F --> S
    F --> V
    S --> M
```

La composición del adaptador queda en la raíz de composición y solo aplica a
PostgreSQL; la ruta en memoria o SQLite conserva el comportamiento anterior.
`ON CONFLICT DO UPDATE` se limita a la tabla auxiliar del índice: el alta de
incidentes mantiene su `INSERT` estricto y su rechazo de identificadores
duplicados.

---

## 4. Consecuencias y Trade-offs

- **Positivas**: la recuperación semántica comparte la misma base que la API y
  el MCP; el puerto mantiene el dominio y la aplicación libres de pgvector y del
  proveedor de embeddings; la indexación es idempotente y no altera incidentes
  previos; la extensión y el índice son idempotentes y no introducen un motor
  adicional.
- **Negativas / Trade-offs**: se asume dependencia operativa de la extensión
  `vector` y de la clave del proveedor de embeddings; el índice es aproximado y
  los filtros posteriores pueden reducir el número de resultados; la
  reindexación no es automática y queda como deuda explícita; la ruta SQLite no
  ofrece búsqueda semántica; la generación de embeddings ocurre fuera de la
  transacción de alta, por lo que un fallo del proveedor no revierte el
  incidente.
- **No resuelto**: no se define una migración masiva del catálogo histórico ni
  una política de reconstrucción programada; tampoco se añade un bloqueo
  distribuido para la indexación. La invocación desde los casos de uso y la
  indexación automática durante el alta quedan fuera de este ADR.
