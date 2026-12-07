#!/usr/bin/env python3
"""One Agent HQ department: a separate process that opens only its own SQLite database.

Started and stopped by the dashboard (hq.py), not by hand:

    python3 tools/agent-dashboard/hq_worker.py --dept infra --dir tools/agent-dashboard/state/hq

What it does, and nothing more:
- reads task files the dashboard drops into <dir>/<dept>/inbox/ (fixed kinds, see hq_roster.TASK_KINDS),
- records them in <dir>/<dept>/<dept>.db,
- hands each task to one of its role agents, which writes a template or report file under
  <dir>/templates/<dept>/ (the Data Center Unit also writes <dir>/dcu/outbox/latest.json),
- writes <dir>/<dept>/status.json for the dashboard to show.

It never runs a command, never opens the network (except the optional local Ollama call, one
at a time across all departments, loopback only), and never reads a secret value.
"""

from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import os
import shutil
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
from hq_roster import ALLOWED_MODELS, DEPARTMENTS, LAN_ENV_NAMES, TASK_KINDS, agents_of  # noqa: E402

TICK_S = 1.0
WORK_S = 2.0          # how long an agent "works" on a task, so the animation is visible
MAX_TASK_BYTES = 4000
PAYLOAD_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL CHECK (state IN ('queued','working','done','failed')),
  agent TEXT, output TEXT, error TEXT,
  created REAL NOT NULL, started REAL, finished REAL);
CREATE INDEX IF NOT EXISTS idx_tasks_state ON tasks(state, created);
"""


def now() -> float:
    return round(time.time(), 3)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# system metrics (best effort, never fails) ----------------------------------------------
def rss_kb() -> int | None:
    with contextlib.suppress(OSError, ValueError):
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    return None


def system_metrics() -> dict:
    out: dict = {"cpu_count": os.cpu_count()}
    with contextlib.suppress(OSError, AttributeError):
        out["load"] = [round(x, 2) for x in os.getloadavg()]
    with contextlib.suppress(OSError, ValueError):
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                mem[key] = int(rest.split()[0])
        if mem:
            out["mem_total_mb"] = mem.get("MemTotal", 0) // 1024
            out["mem_available_mb"] = mem.get("MemAvailable", 0) // 1024
    with contextlib.suppress(OSError):
        du = shutil.disk_usage(ROOT)
        out["disk_free_gb"] = round(du.free / 2**30, 1)
        out["disk_total_gb"] = round(du.total / 2**30, 1)
    return out


# optional local model note (serialised across departments) -------------------------------
@contextlib.contextmanager
def llm_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as f:
        try:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)
        except ImportError:  # Windows
            import msvcrt
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    time.sleep(0.5)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def llm_note(base: Path, prompt: str) -> str:
    url = os.environ.get("HQ_OLLAMA_URL", "http://127.0.0.1:11434")
    model = os.environ.get("HQ_MODEL", ALLOWED_MODELS[0])
    host = urllib.parse.urlparse(url).hostname or ""
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        return "(model note skipped: HQ_OLLAMA_URL must be a loopback address)"
    if model not in ALLOWED_MODELS:
        return f"(model note skipped: {model} is not allowed on this host)"
    body = json.dumps({"model": model, "prompt": prompt[:1500], "stream": False,
                       "options": {"num_predict": 120, "num_ctx": 1024}}).encode()
    with llm_lock(base / "llm.lock"):
        try:
            req = urllib.request.Request(url.rstrip("/") + "/api/generate", body,
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return str(json.load(r).get("response", "")).strip()[:1200]
        except Exception as exc:  # offline model: say so, do not fail the task
            return f"(model note unavailable: {type(exc).__name__})"


# the work each kind produces -----------------------------------------------------------
DEPT_ENV = {
    "infra": ["OLLAMA_MEM_LIMIT", "LCA_UID"],
    "dev": ["LCA_DEFAULT_MODEL", "LCA_FALLBACK_MODEL"],
    "ops": ["LCA_ALERT_EMAIL"],
    "dcu": [],
}


def env_template(dept: str) -> str:
    names = LAN_ENV_NAMES + DEPT_ENV.get(dept, [])
    lines = [
        f"# {DEPARTMENTS[dept]['name']} - .env template (variable NAMES only, no values).",
        "# Deploy:",
        "#   1. Copy this file to the target machine as .env (never commit it).",
        "#   2. Fill each value there, by hand. Do not paste values into chat or logs.",
        "#   3. Restrict it: chmod 600 .env  (Windows: icacls .env /inheritance:r /grant:r \"%USERNAME%:F\")",
        "",
    ]
    return "\n".join(lines + [f"{n}=" for n in names]) + "\n"


def json_config(dept: str) -> str:
    cfg = {
        "version": 1,
        "department": dept,
        "name": DEPARTMENTS[dept]["name"],
        "agents": [{"id": a["id"], "role": a["role"]} for a in agents_of(dept)],
        "lan": {"receiver_url_env": "LCA_LAN_RECEIVER_URL", "hmac_key_env": "LCA_LAN_HMAC_KEY",
                "node_id_env": "LCA_LAN_NODE_ID", "max_payload_bytes": 65536, "max_clock_skew_s": 300},
        "model": {"allowed": list(ALLOWED_MODELS), "serialised": True},
        "deploy": "Copy next to receiver.ps1 on the i5-7400 as lca-lan.json. Values for the *_env names "
                  "come from environment variables on that machine.",
    }
    return json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"


def receiver_ps1() -> str:
    src = ROOT / "deploy" / "lan" / "receiver.ps1"
    return src.read_text(encoding="utf-8")


def status_report(base: Path, dept: str, counts: dict, llm: bool) -> str:
    m = system_metrics()
    lines = [f"# {DEPARTMENTS[dept]['name']} status", "",
             f"- generated: {time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"- tasks: {counts}",
             f"- system: {json.dumps(m)}", ""]
    if llm:
        note = llm_note(base, f"In two short sentences, summarise this status for an operator: {counts} {m}")
        lines += ["## Model note", "", note, ""]
    return "\n".join(lines)


def lan_payload(base: Path) -> dict:
    depts = {}
    for d in DEPARTMENTS:
        st = read_json(base / d / "status.json", {})
        depts[d] = {"alive": bool(st) and now() - st.get("alive_at", 0) < 10,
                    "paused": bool(st.get("paused")), "queued": st.get("counts", {}).get("queued", 0),
                    "done": st.get("counts", {}).get("done", 0), "failed": st.get("counts", {}).get("failed", 0)}
    return {"v": PAYLOAD_VERSION, "kind": "status", "ts": int(time.time()),
            "system": system_metrics(), "departments": depts}


class Worker:
    def __init__(self, dept: str, base: Path, llm: bool = False):
        if dept not in DEPARTMENTS:
            raise SystemExit(f"unknown department: {dept}")
        self.dept, self.base, self.llm = dept, base, llm
        self.dir = base / dept
        self.inbox = self.dir / "inbox"
        self.out = base / "templates" / dept
        for p in (self.inbox, self.out):
            p.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.dir / f"{dept}.db")
        self.db.executescript(SCHEMA)
        self.db.execute("UPDATE tasks SET state='queued', agent=NULL WHERE state='working'")
        self.db.commit()
        self.agents = {a["id"]: {"state": "idle", "task": None} for a in agents_of(dept)}
        self.started = now()

    # inbox -> db
    def ingest(self) -> None:
        for f in sorted(self.inbox.glob("*.json")):
            try:
                if f.stat().st_size > MAX_TASK_BYTES:
                    raise ValueError("too large")
                t = json.loads(f.read_text(encoding="utf-8"))
                kind, tid = str(t["kind"]), str(t["id"])[:32]
                if kind not in TASK_KINDS or self.dept not in TASK_KINDS[kind]["depts"]:
                    raise ValueError(f"kind {kind} not accepted here")
                self.db.execute("INSERT OR IGNORE INTO tasks(id, kind, note, state, created) VALUES (?,?,?,?,?)",
                                (tid, kind, str(t.get("note", ""))[:300], "queued", now()))
            except (OSError, ValueError, KeyError, TypeError):
                pass  # malformed or not ours: dropped, never executed
            finally:
                with contextlib.suppress(OSError):
                    f.unlink()
        self.db.commit()

    def counts(self) -> dict:
        rows = dict(self.db.execute("SELECT state, COUNT(*) FROM tasks GROUP BY state").fetchall())
        return {s: rows.get(s, 0) for s in ("queued", "working", "done", "failed")}

    def pick_agent(self) -> str:
        done = dict(self.db.execute("SELECT agent, COUNT(*) FROM tasks WHERE agent IS NOT NULL GROUP BY agent"))
        return min(self.agents, key=lambda a: (done.get(a, 0), a))

    def produce(self, kind: str, tid: str) -> str:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if kind == "lan_payload":
            path = self.base / "dcu" / "outbox" / "latest.json"
            write_json(path, lan_payload(self.base))
            return str(path.relative_to(self.base))
        if kind == "env_template":
            name, text = f"{self.dept}.env.template", env_template(self.dept)
        elif kind == "json_config":
            name, text = f"{self.dept}.config.json", json_config(self.dept)
        elif kind == "receiver_ps1":
            name, text = "receiver.ps1", receiver_ps1()
        else:
            name, text = f"status-{stamp}-{tid[:6]}.md", status_report(self.base, self.dept, self.counts(), self.llm)
        (self.out / name).write_text(text, encoding="utf-8")
        return str((self.out / name).relative_to(self.base))

    def step(self) -> None:
        row = self.db.execute("SELECT id, kind FROM tasks WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
        if row is None:
            return
        tid, kind = row
        agent = self.pick_agent()
        self.agents[agent] = {"state": "working", "task": kind}
        self.db.execute("UPDATE tasks SET state='working', agent=?, started=? WHERE id=?", (agent, now(), tid))
        self.db.commit()
        self.write_status()
        time.sleep(WORK_S)
        try:
            output = self.produce(kind, tid)
            self.db.execute("UPDATE tasks SET state='done', output=?, finished=? WHERE id=?", (output, now(), tid))
        except Exception as exc:  # report, keep running
            self.db.execute("UPDATE tasks SET state='failed', error=?, finished=? WHERE id=?",
                            (f"{type(exc).__name__}: {exc}"[:200], now(), tid))
        self.db.commit()
        self.agents[agent] = {"state": "idle", "task": None}

    def paused(self) -> bool:
        return bool(read_json(self.dir / "control.json", {}).get("paused"))

    def write_status(self) -> None:
        recent = [dict(zip(("id", "kind", "state", "agent", "output", "error", "created", "finished"), r))
                  for r in self.db.execute("SELECT id, kind, state, agent, output, error, created, finished "
                                           "FROM tasks ORDER BY created DESC LIMIT 8")]
        cpu = os.times()
        paused = self.paused()
        write_json(self.dir / "status.json", {
            "dept": self.dept, "pid": os.getpid(), "alive_at": now(), "started": self.started,
            "paused": paused, "llm": self.llm, "counts": self.counts(),
            "agents": [{"id": a, "state": "paused" if paused and s["state"] == "idle" else s["state"],
                        "task": s["task"]} for a, s in self.agents.items()],
            "rss_kb": rss_kb(), "cpu_s": round(cpu.user + cpu.system, 2), "recent": recent,
        })

    def run(self, max_ticks: int | None = None) -> None:
        ticks = 0
        while not (self.dir / "stop").exists():
            self.ingest()
            if not self.paused():
                self.step()
            self.write_status()
            ticks += 1
            if max_ticks is not None and ticks >= max_ticks:
                break
            time.sleep(TICK_S)
        self.db.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Agent HQ department worker")
    ap.add_argument("--dept", required=True, choices=sorted(DEPARTMENTS))
    ap.add_argument("--dir", required=True, type=Path)
    ap.add_argument("--llm", action="store_true", help="add a short local-model note to status reports")
    args = ap.parse_args(argv)
    Worker(args.dept, args.dir.resolve(), args.llm).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
