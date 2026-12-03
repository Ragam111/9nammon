"""Swarm telemetry: token ledger, hardware sampling and governance checks.

Every agent call (Prompt Engineer, Architect, Governance, or any other name) is
POSTed to the local daemon as one event. The daemon stores it in SQLite, tags it
with a cheap CPU/RAM reading, prices it with ``app.providers.pricing`` when a
price row exists, and lets the Governance agent ask for corrective directives
when a budget is breached.

Run:  python -m swarm_telemetry --sync --port 3000
Bound to 127.0.0.1 only. Importing this package opens no socket.
"""

from __future__ import annotations

from swarm_telemetry.governance import Budget, evaluate
from swarm_telemetry.store import TelemetryStore

__all__ = ["Budget", "TelemetryStore", "evaluate"]
