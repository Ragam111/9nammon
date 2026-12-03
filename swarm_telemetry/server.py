"""Loopback HTTP API for the telemetry ledger (stdlib ThreadingHTTPServer).

POST /api/logs            record one agent event (JSON)
GET  /api/logs?limit=N    newest events first
GET  /api/summary?since=&cycle=
GET  /api/governance?since=&cycle=[&record=1]   summary + budget findings with directives;
                          record=1 (needs cycle) keeps the verdict for the next run
GET  /api/constraints?max_age=SECONDS   directives from the latest kept verdict
GET  /api/hw              live CPU/RAM snapshot (app.hw_meter when available)
GET  /healthz

If SWARM_TELEMETRY_TOKEN is set, every route but /healthz needs
``Authorization: Bearer <token>``.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from swarm_telemetry.governance import Budget, evaluate
from swarm_telemetry.store import EventError, TelemetryStore

MAX_BODY = 16 * 1024
ROOT = Path(__file__).resolve().parent.parent


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _hw() -> dict:
    try:
        from app.hw_meter import snapshot
        return snapshot(ROOT, interval=0.1)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"hardware snapshot unavailable: {type(exc).__name__}"}


def make_handler(store: TelemetryStore, budget: Budget, token: str | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "swarm-telemetry"

        def log_message(self, *args):  # quiet: the ledger is the log
            pass

        def _send(self, status: int, body: dict):
            data = json.dumps(body, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self) -> bool:
            if not token:
                return True
            given = self.headers.get("Authorization", "")
            return hmac.compare_digest(given.encode(), f"Bearer {token}".encode())

        def _query(self) -> tuple[str, dict]:
            parts = urlsplit(self.path)
            return parts.path, {k: v[-1] for k, v in parse_qs(parts.query).items()}

        def _window(self, q: dict) -> tuple[float, str | None]:
            try:
                since = float(q.get("since", 0))
            except ValueError:
                since = 0.0
            return since, (q.get("cycle") or None)

        def do_GET(self):
            path, q = self._query()
            if path == "/healthz":
                return self._send(200, {"ok": True})
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            if path == "/api/logs":
                try:
                    limit = int(q.get("limit", 100))
                except ValueError:
                    limit = 100
                return self._send(200, {"events": store.recent(limit)})
            if path == "/api/summary":
                return self._send(200, store.summary(*self._window(q)))
            if path == "/api/governance":
                since, cycle = self._window(q)
                summary = store.summary(since, cycle)
                findings = evaluate(summary, budget)
                if q.get("record") == "1" and cycle:
                    try:
                        store.save_report(cycle, findings)
                    except EventError as exc:
                        return self._send(400, {"error": str(exc)})
                return self._send(200, {"budget": budget.as_dict(), "summary": summary,
                                        "findings": findings})
            if path == "/api/constraints":
                try:
                    max_age = min(max(float(q.get("max_age", 86_400)), 0.0), 30 * 86_400)
                except ValueError:
                    max_age = 86_400.0
                return self._send(200, store.carried_constraints(max_age))
            if path == "/api/hw":
                return self._send(200, _hw())
            return self._send(404, {"error": "not_found"})

        def do_POST(self):
            path, _ = self._query()
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            if path != "/api/logs":
                return self._send(404, {"error": "not_found"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if not 0 < length <= MAX_BODY:
                return self._send(413 if length > MAX_BODY else 400, {"error": "bad_length"})
            try:
                event = json.loads(self.rfile.read(length))
                row = store.record(event)
            except json.JSONDecodeError:
                return self._send(400, {"error": "bad_json"})
            except EventError as exc:
                return self._send(400, {"error": str(exc)})
            return self._send(201, {"id": row["id"], "usd": row["usd"]})

    return Handler


def build_server(host: str, port: int, store: TelemetryStore, budget: Budget = Budget(),
                 token: str | None = None) -> ThreadingHTTPServer:
    if not is_loopback(host):
        raise ValueError(f"refusing to bind {host}: swarm telemetry is loopback-only")
    token = token if token is not None else (os.environ.get("SWARM_TELEMETRY_TOKEN") or None)
    return ThreadingHTTPServer((host, port), make_handler(store, budget, token))
