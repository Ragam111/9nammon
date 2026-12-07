"""Agent HQ supervisor: starts and stops the four department processes, dispatches tasks.

The dashboard never opens a department's database. It talks to a department through files:
it drops a task into <dept>/inbox/, sets <dept>/control.json (pause), creates <dept>/stop,
and reads <dept>/status.json. Each worker opens only its own <dept>/<dept>.db.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
from hq_roster import AGENTS, DEPARTMENTS, TASK_KINDS  # noqa: E402

WORKER = HERE / "hq_worker.py"
ALIVE_S = 6.0
STOP_WAIT_S = 5.0
TEMPLATE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")


class HQ:
    def __init__(self, base: Path, python: str = sys.executable, cwd: Path | None = None):
        self.base = base
        self.python = python
        self.cwd = cwd or HERE.parent.parent
        self.procs: dict[str, subprocess.Popen] = {}
        self.lock = threading.Lock()

    def _dept(self, dept: str) -> Path:
        if dept not in DEPARTMENTS:
            raise KeyError(dept)
        d = self.base / dept
        (d / "inbox").mkdir(parents=True, exist_ok=True)
        return d

    def _status(self, dept: str) -> dict:
        try:
            return json.loads((self.base / dept / "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def running(self, dept: str) -> bool:
        p = self.procs.get(dept)
        return p is not None and p.poll() is None

    # control ----------------------------------------------------------------------------
    def start(self, dept: str, llm: bool = False) -> bool:
        d = self._dept(dept)
        with self.lock:
            if self.running(dept):
                return False
            (d / "stop").unlink(missing_ok=True)
            cmd = [self.python, str(WORKER), "--dept", dept, "--dir", str(self.base)]
            if llm:
                cmd.append("--llm")
            log = (d / "worker.log").open("ab")
            self.procs[dept] = subprocess.Popen(cmd, cwd=self.cwd, stdin=subprocess.DEVNULL,
                                                stdout=log, stderr=subprocess.STDOUT)
            log.close()
            return True

    def stop(self, dept: str) -> bool:
        d = self._dept(dept)
        with self.lock:
            p = self.procs.pop(dept, None)
            if p is None or p.poll() is not None:
                return False
            (d / "stop").touch()
            try:
                p.wait(STOP_WAIT_S)
            except subprocess.TimeoutExpired:
                p.terminate()
                p.wait(STOP_WAIT_S)
            return True

    def stop_all(self) -> None:
        for dept in list(self.procs):
            self.stop(dept)

    def toggle(self, dept: str) -> bool:
        """Pause or resume. Returns the new paused value."""
        d = self._dept(dept)
        path = d / "control.json"
        try:
            paused = bool(json.loads(path.read_text(encoding="utf-8")).get("paused"))
        except (OSError, ValueError):
            paused = False
        path.write_text(json.dumps({"paused": not paused}), encoding="utf-8")
        return not paused

    def dispatch(self, dept: str, kind: str, note: str = "") -> dict:
        d = self._dept(dept)
        if kind not in TASK_KINDS:
            raise KeyError(kind)
        if dept not in TASK_KINDS[kind]["depts"]:
            raise PermissionError(f"{DEPARTMENTS[dept]['name']} does not take '{kind}'")
        task = {"id": uuid.uuid4().hex[:12], "kind": kind, "note": note[:300], "queued_at": time.time()}
        tmp = d / "inbox" / f".{task['id']}.tmp"
        tmp.write_text(json.dumps(task), encoding="utf-8")
        tmp.replace(d / "inbox" / f"{task['id']}.json")
        return task

    # read -------------------------------------------------------------------------------
    def templates(self) -> list[dict]:
        out = []
        root = self.base / "templates"
        for dept in DEPARTMENTS:
            for f in sorted((root / dept).glob("*")) if (root / dept).is_dir() else []:
                if f.is_file() and TEMPLATE_NAME.fullmatch(f.name):
                    st = f.stat()
                    out.append({"dept": dept, "name": f.name, "bytes": st.st_size, "mtime": st.st_mtime})
        return out

    def template(self, dept: str, name: str) -> str:
        if dept not in DEPARTMENTS or not TEMPLATE_NAME.fullmatch(name or ""):
            raise KeyError(name)
        path = self.base / "templates" / dept / name
        if not path.is_file():
            raise KeyError(name)
        return path.read_text(encoding="utf-8", errors="replace")[:100_000]

    def outbox(self) -> dict | None:
        try:
            return json.loads((self.base / "dcu" / "outbox" / "latest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def snapshot(self) -> dict:
        depts = {}
        t = time.time()
        for dept, meta in DEPARTMENTS.items():
            st = self._status(dept)
            alive = self.running(dept) and t - st.get("alive_at", 0) < ALIVE_S
            depts[dept] = {**meta, "process": "running" if self.running(dept) else "stopped", "alive": alive,
                           "paused": bool(st.get("paused")), "counts": st.get("counts", {}),
                           "rss_kb": st.get("rss_kb"), "cpu_s": st.get("cpu_s"), "llm": st.get("llm", False),
                           "agents": {a["id"]: a for a in st.get("agents", [])} if alive else {},
                           "recent": st.get("recent", [])}
        return {"departments": depts, "agents": AGENTS,
                "kinds": {k: {"label": v["label"], "depts": v["depts"]} for k, v in TASK_KINDS.items()},
                "templates": self.templates(), "outbox": self.outbox()}
