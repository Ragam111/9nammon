"""Signed Access Key issuance for the external subscription service (Domain A's backend).

The subscription service POSTs a JSON body and an HMAC-SHA256 signature:

    X-LCA-Signature: sha256=<hex of HMAC(LCA_ISSUANCE_SECRET, raw body)>
    {"email": "a@b.co", "tier": "free" | "paid", "ts": <unix seconds>, "nonce": "<16+ chars>"}

``issue_signed`` checks the secret, signature, freshness (300 s) and nonce (remembered in
memory and in the org store, so a restart does not reopen the replay window), then
creates a USER account for the email if needed and issues an ``org_store`` key.
The raw key is returned once in the result for the service to deliver; it is never
logged. Pure stdlib, no socket.

Rules that keep the service from escalating:
- it acts as ADMIN, so it can only create USER accounts;
- it never becomes the bootstrap CEO (no users yet -> refused);
- it never issues keys for an existing ADMIN/CEO or a disabled account.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable, Mapping

import org_store

__all__ = ["MAX_SKEW_S", "MIN_SECRET_LEN", "SECRET_ENV", "issue_signed", "sign"]

SECRET_ENV = "LCA_ISSUANCE_SECRET"
MIN_SECRET_LEN = 32
MAX_SKEW_S = 300
MAX_BODY = 4096
_EMAIL = re.compile(r"^[^\s@]{1,64}@[^\s@]+\.[^\s@]{2,}$")
_NONCE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")

_seen: dict[str, float] = {}
_seen_lock = threading.Lock()


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _result(status: int, body: dict) -> dict:
    headers = {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"}
    return {"status": status, "headers": headers, "body": body}


def _err(status: int, code: str) -> dict:
    return _result(status, {"error": code})


def _nonce_fresh(nonce: str, now: float) -> bool:
    with _seen_lock:
        for n, t in list(_seen.items()):
            if now - t > 2 * MAX_SKEW_S:
                del _seen[n]
        if nonce in _seen:
            return False
        _seen[nonce] = now
        return True


def _reject_constant(name: str):
    raise ValueError(f"{name} is not allowed")


def _header(headers: Mapping[str, str], name: str) -> str | None:
    lowered = name.lower()
    for k, v in (headers or {}).items():
        if isinstance(k, str) and k.lower() == lowered:
            return v
    return None


def issue_signed(
    project_root: Path | str,
    raw_body: bytes,
    headers: Mapping[str, str],
    *,
    env: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.time,
) -> dict:
    env = os.environ if env is None else env
    secret = env.get(SECRET_ENV) or ""
    if len(secret) < MIN_SECRET_LEN:
        return _err(503, "issuance_disabled")
    if not isinstance(raw_body, (bytes, bytearray)) or len(raw_body) > MAX_BODY:
        return _err(413, "body_too_large")

    given = _header(headers, "X-LCA-Signature") or ""
    expected = sign(secret, bytes(raw_body))
    if not hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8")):
        return _err(401, "bad_signature")

    try:
        # NaN / Infinity are not JSON; a NaN ts would pass the freshness check below
        payload = json.loads(raw_body, parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return _err(400, "bad_json")
    if not isinstance(payload, dict):
        return _err(400, "bad_json")

    ts = payload.get("ts")
    now = clock()
    if (not isinstance(ts, (int, float)) or isinstance(ts, bool) or not math.isfinite(ts)
            or not abs(now - ts) <= MAX_SKEW_S):
        return _err(401, "stale_request")
    nonce = payload.get("nonce")
    if not isinstance(nonce, str) or not _NONCE.match(nonce):
        return _err(400, "bad_nonce")

    email = str(payload.get("email") or "").strip().lower()
    tier = payload.get("tier")
    if len(email) > 254 or not _EMAIL.match(email):
        return _err(400, "bad_email")
    if tier not in org_store.VALID_TIERS:
        return _err(400, "bad_tier")

    if not _nonce_fresh(nonce, now):
        return _err(409, "replayed_request")

    root = Path(project_root)
    if org_store.bootstrap_needed(root):
        return _err(409, "core_not_bootstrapped")
    try:
        # Durable: a nonce stays claimed for 2 * MAX_SKEW_S, longer than any ts can stay fresh.
        fresh = org_store.claim_once(root, "issuance:" + nonce, int(now * 1000), 2 * MAX_SKEW_S * 1000)
    except (OSError, sqlite3.Error, ValueError):
        return _err(503, "store_unavailable")
    if not fresh:
        return _err(409, "replayed_request")

    users = {u["username"]: u for u in org_store.list_users(root)}
    existing = users.get(email)
    if existing is None:
        try:
            # Random password: the account signs in with its key or Google, not a password.
            org_store.create_user(root, email, secrets.token_urlsafe(24), "USER",
                                  created_by_role="ADMIN")
        except ValueError:
            return _err(409, "account_conflict")
    elif existing.get("role") != "USER":
        return _err(403, "account_not_eligible")
    elif not existing.get("active", False):
        return _err(403, "account_disabled")

    issued = org_store.create_api_key(root, email, tier, actor_role="ADMIN")
    return _result(201, {
        "key": issued["key"],
        "key_id": issued["key_id"],
        "owner": email,
        "tier": tier,
        "daily_limit": issued["daily_limit"],
    })
