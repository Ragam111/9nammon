#!/usr/bin/env python3
"""Keep the i3 host responsive: cap CPU, pin cores, and pause heavy work when the load is high.

Two modes, standard library only, no shell:

    # Guard the core pod (run beside it, e.g. in a second WSL terminal or a tmux pane)
    python3 scripts/core_governor.py watch
    python3 scripts/core_governor.py watch --dry-run         # print what it would do

    # Run one heavy command throttled (nice 19, pinned cores, stopped while the host is busy)
    python3 scripts/core_governor.py run -- ollama pull qwen2.5-coder:0.5b
    python3 scripts/core_governor.py run -- docker compose -f deploy/core/compose.yml build

    # Remove the runtime CPU caps again
    python3 scripts/core_governor.py reset

What `watch` does:
1. Caps each pod container at runtime with `docker update --cpus/--cpuset-cpus` (Ollama
   1.5 CPUs on cores 2-3, core 0.5 on core 1, tunnel 0.25 on core 1). Core 0 stays free for
   Windows/WSL and the Docker daemon. compose.yml is not changed: the caps last until the
   container is recreated, and `watch` re-applies them when it sees a new container.
2. Every few seconds reads the 1-minute load average and the CPU busy share from /proc. When
   either stays above the high mark for --sustain samples, it `docker pause`s Ollama (the
   freezer cgroup: no CPU, memory kept). It resumes Ollama when the load is back under the low
   mark, or after --max-pause seconds at most so a chat never waits forever.
3. Never pauses core or the tunnel: core must keep answering /healthz.
4. On Ctrl+C or SIGTERM it unpauses everything it paused.

What `run` does: starts the command with nice 19 and the given CPU affinity, then SIGSTOPs its
whole process group while the host is over the high mark and SIGCONTs it under the low mark.
It refuses `ollama pull` of a model this host must not run (CLAUDE.md: 1.5b/0.5b only).
It throttles processes on this machine only: work done inside a container (a `docker build`, or
`docker compose exec ollama ollama pull`) runs in the daemon or the container, so guard that
with `watch`, which caps and pauses the containers themselves.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field

NCPU = os.cpu_count() or 4
ALLOWED_PULLS = ("qwen2.5-coder:1.5b", "qwen2.5-coder:0.5b")

# Runtime caps for the core pod on a 4-thread i3 (container name -> (cpus, cpuset)).
DEFAULT_LIMITS: dict[str, tuple[float, str]] = {
    "lca-core-ollama-1": (1.5, "2-3"),
    "lca-core-core-1": (0.5, "1"),
    "lca-core-tunnel-1": (0.25, "1"),
}
PAUSABLE = ("lca-core-ollama-1",)
NEVER_PAUSE = ("lca-core-core-1", "lca-core-tunnel-1")


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} governor: {msg}", flush=True)


# ---------------------------------------------------------------- measurements
def load1() -> float:
    try:
        return os.getloadavg()[0]
    except OSError:
        return 0.0


def cpu_times() -> tuple[int, int]:
    """(busy, total) jiffies from /proc/stat; (0, 0) where /proc is missing."""
    try:
        with open("/proc/stat", encoding="ascii") as f:
            parts = [int(x) for x in f.readline().split()[1:]]
    except (OSError, ValueError):
        return 0, 0
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)  # idle + iowait
    total = sum(parts[:8])
    return total - idle, total


class BusySampler:
    def __init__(self, reader=cpu_times):
        self.reader = reader
        self.prev = reader()

    def sample(self) -> float:
        """CPU busy share (0-100) since the previous call."""
        busy, total = self.reader()
        pb, pt = self.prev
        self.prev = (busy, total)
        dt = total - pt
        return 0.0 if dt <= 0 else round(100.0 * (busy - pb) / dt, 1)


# ---------------------------------------------------------------- decision (pure, tested)
@dataclass
class Policy:
    high_load: float = round(NCPU * 1.0, 2)    # pause above this 1-min load ...
    low_load: float = round(NCPU * 0.6, 2)     # ... resume below this (hysteresis)
    high_busy: float = 90.0                    # or above this CPU busy %
    low_busy: float = 60.0
    sustain: int = 3                           # consecutive hot samples before pausing
    max_pause_s: float = 120.0                 # resume after this long whatever the load
    cooldown_s: float = 30.0                   # after a forced resume, do not pause again for this long

    def validate(self) -> None:
        if not 0 < self.low_load < self.high_load:
            raise ValueError("need 0 < --low-load < --high-load")
        if not 0 < self.low_busy < self.high_busy <= 100:
            raise ValueError("need 0 < --low-busy < --high-busy <= 100")
        if self.sustain < 1 or self.max_pause_s <= 0:
            raise ValueError("--sustain must be >= 1 and --max-pause > 0")


@dataclass
class State:
    paused: bool = False
    hot: int = 0
    paused_at: float = 0.0
    cooldown_until: float = 0.0
    history: list = field(default_factory=list)


def decide(policy: Policy, st: State, load: float, busy: float, now: float) -> str:
    """Return "pause", "resume" or "" and update the state."""
    hot = load > policy.high_load or busy > policy.high_busy
    cool = load < policy.low_load and busy < policy.low_busy
    if st.paused:
        if cool:
            st.paused, st.hot = False, 0
            return "resume"
        if now - st.paused_at >= policy.max_pause_s:
            st.paused, st.hot = False, 0
            st.cooldown_until = now + policy.cooldown_s
            return "resume"
        return ""
    st.hot = st.hot + 1 if hot else 0
    if st.hot >= policy.sustain and now >= st.cooldown_until:
        st.paused, st.paused_at = True, now
        return "pause"
    return ""


# ---------------------------------------------------------------- docker helpers
class Docker:
    def __init__(self, dry_run: bool = False, runner=subprocess.run):
        self.dry_run = dry_run
        self.runner = runner

    def _run(self, *args: str, change: bool = True) -> tuple[int, str]:
        cmd = ["docker", *args]
        if change and self.dry_run:
            log("dry-run: " + " ".join(cmd))
            return 0, ""
        try:
            p = self.runner(cmd, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 1, type(exc).__name__
        return p.returncode, (p.stdout or "").strip() or (p.stderr or "").strip()

    def running(self) -> dict[str, str]:
        """name -> container id, for running containers."""
        code, out = self._run("ps", "--format", "{{.Names}} {{.ID}}", change=False)
        if code != 0:
            return {}
        return dict(line.split(" ", 1) for line in out.splitlines() if " " in line)

    def state(self, name: str) -> str:
        code, out = self._run("inspect", "--format", "{{.State.Status}}", name, change=False)
        return out if code == 0 else "missing"

    def limit(self, name: str, cpus: float, cpuset: str) -> bool:
        cpuset = clamp_cpuset(cpuset)
        code, out = self._run("update", f"--cpus={cpus}", f"--cpuset-cpus={cpuset}", name)
        if code != 0:
            log(f"could not cap {name}: {out[:120]}")
        return code == 0

    def reset(self, name: str) -> bool:
        code, _ = self._run("update", "--cpus=0", f"--cpuset-cpus=0-{NCPU - 1}", name)
        return code == 0

    def pause(self, name: str) -> bool:
        if name in NEVER_PAUSE:
            raise ValueError(f"{name} must never be paused")
        return self._run("pause", name)[0] == 0

    def unpause(self, name: str) -> bool:
        return self._run("unpause", name)[0] == 0


def clamp_cpuset(spec: str) -> str:
    """Drop cores this host does not have ("2-3" on a 2-thread box becomes "1")."""
    cores: list[int] = []
    for part in spec.split(","):
        a, _, b = part.partition("-")
        lo, hi = int(a), int(b or a)
        cores += [c for c in range(lo, hi + 1) if c < NCPU]
    if not cores:
        return str(NCPU - 1)
    return ",".join(str(c) for c in sorted(set(cores)))


def parse_limits(items: list[str]) -> dict[str, tuple[float, str]]:
    """--limit NAME=CPUS@CPUSET, e.g. lca-core-ollama-1=1.5@2-3."""
    out = dict(DEFAULT_LIMITS)
    for item in items:
        name, _, rest = item.partition("=")
        cpus, _, cpuset = rest.partition("@")
        if not name or not cpus or not cpuset:
            raise ValueError(f"--limit {item!r}: use NAME=CPUS@CPUSET")
        value = float(cpus)
        if not 0 < value <= NCPU:
            raise ValueError(f"--limit {item!r}: CPUS must be between 0 and {NCPU}")
        out[name] = (value, cpuset)
    return out


# ---------------------------------------------------------------- watch mode
def watch(policy: Policy, docker: Docker, limits: dict, pausable: tuple[str, ...], interval: float,
          once: bool = False, sampler: BusySampler | None = None, clock=time.monotonic, sleep=time.sleep) -> int:
    sampler = sampler or BusySampler()
    st = State()
    capped: dict[str, str] = {}
    paused_by_me: set[str] = set()
    stop = {"now": False}

    def on_signal(signum, _frame):
        stop["now"] = True

    if not once:
        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)
    log(f"watching: pause {', '.join(pausable)} above load {policy.high_load} or {policy.high_busy}% busy "
        f"({policy.sustain} samples), resume below {policy.low_load} / {policy.low_busy}%, max pause "
        f"{policy.max_pause_s:.0f}s, {NCPU} CPUs")
    try:
        while not stop["now"]:
            running = docker.running()
            for name, (cpus, cpuset) in limits.items():
                cid = running.get(name)
                if cid and capped.get(name) != cid and docker.limit(name, cpus, cpuset):
                    capped[name] = cid
                    log(f"capped {name}: {cpus} CPU on cores {clamp_cpuset(cpuset)}")
            load, busy = load1(), sampler.sample()
            action = decide(policy, st, load, busy, clock())
            if action == "pause":
                for name in pausable:
                    if name in running and docker.pause(name):
                        paused_by_me.add(name)
                log(f"PAUSE {', '.join(sorted(paused_by_me)) or '(nothing running)'}: load {load:.2f}, busy {busy}%")
            elif action == "resume":
                for name in sorted(paused_by_me):
                    docker.unpause(name)
                log(f"RESUME {', '.join(sorted(paused_by_me)) or '(nothing)'}: load {load:.2f}, busy {busy}%")
                paused_by_me.clear()
            if once:
                break
            sleep(interval)
    finally:
        for name in sorted(paused_by_me):
            docker.unpause(name)
            log(f"unpaused {name} on exit")
    return 0


# ---------------------------------------------------------------- run mode
def check_command(cmd: list[str]) -> None:
    if not cmd:
        raise ValueError("give a command after --, e.g. run -- ollama pull qwen2.5-coder:0.5b")
    words = [os.path.basename(c) for c in cmd]
    if "ollama" in words and "pull" in words:
        model = cmd[words.index("pull") + 1] if words.index("pull") + 1 < len(cmd) else ""
        if model not in ALLOWED_PULLS:
            raise ValueError(f"refusing to pull {model or '(no model)'}: this host runs {' / '.join(ALLOWED_PULLS)} only")


def run(policy: Policy, cmd: list[str], cpuset: str, interval: float, sampler: BusySampler | None = None) -> int:
    check_command(cmd)
    if not shutil.which(cmd[0]):
        raise ValueError(f"not found: {cmd[0]}")
    cores = {int(c) for c in clamp_cpuset(cpuset).split(",")}

    def limit_child():  # runs in the child before exec
        os.setpgid(0, 0)
        os.nice(19)
        if hasattr(os, "sched_setaffinity"):
            os.sched_setaffinity(0, cores)

    proc = subprocess.Popen(cmd, preexec_fn=limit_child)  # noqa: S603 - argv list, no shell
    sampler = sampler or BusySampler()
    st = State()
    log(f"running pid {proc.pid} at nice 19 on cores {sorted(cores)}: {' '.join(cmd)}")

    def forward(signum, _frame):
        try:
            os.killpg(proc.pid, signal.SIGCONT)
            os.killpg(proc.pid, signum)
        except ProcessLookupError:
            pass

    signal.signal(signal.SIGINT, forward)
    signal.signal(signal.SIGTERM, forward)
    try:
        while proc.poll() is None:
            time.sleep(interval)
            load, busy = load1(), sampler.sample()
            action = decide(policy, st, load, busy, time.monotonic())
            try:
                if action == "pause":
                    os.killpg(proc.pid, signal.SIGSTOP)
                    log(f"PAUSE pid {proc.pid}: load {load:.2f}, busy {busy}%")
                elif action == "resume":
                    os.killpg(proc.pid, signal.SIGCONT)
                    log(f"RESUME pid {proc.pid}: load {load:.2f}, busy {busy}%")
            except ProcessLookupError:
                break
    finally:
        if proc.poll() is None and st.paused:
            os.killpg(proc.pid, signal.SIGCONT)
    code = proc.wait()
    log(f"command exited with {code}")
    return code


# ---------------------------------------------------------------- CLI
def build_policy(a: argparse.Namespace) -> Policy:
    p = Policy(high_load=a.high_load, low_load=a.low_load, high_busy=a.high_busy, low_busy=a.low_busy,
               sustain=a.sustain, max_pause_s=a.max_pause, cooldown_s=a.cooldown)
    p.validate()
    return p


def main(argv: list[str] | None = None) -> int:
    defaults = Policy()
    ap = argparse.ArgumentParser(description="CPU caps, core pinning and load-based pausing for the i3 host")
    sub = ap.add_subparsers(dest="mode", required=True)
    for name in ("watch", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("--high-load", type=float, default=defaults.high_load, help="1-min load that counts as hot")
        sp.add_argument("--low-load", type=float, default=defaults.low_load, help="1-min load that counts as cool")
        sp.add_argument("--high-busy", type=float, default=defaults.high_busy, help="CPU busy %% that counts as hot")
        sp.add_argument("--low-busy", type=float, default=defaults.low_busy, help="CPU busy %% that counts as cool")
        sp.add_argument("--sustain", type=int, default=defaults.sustain, help="hot samples in a row before pausing")
        sp.add_argument("--max-pause", type=float, default=defaults.max_pause_s, help="seconds a pause may last")
        sp.add_argument("--cooldown", type=float, default=defaults.cooldown_s, help="no new pause for this long after a forced resume")
        sp.add_argument("--interval", type=float, default=5.0, help="seconds between samples")
    w = sub.choices["watch"]
    w.add_argument("--limit", action="append", default=[], metavar="NAME=CPUS@CPUSET",
                   help="override a container cap, e.g. lca-core-ollama-1=1@3")
    w.add_argument("--pause", action="append", default=[], metavar="NAME",
                   help="also pause this container under load (core and tunnel are refused)")
    w.add_argument("--dry-run", action="store_true", help="print docker changes instead of making them")
    w.add_argument("--once", action="store_true", help="one sample, then exit")
    r = sub.choices["run"]
    r.add_argument("--cpus", default="1-3", help="CPU affinity for the command (default 1-3: keep core 0 free)")
    r.add_argument("cmd", nargs=argparse.REMAINDER, help="-- then the command")
    sub.add_parser("reset", help="remove the runtime CPU caps from the pod containers")
    a = ap.parse_args(argv)
    try:
        if a.mode == "reset":
            d = Docker()
            for name in DEFAULT_LIMITS:
                log(f"{'reset' if d.reset(name) else 'skipped (not running)'}: {name}")
            return 0
        policy = build_policy(a)
        if a.mode == "watch":
            pausable = tuple(dict.fromkeys(PAUSABLE + tuple(a.pause)))
            bad = [n for n in pausable if n in NEVER_PAUSE]
            if bad:
                raise ValueError(f"never pause {', '.join(bad)}: core must keep answering /healthz")
            return watch(policy, Docker(a.dry_run), parse_limits(a.limit), pausable, a.interval, a.once)
        cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
        return run(policy, cmd, a.cpus, a.interval)
    except ValueError as exc:
        print(f"governor: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if hasattr(os, "nice"):
        os.nice(10)  # the governor itself stays out of the way
    sys.exit(main())
