"""Herramientas de evaluación offline de IncidentOps (Semana 4).

Viven fuera de `src/`: no son una capa de la arquitectura hexagonal, no se
importan desde la aplicación y nunca se ejecutan en la suite unitaria. Este
`__init__` no reexporta nada, para que `evals.seed_corpus` siga siendo el módulo
y no lo sombree una función homónima.
"""

__all__: list[str] = []
