"""Tri-agent governance loop: Prompt Engineer -> Engineer -> Governance.

    python -m swarm_telemetry.loop --objective "..." --domain B --workspace lca_core \
        --provider ollama --model qwen2.5-coder:1.5b --rounds 3

Each round:
  1. Prompt Engineer compresses the objective plus any governance constraints
     into one short task spec.
  2. Engineer runs ``app.agent.core.run`` inside a sandbox confined to the
     workspace. Reads and listing are direct; file writes and commands are
     *proposals* queued for a person at /dev (``app.agent.approvals``).
  3. Governance reads ``/api/governance`` for this round and the daemon keeps the
     verdict. Each finding's directive becomes a constraint for the Prompt Engineer.

Before round 1 the loop asks ``/api/constraints`` for the directives of the last
kept verdict (24 h max), so a run that was halted re-starts with its corrections
(``--fresh`` skips that). With ``--rag-budget N`` (default 400) the Prompt Engineer
also gets the best-matching code excerpts from the workspace, capped at N tokens,
so the spec can name exact files without the Engineer exploring for them.

Every model call is posted to the telemetry daemon. The daemon is started on
127.0.0.1 if it is not already running.

Stops when: the Engineer finishes and Governance has no findings ("done"),
Governance reports a hard breach (budget, failure rate, RAM: "halted" at once),
soft findings or round errors repeat ``halt_after`` rounds in a row ("halted"),
``--rounds`` is used up ("max_rounds"), or the daemon cannot be reached
("telemetry_down"). A round that raises is recorded with its error type and
retried next round with a corrective constraint; it never kills the run.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode, urlsplit

from swarm_telemetry.governance import has_hard
from swarm_telemetry.server import is_loopback

ROOT = Path(__file__).resolve().parent.parent
DOMAIN_A_DIR = ROOT / "apps" / "public-hub"
MAX_ROUNDS_CAP = 20
SPEC_MAX_CHARS = 1200
RAG_CHUNK_LINES = 60
MAX_RAG_BUDGET = 4000

# A Brain takes chat messages and returns (text, tokens_in, tokens_out).
Brain = Callable[[list], "tuple[str, int, int]"]

PE_SYSTEM = (
    "You are the Prompt Engineer. Rewrite the objective as one task spec for a coding agent. "
    "Rules: imperative sentences, no repetition, no pleasantries, name exact files when known, "
    "state the done condition, apply every constraint listed. Max 150 words. Output the spec only."
)


class LoopError(RuntimeError):
    pass


# --- telemetry -------------------------------------------------------------------------------

class Telemetry:
    def __init__(self, base: str = "http://127.0.0.1:3000", token: str | None = None, timeout: float = 5.0):
        host = urlsplit(base).hostname or ""
        if not is_loopback(host):
            raise LoopError(f"telemetry must be on loopback, got {host!r}")
        self.base = base.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _req(self, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(
            self.base + path,
            data=None if body is None else json.dumps(body).encode(),
            method="GET" if body is None else "POST",
            headers={"Content-Type": "application/json"},
        )
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read())

    def alive(self) -> bool:
        try:
            return bool(self._req("/healthz").get("ok"))
        except (OSError, ValueError):
            return False

    def ensure(self, spawn: bool = True, wait_s: float = 5.0) -> bool:
        if self.alive():
            return True
        if not spawn:
            return False
        port = str(urlsplit(self.base).port or 3000)
        subprocess.Popen(  # noqa: S603 — fixed argv, our own module, loopback only
            [sys.executable, "-m", "swarm_telemetry", "--sync", "--port", port],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if self.alive():
                return True
            time.sleep(0.2)
        return False

    def log(self, **event) -> None:
        self._req("/api/logs", event)

    def governance(self, cycle: str, record: bool = True) -> list[dict]:
        q = urlencode({"cycle": cycle, **({"record": "1"} if record else {})})
        return self._req(f"/api/governance?{q}")["findings"]

    def constraints(self, max_age_s: float = 86_400) -> list[dict]:
        try:
            return self._req(f"/api/constraints?max_age={max_age_s:g}").get("constraints", [])
        except (OSError, ValueError, KeyError):
            return []  # an older daemon without the route: start fresh


# --- brains ----------------------------------------------------------------------------------

def provider_brain(provider: str, model: str, project_root: Path = ROOT) -> Brain:
    """Real model through app.providers (keys come from the existing secret store)."""
    from app.providers.registry import get_provider

    p = get_provider(provider, project_root=project_root)

    def call(messages: list) -> tuple[str, int, int]:
        resp = p.chat(messages, model)
        u = resp.usage
        return resp.text, int(u.input_tokens or 0), int(u.output_tokens or 0)

    return call


def check_model(provider: str, model: str, project_root: Path = ROOT, lister=None) -> None:
    """Fail before round 1, with the fix, when a local Ollama model is not installed."""
    if provider != "ollama":
        return
    if lister is None:
        from app.providers.registry import get_provider
        lister = get_provider(provider, project_root=project_root).list_models
    try:
        rows = lister()
    except Exception as exc:  # noqa: BLE001
        raise LoopError(f"cannot reach Ollama ({type(exc).__name__}). Start it with: ollama serve") from None
    names = set()
    for r in rows or []:
        if isinstance(r, str):
            name = r
        elif isinstance(r, dict):
            name = r.get("id") or r.get("name") or r.get("model") or ""
        else:
            name = getattr(r, "id", None) or getattr(r, "name", None) or ""
        if name:
            names.add(name)
            if name.endswith(":latest"):
                names.add(name[:-7])
    if model not in names:
        have = ", ".join(sorted(names)[:8]) or "none"
        raise LoopError(f"Ollama model {model!r} is not installed. Run: ollama pull {model}  "
                        f"(or pass --model one of: {have})")


# --- loop ------------------------------------------------------------------------------------

@dataclass
class LoopConfig:
    objective: str
    domain: str
    workspace: Path
    provider: str = "ollama"
    model: str = "qwen2.5-coder:1.5b"
    rounds: int = 3
    halt_after: int = 2
    max_steps: int = 8
    approvals_root: Path | None = None
    rag_budget: int = 400          # tokens of retrieved code for the Prompt Engineer; 0 = off
    carry_constraints: bool = True
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])


def check_boundary(domain: str, workspace: Path) -> Path:
    """Domain A agents work only inside apps/public-hub; Domain B agents never do."""
    if domain not in ("A", "B"):
        raise LoopError("domain must be A or B")
    ws = workspace.resolve()
    if not ws.is_dir():
        raise LoopError(f"workspace {ws} is not a directory")
    in_a = ws == DOMAIN_A_DIR or DOMAIN_A_DIR in ws.parents
    in_repo = ws == ROOT or ROOT in ws.parents
    if domain == "A" and not in_a:
        raise LoopError("domain A workspace must be inside apps/public-hub")
    if domain == "B" and (in_a or not in_repo or ws == ROOT):
        raise LoopError("domain B workspace must be a folder inside the repo, outside apps/public-hub")
    return ws


def _logged(brain: Brain, tel: Telemetry, agent: str, cfg: LoopConfig, cycle: str) -> Callable[[list], str]:
    def call(messages: list) -> str:
        t0 = time.monotonic()
        ok = True
        text, tin, tout = "", 0, 0
        try:
            text, tin, tout = brain(messages)
            return text
        except Exception:
            ok = False
            raise
        finally:
            tel.log(agent=agent, domain=cfg.domain, provider=cfg.provider, model=cfg.model,
                    tokens_in=tin, tokens_out=tout, cycle=cycle, ok=ok,
                    latency_ms=int((time.monotonic() - t0) * 1000))
    return call


def _retriever(cfg: LoopConfig, ws: Path) -> Callable[[str], str]:
    if cfg.rag_budget <= 0:
        return lambda _q: ""
    from lca_core.rag import index_directory

    idx = index_directory(ws, chunk_lines=RAG_CHUNK_LINES)

    def retrieve(query: str) -> str:
        index_directory(ws, index=idx, chunk_lines=RAG_CHUNK_LINES)  # picks up files changed last round
        return idx.context(query, budget_tokens=cfg.rag_budget)
    return retrieve


def run_loop(cfg: LoopConfig, brain: Brain, tel: Telemetry, engineer=None, spawn_daemon: bool = True) -> dict:
    """Run up to cfg.rounds rounds. ``engineer`` defaults to app.agent.core.run."""
    if not 1 <= cfg.rounds <= MAX_ROUNDS_CAP:
        raise LoopError(f"rounds must be 1..{MAX_ROUNDS_CAP}")
    if not 0 <= cfg.rag_budget <= MAX_RAG_BUDGET:
        raise LoopError(f"rag_budget must be 0..{MAX_RAG_BUDGET}")
    ws = check_boundary(cfg.domain, cfg.workspace)
    if not tel.ensure(spawn=spawn_daemon):
        return {"run_id": cfg.run_id, "stopped": "telemetry_down", "rounds": []}
    if engineer is None:
        from app.agent.core import run as engineer
    retrieve = _retriever(cfg, ws)

    carried = [c["directive"] for c in tel.constraints()] if cfg.carry_constraints else []
    constraints: list[str] = list(carried)
    rounds: list[dict] = []
    streak = 0
    stopped = "max_rounds"
    for n in range(1, cfg.rounds + 1):
        cycle = f"{cfg.run_id}-r{n}"
        entry: dict = {"cycle": cycle}
        result: dict = {}
        try:
            pe = _logged(brain, tel, "prompt_engineer", cfg, cycle)
            user = f"Objective:\n{cfg.objective}\n\nDomain: {cfg.domain} (workspace: {ws.name})"
            if constraints:
                user += "\n\nConstraints from governance:\n" + "\n".join(f"- {c}" for c in constraints)
            context = retrieve(cfg.objective + "\n" + "\n".join(constraints))
            if context:
                user += "\n\nRelevant code (paths are relative to the workspace):\n" + context
            spec = pe([{"role": "system", "content": PE_SYSTEM}, {"role": "user", "content": user}]).strip()
            spec = spec[:SPEC_MAX_CHARS] or cfg.objective[:SPEC_MAX_CHARS]
            entry["spec"] = spec
            result = engineer(ROOT, spec, ws, model=cfg.model, max_steps=cfg.max_steps,
                              approvals_root=cfg.approvals_root,
                              generate_fn=_logged(brain, tel, "engineer", cfg, cycle))
        except (OSError, urllib.error.URLError) as exc:
            if not tel.alive():
                rounds.append({**entry, "error": type(exc).__name__})
                stopped = "telemetry_down"
                break
            entry["error"] = type(exc).__name__
        except Exception as exc:  # noqa: BLE001 — one bad round must not kill the run
            entry["error"] = type(exc).__name__

        try:
            findings = tel.governance(cycle)
            tel.log(agent="governance", domain=cfg.domain, provider="local", model="rules",
                    tokens_in=0, tokens_out=0, cycle=cycle, ok=not findings)
        except (OSError, ValueError, KeyError):
            rounds.append({**entry, "error": entry.get("error", "telemetry_lost")})
            stopped = "telemetry_down"  # no governance, no next round
            break
        entry.update({"engineer_stopped": result.get("stopped_reason"), "final": result.get("final"),
                      "steps": len(result.get("steps", [])), "findings": findings})
        rounds.append(entry)

        constraints = [f["directive"] for f in findings]
        if "error" in entry:
            constraints.append(f"The last round failed with {entry['error']}: check state before acting "
                               "and take a smaller first step.")
        if has_hard(findings):
            stopped = "halted"
            break
        streak = streak + 1 if (findings or "error" in entry) else 0
        if streak >= cfg.halt_after:
            stopped = "halted"
            break
        if result.get("stopped_reason") == "final" and not findings:
            stopped = "done"
            break
    return {"run_id": cfg.run_id, "stopped": stopped, "carried_constraints": carried, "rounds": rounds}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="swarm_telemetry.loop", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--objective", required=True)
    p.add_argument("--domain", choices=("A", "B"), required=True)
    p.add_argument("--workspace", type=Path, required=True)
    p.add_argument("--provider", default="ollama")
    p.add_argument("--model", default="qwen2.5-coder:1.5b")
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--halt-after", type=int, default=2)
    p.add_argument("--max-steps", type=int, default=8)
    p.add_argument("--rag-budget", type=int, default=400,
                   help="tokens of retrieved workspace code for the Prompt Engineer (0 = off)")
    p.add_argument("--fresh", action="store_true", help="ignore constraints kept from the last run")
    p.add_argument("--telemetry", default="http://127.0.0.1:3000")
    p.add_argument("--approvals-root", type=Path, default=ROOT,
                   help="where write/command proposals are queued for /dev (default: repo root)")
    a = p.parse_args(argv)
    cfg = LoopConfig(objective=a.objective, domain=a.domain, workspace=a.workspace, provider=a.provider,
                     model=a.model, rounds=a.rounds, halt_after=a.halt_after, max_steps=a.max_steps,
                     approvals_root=a.approvals_root, rag_budget=a.rag_budget,
                     carry_constraints=not a.fresh)
    try:
        import os
        tel = Telemetry(a.telemetry, token=os.environ.get("SWARM_TELEMETRY_TOKEN") or None)
        check_model(cfg.provider, cfg.model)
        report = run_loop(cfg, provider_brain(cfg.provider, cfg.model), tel)
    except LoopError as exc:
        print(f"swarm loop: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["stopped"] in ("done", "max_rounds") else 1


if __name__ == "__main__":
    sys.exit(main())
