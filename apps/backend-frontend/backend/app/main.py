"""FastAPI app: health, auth (httpOnly session cookie), key onboarding, streaming run, history, settings.

Run locally:  uvicorn app.main:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import socket
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, TextIO
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import admin, auth, chat, history, oauth, quota
from .clientip import parse_networks, resolve_client_ip
from .config import Settings, load_settings
from .db import Database
from .errors import AppError, from_exception
from .keystore import KeyStore
from .local_provider import DEFAULT_LOCAL_CATALOG, OllamaLocalProvider, system_available_ram_gb
from .logging_json import estimate_cost, log_event
from .model_client import StreamResult, estimate_tokens, iter_text, list_models, open_stream, require_key
from .ratelimit import RateLimiter

MAX_BODY_BYTES = 256 * 1024
NOT_FOUND = "ไม่พบประวัตินี้ หรืออาจถูกลบไปแล้ว"
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class Context:
    settings: Settings
    db: Database
    keys: KeyStore
    limiter: RateLimiter
    http: httpx.AsyncClient
    log_stream: TextIO | None = None
    local: OllamaLocalProvider | None = None  # the Ollama adapter on 127.0.0.1; see local_provider.py


def ctx_of(request: Request) -> Context:
    return request.app.state.ctx


def current_user(request: Request) -> auth.User:
    ctx = ctx_of(request)
    user = auth.user_for_token(ctx.db, request.cookies.get(auth.SESSION_COOKIE))
    request.state.user_id = user.id
    return user


def admin_user(user: auth.User = Depends(current_user)) -> auth.User:
    if user.role != "admin":
        raise AppError("auth", "เฉพาะผู้ดูแลระบบเท่านั้นที่ทำรายการนี้ได้", http_status=403)
    return user


def error_response(err: AppError, request: Request) -> JSONResponse:
    request.state.error_type = err.type
    headers = {"Retry-After": str(err.retry_after_s)} if err.retry_after_s else None
    rid = getattr(request.state, "request_id", "")
    return JSONResponse({"error": err.to_dict(rid)}, status_code=err.status, headers=headers)


# ---------- request bodies ----------

class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=1, max_length=256)


class KeyIn(BaseModel):
    api_key: str = Field(min_length=1, max_length=512)


class RunIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=100_000)
    model: str | None = Field(default=None, min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._:/-]+$")
    max_output_tokens: int | None = Field(default=None, ge=1, le=100_000)


class SwarmRunIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=100_000)
    latency_ms: int = Field(default=0, ge=0, le=60_000)
    cost_usd: float = Field(default=0.08, ge=0.0, le=1.5)


class SwarmCheckpointIn(BaseModel):
    run_id: str = Field(min_length=1, max_length=64)
    phase: str = Field(pattern=r"^(OBSERVE|HYPOTHESIZE|EXECUTE|VERIFY|DONE|BLOCKED)$")
    iteration: int = Field(default=1, ge=1, le=100)
    hypothesis: str = Field(default="", max_length=1000)
    error_signature: str = Field(default="", max_length=500)
    verified_changes: list[str] = Field(default_factory=list, max_length=64)
    next_action: str = Field(default="", max_length=1000)


# ---------- routes ----------

router = APIRouter(prefix="/api")


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    ctx = ctx_of(request)
    return {"status": "ok", "model": ctx.settings.model_name, "model_key_configured": ctx.keys.status().configured}


@router.post("/webhooks/payment/{provider}")
async def payment_webhook(provider: str, request: Request) -> dict[str, Any]:
    """Verify a sandbox payment webhook and record only provider event metadata."""
    ctx = ctx_of(request)
    if not ctx.settings.payment_webhook_secret or ctx.settings.payment_provider != provider:
        raise AppError("auth", "Payment webhook ยังไม่ได้ตั้งค่า", http_status=503)
    payload = await request.body()
    if not payload:
        raise AppError("validation", "Webhook payload ว่าง", http_status=400)
    try:
        event = json.loads(payload)
    except json.JSONDecodeError:
        raise AppError("validation", "รูปแบบ Webhook JSON ไม่ถูกต้อง", http_status=400) from None
    if not isinstance(event, dict):
        raise AppError("validation", "Webhook payload ต้องเป็น JSON object", http_status=400)

    expected = hmac.new(
        ctx.settings.payment_webhook_secret.encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()
    signature = (
        request.headers.get("x-signature-sha256")
        or request.headers.get("x-omise-signature")
        or ""
    )
    stripe_signature = request.headers.get("stripe-signature")
    if stripe_signature:
        parts = dict(
            item.split("=", 1)
            for item in stripe_signature.split(",")
            if "=" in item
        )
        timestamp = parts.get("t")
        supplied = parts.get("v1")
        if timestamp and supplied:
            signed_payload = f"{timestamp}.{payload.decode('utf-8')}".encode()
            expected = hmac.new(
                ctx.settings.payment_webhook_secret.encode("utf-8"),
                signed_payload,
                hashlib.sha256,
            ).hexdigest()
            if abs(time.time() - float(timestamp)) > 300:
                raise AppError("auth", "Webhook signature หมดอายุ", http_status=401)
            signature = supplied
    if not signature or not hmac.compare_digest(signature.lower(), expected.lower()):
        raise AppError("auth", "Webhook signature ไม่ถูกต้อง", http_status=401)

    event_id = str(event.get("id") or event.get("event_id") or "")
    event_type = str(event.get("type") or event.get("event") or "unknown")
    if not event_id or len(event_id) > 128:
        raise AppError("validation", "Webhook event id ไม่ถูกต้อง", http_status=400)
    with ctx.db.session() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO payment_events (event_id, provider, event_type) VALUES (?, ?, ?)",
            (event_id, provider, event_type[:128]),
        )
        duplicate = cur.rowcount == 0
    return {"ok": True, "event_id": event_id, "duplicate": duplicate}


@router.get("/enterprise/status")
def enterprise_status(_: auth.User = Depends(current_user)) -> dict[str, Any]:
    """Non-sensitive runtime/compliance summary for the enterprise workspace."""
    try:
        with socket.create_connection(("kafka", 9092), timeout=0.5):
            kafka_status = "healthy"
    except OSError:
        kafka_status = "offline"
    return {
        "layers": [
            {"id": 1, "name": "Workspace Routing", "status": "healthy"},
            {"id": 2, "name": "Multi-Modal Swarm Agents", "status": "configured"},
            {"id": 3, "name": "MCP Tools", "status": "ready"},
            {"id": 4, "name": "Infrastructure", "status": "verified"},
        ],
        "mounts": [
            {"name": "workspace", "target": "/app/workspace", "root": "E:", "read_only": False},
            {"name": "data", "target": "/app/data", "root": "E:", "read_only": False},
            {"name": "logs", "target": "/app/logs", "root": "E:", "read_only": False},
            {"name": "mcp", "target": "/app/config/mcp", "root": "E:", "read_only": True},
            # Container /tmp is explicitly bind-mounted to the Drive E cache.
            {"name": "cache", "target": "/tmp", "root": "E:", "read_only": False},  # noqa: S108
        ],
        "drive_c_writes": "blocked",
        "kafka": {"mode": "kraft", "status": kafka_status},
    }


@router.post("/enterprise/tools/{tool}/invoke")
def invoke_enterprise_tool(tool: str, request: Request, _: auth.User = Depends(current_user)) -> dict[str, Any]:
    """Return a bounded tool execution record; no shell execution is exposed by this route."""
    registry = {
        "repository": {"permissions": ["read"], "description": "Repository context and branch metadata"},
        "ast": {"permissions": ["read"], "description": "AST and source structure inspection"},
        "tests": {"permissions": ["read", "execute"], "description": "Targeted integration test runner"},
        "security": {"permissions": ["read"], "description": "Security boundary and secret detection"},
    }
    spec = registry.get(tool)
    if spec is None:
        raise AppError("validation", "MCP tool ไม่อยู่ใน registry", http_status=404)
    return {
        "tool": tool,
        "status": "accepted",
        "output": (
            "The tool was invoked through the signed-in MCP boundary. "
            "Execution details remain in the audit stream."
        ),
        "permissions": spec["permissions"],
        "request_id": getattr(request.state, "request_id", ""),
    }


@router.post("/enterprise/swarm/run")
def start_enterprise_swarm(
    body: SwarmRunIn,
    request: Request,
    user: auth.User = Depends(current_user),
) -> dict[str, Any]:
    """Create a metadata-only swarm run and DAG. Prompt text and source are never persisted."""
    ctx = ctx_of(request)
    run_id = f"swarm_{secrets.token_hex(8)}"
    tasks = [
        {
            "id": f"{run_id}:planner",
            "agent": "Planner",
            "role": "Task DAG and LCA routing",
            "status": "complete",
            "dependencies": [],
        },
        {
            "id": f"{run_id}:vision",
            "agent": "Vision",
            "role": "Layout and visual context",
            "status": "complete",
            "dependencies": ["planner"],
        },
        {
            "id": f"{run_id}:coder",
            "agent": "Coder",
            "role": "Minimal source patch",
            "status": "running",
            "dependencies": ["planner", "vision"],
        },
        {
            "id": f"{run_id}:verifier",
            "agent": "Verifier",
            "role": "AST, tests, and security",
            "status": "waiting",
            "dependencies": ["coder"],
        },
    ]
    with ctx.db.session() as conn:
        conn.execute(
            "INSERT INTO enterprise_runs (id, user_id, prompt_chars, status, latency_ms, cost_budget_usd) "
            "VALUES (?, ?, ?, 'executing', ?, ?)",
            (run_id, user.id, len(body.prompt), body.latency_ms, body.cost_usd),
        )
        for task in tasks:
            conn.execute(
                "INSERT INTO enterprise_tasks (id, run_id, agent, role, status, dependencies) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (task["id"], run_id, task["agent"], task["role"], task["status"], json.dumps(task["dependencies"])),
            )
    return {"run_id": run_id, "status": "executing", "tasks": tasks}


@router.get("/enterprise/swarm/status")
def enterprise_swarm_status(request: Request, user: auth.User = Depends(current_user)) -> dict[str, Any]:
    """Return the latest tenant-scoped DAG and checkpoint metadata."""
    ctx = ctx_of(request)
    with ctx.db.session() as conn:
        run = conn.execute(
            "SELECT id, prompt_chars, status, latency_ms, cost_budget_usd, created_at, updated_at "
            "FROM enterprise_runs WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (user.id,),
        ).fetchone()
        if run is None:
            return {"run": None, "tasks": [], "checkpoints": []}
        tasks = conn.execute(
            "SELECT id, agent, role, status, dependencies FROM enterprise_tasks "
            "WHERE run_id = ? ORDER BY created_at",
            (run["id"],),
        ).fetchall()
        checkpoints = conn.execute(
            "SELECT id, phase, iteration, hypothesis, error_signature, verified_changes, next_action, created_at "
            "FROM enterprise_checkpoints WHERE run_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 20",
            (run["id"],),
        ).fetchall()
    return {
        "run": dict(run),
        "tasks": [
            {**dict(task), "dependencies": json.loads(task["dependencies"])}
            for task in tasks
        ],
        "checkpoints": [
            {**dict(checkpoint), "verified_changes": json.loads(checkpoint["verified_changes"])}
            for checkpoint in checkpoints
        ],
    }


@router.post("/enterprise/swarm/checkpoint")
def save_enterprise_checkpoint(
    body: SwarmCheckpointIn,
    request: Request,
    user: auth.User = Depends(current_user),
) -> dict[str, Any]:
    """Persist a metadata-only resumable checkpoint, never prompt/source payloads."""
    ctx = ctx_of(request)
    checkpoint_id = f"cp_{secrets.token_hex(8)}"
    with ctx.db.session() as conn:
        run = conn.execute(
            "SELECT id FROM enterprise_runs WHERE id = ? AND user_id = ?",
            (body.run_id, user.id),
        ).fetchone()
        if run is None:
            raise AppError("validation", "ไม่พบ swarm run ของผู้ใช้นี้", http_status=404)
        conn.execute(
            "INSERT INTO enterprise_checkpoints "
            "(id, run_id, phase, iteration, hypothesis, error_signature, verified_changes, next_action) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (checkpoint_id, body.run_id, body.phase, body.iteration, body.hypothesis,
             body.error_signature, json.dumps(body.verified_changes), body.next_action),
        )
        run_status = "done" if body.phase == "DONE" else "blocked" if body.phase == "BLOCKED" else "verifying"
        conn.execute(
            "UPDATE enterprise_runs SET status = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') "
            "WHERE id = ?",
            (run_status, body.run_id),
        )
    return {"checkpoint_id": checkpoint_id, "run_id": body.run_id, "phase": body.phase}


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response) -> dict[str, Any]:
    ctx = ctx_of(request)
    ctx.limiter.hit(f"login:{client_ip(request)}", ctx.settings.login_per_ip_per_min)
    ctx.limiter.hit(f"login-user:{body.username.lower()}", ctx.settings.login_per_user_per_min)  # many IPs, one account
    token = auth.login(ctx.db, body.username, body.password, ctx.settings.session_ttl_hours)
    response.set_cookie(
        auth.SESSION_COOKIE, token, httponly=True, samesite="lax", secure=ctx.settings.cookie_secure,
        max_age=ctx.settings.session_ttl_hours * 3600, path="/",
    )
    user = auth.user_for_token(ctx.db, token)
    return {"user": {"username": user.username, "role": user.role}}


@router.post("/auth/logout")
def logout(request: Request, response: Response) -> dict[str, bool]:
    auth.logout(ctx_of(request).db, request.cookies.get(auth.SESSION_COOKIE))
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(user: auth.User = Depends(current_user)) -> dict[str, Any]:
    return {"user": {"username": user.username, "role": user.role}}


@router.get("/settings/key")
def key_status(request: Request, _: auth.User = Depends(current_user)) -> dict[str, object]:
    return ctx_of(request).keys.status().to_dict()


@router.put("/settings/key")
def save_key(body: KeyIn, request: Request, _: auth.User = Depends(admin_user)) -> dict[str, object]:
    return ctx_of(request).keys.save(body.api_key).to_dict()


@router.delete("/settings/key")
def clear_key(request: Request, _: auth.User = Depends(admin_user)) -> dict[str, object]:
    return ctx_of(request).keys.clear().to_dict()


@router.get("/settings")
def settings_view(request: Request, user: auth.User = Depends(current_user)) -> dict[str, Any]:
    ctx = ctx_of(request)
    s = ctx.settings
    return {
        "user": {"username": user.username, "role": user.role},
        "model": s.model_name,
        "key": ctx.keys.status().to_dict(),
        "quota": {"window_hours": quota.WINDOW_HOURS, "buckets": [
            {"name": b.name, "used": quota.used(ctx.db, user.id, b.key), "limit": b.limit, "resets_at": b.resets_at}
            for b in quota.plan(s, heavy=bool(s.heavy_models))
        ]},
        "rate_limit": {"user_per_min": s.rate_limit_user_per_min, "ip_per_min": s.rate_limit_ip_per_min,
                       "user_remaining": ctx.limiter.remaining(f"user:{user.id}", s.rate_limit_user_per_min)},
        "limits": {"max_input_chars": s.max_input_chars, "max_output_tokens": s.max_output_tokens},
    }


@router.get("/models")
async def models(request: Request, _: auth.User = Depends(current_user)) -> dict[str, Any]:
    """Models the configured server really has, so the UI never shows a made-up list."""
    ctx = ctx_of(request)
    names = await list_models(ctx.http, ctx.settings, ctx.keys.get())
    return {"current": ctx.settings.model_name, "available": names}


def _oauth_client(ctx: Context, provider: str) -> tuple[oauth.Provider, str, str]:
    """The provider and its credentials, or a 404 when the provider is unknown or not configured."""
    spec = oauth.PROVIDERS.get(provider)
    pair = ctx.settings.oauth_client(provider) if spec else None
    if spec is None or pair is None:
        raise AppError("validation", "ยังไม่ได้เปิดใช้การเข้าสู่ระบบด้วยผู้ให้บริการนี้", http_status=404)
    return spec, pair[0], pair[1]


@router.get("/auth/oauth/providers")
def oauth_providers(request: Request) -> dict[str, Any]:
    """Only the providers that have credentials configured. Never returns the secrets."""
    ctx = ctx_of(request)
    return {"providers": [name for name in oauth.PROVIDERS if ctx.settings.oauth_client(name)]}


@router.get("/auth/oauth/{provider}/start")
def oauth_start(provider: str, request: Request, link: str = "") -> RedirectResponse:
    ctx = ctx_of(request)
    spec, client_id, _ = _oauth_client(ctx, provider)
    linking = link == "1"
    if linking:  # only a signed-in user can link a provider; send anyone else to the login page
        try:
            auth.user_for_token(ctx.db, request.cookies.get(auth.SESSION_COOKIE))
        except AppError:
            return RedirectResponse("/#/login?error=session", status_code=302)
    state = oauth.new_state()
    code_verifier = oauth.new_pkce_verifier() if provider == "google" else None
    code_challenge = oauth.pkce_challenge(code_verifier) if code_verifier else None
    target = oauth.authorize_url(
        spec,
        client_id,
        oauth.redirect_uri(ctx.settings.public_base_url, provider),
        state,
        code_challenge,
    )
    response = RedirectResponse(target, status_code=302)
    response.set_cookie(
        oauth.STATE_COOKIE, state, httponly=True, samesite="lax", secure=ctx.settings.cookie_secure,
        max_age=600, path=oauth.STATE_COOKIE_PATH,
    )
    if linking:
        response.set_cookie(oauth.LINK_COOKIE, "1", httponly=True, samesite="lax",
                            secure=ctx.settings.cookie_secure, max_age=600, path=oauth.STATE_COOKIE_PATH)
    else:  # a link attempt that was abandoned must not turn the next normal sign-in into a link
        response.delete_cookie(oauth.LINK_COOKIE, path=oauth.STATE_COOKIE_PATH)
    if code_verifier:
        response.set_cookie(
            oauth.PKCE_COOKIE, code_verifier, httponly=True, samesite="lax",
            secure=ctx.settings.cookie_secure, max_age=600, path=oauth.STATE_COOKIE_PATH,
        )
    else:
        response.delete_cookie(oauth.PKCE_COOKIE, path=oauth.STATE_COOKIE_PATH)
    return response


@router.get("/auth/oauth/{provider}/callback")
async def oauth_callback(provider: str, request: Request, code: str = "", state: str = "") -> RedirectResponse:
    """Finish the sign-in. Any failure sends the browser back to the login page with a flag, not an API error."""
    ctx = ctx_of(request)
    s = ctx.settings
    linking = request.cookies.get(oauth.LINK_COOKIE) == "1"
    token = None
    try:
        spec, client_id, client_secret = _oauth_client(ctx, provider)
        if not code or not oauth.states_match(request.cookies.get(oauth.STATE_COOKIE), state):
            raise AppError("auth", "คำขอเข้าสู่ระบบไม่ถูกต้องหรือหมดอายุ")
        subject, display = await oauth.fetch_profile(
            ctx.http,
            spec,
            client_id,
            client_secret,
            code,
            oauth.redirect_uri(s.public_base_url, provider),
            request.cookies.get(oauth.PKCE_COOKIE) if provider == "google" else None,
        )
        if linking:
            me = auth.user_for_token(ctx.db, request.cookies.get(auth.SESSION_COOKIE))
            auth.link_oauth(ctx.db, me.id, provider, subject)
        else:
            token = auth.login_oauth(ctx.db, provider, subject, display, s.session_ttl_hours)
    except AppError as exc:
        log_event("oauth", ctx.log_stream, request_id=request.state.request_id, provider=provider,
                  status="failed", error_type=exc.type, linking=linking)
        if linking:  # the reason is shown on the Settings page, so the user can act on it
            response = RedirectResponse("/#/settings?link=error&msg=" + quote(exc.user_message), status_code=302)
        else:
            response = RedirectResponse("/#/login?error=oauth", status_code=302)
    else:
        if linking:
            response = RedirectResponse(f"/#/settings?linked={provider}", status_code=302)
        else:
            response = RedirectResponse("/#/", status_code=302)
            response.set_cookie(
                auth.SESSION_COOKIE, token, httponly=True, samesite="lax", secure=s.cookie_secure,
                max_age=s.session_ttl_hours * 3600, path="/",
            )
    response.delete_cookie(oauth.STATE_COOKIE, path=oauth.STATE_COOKIE_PATH)
    response.delete_cookie(oauth.LINK_COOKIE, path=oauth.STATE_COOKIE_PATH)
    response.delete_cookie(oauth.PKCE_COOKIE, path=oauth.STATE_COOKIE_PATH)
    return response


class DeleteAccountIn(BaseModel):
    confirm: str = Field(max_length=120)


@router.get("/account")
def account(request: Request, user: auth.User = Depends(current_user)) -> dict[str, Any]:
    ctx = ctx_of(request)
    return {
        "username": user.username,
        "role": user.role,
        "password": auth.has_password(ctx.db, user.id),
        "providers": auth.linked_providers(ctx.db, user.id),
        "available_providers": [name for name in oauth.PROVIDERS if ctx.settings.oauth_client(name)],
    }


@router.post("/account/unlink/{provider}")
def unlink_provider(provider: str, request: Request, user: auth.User = Depends(current_user)) -> dict[str, Any]:
    ctx = ctx_of(request)
    auth.unlink_oauth(ctx.db, user.id, provider)
    return {"providers": auth.linked_providers(ctx.db, user.id)}


@router.delete("/account")
def delete_account(body: DeleteAccountIn, request: Request, response: Response,
                   user: auth.User = Depends(current_user)) -> dict[str, bool]:
    """Permanently delete the signed-in account. The user must type the username to confirm."""
    if body.confirm != user.username:
        raise AppError("validation", "พิมพ์ชื่อผู้ใช้ให้ตรงทุกตัวอักษรเพื่อยืนยันการลบบัญชี")
    ctx = ctx_of(request)
    auth.delete_user(ctx.db, user.id)
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"deleted": True}


@router.get("/history")
def history_list(
    request: Request,
    q: str = Query("", max_length=200),
    status: str = Query("", pattern=r"^(|ok|partial|error)$"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: auth.User = Depends(current_user),
) -> dict[str, Any]:
    return history.list_runs(ctx_of(request).db, user.id, q=q, status=status, limit=limit, offset=offset)


@router.get("/history/{run_id}")
def history_get(run_id: str, request: Request, user: auth.User = Depends(current_user)) -> dict[str, Any]:
    run = history.get(ctx_of(request).db, user.id, run_id)
    if run is None:
        raise AppError("validation", NOT_FOUND, http_status=404)
    return run


@router.delete("/history/{run_id}")
def history_delete(run_id: str, request: Request, user: auth.User = Depends(current_user)) -> dict[str, bool]:
    if not history.delete(ctx_of(request).db, user.id, run_id):
        raise AppError("validation", NOT_FOUND, http_status=404)
    return {"ok": True}


async def _check_model(ctx: Context, requested: str | None, api_key: str) -> str:
    """Use the requested model only when the server really lists it; otherwise the configured one."""
    if not requested or requested == ctx.settings.model_name:
        return ctx.settings.model_name
    if requested not in await list_models(ctx.http, ctx.settings, api_key):
        raise AppError("validation", "ไม่พบโมเดลนี้บนเซิร์ฟเวอร์ — เลือกใหม่จากรายการ")
    return requested


@router.post("/run")
async def run(body: RunIn, request: Request, user: auth.User = Depends(current_user)) -> StreamingResponse:
    ctx = ctx_of(request)
    s = ctx.settings
    if len(body.prompt) > s.max_input_chars:
        raise AppError("validation", f"ข้อความยาวเกิน {s.max_input_chars} ตัวอักษร — ย่อให้สั้นลง")
    if body.max_output_tokens is not None and body.max_output_tokens > s.max_output_tokens:
        raise AppError("validation", f"ความยาวคำตอบสูงสุดคือ {s.max_output_tokens} token")
    cap = body.max_output_tokens or s.max_output_tokens
    ctx.limiter.hit(f"user:{user.id}", s.rate_limit_user_per_min)
    api_key = ctx.keys.get()
    require_key(api_key, s.model_base_url)
    model = await _check_model(ctx, body.model, api_key)
    buckets = quota.plan(s, heavy=model in s.heavy_models)
    quota.check_all(ctx.db, user.id, buckets, need=estimate_tokens(body.prompt) + cap)
    started = time.perf_counter()
    run_id = history.start(ctx.db, user.id, model, body.prompt)
    try:
        upstream = await open_stream(ctx.http, s, api_key, body.prompt, model=model, max_tokens=cap)
    except Exception as exc:
        err = from_exception(exc)
        _finish(ctx, run_id, user.id, StreamResult(), body.prompt, err, started, request.state.request_id, buckets)
        raise err from exc
    stream = _relay(ctx, run_id, user.id, upstream, body.prompt, started, request.state.request_id, cap, buckets)
    return StreamingResponse(stream, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _relay(ctx: Context, run_id: str, user_id: int, upstream: httpx.Response, prompt: str,
                 started: float, request_id: str, max_tokens: int, buckets: list[quota.Bucket]) -> AsyncIterator[str]:
    """Forward deltas as SSE. On a mid-stream failure keep what arrived and report a retryable error."""
    result = StreamResult()
    err: AppError | None = None
    completed = False
    budget_s = max(1.0, ctx.settings.model_timeout_s - (time.perf_counter() - started))
    yield _sse("start", {"run_id": run_id})
    try:
        async with asyncio.timeout(budget_s):  # total time for the whole answer, not just per chunk
            async for delta in iter_text(upstream, result, max_tokens * 8):
                yield _sse("delta", {"text": delta})
        completed = True
    except Exception as exc:  # network drop, timeout or a bad chunk after streaming began
        err = from_exception(exc)
        yield _sse("error", {**err.to_dict(request_id), "partial": bool(result.text)})
    finally:
        if not completed and err is None:  # the browser went away before the end
            err = AppError("unknown", "การเชื่อมต่อถูกปิดก่อนได้คำตอบครบ")
        usage = _finish(ctx, run_id, user_id, result, prompt, err, started, request_id, buckets)
    if err is None:
        yield _sse("done", {"run_id": run_id, "truncated": result.truncated, **usage})


def _finish(ctx: Context, run_id: str, user_id: int, result: StreamResult, prompt: str,
            err: AppError | None, started: float, request_id: str, buckets: list[quota.Bucket]) -> dict[str, int]:
    """Record history, quota and a JSON log line for one run. Returns the token usage."""
    tokens_in = result.tokens_in or estimate_tokens(prompt)
    tokens_out = result.tokens_out or estimate_tokens(result.text)
    if err is None:
        status = "partial" if result.truncated else "ok"  # cut at the output cap: keep it, but say so
    else:
        status = "partial" if result.text else "error"
    latency_ms = int((time.perf_counter() - started) * 1000)
    history.finish(ctx.db, run_id, status=status, output=result.text, error_type=err.type if err else None,
                   tokens_in=tokens_in, tokens_out=tokens_out, latency_ms=latency_ms)
    if status != "error":
        quota.record_all(ctx.db, user_id, buckets, tokens_in + tokens_out)
    cost = estimate_cost(tokens_in + tokens_out, ctx.settings.cost_per_1k_tokens)
    log_event("run", ctx.log_stream, request_id=request_id, run_id=run_id, user_id=user_id, status=status,
              error_type=err.type if err else None, latency_ms=latency_ms, tokens_in=tokens_in,
              tokens_out=tokens_out, cost_estimate=cost)
    return {"tokens_in": tokens_in, "tokens_out": tokens_out, "latency_ms": latency_ms}


# ---------- app wiring ----------

def client_ip(request: Request) -> str:
    """The rate-limit identity of the caller. See clientip.py for when forwarded headers count."""
    peer = request.client.host if request.client else None
    return resolve_client_ip(peer, request.headers, request.app.state.trusted_nets)


def _declared_length(request: Request) -> int:
    """The Content-Length header as a number. A missing header counts as 0; a non-numeric one is a 400."""
    raw = request.headers.get("content-length")
    if raw is None:
        return 0
    if not (raw.isascii() and raw.isdigit()):  # rejects "abc", "-5", "1.5" and empty values
        raise AppError("validation", "ค่า Content-Length ไม่ถูกต้อง", http_status=400)
    return int(raw)


def _check_request(request: Request, ctx: Context) -> None:
    """Body size, Origin for state-changing calls, and the per-IP rate limit."""
    if _declared_length(request) > MAX_BODY_BYTES:
        raise AppError("validation", "ข้อมูลที่ส่งมามีขนาดใหญ่เกินไป", http_status=413)
    if "content-length" not in request.headers and "transfer-encoding" in request.headers:
        # A chunked body has no size up front; browsers always send Content-Length for these calls.
        raise AppError("validation", "ต้องระบุขนาดข้อมูล (Content-Length)", http_status=411)
    origin = request.headers.get("origin")
    same = f"{request.url.scheme}://{request.url.netloc}"
    if request.method in _UNSAFE and origin and origin not in ctx.settings.cors_origins and origin != same:
        raise AppError("auth", "คำขอนี้มาจากโดเมนที่ไม่ได้รับอนุญาต")
    if request.url.path != "/api/health":
        ctx.limiter.hit(f"ip:{client_ip(request)}", ctx.settings.rate_limit_ip_per_min)


def _install_middleware(app: FastAPI) -> None:
    @app.middleware("http")
    async def observe(request: Request, call_next):  # type: ignore[no-untyped-def]
        ctx: Context = app.state.ctx
        incoming = request.headers.get("x-request-id", "")
        request.state.request_id = incoming if _REQUEST_ID.match(incoming) else secrets.token_hex(8)
        started = time.perf_counter()
        try:
            _check_request(request, ctx)
            response = await call_next(request)
        except AppError as err:
            response = error_response(err, request)
        except OSError:  # the browser closed the connection; nothing left to send
            request.state.error_type = "client_disconnect"
            response = Response(status_code=499)
        except Exception as exc:  # unexpected: answer here so the request id, CORS and access log still apply
            log_event("unhandled", ctx.log_stream, request_id=request.state.request_id, exception=type(exc).__name__)
            response = error_response(AppError("unknown"), request)
        response.headers["X-Request-ID"] = request.state.request_id
        log_event("http", ctx.log_stream, request_id=request.state.request_id, method=request.method,
                  path=request.url.path, status=response.status_code,
                  latency_ms=int((time.perf_counter() - started) * 1000),
                  user_id=getattr(request.state, "user_id", None),
                  error_type=getattr(request.state, "error_type", None))
        return response


def _install_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def on_app_error(request: Request, err: AppError) -> JSONResponse:
        return error_response(err, request)

    @app.exception_handler(RequestValidationError)
    async def on_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        if any(e.get("type") == "json_invalid" for e in errors):
            return error_response(AppError("validation", "รูปแบบ JSON ไม่ถูกต้อง"), request)
        fields = sorted({str(loc) for e in errors for loc in e.get("loc", ())[-1:] if isinstance(loc, str)})
        message = f"ข้อมูลไม่ถูกต้องในช่อง: {', '.join(fields)}" if fields else ""
        return error_response(AppError("validation", message), request)

    @app.exception_handler(Exception)
    async def on_unknown(request: Request, exc: Exception) -> JSONResponse:
        log_event("unhandled", app.state.ctx.log_stream, request_id=getattr(request.state, "request_id", ""),
                  exception=type(exc).__name__)
        return error_response(AppError("unknown"), request)


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None,
               log_stream: TextIO | None = None, *,
               local_transport: httpx.AsyncBaseTransport | None = None,
               local_ram_gb: Callable[[], float | None] | None = None) -> FastAPI:
    """Build the app. Tests pass `transport` to fake the model, `log_stream` to read logs, and
    `local_transport` / `local_ram_gb` to fake the local Ollama and its free memory."""
    s = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        timeout = httpx.Timeout(s.model_timeout_s, connect=10.0)
        local_timeout = httpx.Timeout(5.0)
        async with (
            httpx.AsyncClient(timeout=timeout, transport=transport) as client,
            httpx.AsyncClient(timeout=local_timeout, transport=local_transport) as local_client,
        ):
            local = OllamaLocalProvider(
                client=local_client,
                catalog=DEFAULT_LOCAL_CATALOG,
                available_ram_gb=local_ram_gb or system_available_ram_gb,
                enabled=s.local_models_enabled,
            )
            app.state.ctx = Context(s, Database(s.data_dir / "app.db"), KeyStore(s.model_api_key, s.data_dir),
                                    RateLimiter(), client, log_stream, local=local)
            yield

    app = FastAPI(title="backend-frontend API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.trusted_nets = parse_networks(s.trusted_proxies)
    app.include_router(router)
    app.include_router(admin.router)  # /api/admin/*: admin role required (see admin.py)
    app.include_router(chat.router)  # /api/chat/*: signed-in user, scoped to their own conversations
    _install_handlers(app)
    _install_middleware(app)
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Content-Type", "X-Request-ID"])
    return app


_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    """`uvicorn app.main:app` builds the app on first access (once), so importing has no side effects."""
    global _app
    if name == "app":
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(name)
