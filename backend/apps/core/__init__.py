"""Core app: shared infrastructure tasks.

Phase 0 hosts only the harmless broker smoke task required by the Phase 0
gate (ADR 0009). Domain job tasks arrive with their owning apps in later
phases; messages must carry internal record IDs only.
"""
