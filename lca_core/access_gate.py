"""L2 — Access Key barrier in front of every Domain B route.

Domain B (the LCA core behind ``core.lcacode.com`` / the :8421 gateway) admits a
request only when it carries a valid Access Key. This module decides that and
nothing else. It is stdlib only, opens no socket, and never stores or echoes
the raw key.

The key format is the one ``org_store.create_api_key`` issues:
``lca_<tier letter>_<urlsafe random>``. Checking the shape first means junk
never reaches the verifier (which hashes and scans the key store).

The verifier is injected so the gateway decides where keys live:

    from org_store import verify_api_key
    gate = AccessGate(lambda raw: verify_api_key(project_root, raw))
    decision = gate.check(request_headers, path)
    if not decision.allowed:
        return decision.response()

Domain A (the public site) never imports this module; it only hands out
keys through the external subscription service.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Callable, Mapping

__all__ = [
    "ACCESS_KEY_HEADER",
    "PUBLIC_PATHS",
    "AccessDecision",
    "AccessGate",
    "extract_access_key",
    "looks_like_access_key",
]

ACCESS_KEY_HEADER = "X-LCA-Access-Key"

# Only the sign-in round trip may pass without a key: the browser must reach it
# to obtain a session in the first place. Everything else needs a key.
PUBLIC_PATHS = frozenset({"/auth/google"})

_KEY_SHAPE = re.compile(r"^lca_[fp]_[A-Za-z0-9_-]{32,64}$")
_MAX_HEADER = 256

Verifier = Callable[[str], "dict | None"]


def looks_like_access_key(raw: str | None) -> bool:
    return isinstance(raw, str) and len(raw) <= _MAX_HEADER and bool(_KEY_SHAPE.match(raw))


def _header(headers: Mapping[str, str], name: str) -> str | None:
    lowered = name.lower()
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() == lowered:
            return value if isinstance(value, str) else None
    return None


def extract_access_key(headers: Mapping[str, str]) -> str | None:
    """``Authorization: Bearer <key>`` wins; ``X-LCA-Access-Key`` is the fallback.

    Returns the stripped key or None. Oversized values are dropped unread.
    """
    auth = _header(headers, "Authorization")
    if auth and len(auth) <= _MAX_HEADER + 7:
        scheme, _, token = auth.strip().partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            return token.strip()
    alt = _header(headers, ACCESS_KEY_HEADER)
    if alt and len(alt) <= _MAX_HEADER:
        return alt.strip() or None
    return None


@dataclass(frozen=True)
class AccessDecision:
    allowed: bool
    status: int
    reason: str
    identity: dict = field(default_factory=dict)

    def response(self) -> dict:
        """Gateway-shaped refusal: same dict layout ``routes.dispatch`` returns."""
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-store",
        }
        if self.status == 401:
            headers["WWW-Authenticate"] = 'Bearer realm="lca"'
        body = json.dumps({"error": self.reason}).encode("utf-8")
        return {"status": self.status, "headers": headers, "body": body}


class AccessGate:
    def __init__(self, verifier: Verifier, public_paths: frozenset[str] = PUBLIC_PATHS):
        self._verify = verifier
        self._public = public_paths

    def check(self, headers: Mapping[str, str], path: str) -> AccessDecision:
        route = (path or "/").split("?", 1)[0]
        if route in self._public:
            return AccessDecision(True, 200, "public")

        raw = extract_access_key(headers)
        if raw is None:
            return AccessDecision(False, 401, "access_key_required")
        if not looks_like_access_key(raw):
            return AccessDecision(False, 401, "access_key_invalid")

        try:
            record = self._verify(raw)
        except Exception:  # noqa: BLE001 — a broken key store must fail closed
            return AccessDecision(False, 503, "access_check_unavailable")
        if not record:
            return AccessDecision(False, 403, "access_key_rejected")

        # Copy only identity fields; never carry the raw key or its hash onward.
        identity = {k: record[k] for k in ("key_id", "username", "role", "tier") if k in record}
        return AccessDecision(True, 200, "ok", identity)
