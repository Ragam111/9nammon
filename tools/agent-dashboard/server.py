#!/usr/bin/env python3
"""Agent Ops Dashboard: a local, operator-only view of what the agent and the checks are doing.

    python3 tools/agent-dashboard/server.py            # http://127.0.0.1:8430
    python3 tools/agent-dashboard/server.py --port 8431

Separate from the product: nothing in apps/ or deploy/ imports it, it is not in any image,
and it is never published through the tunnel. Standard library only.

Safety rules it enforces:
- Listens on 127.0.0.1 only. A non-loopback --host is refused, and requests whose Host
  header is not 127.0.0.1/localhost are refused (blocks DNS rebinding).
- Every POST needs the per-process token from /api/state and a same-origin Origin header,
  so another website open in your browser cannot trigger anything.
- It runs only the commands listed in CHECKS and ACTIONS below. Checks are read-only and
  run on click. Actions change state, so they go to a queue and run only after you approve.
- It never reads secret values: for deploy/core/.env it reports which keys are set, not
  what they are. All command output and log text pass through redact() before they are
  stored or shown.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import lan_send  # noqa: E402
from hq import HQ  # noqa: E402
ROOT = HERE.parent.parent
STATE = Path(os.environ.get("AGENT_DASH_STATE", HERE / "state"))
PLAN = HERE / "plan.json"
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/app.css": ("app.css", "text/css"), "/hq": ("hq.html", "text/html"),
          "/hq.js": ("hq.js", "text/javascript"), "/hq3d.js": ("hq3d.js", "text/javascript"),
          "/hq.css": ("hq.css", "text/css"),
          "/vendor/three.module.min.js": ("vendor/three.module.min.js", "text/javascript")}
DEFAULT_PORT = 8430
REPO = "Ragam111/9nammon"
PY = sys.executable

# Read-only checks: run on click.
CHECKS: dict[str, dict] = {
    "edge_hub": {"label": "Edge: hub (lcacode.com)", "cmd": [PY, "scripts/check_edge.py", "--only", "hub"]},
    "edge_core": {"label": "Edge: core (core.lcacode.com)", "cmd": [PY, "scripts/check_edge.py", "--only", "core"]},
    "edge_all": {"label": "Edge: everything", "cmd": [PY, "scripts/check_edge.py"]},
    "boundary": {"label": "Domain boundary", "cmd": [PY, "scripts/check_domain_boundary.py"]},
    "unit_fast": {"label": "Unit tests (deploy + edge)", "cmd": [
        PY, "-m", "unittest", "tests.test_check_edge", "tests.test_core_compose",
        "tests.test_cicd_workflows", "tests.test_domain_boundary", "tests.test_agent_dashboard",
        "tests.test_agent_hq"]},
    "unit_all": {"label": "Unit tests (all, ~3 min)", "cmd": [PY, "-m", "unittest", "discover", "-s", "tests"]},
    "pod_status": {"label": "Core pod status", "cmd": [
        "docker", "ps", "-a", "--filter", "name=lca-core", "--format", "{{.Names}}\t{{.Status}}\t{{.Image}}"]},
    "smoke_core": {"label": "Core image smoke test", "cmd": ["bash", "scripts/smoke_core_image.sh"]},
}

# State-changing actions: queued, run only after approval in the dashboard.
ACTIONS: dict[str, dict] = {
    "git_pull": {"label": "Pull main (fast-forward only)", "risk": "low",
                 "cmd": ["git", "pull", "--ff-only", "origin", "main"]},
    "build_hub": {"label": "Build hub zip into dist/", "risk": "low",
                  "cmd": ["bash", "scripts/build_public_hub.sh"]},
    "deploy_core": {"label": "Deploy core pod (deploy_core.sh)", "risk": "high", "flag": "allow_deploy_actions",
                    "cmd": ["bash", "scripts/deploy_core.sh", "--yes"]},
    "lan_sync": {"label": "LAN sync: send HQ status to the i5-7400 (data only)", "risk": "low",
                 "flag": "allow_lan_sync", "cmd": [PY, "tools/agent-dashboard/lan_send.py"]},
}

FLAGS = {
    "allow_deploy_actions": (False, "Allow high-risk actions (core deploy) to be queued"),
    "ci_polling": (True, "Fetch GitHub Actions status (public API, no token)"),
    "check_hub_on_start": (False, "Run the hub edge check when the dashboard starts"),
    "allow_lan_sync": (False, "Allow LAN sync to the i5-7400 receiver to be queued"),
    "hq_llm": (False, "Agent HQ: add a local-model note to status reports (one call at a time)"),
}

ENV_FILE = ROOT / "deploy" / "core" / ".env"
CMD_TIMEOUT_S = 900
MAX_POST_BODY = 10_000   # bytes of a POST body the dashboard reads
OUTPUT_LIMIT = 20000

_SECRET_PATTERNS = [
    (re.compile(r"lca_[fp]_[A-Za-z0-9_\-]{8,}"), "lca_*_[redacted]"),
    (re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}(?:\.[A-Za-z0-9_\-]+)?"), "[redacted-jwt]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[redacted-key]"),
    (re.compile(r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY)[A-Z0-9_]*)\s*[=:]\s*\S+"),
     r"\1=[redacted]"),
    (re.compile(r"(?i)(authorization:\s*(?:bearer|basic)\s+)\S+"), r"\1[redacted]"),
    (re.compile(r"(?i)(cf-access-client-secret:\s*)\S+"), r"\1[redacted]"),
    (re.compile(r"(?i)\b(postgres|mysql|mongodb|redis)://\S+"), r"\1://[redacted]"),
]
_LONG_TOKEN = re.compile(r"[A-Za-z0-9+/_\-]{48,}={0,2}")


def redact(text: str) -> str:
    """Remove anything that looks like a credential. Long hex (hashes) is kept."""
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return _LONG_TOKEN.sub(lambda m: m.group(0) if re.fullmatch(r"[0-9a-f]+", m.group(0)) else "[redacted]", text)


def now() -> float:
    return round(time.time(), 3)


class Store:
    """Small JSON/JSONL state under STATE (git-ignored). Thread-safe."""

    def __init__(self, base: Path):
        self.base = base
        self.lock = threading.Lock()
        base.mkdir(parents=True, exist_ok=True)

    def _path(self, name: str) -> Path:
        return self.base / name

    def append(self, name: str, record: dict) -> None:
        with self.lock, self._path(name).open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def tail(self, name: str, n: int) -> list[dict]:
        p = self._path(name)
        if not p.exists():
            return []
        with self.lock:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def load(self, name: str, default):
        p = self._path(name)
        with self.lock:
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return default

    def save(self, name: str, data) -> None:
        p = self._path(name)
        with self.lock:
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(p)


def log_activity(store: Store, actor: str, kind: str, message: str, **extra) -> dict:
    rec = {"ts": now(), "actor": redact(actor)[:40], "kind": redact(kind)[:40], "message": redact(message)[:500]}
    rec.update({k: redact(str(v))[:200] for k, v in extra.items()})
    store.append("activity.jsonl", rec)
    return rec


def run_cmd(cmd: list[str]) -> tuple[int, str, float]:
    started = time.time()
    try:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=CMD_TIMEOUT_S,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        code, out = p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError as exc:
        code, out = 127, f"not installed: {exc.filename}"
    except subprocess.TimeoutExpired:
        code, out = 124, f"timed out after {CMD_TIMEOUT_S}s"
    out = redact(out)
    if len(out) > OUTPUT_LIMIT:
        out = "...\n" + out[-OUTPUT_LIMIT:]
    return code, out, round(time.time() - started, 1)


def git_state() -> dict:
    def git(*args: str) -> str:
        try:
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=10,
                                  encoding="utf-8", errors="replace").stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""
    status = [line for line in git("status", "--porcelain").splitlines() if line]
    return {
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "head": git("log", "-1", "--format=%h %s"),
        "changes": [redact(s)[:200] for s in status[:30]],
        "changes_total": len(status),
        "log": [redact(s) for s in git("log", "-n", "10", "--format=%h|%cr|%s").splitlines()],
    }


def env_keys(path: Path = ENV_FILE) -> dict:
    """Which keys deploy/core/.env sets. Values are never returned."""
    if not path.exists():
        return {"exists": False, "keys": []}
    keys = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if re.fullmatch(r"[A-Z_][A-Z0-9_]*", name.strip()):
            keys.append({"name": name.strip(), "set": bool(value.strip().strip("'\""))})
    return {"exists": True, "keys": keys}


class Dashboard:
    def __init__(self, store: Store, port: int):
        self.store = store
        self.port = port
        self.token = secrets.token_urlsafe(24)
        self.running: dict[str, float] = {}
        self.run_lock = threading.Lock()
        self.ci_cache: dict = {"at": 0.0, "data": None}
        self.hq = HQ(store.base / "hq")

    # Agent HQ ----------------------------------------------------------------------------
    def hq_control(self, dept: str, op: str) -> dict:
        depts = list(hq_departments()) if dept == "all" else [dept]
        changed = {}
        for d in depts:
            if op == "start":
                changed[d] = self.hq.start(d, llm=self.flags()["hq_llm"]["value"])
            elif op == "stop":
                changed[d] = self.hq.stop(d)
            elif op == "toggle":
                changed[d] = self.hq.toggle(d)
            else:
                raise KeyError(op)
        log_activity(self.store, "operator", "hq", f"{op}: {dept}")
        return changed

    def hq_dispatch(self, dept: str, kind: str, note: str = "") -> dict:
        task = self.hq.dispatch(dept, kind, redact(note))
        log_activity(self.store, "operator", "hq", f"dispatch {kind} -> {dept}")
        return task

    def lan_preview(self) -> dict:
        try:
            return lan_send.send(self.store.base, dry_run=True)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

    # flags -------------------------------------------------------------------------------
    def flags(self) -> dict:
        saved = self.store.load("flags.json", {})
        return {k: {"value": bool(saved.get(k, d)), "label": label} for k, (d, label) in FLAGS.items()}

    def set_flag(self, name: str, value: bool) -> None:
        if name not in FLAGS:
            raise KeyError(name)
        saved = self.store.load("flags.json", {})
        saved[name] = bool(value)
        self.store.save("flags.json", saved)
        log_activity(self.store, "operator", "flag", f"{name} = {bool(value)}")

    # checks ------------------------------------------------------------------------------
    def start_check(self, check_id: str) -> bool:
        if check_id not in CHECKS:
            raise KeyError(check_id)
        with self.run_lock:
            if check_id in self.running:
                return False
            self.running[check_id] = now()
        threading.Thread(target=self._run_check, args=(check_id,), daemon=True).start()
        return True

    def _run_check(self, check_id: str) -> None:
        spec = CHECKS[check_id]
        log_activity(self.store, "dashboard", "check", f"started: {spec['label']}")
        try:
            code, out, secs = run_cmd(spec["cmd"])
            rec = {"id": check_id, "ts": now(), "ok": code == 0, "code": code, "seconds": secs, "output": out}
            self.store.append("checks.jsonl", rec)
            log_activity(self.store, "dashboard", "check",
                         f"{'PASS' if code == 0 else 'FAIL'}: {spec['label']} ({secs}s)")
        finally:
            with self.run_lock:
                self.running.pop(check_id, None)

    def latest_checks(self) -> dict:
        latest: dict[str, dict] = {}
        for rec in self.store.tail("checks.jsonl", 300):
            latest[rec.get("id", "")] = rec
        return {cid: {"label": spec["label"], "running": cid in self.running, "last": latest.get(cid)}
                for cid, spec in CHECKS.items()}

    # queue -------------------------------------------------------------------------------
    def queue(self) -> list[dict]:
        return self.store.load("queue.json", [])

    def enqueue(self, action: str, note: str = "", actor: str = "operator") -> dict:
        if action not in ACTIONS:
            raise KeyError(action)
        spec = ACTIONS[action]
        if spec.get("flag") and not self.flags()[spec["flag"]]["value"]:
            raise PermissionError(f"turn on '{spec['flag']}' first")
        item = {"id": uuid.uuid4().hex[:10], "action": action, "label": spec["label"], "risk": spec["risk"],
                "note": redact(note)[:300], "state": "pending", "queued_at": now(), "queued_by": actor}
        q = self.queue()
        q.append(item)
        self.store.save("queue.json", q[-50:])
        log_activity(self.store, actor, "queue", f"queued: {spec['label']} (waiting for approval)")
        return item

    def decide(self, item_id: str, approve: bool) -> dict:
        q = self.queue()
        item = next((i for i in q if i["id"] == item_id), None)
        if item is None:
            raise KeyError(item_id)
        if item["state"] != "pending":
            raise PermissionError(f"already {item['state']}")
        spec = ACTIONS[item["action"]]
        if approve and spec.get("flag") and not self.flags()[spec["flag"]]["value"]:
            raise PermissionError(f"turn on '{spec['flag']}' first")
        item["state"] = "running" if approve else "rejected"
        item["decided_at"] = now()
        self.store.save("queue.json", q)
        log_activity(self.store, "operator", "queue", f"{'approved' if approve else 'rejected'}: {item['label']}")
        if approve:
            threading.Thread(target=self._run_action, args=(item_id,), daemon=True).start()
        return item

    def _run_action(self, item_id: str) -> None:
        item = next(i for i in self.queue() if i["id"] == item_id)
        code, out, secs = run_cmd(ACTIONS[item["action"]]["cmd"])
        q = self.queue()
        for i in q:
            if i["id"] == item_id:
                i.update(state="done" if code == 0 else "failed", code=code, seconds=secs, output=out, finished_at=now())
        self.store.save("queue.json", q)
        log_activity(self.store, "dashboard", "action",
                     f"{'DONE' if code == 0 else 'FAILED'}: {item['label']} ({secs}s)")

    # CI ----------------------------------------------------------------------------------
    def ci(self) -> dict:
        if not self.flags()["ci_polling"]["value"]:
            return {"enabled": False}
        if time.time() - self.ci_cache["at"] < 60 and self.ci_cache["data"] is not None:
            return self.ci_cache["data"]
        url = f"https://api.github.com/repos/{REPO}/actions/runs?per_page=8"
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                       "User-Agent": "lca-agent-dashboard"})
            with urllib.request.urlopen(req, timeout=8) as r:
                runs = json.load(r).get("workflow_runs", [])
            data = {"enabled": True, "runs": [
                {"name": x.get("name"), "branch": x.get("head_branch"), "status": x.get("status"),
                 "conclusion": x.get("conclusion"), "sha": (x.get("head_sha") or "")[:7],
                 "url": x.get("html_url"), "updated": x.get("updated_at")} for x in runs]}
        except Exception as exc:  # offline, rate-limited: show it, do not crash
            data = {"enabled": True, "error": f"{type(exc).__name__}: {exc}"[:200], "runs": []}
        self.ci_cache = {"at": time.time(), "data": data}
        return data

    # snapshot ----------------------------------------------------------------------------
    def plan(self) -> dict:
        try:
            return json.loads(PLAN.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {"error": str(exc)}

    def state(self) -> dict:
        return {
            "token": self.token,
            "now": now(),
            "git": git_state(),
            "plan": self.plan(),
            "activity": list(reversed(self.store.tail("activity.jsonl", 80))),
            "checks": self.latest_checks(),
            "actions": {k: {"label": v["label"], "risk": v["risk"], "flag": v.get("flag")} for k, v in ACTIONS.items()},
            "queue": list(reversed(self.queue())),
            "flags": self.flags(),
            "config": {"env_file": "deploy/core/.env", **env_keys(),
                       "port": self.port, "state_dir": str(self.store.base.relative_to(ROOT))
                       if self.store.base.is_relative_to(ROOT) else str(self.store.base)},
        }


def hq_departments():
    from hq_roster import DEPARTMENTS
    return DEPARTMENTS


def make_handler(dash: Dashboard):
    allowed_hosts = {f"127.0.0.1:{dash.port}", f"localhost:{dash.port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}

    class Handler(BaseHTTPRequestHandler):
        server_version = "agent-dashboard"
        timeout = 10   # per socket read: a client that announces a body and never sends it can't hold a thread

        def log_message(self, fmt, *args):  # keep the terminal quiet
            pass

        def _send(self, status: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", f"{ctype}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                             "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False).encode())

        def _host_ok(self) -> bool:
            if self.headers.get("Host", "") not in allowed_hosts:
                self._json(421, {"error": "wrong Host header"})
                return False
            return True

        def do_GET(self):
            if not self._host_ok():
                return
            path = self.path.split("?", 1)[0]
            if path in STATIC:
                name, ctype = STATIC[path]
                return self._send(200, (HERE / name).read_bytes(), ctype)
            if path == "/api/state":
                return self._json(200, dash.state())
            if path == "/api/ci":
                return self._json(200, dash.ci())
            if path == "/api/hq":
                return self._json(200, dash.hq.snapshot())
            if path == "/api/hq/lan-preview":
                return self._json(200, dash.lan_preview())
            if path == "/api/hq/template":
                q = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
                try:
                    text = dash.hq.template(q.get("dept", [""])[0], q.get("name", [""])[0])
                except KeyError:
                    return self._json(404, {"error": "no such template"})
                return self._json(200, {"text": redact(text)})
            self._json(404, {"error": "not found"})

        def do_POST(self):
            # Read the body (at most MAX_POST_BODY) before any answer, refusals included: Windows
            # resets a socket closed with unread bytes, so the client would get
            # ConnectionAbortedError instead of the 421/403 (seen on the Windows CI job).
            try:
                announced = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                announced = -1
            raw = self.rfile.read(min(announced, MAX_POST_BODY)) if announced > 0 else b""
            if announced < 0 or announced > MAX_POST_BODY:
                self.close_connection = True
            if not self._host_ok():
                return
            if self.headers.get("Origin") not in allowed_origins:
                return self._json(403, {"error": "cross-site request refused"})
            if not secrets.compare_digest(self.headers.get("X-Dash-Token", ""), dash.token):
                return self._json(403, {"error": "missing or wrong dashboard token (reload the page)"})
            try:
                if announced < 0:
                    raise ValueError("bad Content-Length")
                body = json.loads(raw or b"{}")
            except (ValueError, json.JSONDecodeError):
                return self._json(400, {"error": "bad JSON"})
            parts = self.path.split("?", 1)[0].strip("/").split("/")
            try:
                if parts[:2] == ["api", "checks"] and len(parts) == 3:
                    started = dash.start_check(parts[2])
                    return self._json(202 if started else 409, {"started": started})
                if parts == ["api", "flags"]:
                    dash.set_flag(str(body.get("name")), bool(body.get("value")))
                    return self._json(200, dash.flags())
                if parts == ["api", "queue"]:
                    return self._json(201, dash.enqueue(str(body.get("action")), str(body.get("note", ""))))
                if parts[:2] == ["api", "queue"] and len(parts) == 4 and parts[3] in ("approve", "reject"):
                    return self._json(200, dash.decide(parts[2], parts[3] == "approve"))
                if parts == ["api", "hq", "lan-sync"]:
                    return self._json(201, dash.enqueue("lan_sync", str(body.get("note", "")), "agent-hq"))
                if parts[:2] == ["api", "hq"] and len(parts) == 4 and parts[3] in ("start", "stop", "toggle"):
                    return self._json(200, dash.hq_control(parts[2], parts[3]))
                if parts[:2] == ["api", "hq"] and len(parts) == 4 and parts[3] == "dispatch":
                    return self._json(201, dash.hq_dispatch(parts[2], str(body.get("kind")),
                                                            str(body.get("note", ""))))
            except KeyError as exc:
                return self._json(404, {"error": f"unknown: {exc.args[0]}"})
            except PermissionError as exc:
                return self._json(409, {"error": str(exc)})
            self._json(404, {"error": "not found"})

    return Handler


def serve(host: str, port: int, store_dir: Path = STATE) -> None:
    if not ipaddress.ip_address(host).is_loopback:
        raise SystemExit(f"refusing to listen on {host}: the dashboard is loopback-only (use 127.0.0.1)")
    dash = Dashboard(Store(store_dir), port)
    log_activity(dash.store, "dashboard", "start", f"listening on http://127.0.0.1:{port}")
    if dash.flags()["check_hub_on_start"]["value"]:
        dash.start_check("edge_hub")
    httpd = ThreadingHTTPServer((host, port), make_handler(dash))
    print(f"Agent Ops Dashboard: http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        dash.hq.stop_all()
        httpd.server_close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Agent Ops Dashboard (local only)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args(argv)
    serve(args.host, args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
