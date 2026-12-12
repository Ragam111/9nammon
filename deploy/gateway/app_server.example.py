"""LCA dashboard gateway on 127.0.0.1:8421 with the Access Key barrier.

Copy this file to the project root as ``app_server.py`` on the PC (do not commit
that copy), then run:

    python app_server.py --project-dir .

What it does, per request:

1. Refuses any peer that is not loopback. cloudflared connects from 127.0.0.1,
   so tunnel traffic still gets in. Loopback is NOT a reason to skip the key.
2. ``/access``: a small page where a person pastes their Access Key once. The key
   is verified against ``org_store`` and kept in server memory. The browser only
   gets a random ``lca_sid`` cookie (HttpOnly, SameSite=Lax, Secure behind HTTPS).
3. Every other path needs a valid key, sent as ``Authorization: Bearer lca_...``
   (scripts) or attached from the browser's ``lca_sid`` session (the dashboard).
   API routes go through ``lca_gateway.handle``, which re-checks the key against
   ``org_store`` on every call, so a revoked key stops working immediately.
   Pages and static files without access redirect to ``/access``.
4. ``POST /api/keys/issue`` is for the external subscription service only. It is
   authenticated by an HMAC signature (``app/key_issuance.py``), not by an Access
   Key, and answers 503 until ``LCA_ISSUANCE_SECRET`` (32+ chars) is set.
5. ``/auth/google`` stays public (the contract's sign-in route). The callback
   exchanges the code with Google using ``GOOGLE_CLIENT_SECRET`` from the
   environment and stores the profile in that browser's session only.
6. ``GET /api/whoami`` and ``POST /api/chat`` serve the workspace on the public hub
   (lcacode.com). They need the key as a bearer header, check model parameters
   against the key's tier, and run one generation at a time
   (``LCA_CHAT_CONCURRENCY``, default 1). Quota is the Hybrid Dual-Window Quota
   (``org_store.TIER_TOKEN_LIMITS``): tokens per 5-hour window (opened by the key's
   first request) and per week (resets Wednesday 15:00 Asia/Bangkok), plus a daily request
   cap on free. A Google account has two buckets, Chat AI (web keys) and API (terminal, agent
   keys), each shared by its keys (``org_store._scope``). The estimate is reserved before the model runs, settled to the real
   token count with the usage event, and released if the model fails, the node is
   busy, or the caller hung up. Chat replies, 429s and ``/api/whoami`` carry a
   ``quota`` object (used, limit, percent, resets_at); ``GET /api/quota`` returns the
   same for the key in the header. F4 (``lca_core/middleware.py``): every ``/api/*`` route
   runs L1 the key, L2 a token bucket per key (429 ``rate_limited`` with ``Retry-After``),
   then chat runs L3 the quota and waits its turn in a queue served round robin across
   keys. The server has a fixed pool of ``LCA_MAX_WORKERS`` threads (default 32) plus a
   short queue; past that a caller gets an immediate 503. Only the small models
   in ``CHAT_MODELS`` (plus the operator's 1.5b/0.5b fine-tunes from ``data/models.json``:
   LCA AI and the lca-tech / lca-pro / lca-core-reasoner / lca-exec suite) are offered.
   Any other name (7b or larger included) is refused with 400 ``model_not_allowed``. A suite
   name that is not released, a model that does not fit free RAM, or a fine-tune that
   fails at once is answered by an offered fallback instead of an error; the reply
   names the model that answered (``model``) and, when it differs, ``requested_model``
   and ``model_fallback`` (not_offered | low_ram | model_failed). One context size and a bounded answer
   so a reply finishes inside Cloudflare's 100 s window. ``"stream": true`` in the chat body
   (opt-in) answers ``application/x-ndjson`` in HTTP/1.1 chunks after the same gates:
   ``{"delta"}`` lines, then one line with the usual reply fields plus ``usage`` and ``done``
   (or ``{"error", "done"}`` with the quota released). The slot is held until the stream ends.
7. CORS: only origins in ``LCA_CORS_ORIGINS`` (default: https://lcacode.com,
   https://www.lcacode.com; chat.lcacode.com is retired) may call ``/api/*`` from a
   browser. Cross-origin calls never use the ``lca_sid`` cookie: the key must come
   in the header, so another site cannot ride a logged-in browser.

8. ``GET /healthz`` (no key; behind Cloudflare Access on core.) reports the store,
   the model backend, how long the chat slot has been held and, in the pod, the
   tunnel. It answers 503 when keys cannot be read or the chat slot is stuck, so
   the container healthcheck and ``scripts/watchdog_core.sh`` can act on it.

9. ``GET /api/health`` is the public, CORS-enabled twin of ``/healthz`` for the hub's
   "node online" badge. It returns only ``{"status": "ok"|"degraded"|"fail"}``, no key
   needed, and is cached for a few seconds so it cannot be used to load the node.

10. Google accounts on the hub (F5b). ``GET /auth/google/start`` sends the browser to Google
   (state + PKCE, kept in memory for 10 minutes, bound to that browser by the HttpOnly
   ``lca_oauth`` cookie against login CSRF); ``GET /auth/google/callback`` checks the
   state and the cookie, swaps the code (``GOOGLE_CLIENT_ID``, ``GOOGLE_CLIENT_SECRET``,
   ``GOOGLE_REDIRECT_URI`` from the environment), requires a verified email, and sends the
   browser back to the hub with a one-time code in the URL fragment (60 s, memory only).
   The hub trades it for a session token at ``POST /api/account/session``; ``/api/account/*``
   then takes ``Authorization: Bearer lca_s_...`` to list, create and revoke the account's own
   Access Keys. Until all three variables are set, ``GET /api/account/config`` says
   ``{"google": false}`` and the start route sends people back with an error.

11. Prepaid credit (F5b PR 2). With ``LCA_CREDIT_SATANG_PER_1K`` above 0, a chat on an account
   key (made in the Console) holds the estimate's price from the owner's wallet when the quota is
   reserved, is charged the real tokens in the same transaction as its ``usage_events`` row, and
   gets the hold back if the model fails; too little credit is a 402 ``insufficient_credit``.
   Keys issued by an admin are never charged. ``GET /api/account/wallet`` (balance and ledger)
   and ``POST /api/account/usage`` (one key's history) read it. Operators top up with
   ``scripts/wallet_topup.py``. 0 (the default) keeps credit off.

12. Graceful stop. SIGTERM (``docker stop``, ``docker compose up -d`` recreating core) or SIGINT
   starts a drain: new requests get 503 ``draining`` with ``Retry-After`` and ``/healthz`` answers
   503 ``{"status": "draining"}``, while requests already running (a streamed ``/api/chat``) get up
   to ``DRAIN_ON_STOP_S`` (100 s, ``LCA_STOP_DRAIN_S`` 0-105) to finish. Then the listener stops,
   the audit log is flushed and the process exits 0. A second signal ends the drain at once.
   compose gives core ``stop_grace_period: 110s``, so Docker's SIGKILL comes after the drain.

Sessions live in memory: restarting the gateway asks people for their key again.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import html
import http.client
import json
import math
import mimetypes
import os
import secrets
import select
import signal
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Works both as <root>/app_server.py and as <root>/deploy/gateway/app_server.example.py
REPO_ROOT = HERE if (HERE / "lca_gateway.py").exists() else HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

import org_store  # noqa: E402
from app import chat_context, chat_rag, db, dev_store, model_backend, resource_budget, trained_model, webauthn  # noqa: E402
from app.tier_params import validate_params  # noqa: E402
from app.key_issuance import issue_signed  # noqa: E402
from lca_core.access_gate import looks_like_access_key  # noqa: E402
from lca_core.constants import AUTH_REDIRECT_URIS, DASHBOARD_PORT, GOOGLE_CLIENT_ID  # noqa: E402
from lca_core.executor import get_executor, shutdown_executor  # noqa: E402
from lca_core.logs import AuditLog  # noqa: E402
from lca_core.middleware import BoundedWorkersMixIn, FairSlots, TokenBuckets, caller_id  # noqa: E402
from lca_core.router import tcp_probe  # noqa: E402
from lca_core.routes import GatewayContext  # noqa: E402
from lca_core.security import is_loopback_ip  # noqa: E402
from lca_gateway import gate_for  # noqa: E402
from lca_gateway import handle as gated_handle  # noqa: E402

API_ROUTES = ("/auth/google", "/api/cluster/status", "/api/logs/stream")
ISSUE_PATH = "/api/keys/issue"
SID_COOKIE = "lca_sid"
SESSION_IDLE_S = 12 * 3600
MAX_SESSIONS = 1000
MAX_FORM = 4096
MAX_CHAT_BODY = 64 * 1024
MAX_CHAT_MESSAGES = 40
MAX_MESSAGE_CHARS = 16_000
MAX_MODEL_NAME = 128
CHAT_PATH = "/api/chat"
WHOAMI_PATH = "/api/whoami"
QUOTA_PATH = "/api/quota"
DEV_PREFIX = "/api/dev/"      # F5 developer login with hardware keys / passkeys (WebAuthn)
MAX_DEV_BODY = 16 * 1024
# An over-limit body up to this size is read and dropped before the 413, so the client
# gets the answer instead of a reset (Windows resets a socket closed with unread bytes).
DRAIN_MAX = 1024 * 1024
DRAIN_DEADLINE_S = 5.0   # total time a drain may take, so a trickling sender can't hold a worker
DEV_ATTEMPTS = 20             # unauthenticated /api/dev/ calls per client per window
DEV_USER_ATTEMPTS = 10        # failed enrol/sign-in tries per username per window
DEV_RP_NAME = "Local Code Assistant"
# quota_reserve blocked_by -> the 429 error code ("daily_quota_used" is the pre-F3 code, kept)
QUOTA_ERRORS = {"burst": "quota_burst", "weekly": "quota_weekly", "daily_requests": "daily_quota_used"}
DEFAULT_CORS_ORIGINS = "https://lcacode.com,https://www.lcacode.com"
CORS_ALLOW_HEADERS = "Authorization, X-LCA-Access-Key, Content-Type"
CHAT_SYSTEM_PROMPT = ("You are Local Code Assistant, a concise coding assistant. Answer in the user's "
                      "language. Use code blocks for code. Say when you are unsure.")
ACCESS_ATTEMPTS = 10          # per client per window
ACCESS_WINDOW_S = 300
OAUTH_STARTS = 20             # new-browser Google sign-in starts per client per window
GOOGLE_START_PATH = "/auth/google/start"
GOOGLE_CALLBACK_PATH = "/auth/google/callback"
# Login-CSRF guard: /auth/google/start sets this random cookie in the browser that starts sign-in;
# the pending state keeps only its sha256, and the callback is accepted only from a browser that
# sends the matching cookie. A callback link made in another browser (an attacker's) is refused.
OAUTH_COOKIE = "lca_oauth"
ACCOUNT_PREFIX = "/api/account/"
OAUTH_STATE_TTL_S = 600       # a sign-in must come back from Google within 10 minutes
HANDOFF_TTL_S = 60            # the hub trades the one-time code right away
ACCOUNT_ATTEMPTS = 30         # session trades per client per window
HUB_RETURNS = ("console", "workspace", "packages")
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
HEALTH_PATH = "/healthz"
PUBLIC_HEALTH_PATH = "/api/health"
PUBLIC_HEALTH_CACHE_S = 5.0
# This host (8 GB laptop, CPU only) serves these two models only; the first is the default.
CHAT_MODELS = ("qwen2.5-coder:1.5b", "qwen2.5-coder:0.5b")
CHAT_NUM_CTX = 8192           # one size for every tier, so Ollama never reloads to resize
CHAT_MAX_TOKENS = 600         # ~10 tok/s on the i3: the answer ends well before Cloudflare's 100 s
# How long after its last answer a model counts as still loaded in Ollama (OLLAMA_KEEP_ALIVE 10m)
LOADED_FOR_S = 600
# A fine-tune that fails faster than this (not in Ollama, bad file) is retried once on the
# default; a slow failure is not, so the answer still ends inside Cloudflare's 100 s.
FAST_FAIL_S = 10.0
HEALTH_SLOW_S = 5.0           # /healthz slower than this logs which probe took the time
STUCK_SLOT_S = 150            # a chat holding the slot longer than this is stuck (model timeout is 95 s)
SOCKET_TIMEOUT_S = 30         # slow or half-open clients lose their thread after this
# Graceful stop: in-flight requests get this long after SIGTERM/SIGINT. A chat ends inside
# Cloudflare's 100 s, so 100 s lets a reply that just started finish.
DRAIN_ON_STOP_S = 100.0
# LCA_STOP_DRAIN_S is clamped to 0..this: under compose's stop_grace_period (110s) so the cleanup
# (audit flush) always runs before Docker sends SIGKILL.
DRAIN_ON_STOP_MAX_S = 105.0
DRAIN_RETRY_AFTER_S = 10      # Retry-After on the 503 a new request gets while the gateway drains

PAGE_CSP = ("default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'none'")


# --- browser sessions ------------------------------------------------------------------------

class Sessions:
    """sid -> {"key", "profile", "expected_state", "seen"}. Memory only."""

    def __init__(self, idle_s: float = SESSION_IDLE_S, cap: int = MAX_SESSIONS):
        self._d: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.idle_s = idle_s
        self.cap = cap

    def _prune(self, now: float) -> None:
        for sid in [s for s, v in self._d.items() if now - v["seen"] > self.idle_s]:
            del self._d[sid]
        while len(self._d) >= self.cap:
            # A flood of half-finished sign-ins must not push out people who are logged in.
            pending = [s for s, v in self._d.items() if not v["key"] and not v["profile"]]
            pool = pending or list(self._d)
            oldest = min(pool, key=lambda s: self._d[s]["seen"])
            del self._d[oldest]

    def get(self, sid: str | None) -> dict | None:
        if not sid:
            return None
        now = time.monotonic()
        with self._lock:
            rec = self._d.get(sid)
            if rec is None or now - rec["seen"] > self.idle_s:
                self._d.pop(sid, None)
                return None
            rec["seen"] = now
            return rec

    def create(self) -> tuple[str, dict]:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            sid = secrets.token_urlsafe(32)
            rec = {"key": None, "profile": {}, "expected_state": None, "seen": now}
            self._d[sid] = rec
            return sid, rec

    def drop(self, sid: str | None) -> None:
        with self._lock:
            self._d.pop(sid or "", None)


class Attempts:
    """Sliding-window limit on /access POSTs per client address."""

    def __init__(self, limit: int = ACCESS_ATTEMPTS, window_s: float = ACCESS_WINDOW_S):
        self.limit, self.window_s = limit, window_s
        self._d: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, who: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._d.get(who, []) if now - t < self.window_s]
            if len(hits) >= self.limit:
                self._d[who] = hits
                return False
            hits.append(now)
            self._d[who] = hits
            if len(self._d) > 10_000:
                self._d.clear()
            return True


# --- Google sign-in --------------------------------------------------------------------------

def exchange_google_code(code: str, redirect_uri: str, secret: str, timeout: float = 10.0) -> dict:
    """Swap the authorization code for a profile. Returns {"name", "email"}."""
    form = urllib.parse.urlencode({
        "code": code, "client_id": GOOGLE_CLIENT_ID, "client_secret": secret,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code",
    }).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=form, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        token = json.loads(r.read())["access_token"]
    req = urllib.request.Request("https://openidconnect.googleapis.com/v1/userinfo",
                                 headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        info = json.loads(r.read())
    if not info.get("email_verified", False):
        raise ValueError("email not verified")
    return {"name": str(info.get("name") or ""), "email": str(info.get("email") or "")}


def exchange_google_account(code: str, redirect_uri: str, client_id: str, secret: str, verifier: str,
                            timeout: float = 10.0) -> dict:
    """Hub sign-in (F5b): swap the code (with the PKCE verifier) for {"name", "email"}.
    Raises on any failure, including an unverified email."""
    form = urllib.parse.urlencode({
        "code": code, "client_id": client_id, "client_secret": secret, "code_verifier": verifier,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code",
    }).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=form, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        token = json.loads(r.read())["access_token"]
    req = urllib.request.Request("https://openidconnect.googleapis.com/v1/userinfo",
                                 headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        info = json.loads(r.read())
    if info.get("email_verified") is not True:
        raise ValueError("email not verified")
    email = str(info.get("email") or "").strip().lower()
    if "@" not in email:
        raise ValueError("no email")
    return {"name": str(info.get("name") or ""), "email": email}


class OneTime:
    """Short-lived single-use values in memory (OAuth states, hub hand-off codes)."""

    def __init__(self, ttl_s: float, cap: int = 2000):
        self.ttl_s, self.cap = ttl_s, cap
        self._d: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def put(self, value: dict) -> str:
        key = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            for k in [k for k, (t, _) in self._d.items() if now - t > self.ttl_s]:
                del self._d[k]
            while len(self._d) >= self.cap:
                del self._d[min(self._d, key=lambda k: self._d[k][0])]
            self._d[key] = (now, value)
        return key

    def take(self, key) -> dict | None:
        if not isinstance(key, str) or not 0 < len(key) <= 128:
            return None
        with self._lock:
            item = self._d.pop(key, None)
        if item is None or time.monotonic() - item[0] > self.ttl_s:
            return None
        return item[1]


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _metrics_ready(hostport: str, timeout: float = 0.5) -> bool:
    """GET http://<hostport>/ready on cloudflared's metrics server; True on 2xx.

    http.client, not urllib: on Windows urlopen first consults the registry proxy settings,
    and with a proxy override it resolves the host name (getfqdn), outside the socket timeout.
    On the HP that made this 0.5 s probe take ~32 s and /healthz time out."""
    host, _, port = hostport.rpartition(":")
    try:
        conn = http.client.HTTPConnection(host or hostport, int(port) if host else 80, timeout=timeout)
        try:
            conn.request("GET", "/ready")
            return 200 <= conn.getresponse().status < 300
        finally:
            conn.close()
    except (OSError, ValueError, http.client.HTTPException):
        return False


def _reject_constant(name: str):
    raise ValueError(f"{name} is not allowed")


def _token_estimate(messages: list, num_ctx: int, max_tokens: int) -> int:
    """Tokens to hold before the model runs: the prompt as sent (chat_context's estimate, which
    over-counts a little; the prompt is already fitted, capped at the context size anyway) plus
    the answer cap."""
    return min(chat_context.message_tokens(messages), num_ctx) + max_tokens


def _daily_remaining(quota: dict | None) -> int | None:
    """The pre-F3 `remaining` field: requests left today on free, -1 for no daily cap."""
    daily = (quota or {}).get("daily_requests")
    if daily is None:
        return -1
    return max(0, daily["limit"] - daily["used"])


def _encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:  # lone surrogates such as "\ud800"
        return False
    return True


# --- server ----------------------------------------------------------------------------------

class Gateway:
    def __init__(self, project_root: Path, web_root: Path, audit_path: Path,
                 exchange=exchange_google_code, env=None, account_exchange=exchange_google_account):
        self.project_root = Path(project_root).resolve()
        self.web_root = Path(web_root).resolve()
        self.audit_path = Path(audit_path)
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        self.audit = AuditLog(self.audit_path)
        self.gate = gate_for(self.project_root)
        self.sessions = Sessions()
        self.attempts = Attempts()
        self.oauth_starts = Attempts(OAUTH_STARTS, ACCESS_WINDOW_S)
        self.exchange = exchange
        self.env = os.environ if env is None else env
        self.cors_origins = frozenset(
            o.strip().rstrip("/") for o in
            (self.env.get("LCA_CORS_ORIGINS") or DEFAULT_CORS_ORIGINS).split(",") if o.strip())
        try:
            slots = max(1, int(self.env.get("LCA_CHAT_CONCURRENCY") or 1))
        except ValueError:
            slots = 1
        self.chat_slots = FairSlots(slots)    # F4: round robin across keys, bounded queue
        # F5b PR 2: price of account keys in satang per 1,000 tokens; 0 (default) = credit is off
        try:
            self.credit_price = max(0, int(self.env.get("LCA_CREDIT_SATANG_PER_1K") or 0))
        except ValueError:
            self.credit_price = 0
        self.chat_wait_s = 30.0
        self.rate_limits = TokenBuckets()      # F4: L2, one bucket per key
        try:
            self.max_workers = max(4, int(self.env.get("LCA_MAX_WORKERS") or 32))
        except ValueError:
            self.max_workers = 32
        self.server = None                     # set by build_server, for /healthz
        # F5: WebAuthn relying party = the hub's registrable domain; only hub origins under it.
        self.rp_id = (self.env.get("LCA_WEBAUTHN_RP_ID") or "lcacode.com").strip().lower()
        self.dev_origins = frozenset(
            o for o in self.cors_origins
            if (urllib.parse.urlsplit(o).hostname or "") in (self.rp_id,)
            or (urllib.parse.urlsplit(o).hostname or "").endswith("." + self.rp_id))
        # F5b: Google accounts on the hub. Off until the three GOOGLE_* variables are set.
        self.account_exchange = account_exchange
        self.google_client_id = (self.env.get("GOOGLE_CLIENT_ID") or "").strip()
        self.google_redirect_uri = (self.env.get("GOOGLE_REDIRECT_URI") or "").strip()
        hub = (self.env.get("LCA_HUB_ORIGIN") or "https://lcacode.com").strip().rstrip("/")
        self.hub_origin = hub if hub in self.cors_origins else None
        self.oauth_states = OneTime(OAUTH_STATE_TTL_S)
        self.account_handoffs = OneTime(HANDOFF_TTL_S)
        self.account_attempts = Attempts(ACCOUNT_ATTEMPTS, ACCESS_WINDOW_S)
        self.dev_attempts = Attempts(DEV_ATTEMPTS, ACCESS_WINDOW_S)
        self.dev_user_attempts = Attempts(DEV_USER_ATTEMPTS, ACCESS_WINDOW_S)
        self.generate = model_backend.generate
        self.stream_events = model_backend.stream_events   # /api/chat with "stream": true
        self.chat_models = CHAT_MODELS
        self.default_model = CHAT_MODELS[0]
        self.models_record = None             # validated data/models.json, for /api/whoami model_info
        self.model_bases = {m: m for m in CHAT_MODELS}   # offered model -> stock base, for the RAM check
        self.available_ram = resource_budget.available_ram   # tests pin it
        self._loaded = (None, 0.0)            # (model, monotonic time) of the last answer
        self._models_stamp = None             # (mtime_ns, size) of data/models.json last loaded
        self.slot_started: dict = {}          # token -> monotonic start, for /healthz
        self.tunnel_metrics = (self.env.get("LCA_TUNNEL_METRICS") or "").strip()
        self._public_health: tuple[float, int, str] | None = None
        self._public_health_lock = threading.Lock()
        # Graceful stop: set on SIGTERM/SIGINT; requests in _route are counted so the drain
        # knows when the last one (a streamed chat) has finished.
        self.draining = threading.Event()
        self._inflight = 0
        self._inflight_cond = threading.Condition()

    @property
    def inflight(self) -> int:
        with self._inflight_cond:
            return self._inflight

    def request_started(self) -> None:
        with self._inflight_cond:
            self._inflight += 1

    def request_finished(self) -> None:
        with self._inflight_cond:
            self._inflight -= 1
            if self._inflight <= 0:
                self._inflight_cond.notify_all()

    def wait_idle(self, timeout_s: float, stop_now: threading.Event | None = None) -> bool:
        """Wait until no request is in flight. False when ``timeout_s`` passed first or
        ``stop_now`` was set (a second signal) while requests were still running."""
        deadline = time.monotonic() + max(0.0, timeout_s)
        with self._inflight_cond:
            while self._inflight > 0:
                left = deadline - time.monotonic()
                if left <= 0 or (stop_now is not None and stop_now.is_set()):
                    return False
                self._inflight_cond.wait(min(left, 0.2))   # short slices: stop_now is polled
            return True

    def refresh_models(self) -> None:
        """Offer the operator's trained model (app/trained_model, data/models.json) next to the
        stock ones. Re-read only when the file changes; a removed or bad file means stock only."""
        try:
            st = trained_model.models_file(self.project_root).stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = None
        if stamp == self._models_stamp:
            return
        self._models_stamp = stamp
        record = trained_model.load(self.project_root) if stamp else None
        self.models_record = record
        self.chat_models, self.default_model = trained_model.chat_models(record, CHAT_MODELS)
        self.model_bases = trained_model.bases(self.chat_models, record)

    def pick_chat_model(self, requested) -> tuple[str | None, str | None, str | None]:
        """(model to run, fallback reason or None, what the caller asked for): the name resolved
        against the offered models (unreleased suite name -> default; anything else outside the
        allowlist -> model None, refused), then the free-RAM check
        (resource_budget, offered models only)."""
        model, why = trained_model.resolve(requested, self.chat_models, self.default_model)
        if model is None:   # outside the allowlist (e.g. 7b): refused, never a fallback
            return None, None, requested
        loaded, at = self._loaded
        if loaded is not None and time.monotonic() - at > LOADED_FOR_S:
            loaded = None
        try:
            avail = int(self.available_ram())
        except Exception:  # noqa: BLE001 — unknown RAM means no RAM fallback, never an error
            avail = 0
        pick = resource_budget.pick_offered(model, self.model_bases, avail=avail, loaded=loaded)
        asked = requested if why else model
        if pick["model"] != model:
            return pick["model"], "low_ram", asked
        return model, why, asked

    def answered_with(self, model: str) -> None:
        self._loaded = (model, time.monotonic())

    def google_ready(self) -> bool:
        """All of client id, secret and an https callback URI on this gateway, plus a hub to return to."""
        uri = urllib.parse.urlsplit(self.google_redirect_uri)
        return bool(self.google_client_id and (self.env.get("GOOGLE_CLIENT_SECRET") or "").strip()
                    and uri.scheme == "https" and uri.path == GOOGLE_CALLBACK_PATH and self.hub_origin)

    def public_health(self) -> tuple[int, dict]:
        """Status word only, cached: anyone on the internet may call this."""
        if self.draining.is_set():
            return 503, {"status": "draining"}
        now = time.monotonic()
        with self._public_health_lock:
            cached = self._public_health
            if cached is None or now - cached[0] > PUBLIC_HEALTH_CACHE_S:
                code, body = self.health()
                cached = self._public_health = (now, code, body["status"])
        return cached[1], {"status": cached[2]}

    def health(self) -> tuple[int, dict]:
        if self.draining.is_set():   # stopping: nothing should route new work here
            return 503, {"status": "draining", "in_flight": self.inflight}
        t0 = time.monotonic()
        store = org_store.store_health(self.project_root)
        t_store = time.monotonic()
        store_state = {"backup": "backup", "unreadable": "unreadable"}.get(store["source"], "ok")
        now = time.monotonic()
        held = max((now - t for t in list(self.slot_started.values())), default=0.0)
        try:
            backend_up = bool(model_backend.get_backend(self.project_root).is_available())
        except Exception:  # noqa: BLE001 — health must answer even if the probe breaks
            backend_up = False
        t_backend = time.monotonic()
        body = {"store": store_state, "model_backend": "up" if backend_up else "down",
                "chat_slot_held_s": round(held, 1), "chat_waiting": self.chat_slots.waiting,
                "default_model": self.default_model}
        if self.server is not None:
            body["workers"] = {"active": self.server.active, "max": self.server.max_workers,
                               "refused": self.server.refused}
        if self.tunnel_metrics:
            body["tunnel"] = "ready" if _metrics_ready(self.tunnel_metrics) else "not_ready"
        t_end = time.monotonic()
        if t_end - t0 > HEALTH_SLOW_S:   # say which probe stalled (seen on the HP: ~33 s, then 0.1 s)
            print(f"[healthz][warn] slow: {t_end - t0:.1f} s (store {t_store - t0:.1f} s, "
                  f"backend {t_backend - t_store:.1f} s, rest {t_end - t_backend:.1f} s)",
                  file=sys.stderr, flush=True)
        failed = store_state == "unreadable" or held > STUCK_SLOT_S
        body["status"] = "fail" if failed else ("ok" if backend_up and store_state == "ok" else "degraded")
        return (503 if failed else 200), body

    def context(self, sess: dict | None) -> GatewayContext:
        profile = (sess or {}).get("profile") or {}
        session = {"authenticated": True, **profile} if profile else {}
        return GatewayContext(audit_path=self.audit_path, probe=tcp_probe, executor=get_executor(),
                              probe_timeout=0.4, session=session,
                              expected_state=(sess or {}).get("expected_state"))

    def close(self) -> None:
        self.audit.close()
        shutdown_executor(wait=True)


def make_handler(gw: Gateway):
    class Handler(BaseHTTPRequestHandler):
        server_version = "lca-gateway"
        protocol_version = "HTTP/1.1"
        timeout = SOCKET_TIMEOUT_S

        def log_message(self, fmt, *args):  # route to the audit log, never log query strings
            pass

        # ---- helpers ----
        def _headers(self) -> dict:
            return {k: v for k, v in self.headers.items()}

        def _secure(self) -> bool:
            return (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"

        def _client(self) -> str:
            return self.headers.get("Cf-Connecting-Ip") or self.client_address[0]

        def _sid(self) -> str | None:
            for part in (self.headers.get("Cookie") or "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == SID_COOKIE and value:
                    return value
            return None

        def _cookie(self, sid: str, max_age: int | None = None) -> str:
            c = f"{SID_COOKIE}={sid}; HttpOnly; SameSite=Lax; Path=/"
            if max_age is not None:
                c += f"; Max-Age={max_age}"
            return c + ("; Secure" if self._secure() else "")

        def _send(self, status: int, body: bytes = b"", ctype: str = "text/plain; charset=utf-8",
                  extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            extra = dict(extra or {})
            if gw.draining.is_set():   # stopping: no keep-alive, the next request would be refused
                self.close_connection = True
                extra.setdefault("Connection", "close")
            for k, v in {**getattr(self, "_cors", {}), **extra}.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _redirect(self, location: str, extra: dict | None = None):
            self._send(302, b"", extra={"Location": location, "Cache-Control": "no-store", **(extra or {})})

        def _write_result(self, result: dict, extra: dict | None = None):
            headers = {**(result.get("headers") or {}), **(extra or {})}
            if result.get("chunks"):
                self.send_response(result["status"])
                for k, v in {**getattr(self, "_cors", {}), **headers}.items():
                    self.send_header(k, v)
                self.send_header("Connection", "close")
                self.end_headers()
                for chunk in result["chunks"]:
                    self.wfile.write(chunk if isinstance(chunk, bytes) else str(chunk).encode())
                self.close_connection = True
                return
            body = result.get("body")
            if body is None:
                data = b""
            elif isinstance(body, (bytes, bytearray)):
                data = bytes(body)
            else:
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            ctype = headers.pop("Content-Type", "application/json; charset=utf-8")
            self._send(result["status"], data, ctype, headers)

        def _session(self) -> tuple[str | None, dict | None]:
            sid = self._sid()
            return sid, gw.sessions.get(sid)

        def _has_access(self, sess: dict | None, path: str) -> bool:
            """Same check as the API routes: a bearer header, or this browser's stored key."""
            headers = self._headers()
            if not any(k.lower() == "authorization" for k in headers):
                key = (sess or {}).get("key")
                if not key:
                    return False
                headers["Authorization"] = f"Bearer {key}"
            return gw.gate.check(headers, path).allowed

        # ---- /access ----
        def _access_page(self, message: str = "", status: int = 200):
            msg = f'<p class="err">{html.escape(message)}</p>' if message else ""
            page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>LCA access</title>
<style>body{{font:16px system-ui,sans-serif;max-width:26rem;margin:15vh auto;padding:0 16px;color:#18202b}}
input{{width:100%;padding:.6rem;font:inherit;box-sizing:border-box;margin:.4rem 0 .25rem}}
.hint{{font-size:.85rem;opacity:.75;margin:0 0 1rem}}
button{{padding:.6rem 1rem;font:inherit;background:#0e7490;color:#fff;border:0;border-radius:6px}}
.err{{color:#a8322b}}@media(prefers-color-scheme:dark){{body{{background:#0f1419;color:#e6ebf2}}}}</style>
</head><body><h1>Local Code Assistant</h1><p>Paste your Access Key to open this node.</p>{msg}
<form method="post" action="/access"><label for="k">Access Key</label>
<input id="k" name="key" type="password" autocomplete="off" spellcheck="false" required>
<p class="hint">Keys start with <code>lca_f_</code> or <code>lca_p_</code>.</p>
<button type="submit">Open</button></form></body></html>"""
            self._send(status, page.encode(), "text/html; charset=utf-8",
                       {"Content-Security-Policy": PAGE_CSP, "Cache-Control": "no-store",
                        "X-Frame-Options": "DENY"})

        def _same_origin(self) -> bool:
            origin = self.headers.get("Origin")
            if not origin:
                return True
            scheme = "https" if self._secure() else "http"
            return origin == f"{scheme}://{self.headers.get('Host', '')}"

        def _post_access(self):
            if not self._same_origin():
                return self._send(403, b"origin refused")
            if not gw.attempts.allow(self._client()):
                return self._access_page("Too many attempts. Wait a few minutes.", 429)
            if not self._body:
                return self._access_page("Paste your key and try again.", 400)
            form = urllib.parse.parse_qs(self._body.decode("utf-8", "replace"))
            # A key copied from a terminal or chat often carries spaces, line breaks or quotes.
            key = "".join((form.get("key") or [""])[0].split()).strip("'\"`")
            if not looks_like_access_key(key):
                gw.audit.write("warn", f"malformed key from {self._client()}")
                return self._access_page(
                    "That doesn't look like an Access Key. Keys start with lca_f_ or lca_p_ "
                    "followed by 32 to 64 letters, digits, - or _.", 400)
            if org_store.verify_api_key(gw.project_root, key) is None:
                gw.audit.write("warn", f"access refused from {self._client()}")
                return self._access_page("That key wasn't accepted. It may be revoked, or issued "
                                         "for a different project folder.", 403)
            old_sid, old = self._session()
            gw.sessions.drop(old_sid)  # a new id on every sign-in: a planted cookie gains nothing
            sid, sess = gw.sessions.create()
            sess["profile"] = dict((old or {}).get("profile") or {})
            sess["key"] = key
            gw.audit.write("info", f"access granted to key {key[:12]}…")
            self._redirect("/", {"Set-Cookie": self._cookie(sid)})

        # ---- Google callback ----
        def _google_callback(self, query: dict, sid: str | None, sess: dict | None):
            ctx = gw.context(sess)
            checked = gated_handle("GET", "/auth/google", self._headers(), query, ctx, gw.project_root,
                                   gate=gw.gate)
            if checked["status"] != 200:
                return self._write_result(checked)
            secret = gw.env.get("GOOGLE_CLIENT_SECRET", "")
            if not secret:
                return self._write_result({"status": 503, "headers": {},
                                           "body": {"error": "offline", "detail": "oauth secret missing"}})
            scheme = "https" if self._secure() else "http"
            redirect_uri = f"{scheme}://{self.headers.get('Host', '')}/auth/google"
            if redirect_uri not in AUTH_REDIRECT_URIS:
                return self._write_result({"status": 400, "headers": {},
                                           "body": {"error": "redirect_uri not allow-listed"}})
            try:
                profile = gw.exchange(query["code"], redirect_uri, secret)
            except (OSError, ValueError, KeyError, urllib.error.URLError):
                return self._write_result({"status": 502, "headers": {}, "body": {"error": "sign-in failed"}})
            gw.sessions.drop(sid)  # new id after sign-in (session fixation)
            key = (sess or {}).get("key")
            sid, sess = gw.sessions.create()
            sess["key"], sess["profile"], sess["expected_state"] = key, profile, None
            self._redirect("/#/account", {"Set-Cookie": self._cookie(sid)})

        # ---- CORS + workspace API ----
        def _origin(self) -> str | None:
            o = self.headers.get("Origin")
            return o.rstrip("/") if o else None

        def _cross_origin(self) -> bool:
            return self._origin() is not None and not self._same_origin()

        def _cors_headers(self, path: str) -> dict:
            origin = self._origin()
            if not path.startswith("/api/") or not origin or origin not in gw.cors_origins:
                return {}
            return {"Access-Control-Allow-Origin": origin, "Vary": "Origin",
                    "Access-Control-Expose-Headers": "Content-Type"}

        def _preflight(self, path: str):
            if not self._cors:
                return self._send(403, b"origin not allowed")
            return self._send(204, b"", extra={
                "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                "Access-Control-Allow-Headers": CORS_ALLOW_HEADERS,
                "Access-Control-Max-Age": "600"})

        def _json(self, status: int, body: dict, extra: dict | None = None):
            self._send(status, json.dumps(body, ensure_ascii=False).encode("utf-8", "replace"),
                       "application/json; charset=utf-8", {"Cache-Control": "no-store", **(extra or {})})

        def _rate_limited(self, wait_s: float):
            after = max(1, math.ceil(wait_s)) if math.isfinite(wait_s) else 60
            return self._json(429, {"error": "rate_limited", "retry_after": after},
                              {"Retry-After": str(after)})

        def _client_gone(self) -> bool:
            """True when the caller already hung up (Cloudflare 524, closed tab)."""
            try:
                readable, _, _ = select.select([self.connection], [], [], 0)
                return bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
            except (OSError, ValueError):
                return True

        def _identity(self, path: str, sess: dict | None):
            """Gate check for the workspace API. Cross-origin callers must send the key."""
            headers = self._headers()
            has_key = any(k.lower() in ("authorization", "x-lca-access-key") for k in headers)
            if not has_key and not self._cross_origin() and sess and sess.get("key"):
                headers["Authorization"] = f"Bearer {sess['key']}"
            decision = gw.gate.check(headers, path)
            if not decision.allowed:
                self._write_result(decision.response())
                return None
            return decision.identity

        def _guard(self, path: str, sess: dict | None):
            """L1 then L2 for every /api/* route: the Access Key, then the key's token bucket.
            Returns the identity, or None after answering 401/403/429. Chat adds L3 (quota)."""
            ident = self._identity(path, sess)
            if ident is None:
                return None
            wait = gw.rate_limits.take(caller_id(ident, self._client()), ident.get("tier"))
            if wait > 0:
                self._rate_limited(wait)
                return None
            return ident

        def _reserve_quota(self, ident: dict, messages: list, params: dict):
            """L3: hold the estimate in the 5-hour and weekly windows (+1 daily request on free) in
            one transaction. Returns (reservation, quota), or None after answering 429/503."""
            held = org_store.quota_reserve(gw.project_root, ident["key_id"],
                                           _token_estimate(messages, params["num_ctx"], params["max_tokens"]),
                                           credit_satang_per_1k=gw.credit_price)
            if held["ok"]:
                return held["reservation"], held["quota"]
            if held["blocked_by"] == "credit":   # F5b PR 2: an account key with too little credit
                self._json(402, {"error": "insufficient_credit", "credit": held.get("credit"),
                                 "price_satang_per_1k": gw.credit_price})
            elif held["blocked_by"] in QUOTA_ERRORS:
                self._json(429, {"error": QUOTA_ERRORS[held["blocked_by"]], "quota": held["quota"]})
            else:
                self._json(503, {"error": "quota_unavailable"})
            return None

        def _whoami(self, sess):
            ident = self._guard(WHOAMI_PATH, sess)
            if ident is None:
                return
            gw.refresh_models()
            # Pinned, not picked by free RAM: switching models on a 3 GB Ollama budget
            # forces a reload on every flip (resource_budget measures the whole VM).
            default_model = gw.default_model
            body = {"username": ident.get("username"), "tier": ident.get("tier"),
                    "role": ident.get("role"), "default_model": default_model,
                    "models": list(gw.chat_models),
                    "model_info": trained_model.model_info(gw.chat_models, gw.models_record)}
            if ident.get("key_id"):
                body["quota"] = org_store.quota_status(gw.project_root, ident["key_id"])
            self._json(200, body)

        def _quota(self, sess):
            ident = self._guard(QUOTA_PATH, sess)
            if ident is None:
                return
            if not ident.get("key_id"):
                return self._json(400, {"error": "access_key_required"})
            quota = org_store.quota_status(gw.project_root, ident["key_id"])
            if quota is None:
                return self._json(503, {"error": "quota_unavailable"})
            self._json(200, {"quota": quota})

        def _chat(self, sess):
            ident = self._guard(CHAT_PATH, sess)
            if ident is None:
                return
            gw.refresh_models()
            if not gw.chat_slots.admits(caller_id(ident, self._client())):
                return self._rate_limited(5)   # this key already has its share queued
            try:
                data = json.loads(self._body or b"{}", parse_constant=_reject_constant)
            except (ValueError, UnicodeDecodeError, RecursionError):
                return self._json(400, {"error": "bad_json"})
            if not isinstance(data, dict):
                return self._json(400, {"error": "bad_json"})
            msgs = data.get("messages")
            if not isinstance(msgs, list) or not 0 < len(msgs) <= MAX_CHAT_MESSAGES:
                return self._json(400, {"error": f"messages must be a list of 1-{MAX_CHAT_MESSAGES}"})
            clean = []
            for m in msgs:
                if (not isinstance(m, dict) or m.get("role") not in ("user", "assistant")
                        or not isinstance(m.get("content"), str)
                        or not 0 < len(m["content"]) <= MAX_MESSAGE_CHARS
                        or not _encodable(m["content"])):
                    return self._json(400, {"error": "each message needs role user|assistant and content"})
                clean.append({"role": m["role"], "content": m["content"]})
            if clean[-1]["role"] != "user":
                return self._json(400, {"error": "the last message must be from the user"})
            ok, params = validate_params(ident.get("tier") or "free", data.get("params"))
            if not ok:
                return self._json(400, {"error": params})
            params["num_ctx"] = CHAT_NUM_CTX
            params["max_tokens"] = min(params["max_tokens"], CHAT_MAX_TOKENS)
            requested = data.get("model")
            if requested not in (None, "") and (not isinstance(requested, str) or len(requested) > MAX_MODEL_NAME
                                                or not requested.strip()):
                return self._json(400, {"error": "bad model name"})
            model, fallback, asked = gw.pick_chat_model(requested)
            if model is None:   # not offered and not a suite name: refused as before (CLAUDE.md host limit)
                return self._json(400, {"error": "model_not_allowed", "models": list(gw.chat_models)})
            # Honest about who answered: set when the model that runs is not the one asked for.
            served = {} if fallback is None else {"requested_model": asked, "model_fallback": fallback}
            key_id = ident.get("key_id")
            messages = [{"role": "system", "content": CHAT_SYSTEM_PROMPT}] + clean
            messages = chat_rag.augment(gw.project_root, ident, messages, params["num_ctx"])
            # PR-B: fit the chat here, so Ollama never cuts the instructions off the front and
            # nobody pays for tokens the model would drop anyway
            messages, fitted = chat_context.fit(messages, params["num_ctx"], params["max_tokens"])
            remaining, reservation, quota = None, None, None
            if key_id:  # L3; settled to the real count or released below
                held = self._reserve_quota(ident, messages, params)
                if held is None:
                    return
                reservation, quota = held
                remaining = _daily_remaining(quota)

            def refund(why: str):
                if reservation is not None:
                    org_store.quota_release(gw.project_root, reservation)
                gw.audit.write("warn", f"chat not delivered ({why}); quota refunded")

            options = {"temperature": params["temperature"], "top_p": params["top_p"],
                       "num_predict": params["max_tokens"]}
            if params.get("stop"):
                options["stop"] = params["stop"]
            turn = gw.chat_slots.acquire(caller_id(ident, self._client()), gw.chat_wait_s)
            if turn == "too_many":
                refund("too many queued for this key")
                return self._rate_limited(5)
            if turn != "ok":
                refund("busy")
                return self._json(503, {"error": "busy", "detail": "the node is answering someone else"})
            token = object()
            gw.slot_started[token] = time.monotonic()
            if data.get("stream") is True:   # opt-in NDJSON; the slot is held until the stream ends
                try:
                    return self._chat_stream(ident, model, messages, params, options, fitted,
                                             reservation, quota, remaining, refund, served)
                finally:
                    gw.slot_started.pop(token, None)
                    gw.chat_slots.release()
            try:
                started = time.monotonic()
                try:
                    reply = gw.generate(gw.project_root, model, messages, params["num_ctx"], options)
                except Exception:  # noqa: BLE001 — a fine-tune missing from Ollama: once more on the default
                    if not self._retry_on_default(model, started):
                        raise
                    served = {"requested_model": served.get("requested_model", model),
                              "model_fallback": "model_failed"}
                    model = gw.default_model
                    reply = gw.generate(gw.project_root, model, messages, params["num_ctx"], options)
            except Exception as exc:  # noqa: BLE001 — any model failure is a clean 502, never a dropped socket
                refund(f"model {type(exc).__name__}")
                return self._json(502, {"error": "model_unavailable", "model": model})
            finally:
                gw.slot_started.pop(token, None)
                gw.chat_slots.release()
            if not isinstance(reply, str):
                refund("bad reply")
                return self._json(502, {"error": "model_unavailable", "model": model})
            gw.answered_with(model)
            if self._client_gone():
                self.close_connection = True
                return refund("caller hung up")
            # Settle: the reservation becomes the real token count and one usage_events row, in one
            # transaction, before the reply goes out; dropped and refunded if delivery fails.
            event_id, credit = None, None
            if reservation is not None:
                try:
                    settled = org_store.quota_settle(gw.project_root, reservation, ident.get("username"),
                                                     ident.get("tier"), model, getattr(reply, "usage", None),
                                                     credit_satang_per_1k=gw.credit_price)
                    event_id, quota, credit = settled["event_id"], settled["quota"], settled.get("credit")
                except Exception:  # noqa: BLE001 — metering must not break the answer
                    gw.audit.write("warn", "usage settle failed")
            body = {"reply": reply, "model": model, **served, "remaining": remaining,
                    "context": {"num_ctx": params["num_ctx"], "prompt_tokens": fitted["prompt_tokens"],
                                "dropped_messages": fitted["dropped"],
                                "shortened_messages": fitted["shortened"]}}
            if quota is not None:
                body["quota"] = quota
            if credit is not None:
                body["credit"] = credit
            try:
                self._json(200, body)
            except OSError:
                self.close_connection = True
                if event_id is not None:
                    org_store.refund_chat_credit(gw.project_root, event_id)
                    org_store.drop_usage_event(gw.project_root, event_id)
                    org_store.refund_quota(gw.project_root, key_id)
                    return gw.audit.write("warn", "chat not delivered (write failed); quota refunded")
                return refund("write failed")

        def _retry_on_default(self, model: str, started: float) -> bool:
            """Retry a failed fine-tune once on the default: only an operator-released model (not a
            stock one), only when the default is a different model, and only after a fast failure."""
            return (model not in CHAT_MODELS and model != gw.default_model
                    and time.monotonic() - started < FAST_FAIL_S)

        def _chat_stream(self, ident, model, messages, params, options, fitted,
                         reservation, quota, remaining, refund, served=None):
            """``"stream": true``: every gate already passed and the slot is held by the caller.
            Writes ``application/x-ndjson`` in HTTP/1.1 chunks, one ``{"delta"}`` line per piece,
            then one final line with the non-stream reply's fields plus ``usage`` and ``done``.
            A model failure before the first piece is the normal 502 JSON; after it, a final
            ``{"error", "done"}`` line, and the reservation is released either way. A caller who
            hangs up stops the model; what was produced is settled (nothing produced: released)."""
            served = dict(served or {})
            started = time.monotonic()
            events = gw.stream_events(gw.project_root, model, messages, params["num_ctx"], options)
            deadline = started + model_backend.OLLAMA_TIMEOUT_S
            try:
                try:
                    first = next(events)
                except Exception:  # noqa: BLE001 — nothing sent yet: a missing fine-tune retries on the default
                    events.close()
                    if not self._retry_on_default(model, started):
                        raise
                    served = {"requested_model": served.get("requested_model", model),
                              "model_fallback": "model_failed"}
                    model = gw.default_model
                    events = gw.stream_events(gw.project_root, model, messages, params["num_ctx"], options)
                    first = next(events)
            except Exception as exc:  # noqa: BLE001 — incl. StopIteration: nothing sent yet, a clean 502
                events.close()
                refund(f"model {type(exc).__name__}")
                return self._json(502, {"error": "model_unavailable", "model": model})

            def emit(obj: dict):
                line = json.dumps(obj, ensure_ascii=False).encode("utf-8", "replace") + b"\n"
                self.wfile.write(b"%X\r\n%s\r\n" % (len(line), line))

            parts, usage, failed, gone = [], None, None, False
            try:
                self.send_response(200)
                for k, v in {"Content-Type": "application/x-ndjson; charset=utf-8",
                             "Transfer-Encoding": "chunked", "Cache-Control": "no-store",
                             "X-Accel-Buffering": "no", "X-Content-Type-Options": "nosniff",
                             "Referrer-Policy": "same-origin", **getattr(self, "_cors", {})}.items():
                    self.send_header(k, v)
                self.end_headers()
            except OSError:
                gone = True
            ev = first
            while not gone:
                kind, value = ev
                if kind == "done":
                    usage = value if isinstance(value, dict) else {}
                    break
                if kind == "delta" and isinstance(value, str) and value:
                    parts.append(value)
                    try:
                        emit({"delta": value})
                    except OSError:
                        gone = True
                        break
                if time.monotonic() > deadline:
                    failed = "deadline"
                    break
                try:
                    ev = next(events)
                except StopIteration:
                    failed = "ended early"
                    break
                except Exception as exc:  # noqa: BLE001 — reported in the final line
                    failed = type(exc).__name__
                    break
            events.close()   # stops reading from the model (closes the Ollama connection)
            if gone or failed:
                self.close_connection = True
            if gone and not parts:
                return refund("caller hung up")
            if failed:
                refund(f"model {failed}")
                try:
                    emit({"error": "model_unavailable", "model": model, "done": True})
                    self.wfile.write(b"0\r\n\r\n")
                except OSError:
                    pass
                return None
            text = "".join(parts)
            gw.answered_with(model)
            if gone:   # hung up mid-answer: charge the prompt and what was produced (estimated)
                usage = {"prompt_tokens": fitted["prompt_tokens"],
                         "completion_tokens": chat_context.estimate_tokens(text)}
            credit = None
            if reservation is not None:
                try:
                    settled = org_store.quota_settle(gw.project_root, reservation, ident.get("username"),
                                                     ident.get("tier"), model, usage,
                                                     credit_satang_per_1k=gw.credit_price)
                    quota, credit = settled["quota"], settled.get("credit")
                except Exception:  # noqa: BLE001 — metering must not break the answer
                    gw.audit.write("warn", "usage settle failed")
            if gone:
                gw.audit.write("warn", "chat stream: caller hung up; the produced part was settled")
                return None
            body = {"reply": text, "model": model, **served, "remaining": remaining,
                    "context": {"num_ctx": params["num_ctx"], "prompt_tokens": fitted["prompt_tokens"],
                                "dropped_messages": fitted["dropped"],
                                "shortened_messages": fitted["shortened"]},
                    "usage": {"prompt_tokens": usage.get("prompt_tokens"),
                              "completion_tokens": usage.get("completion_tokens")}}
            if quota is not None:
                body["quota"] = quota
            if credit is not None:
                body["credit"] = credit
            body["done"] = True
            try:
                emit(body)
                self.wfile.write(b"0\r\n\r\n")
            except OSError:   # the text was already delivered; the settle stands
                self.close_connection = True
            return None

        # ---- F5b: Google accounts on the hub ----
        def _to_hub(self, fragment: dict, extra: dict | None = None):
            """Back to the hub's #/signin page. Values ride in the fragment, which browsers never
            send to a server, so the one-time code stays out of every log on the way."""
            target = (gw.hub_origin or "https://lcacode.com") + "/#/signin?" + urllib.parse.urlencode(fragment)
            self._redirect(target, {"Referrer-Policy": "no-referrer", **(extra or {})})

        def _oauth_cookie(self, value: str, max_age: int) -> str:
            c = (f"{OAUTH_COOKIE}={value}; HttpOnly; SameSite=Lax; Path={GOOGLE_CALLBACK_PATH}"
                 f"; Max-Age={max_age}")
            return c + ("; Secure" if self._secure() else "")

        def _oauth_bind_ok(self, expected) -> bool:
            sent = None
            for part in (self.headers.get("Cookie") or "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == OAUTH_COOKIE and value:
                    sent = value
            if not sent or not isinstance(expected, str) or len(sent) > 128:
                return False
            return hmac.compare_digest(hashlib.sha256(sent.encode("ascii", "replace")).hexdigest(), expected)

        def _google_start(self, query: dict):
            back = query.get("return") if query.get("return") in HUB_RETURNS else "console"
            if not gw.google_ready():
                return self._to_hub({"error": "not_configured", "return": back})
            if not gw.oauth_starts.allow(self._client()):
                return self._to_hub({"error": "too_many", "return": back})
            verifier = secrets.token_urlsafe(48)
            bind = secrets.token_urlsafe(32)
            state = gw.oauth_states.put({"verifier": verifier, "return": back,
                                         "bind": hashlib.sha256(bind.encode("ascii")).hexdigest()})
            params = {"client_id": gw.google_client_id, "redirect_uri": gw.google_redirect_uri,
                      "response_type": "code", "scope": "openid email profile", "state": state,
                      "code_challenge": _pkce_challenge(verifier), "code_challenge_method": "S256",
                      "prompt": "select_account"}
            self._redirect(GOOGLE_AUTH_URL + "?" + urllib.parse.urlencode(params),
                           {"Referrer-Policy": "no-referrer",
                            "Set-Cookie": self._oauth_cookie(bind, int(OAUTH_STATE_TTL_S))})

        def _google_return(self, query: dict):
            done = {"Set-Cookie": self._oauth_cookie("", 0)}   # every outcome ends this sign-in
            pending = gw.oauth_states.take(query.get("state"))
            if pending is None:
                return self._to_hub({"error": "expired"}, done)
            back = pending["return"]
            if not self._oauth_bind_ok(pending.get("bind")):
                gw.audit.write("warn", f"google sign-in refused: callback from another browser ({self._client()})")
                return self._to_hub({"error": "expired", "return": back}, done)
            if query.get("error") or not query.get("code"):
                return self._to_hub({"error": "cancelled", "return": back}, done)
            if not gw.google_ready():
                return self._to_hub({"error": "not_configured", "return": back}, done)
            try:
                profile = gw.account_exchange(query["code"], gw.google_redirect_uri, gw.google_client_id,
                                              gw.env.get("GOOGLE_CLIENT_SECRET", ""), pending["verifier"])
                user = org_store.create_or_update_google_user(gw.project_root, profile["email"],
                                                              profile.get("name") or "")
            except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError, sqlite3.Error):
                gw.audit.write("warn", f"google sign-in failed from {self._client()}")
                return self._to_hub({"error": "failed", "return": back}, done)
            if not user.get("active"):
                gw.audit.write("warn", "google sign-in refused: account closed")
                return self._to_hub({"error": "disabled", "return": back}, done)
            code = gw.account_handoffs.put({"username": user["username"]})
            gw.audit.write("info", "google sign-in")
            self._to_hub({"code": code, "return": back}, done)

        def _account_token(self) -> str:
            auth = self.headers.get("Authorization") or ""
            return auth[7:].strip() if auth[:7].lower() == "bearer " else ""

        def _account(self, route: str, method: str):
            try:
                return self._account_route(route, method)
            except (OSError, sqlite3.Error, db.MigrationError) as exc:
                gw.audit.write("error", f"account store: {type(exc).__name__}")
                return self._json(503, {"error": "account_store_unavailable"})

        def _account_route(self, route: str, method: str):
            if route == "config":
                if method != "GET":
                    return self._send(405, b"method not allowed")
                return self._json(200, {"google": gw.google_ready()})
            if route == "session":
                if method != "POST":
                    return self._send(405, b"method not allowed")
                if not gw.account_attempts.allow(self._client()):
                    return self._json(429, {"error": "too_many_attempts"}, {"Retry-After": str(int(ACCESS_WINDOW_S))})
                data = self._dev_json()
                handoff = gw.account_handoffs.take((data or {}).get("code"))
                user = org_store.account_user(gw.project_root, handoff["username"]) if handoff else None
                if user is None:
                    return self._json(401, {"error": "invalid_code"})
                sess = org_store.create_account_session(gw.project_root, user["username"])
                return self._json(200, {"token": sess["token"], "expires_ms": sess["expires_ms"],
                                        "account": user})
            token = self._account_token()
            who = org_store.account_session(gw.project_root, token) if token else None
            if who is None:
                return self._json(401, {"error": "account_session_required"})
            account = {k: who[k] for k in ("username", "name", "email", "role")}
            if route == "me":
                if method != "GET":
                    return self._send(405, b"method not allowed")
                return self._json(200, {"account": account, "expires_ms": who["expires_ms"],
                                        "keys": org_store.list_account_keys(gw.project_root, who["username"]),
                                        "max_keys": org_store.ACCOUNT_MAX_KEYS})
            if route == "wallet":   # F5b PR 2: balance and the latest ledger rows
                if method != "GET":
                    return self._send(405, b"method not allowed")
                wallet = org_store.account_wallet(gw.project_root, who["username"])
                return self._json(200, {"wallet": wallet, "price_satang_per_1k": gw.credit_price,
                                        "billing": gw.credit_price > 0})
            if method != "POST":
                return self._send(405, b"method not allowed")
            data = self._dev_json()
            if data is None:
                return self._json(400, {"error": "bad_json"})
            if route == "logout":
                org_store.end_account_session(gw.project_root, token)
                return self._json(200, {"ok": True})
            if route == "keys":
                label, purpose = data.get("label", ""), data.get("purpose")
                if not isinstance(label, str) or len(label) > 200 or not isinstance(purpose, str):
                    return self._json(400, {"error": "label and purpose required"})
                try:
                    key = org_store.create_account_key(gw.project_root, who["username"], label, purpose)
                except ValueError as exc:
                    return self._json(409, {"error": "refused", "detail": str(exc)})
                gw.audit.write("info", f"account key created ({key['purpose']})")
                return self._json(201, {"key": key})
            if route == "usage":   # F5b PR 2: one key's history and totals (own keys only)
                key_id = data.get("key")
                if not isinstance(key_id, str) or not 0 < len(key_id) <= 64:
                    return self._json(400, {"error": "key required"})
                usage = org_store.account_key_usage(gw.project_root, who["username"], key_id)
                if usage is None:
                    return self._json(404, {"error": "not_found"})
                return self._json(200, {"usage": usage, "price_satang_per_1k": gw.credit_price})
            if route == "keys/revoke":
                key_id = data.get("id")
                if not isinstance(key_id, str) or not 0 < len(key_id) <= 64:
                    return self._json(400, {"error": "id required"})
                if not org_store.revoke_account_key(gw.project_root, who["username"], key_id):
                    return self._json(404, {"error": "not_found"})
                gw.audit.write("info", "account key revoked")
                return self._json(200, {"ok": True})
            return self._json(404, {"error": "not_found"})

        # ---- F5: developer login with hardware keys / passkeys (data/dev.db) ----
        def _dev_user(self, username) -> dict | None:
            """The active org user behind a developer login, or None."""
            if not isinstance(username, str) or not 0 < len(username) <= 64:
                return None
            return next((u for u in org_store.list_users(gw.project_root)
                         if u["username"] == username and u.get("active")), None)

        def _dev_session(self):
            """(token, session with role) from ``Authorization: Bearer lca_dev_...``, else (token, None)."""
            auth = self.headers.get("Authorization") or ""
            token = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
            sess = dev_store.session(gw.project_root, token) if token else None
            user = self._dev_user(sess["username"]) if sess else None
            return token, ({**sess, "role": user["role"]} if user else None)

        def _dev_json(self) -> dict | None:
            try:
                data = json.loads(self._body or b"{}", parse_constant=_reject_constant)
            except (ValueError, UnicodeDecodeError, RecursionError):
                return None
            return data if isinstance(data, dict) else None

        def _dev(self, route: str, method: str):
            try:
                return self._dev_route(route, method)
            except dev_store.DevStoreError as exc:
                return self._json(409, {"error": "refused", "detail": str(exc)})
            except (OSError, sqlite3.Error) as exc:
                gw.audit.write("error", f"dev store: {type(exc).__name__}")
                return self._json(503, {"error": "dev_store_unavailable"})

        def _dev_route(self, route: str, method: str):
            if route == "me":
                if method != "GET":
                    return self._send(405, b"method not allowed")
                _, who = self._dev_session()
                if who is None:
                    return self._json(401, {"error": "dev_session_required"})
                return self._json(200, {"username": who["username"], "role": who["role"],
                                        "expires_ms": who["expires_ms"],
                                        "keys": dev_store.credentials_for(gw.project_root, who["username"])})
            if method != "POST":
                return self._send(405, b"method not allowed")
            data = self._dev_json()
            if data is None:
                return self._json(400, {"error": "bad_json"})
            if route == "logout":
                token, _ = self._dev_session()
                dev_store.end_session(gw.project_root, token)
                return self._json(200, {"ok": True})
            if route == "keys/remove":
                _, who = self._dev_session()
                if who is None:
                    return self._json(401, {"error": "dev_session_required"})
                key_id = data.get("id")
                if not isinstance(key_id, str) or not 0 < len(key_id) <= 1400:
                    return self._json(400, {"error": "id required"})
                dev_store.revoke_credential(gw.project_root, who["username"], key_id)
                return self._json(200, {"ok": True})
            handlers = {"enroll/options": self._dev_enroll_options, "enroll/finish": self._dev_enroll_finish,
                        "login/options": self._dev_login_options, "login/finish": self._dev_login_finish}
            if route not in handlers:
                return self._json(404, {"error": "not_found"})
            if not gw.dev_origins:
                return self._json(503, {"error": "webauthn_not_configured"})
            if not gw.dev_attempts.allow(self._client()):
                return self._json(429, {"error": "too_many_attempts"}, {"Retry-After": str(int(ACCESS_WINDOW_S))})
            return handlers[route](data)

        def _dev_refused(self, username, event: str, status: int, error: str):
            gw.audit.write("warn", f"dev {event} refused from {self._client()}")
            if isinstance(username, str) and username:
                dev_store.audit(gw.project_root, username[:64], event + "_refused")
            return self._json(status, {"error": error})

        def _dev_enroll_options(self, data: dict):
            token, who = self._dev_session()
            if who is not None:  # signed in: add another key to the same account
                username, code_hash, session = who["username"], None, token
            else:
                username = data.get("username")
                password, code = data.get("password"), data.get("code")
                if not all(isinstance(v, str) and 0 < len(v) <= 256 for v in (username, password, code)):
                    return self._json(400, {"error": "username, password and code are required"})
                if not gw.dev_user_attempts.allow("user:" + username):
                    return self._json(429, {"error": "too_many_attempts"})
                user = org_store.verify_password(gw.project_root, username, password)
                code_hash = dev_store.enroll_code_hash(gw.project_root, username, code) if user else None
                if code_hash is None:  # one answer for a bad name, password or code
                    return self._dev_refused(username, "enroll", 403, "enroll_refused")
                session = None
            cid, challenge = dev_store.new_challenge(gw.project_root, "enroll", username,
                                                     code_hash=code_hash, session=session)
            have = dev_store.credentials_for(gw.project_root, username)
            return self._json(200, {"challenge_id": cid, "publicKey": {
                "challenge": webauthn.b64url(challenge),
                "rp": {"id": gw.rp_id, "name": DEV_RP_NAME},
                "user": {"id": webauthn.b64url(dev_store.user_handle(username)), "name": username,
                         "displayName": username},
                "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in webauthn.SUPPORTED_ALGS],
                "timeout": 120_000, "attestation": "none",
                "authenticatorSelection": {"userVerification": "preferred", "residentKey": "discouraged"},
                "excludeCredentials": [{"type": "public-key", "id": k["id"]} for k in have]}})

        def _dev_enroll_finish(self, data: dict):
            ch = dev_store.take_challenge(gw.project_root, data.get("challenge_id"), "enroll")
            if ch is None:
                return self._json(400, {"error": "challenge_expired"})
            new_session = ch["session"] is None
            if not new_session:  # started while signed in: must finish in the same session
                token, who = self._dev_session()
                if who is None or dev_store.token_hash(token) != ch["session"]:
                    return self._json(401, {"error": "dev_session_required"})
            cred = data.get("credential")
            resp = cred.get("response") if isinstance(cred, dict) else None
            try:
                if not isinstance(resp, dict):
                    raise webauthn.WebAuthnError("no response")
                out = webauthn.verify_registration(
                    client_data_json=webauthn.b64url_decode(resp.get("clientDataJSON")),
                    attestation_object=webauthn.b64url_decode(resp.get("attestationObject")),
                    challenge=ch["challenge"], rp_id=gw.rp_id, origins=gw.dev_origins)
                if cred.get("id") not in (None, out["credential_id"]):
                    raise webauthn.WebAuthnError("credential id mismatch")
            except webauthn.WebAuthnError as exc:
                gw.audit.write("warn", f"dev enroll: key not accepted ({exc})")
                return self._dev_refused(ch["username"], "enroll", 400, "key_not_accepted")
            label = data.get("label") if isinstance(data.get("label"), str) else ""
            key = dev_store.add_credential(gw.project_root, ch["username"], out, label, code_hash=ch["code_hash"])
            body = {"key": key, "username": ch["username"]}
            if new_session:  # password + code + the key itself: sign in straight away
                body.update(dev_store.create_session(gw.project_root, ch["username"], out["credential_id"]))
            return self._json(201, body)

        def _dev_login_options(self, data: dict):
            username = data.get("username")
            if not isinstance(username, str) or not 0 < len(username) <= 64:
                return self._json(400, {"error": "username required"})
            keys = dev_store.credentials_for(gw.project_root, username) if self._dev_user(username) else []
            cid, challenge = dev_store.new_challenge(gw.project_root, "login", username)
            return self._json(200, {"challenge_id": cid, "publicKey": {
                "challenge": webauthn.b64url(challenge), "rpId": gw.rp_id, "timeout": 120_000,
                "userVerification": "preferred",
                "allowCredentials": [{"type": "public-key", "id": k["id"]} for k in keys]}})

        def _dev_login_finish(self, data: dict):
            ch = dev_store.take_challenge(gw.project_root, data.get("challenge_id"), "login")
            if ch is None:
                return self._json(400, {"error": "challenge_expired"})
            if not gw.dev_user_attempts.allow("user:" + ch["username"]):
                return self._json(429, {"error": "too_many_attempts"})
            cred = data.get("credential")
            resp = cred.get("response") if isinstance(cred, dict) else None
            key_id = cred.get("id") if isinstance(cred, dict) else None
            row = dev_store.credential(gw.project_root, key_id) if isinstance(key_id, str) and len(key_id) <= 1400 else None
            user = self._dev_user(ch["username"])
            if row is None or user is None or row["username"] != ch["username"] or not isinstance(resp, dict):
                return self._dev_refused(ch["username"], "login", 401, "login_refused")
            try:
                handle = resp.get("userHandle")
                if handle and webauthn.b64url_decode(handle) != dev_store.user_handle(ch["username"]):
                    raise webauthn.WebAuthnError("user handle mismatch")
                out = webauthn.verify_assertion(
                    client_data_json=webauthn.b64url_decode(resp.get("clientDataJSON")),
                    authenticator_data=webauthn.b64url_decode(resp.get("authenticatorData")),
                    signature=webauthn.b64url_decode(resp.get("signature")),
                    challenge=ch["challenge"], rp_id=gw.rp_id, origins=gw.dev_origins,
                    public_key=row["public_key"], sign_count=row["sign_count"])
            except webauthn.WebAuthnError as exc:
                gw.audit.write("warn", f"dev login: key not accepted ({exc})")
                return self._dev_refused(ch["username"], "login", 401, "login_refused")
            dev_store.record_use(gw.project_root, key_id, out["sign_count"])
            sess = dev_store.create_session(gw.project_root, ch["username"], key_id)
            return self._json(200, {"username": ch["username"], "role": user["role"], **sess})

        # ---- static files ----
        def _static(self, path: str):
            rel = urllib.parse.unquote(path).lstrip("/") or "index.html"
            try:  # "\0" (GET /%00) and over-long names raise instead of returning False
                target = (gw.web_root / rel).resolve()
                if gw.web_root not in target.parents and target != gw.web_root:
                    return self._send(404, b"not found")
                if target.is_dir():
                    target = target / "index.html"
                if not target.is_file():
                    return self._send(404, b"not found")
            except (ValueError, OSError):
                return self._send(404, b"not found")
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if target.suffix in (".js", ".mjs"):
                ctype = "text/javascript"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self._send(200, target.read_bytes(), ctype, {"Cache-Control": "no-cache"})

        # ---- dispatch ----
        def _read_body(self) -> bool:
            """Read the whole request body first so an early answer never leaves bytes
            on a keep-alive connection. False means the body was refused."""
            self._body = b""
            self._refusal = (413, b"request body too large")
            if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                self.close_connection = True
                self._refusal = (411, b"send Content-Length; chunked bodies are not accepted")
                return False
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            req_path = urllib.parse.urlsplit(self.path).path
            limit = (MAX_CHAT_BODY if req_path == CHAT_PATH
                     else MAX_DEV_BODY if req_path.startswith(DEV_PREFIX) else MAX_FORM)
            if length < 0 or length > limit:
                self.close_connection = True
                self._drain(length)
                return False
            self._body = self.rfile.read(length) if length else b""
            return True

        def _drain(self, length: int) -> None:
            """Read and drop an over-limit body of at most DRAIN_MAX bytes, within
            DRAIN_DEADLINE_S in total (the socket timeout alone is per read)."""
            if length <= 0 or length > DRAIN_MAX:
                return
            deadline = time.monotonic() + DRAIN_DEADLINE_S
            try:
                while length > 0:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return
                    self.connection.settimeout(min(left, SOCKET_TIMEOUT_S))
                    chunk = self.rfile.read1(min(length, 65536))
                    if not chunk:
                        return
                    length -= len(chunk)
            except OSError:
                return

        def _route(self):
            if not self._read_body():
                return self._send(*self._refusal, extra={"Connection": "close"})
            if not is_loopback_ip(self.client_address[0]):
                return self._send(403, b"loopback only")
            parts = urllib.parse.urlsplit(self.path)
            path = parts.path
            query = {k: v[-1] for k, v in urllib.parse.parse_qs(parts.query).items()}
            method = self.command
            self._cors = self._cors_headers(path)
            # A CORS preflight is answered as usual while draining, so the browser can read the
            # 503 ``draining`` on the real request instead of reporting a CORS failure.
            if method == "OPTIONS" and path.startswith("/api/") and self._cross_origin():
                return self._preflight(path)
            if gw.draining.is_set() and path not in (HEALTH_PATH, PUBLIC_HEALTH_PATH):
                return self._json(503, {"error": "draining", "retry_after": DRAIN_RETRY_AFTER_S},
                                  {"Retry-After": str(DRAIN_RETRY_AFTER_S)})
            if self._cross_origin() and path.startswith("/api/") and not self._cors:
                return self._send(403, b"origin not allowed")
            sid, sess = self._session()

            if path == HEALTH_PATH:
                if method not in ("GET", "HEAD"):
                    return self._send(405, b"method not allowed")
                status, body = gw.health()
                return self._json(status, body)
            if path == PUBLIC_HEALTH_PATH:
                if method not in ("GET", "HEAD"):
                    return self._send(405, b"method not allowed")
                status, body = gw.public_health()
                return self._json(status, body)
            if path == WHOAMI_PATH:
                return self._whoami(sess) if method == "GET" else self._send(405, b"method not allowed")
            if path == CHAT_PATH:
                return self._chat(sess) if method == "POST" else self._send(405, b"method not allowed")
            if path == QUOTA_PATH:
                return self._quota(sess) if method == "GET" else self._send(405, b"method not allowed")
            if path.startswith(DEV_PREFIX):
                return self._dev(path[len(DEV_PREFIX):], method)
            if path.startswith(ACCOUNT_PREFIX):
                return self._account(path[len(ACCOUNT_PREFIX):], method)
            if path in (GOOGLE_START_PATH, GOOGLE_CALLBACK_PATH):
                if method not in ("GET", "HEAD"):
                    return self._send(405, b"method not allowed")
                return self._google_start(query) if path == GOOGLE_START_PATH else self._google_return(query)

            if path == "/access":
                if method == "POST":
                    return self._post_access()
                return self._access_page()
            if path == "/access/logout" and method == "POST":
                if not self._same_origin():
                    return self._send(403, b"origin refused")
                gw.sessions.drop(sid)
                return self._redirect("/access", {"Set-Cookie": self._cookie("", max_age=0)})

            if path == ISSUE_PATH:
                if method != "POST":
                    return self._send(405, b"method not allowed")
                result = issue_signed(gw.project_root, self._body, self._headers(), env=gw.env)
                code = (result.get("body") or {}).get("error") or "issued"
                gw.audit.write("info" if result["status"] == 201 else "warn",
                               f"key issuance: {result['status']} {code}")
                return self._write_result(result)

            if path == "/auth/google" and method == "GET" and query.get("code"):
                return self._google_callback(query, sid, sess)

            if path in API_ROUTES:
                if (path == "/auth/google" and sess is None and method == "GET"
                        and not gw.oauth_starts.allow(self._client())):
                    return self._json(429, {"error": "too_many_sign_in_starts"})
                headers = self._headers()
                if (not any(k.lower() == "authorization" for k in headers) and sess and sess.get("key")
                        and not self._cross_origin()):
                    headers["Authorization"] = f"Bearer {sess['key']}"
                ctx = gw.context(sess)
                result = gated_handle(method, path, headers, query, ctx, gw.project_root, gate=gw.gate)
                if sess is not None:  # keep per-browser login state, never shared across browsers
                    sess["expected_state"] = ctx.expected_state
                    if path == "/auth/google" and query.get("mode") == "logout" and method == "POST":
                        sess["profile"] = {}
                elif path == "/auth/google" and ctx.expected_state:
                    sid, sess = gw.sessions.create()
                    sess["expected_state"] = ctx.expected_state
                    return self._write_result(result, {"Set-Cookie": self._cookie(sid)})
                return self._write_result(result)

            if method not in ("GET", "HEAD"):
                return self._send(405, b"method not allowed")
            if not self._has_access(sess, path):
                return self._redirect("/access")
            return self._static(path)

        def _serve(self):
            """One request, counted while it runs so a graceful stop can wait for it. Idle
            keep-alive connections are not counted: they hold no work."""
            gw.request_started()
            try:
                self._route()
            finally:
                if gw.draining.is_set():
                    self.close_connection = True
                gw.request_finished()

        def do_GET(self):
            self._serve()

        def do_HEAD(self):
            self._serve()

        def do_POST(self):
            self._serve()

        def do_OPTIONS(self):
            self._serve()

        def _not_allowed(self):
            self.close_connection = True  # the body, if any, is never read
            self._send(405, b"method not allowed", extra={"Allow": "GET, HEAD, POST, OPTIONS",
                                                          "Connection": "close"})

        do_PUT = do_DELETE = do_PATCH = _not_allowed

    return Handler


def default_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "LocalCodeAssistant" / "data"


# On Windows, SO_REUSEADDR (http.server's default) lets a second process bind and listen on a
# port another socket already listens on, and which one gets a new connection is undefined. A
# gateway left over from an earlier start could then keep 8421 alongside the new one and never
# answer, so /healthz hangs until the client gives up (seen on the HP: WinError 10053 in core.log,
# setup step 4 "gateway /healthz does not answer"). SO_EXCLUSIVEADDRUSE makes the second bind fail
# instead, as tests/localserver.py does for the test servers. Other platforms are unchanged.
EXCLUSIVE_BIND = os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE")


class GatewayServer(BoundedWorkersMixIn, HTTPServer):
    """The HTTP server with a fixed worker pool (F4): at most ``LCA_MAX_WORKERS`` handler threads.

    It never shares its port with another listener (see ``EXCLUSIVE_BIND``)."""

    # SO_REUSEADDR and SO_EXCLUSIVEADDRUSE cannot be set together on one socket.
    allow_reuse_address = not EXCLUSIVE_BIND

    def server_bind(self):
        if EXCLUSIVE_BIND:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def stop_drain_s(env) -> float:
    """``LCA_STOP_DRAIN_S`` clamped to 0..DRAIN_ON_STOP_MAX_S; unset or bad means DRAIN_ON_STOP_S."""
    try:
        value = float((env.get("LCA_STOP_DRAIN_S") or "").strip() or DRAIN_ON_STOP_S)
    except ValueError:
        return DRAIN_ON_STOP_S
    if not math.isfinite(value):
        return DRAIN_ON_STOP_S
    return max(0.0, min(value, DRAIN_ON_STOP_MAX_S))


class GracefulStop:
    """SIGTERM/SIGINT handler: drain, then stop ``serve_forever`` from another thread.

    The handler runs on the main thread, which is inside ``serve_forever``. ``server.shutdown()``
    waits for that loop to end, so calling it here would deadlock; it is called from a helper
    thread once in-flight requests finish or ``drain_s`` passes. The listener keeps accepting
    meanwhile so new callers get a quick 503 instead of a hung connection. A second signal ends
    the drain at once. ``main`` then closes the server and flushes the audit log."""

    def __init__(self, gw: Gateway, server, drain_s: float):
        self.gw = gw
        self.server = server
        self.drain_s = drain_s
        self.stop_now = threading.Event()
        self.started = False
        self.drained: bool | None = None   # True: all finished; False: deadline or second signal
        self.thread: threading.Thread | None = None

    def install(self) -> None:
        for name in ("SIGTERM", "SIGINT"):
            sig = getattr(signal, name, None)
            if sig is not None:
                signal.signal(sig, self)

    def __call__(self, signum=None, frame=None) -> None:
        # No locks and no blocking: this can interrupt any code on the main thread.
        if self.started:
            self.stop_now.set()
            return
        self.started = True
        self.gw.draining.set()
        self.thread = threading.Thread(target=self._drain, name="lca-graceful-stop", daemon=True)
        self.thread.start()

    def _drain(self) -> None:
        start = time.monotonic()
        print(f"app_server: stopping; draining {self.gw.inflight} request(s) for up to {self.drain_s:g} s",
              file=sys.stderr)
        self.drained = self.gw.wait_idle(self.drain_s, self.stop_now)
        took = time.monotonic() - start
        if self.drained:
            msg = f"graceful stop: drained in {took:.1f} s"
        else:
            msg = f"graceful stop: {self.gw.inflight} request(s) still running after {took:.1f} s; stopping anyway"
        print(f"app_server: {msg}", file=sys.stderr)
        try:
            self.gw.audit.write("info" if self.drained else "warn", msg)
        except Exception:  # noqa: BLE001 — the stop must go on
            pass
        self.server.shutdown()


def build_server(gw: Gateway, host: str = "127.0.0.1", port: int = DASHBOARD_PORT) -> GatewayServer:
    if not is_loopback_ip(host):
        raise ValueError(f"refusing to bind {host}: the gateway is loopback-only, publish it with the tunnel")
    gw.server = GatewayServer((host, port), make_handler(gw), max_workers=gw.max_workers)
    return gw.server


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="LCA dashboard gateway with Access Key barrier")
    p.add_argument("--project-dir", type=Path, default=Path(os.environ.get("LCA_PROJECT_DIR", REPO_ROOT)),
                   help="project folder: keys live in <dir>/data/lca.db (an old org.json there is imported once)")
    p.add_argument("--web-root", type=Path, default=REPO_ROOT / "local_dashboard" / "web")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=DASHBOARD_PORT)
    a = p.parse_args(argv)
    gw = Gateway(a.project_dir, a.web_root, default_data_dir() / "dashboard-audit.log")
    # Prepare the store before opening the port: a listening socket that is not served yet
    # queues connections with no answer (on the HP's HDD this took ~30 s; clients timed out).
    t0 = time.monotonic()
    try:
        org_store.init_storage(gw.project_root)  # migrate + one-time org.json import, logged by org_store
    except Exception as exc:  # noqa: BLE001 — still start: /healthz reports the store as unreadable
        print(f"app_server: key store not ready ({type(exc).__name__}); /healthz will say so", file=sys.stderr)
    try:
        if org_store.bootstrap_needed(gw.project_root):
            print("app_server: no users yet; create the CEO and a key in the console first", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 — an unreadable store is reported by /healthz
        print(f"app_server: cannot check for users ({type(exc).__name__})", file=sys.stderr)
    print(f"app_server: store ready in {time.monotonic() - t0:.1f} s", file=sys.stderr, flush=True)
    try:
        server = build_server(gw, a.host, a.port)
    except (ValueError, OSError) as exc:
        print(f"app_server: {exc}", file=sys.stderr)
        return 2
    GracefulStop(gw, server, stop_drain_s(gw.env)).install()
    print(f"app_server on http://{a.host}:{server.server_address[1]}  keys from {gw.project_root / 'data' / 'lca.db'}",
          file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        gw.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
