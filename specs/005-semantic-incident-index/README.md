# Registro de trazabilidad · H005 · Recuperación semántica, duplicados asistidos y canal MCP

- **Estado**: registro retrospectivo del hito **H005** (`docs/ROADMAP.md`).
- **Fecha de entrega**: 2026-11-30.
- **Decisión arquitectónica**: [ADR-010](../../docs/adr/010-indice-semantico-pgvector.md).
- **Alcance**: capacidades ya entregadas; no introduce comportamiento nuevo.

> Este directorio **no es un paquete Spec Kit completo**. H005 se entregó por commits directos,
> antes de abrir un paquete para esta capacidad, así que no existen `spec.md`, `plan.md`, `tasks.md`
> ni `research.md` de ese incremento y no se reconstruyen aquí: inventar esos artefactos después de
> implementar falsearía la bitácora. Este documento cubre la trazabilidad mínima exigible
> (capacidad → comportamiento → prueba → decisión) y deja el número `005` reservado para que el
> siguiente hito empiece en `006` sin ambigüedad.

## 1. Capacidades entregadas

| Capacidad | Dónde vive |
|---|---|
| Índice semántico de incidentes en tabla derivada `incident_embeddings` | `src/adapters/outbound/pgvector_semantic_store.py` |
| Puerto de recuperación y puerto de veredicto de duplicados | `src/application/ports.py` (`IncidentSemanticSearchPort`, `DuplicateDetectorPort`) |
| Consulta de incidentes parecidos (solo lectura) | `IncidentService.search_similar_incidents` en `src/application/services.py` |
| Detección asistida por LLM con reserva determinista y estrategia auditada | `src/adapters/outbound/langgraph_duplicate_detector.py` |
| Composición condicionada a PostgreSQL + `GEMINI_API_KEY` | `src/adapters/outbound/factory.py` |
| Tercer adaptador de entrada MCP (seis herramientas) | `src/adapters/inbound/mcp_server.py` |

## 2. Trazabilidad comportamiento → prueba

| Comportamiento | Prueba |
|---|---|
| El contrato semántico se satisface con un doble en memoria | `tests/application/test_ports.py::test_el_doble_completo_satisface_ambos_protocolos` |
| `SimilarIncidentMatch` y `DuplicateDetectionResult` son inmutables | `tests/domain/test_semantic_models.py` (4 pruebas) |
| El índice hace upsert idempotente por `incident_id` y valida estado y dimensión | `tests/adapters/test_pgvector_semantic_store.py::test_index_incident_hace_upsert_con_titulo_y_texto`, `::test_index_incident_rechaza_estado_desconocido`, `::test_index_incident_rechaza_dimension_incorrecta` |
| La búsqueda filtra abiertos, excluye el propio incidente, aplica umbral y límite | `tests/adapters/test_pgvector_semantic_store.py::test_search_similar_filtra_abiertos_excluye_y_mapea`, `::test_search_similar_valida_limite_y_umbral` |
| El grafo recupera con los límites exactos y no llama al LLM sin candidatos | `tests/adapters/test_langgraph_duplicate_detector.py::test_recupera_candidatos_con_la_consulta_y_los_limites_exactos`, `::test_sin_candidatos_corta_el_grafo_sin_llamar_al_llm` |
| Índice caído, LLM caído o clave ausente degradan a la heurística | `tests/adapters/test_langgraph_duplicate_detector.py::test_fallo_del_indice_degrada_a_la_heuristica`, `::test_fallo_del_llm_degrada_a_la_heuristica`, `::test_sin_clave_de_gemini_degrada_a_la_heuristica` |
| El LLM no puede declarar duplicado sin identificadores válidos | `tests/adapters/test_langgraph_duplicate_detector.py::test_el_llm_no_puede_declarar_duplicado_sin_identificadores_validos` |
| La reserva reproduce la regla estructural de H003 | `tests/adapters/test_langgraph_duplicate_detector.py::test_la_heuristica_reproduce_la_regla_estructural_de_h003` |
| Paráfrasis detectada, falso positivo descartado y fallback en el alta | `tests/test_week3_mcp_and_dedup_agent.py::test_detecta_duplicado_parafraseado_entre_inc_3101_e_inc_3102`, `::test_rechaza_falso_positivo_semantico_entre_dos_incidentes_redis`, `::test_fallback_automatico_cuando_el_llm_falla` |
| El servidor MCP expone seis herramientas y no construye el servicio al importar | `tests/adapters/test_mcp_server.py::test_expone_las_seis_herramientas_con_docstrings_detallados`, `::test_el_servidor_de_modulo_no_construye_el_servicio_al_importar` |
| La búsqueda parecida responde, rechaza consulta vacía y devuelve 503 sin almacén | `tests/adapters/test_mcp_server.py::test_busqueda_semantica_devuelve_los_matches`, `::test_busqueda_rechaza_consulta_vacia`, `::test_busqueda_sin_almacen_devuelve_503` |
| `stdout` permanece limpio y el módulo no importa persistencia concreta | `tests/adapters/test_mcp_server.py::test_stdout_permanece_limpio`, `::test_modulo_sin_print_y_sin_persistencia_concreta` |
| Las fronteras hexagonales siguen verificadas por Ruff | `tests/test_week3_mcp_and_dedup_agent.py::test_fronteras_hexagonales_con_ruff_sin_errores` |

## 3. Contrato publicado por el canal MCP

Herramienta `search_similar_incidents` (`query`, `limit=5`, `only_open=True`):

```json
{
  "total": 1,
  "incidents": [
    {
      "incident_id": "INC-3001",
      "title": "Pasarela de pagos caída",
      "component": "payments-gateway",
      "status": "OPEN",
      "similarity_score": 0.91,
      "snippet": "El gateway de pagos devuelve HTTP 502..."
    }
  ]
}
```

| `code` | Estado equivalente | Causa |
|---|---|---|
| `SEARCH_CONSULTA_VACIA` | 422 | `query` vacío o solo espacios |
| `SEARCH_LIMITE_INVALIDO` | 422 | `limit` no es entero ≥ 1 |
| `SEARCH_ALMACEN_NO_DISPONIBLE` | 503 | Índice no configurado o no disponible |
| `SEARCH_ERROR_INTERNO` | 500 | Fallo inesperado |

REST y CLI no publican esta capacidad: el triaje, el resumen, el alta y el SLA conservan sus
contratos de H001–H004 sin cambios.

## 4. Configuración y límites

- El índice y el detector asistido se componen **solo** con `DATABASE_URL` PostgreSQL y
  `GEMINI_API_KEY` presente; en SQLite, en memoria o sin clave se inyecta
  `HeuristicDuplicateDetector` y la búsqueda responde 503.
- La tabla es una **proyección derivada**: no participa en la transacción del alta, su `upsert` es
  idempotente y su pérdida solo degrada el recall. El `INSERT` estricto sobre `incidents` no cambia.
- El adaptador ejecuta `CREATE EXTENSION IF NOT EXISTS vector` de forma perezosa en la primera
  operación semántica; si el rol no tiene privilegios, la capa semántica degrada y la extensión
  debe habilitarse explícitamente en el volumen.
- Variables: `GEMINI_API_KEY`, `GEMINI_MODEL` (`gemini-3.5-flash-lite` por defecto en el detector) y
  `GEMINI_EMBEDDING_MODEL` (consumida por el índice).

## 5. Deuda derivada de este hito

- Reindexación masiva y reconstrucción programada del índice: no implementadas.
- El corto circuito semántico no se reconcilia con la regla estructural de H003.
- La búsqueda semántica no se expone por REST ni por CLI.
- El canal MCP no tiene ADR propio.
