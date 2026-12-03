"""Domain B front door: Access Key barrier + the three dashboard routes.

``handle`` is the single function the PC gateway (``app_server.py``) calls per
request. It runs ``lca_core.access_gate.AccessGate`` first, then hands allowed
requests to ``lca_core.routes.dispatch``. Pure: importing this module binds no
port and starts no thread.

    from lca_gateway import handle
    result = handle("GET", "/api/cluster/status", headers, query, ctx, PROJECT_ROOT)
    # write result["status"], result["headers"], then result["body"] or result["chunks"]
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

import org_store
from lca_core.access_gate import AccessDecision, AccessGate
from lca_core.routes import GatewayContext, dispatch
from lca_core.security import cors_headers

__all__ = ["handle", "gate_for"]


def gate_for(project_root: Path | str) -> AccessGate:
    root = Path(project_root)
    return AccessGate(lambda raw: org_store.verify_api_key(root, raw))


def _header(headers: Mapping[str, str], name: str) -> str | None:
    lowered = name.lower()
    for key, value in (headers or {}).items():
        if isinstance(key, str) and key.lower() == lowered:
            return value
    return None


def _refusal(decision: AccessDecision, origin: str | None) -> dict:
    out = decision.response()
    # dispatch returns JSON bodies as dicts; keep one shape for the gateway writer.
    out["body"] = json.loads(out["body"])
    extra = cors_headers(origin) if origin else None
    if extra:
        out["headers"] = {**out["headers"], **extra}
    return out


def handle(
    method: str,
    path: str,
    headers: Mapping[str, str] | None,
    query: dict | None,
    ctx: GatewayContext,
    project_root: Path | str,
    *,
    gate: AccessGate | None = None,
) -> dict:
    """Gate, then dispatch. Returns the same dict shape as ``dispatch``.

    CORS preflight (OPTIONS) skips the key check: browsers never attach
    credentials to a preflight, and dispatch answers it without touching state.
    On success the caller's identity is put on ``ctx.session["access"]``.
    """
    headers = headers or {}
    origin = _header(headers, "Origin")
    accept = _header(headers, "Accept") or ""
    if (method or "").upper() != "OPTIONS":
        decision = (gate or gate_for(project_root)).check(headers, path)
        if not decision.allowed:
            return _refusal(decision, origin)
        if decision.identity:
            ctx.session = {**(ctx.session or {}), "access": decision.identity}
    return dispatch(method, path, query, ctx=ctx, accept=accept, origin=origin)
