# Bitácora de Agentes, RAG Semántico y MCP — Semana 3 (`TRIAGE_AGENT_LOG.md`)
**Estudiante(s)**: `Diego Fernando Betancourt Cruz`
**Fecha**: `2026-11-30`
**Modelo Gemini Utilizado (`GEMINI_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `[Ej. gemini3.5-flash-lite / gemini-embedding-001]`
---
## 1. Comparación Empírica: Reglas Deterministas vs. Agente LangGraph de Triaje (Casos
1–6 vía MCP)
| Caso | Descripción Resumida | Clasificación Esperada | Salida `triage_rules.py`
(Heurística) | Salida `LangGraphTriageAgent` (vía MCP) | `strategy` &
`similar_incident_ids` |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | 502 gateway de pagos | | | | |
| **2** | Checkout caído sin `"502"` | | | | |
| **3** | Cuenta personal bloqueada `"hoy"` | | | | |
| **4** | Fuga entre empresas (`tenant_id`) | | | | |
| **5** | Cobro en carrito (similitud histórica) | | | | |
| **6** | Ejecución sin `GEMINI_API_KEY` (*Fallback*) | | | | |
---
## 2. Arquitectura Agéntica, Recuperación Semántica y MCP
1. **MCP como Adaptador Primario Hexagonal**: Explica cómo se integró
`src/adapters/inbound/mcp_server.py` sobre `IncidentService` sin duplicar lógica de
negocio ni contaminar `src/domain/`, y por qué el transporte `stdio` exige enviar logs
únicamente a `sys.stderr`.
2. **RAG sobre Historial de Incidentes vs. Búsqueda Pura**: Explica qué aportó la
herramienta/nodo `retrieve_similar_incidents` sobre `pgvector` dentro del Agente de
Triaje, y compárala con el patrón *Retrieve + Verify* del Agente de Duplicados visto en
la Práctica Guiada.
3. **Resiliencia y *Fallback* Determinista**: ¿Qué riesgos operativos mitiga conservar
`RuleBasedTriageClassifier` detrás de `TriageClassifierPort` cuando se opera con APIs
gratuitas de Gemini?
4. **Orden Causal (`ADR-005` $\rightarrow$ Constitución $\rightarrow$ Spec Kit)**:
Resume qué ambigüedades resolvió `/speckit.clarify` y qué validó `/speckit.analyze`
antes de implementar `005-langgraph-triage-agent`.
---
## 3. Evidencia de Verificación
### 3.1 Análisis Estático (`uv run ruff check src/`) y Suite de Pruebas (`uv run pytest
-v`)
```text
[Pega aquí la salida completa de uv run ruff check src/ y uv run pytest -v con el 100%
en PASSED]
```
### 3.2 Conexión `/mcp` y Respuestas en Conversación Separada de OpenCode
```text
[Pega aquí la captura en texto del comando /mcp mostrando incidentops conectado y extractos reales de las respuestas JSON obtenidas para los Casos 2, 3, 4, 5 y 6]
```