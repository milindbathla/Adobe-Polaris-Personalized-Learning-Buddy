"""Chat retrieval layer: read-only tools over the Postgres KB views that return cited fact cards.

Design: "Learning Buddy Knowledge Base Retrieval and Context Design.md"; build plan: "Learning Buddy Retrieval Build
Plan.md". Off unless ``ORCH_RETRIEVAL=1``; with it off the orchestrator answers exactly as before.
"""
