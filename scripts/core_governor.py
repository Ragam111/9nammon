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

    # At boot (WSL cron @reboot or a Windows Scheduled Task; see deploy/README.md)
    python3 scripts/core_governor.py watch --log ~/lca-governor.log

What `watch` does:
1. Caps each pod container at runtime with `docker update --cpus/--cpuset-cpus` (Ollama
   1.5 CPUs on cores 2-3, core 0.5 on core 1, tunnel 0.25 on core 1). Core 0 stays free for
   Windows/WSL and the Docker daemon. compose.yml is not changed: the caps last until the
   container is recreated, and `watch` re-applies them when it sees a new container.
2. Every few seconds reads the 1-minute load average and the CPU busy share from /proc, and
   takes the pausable containers' own CPU (`docker stats`) out of it, so Ollama's own work never
   makes the governor pause Ollama. "Others busy" is the busy share of the CPU time Ollama does
   not use: (busy - ollama) / (100 - min(ollama, its cap)), so with Ollama at its cap the others
   can still reach 100%, and an uncapped Ollama (failed `docker update`) cannot inflate them;
   others under one CPU never count as hot. The host counts as hot when others busy stays above --high-busy, or the load stays
   above --high-load while others busy is also above --low-busy (the load average cannot be split
   per container, so load alone no longer counts). After --sustain hot samples it `docker
   pause`s Ollama (the freezer cgroup: no CPU, memory kept). It resumes Ollama when the load is
   back under the low mark, or after --max-pause seconds (default 45, well inside the gateway's
   95 s model timeout) at most so a chat never waits long. After every resume there is a
   --cooldown (default 45 s) before the next pause.
   CPU attribution: with Docker Desktop + WSL2 the containers' cgroups live in Docker's own
   distro, not in this one, so `docker stats --no-stream` (CPUPerc, % of one CPU) is the
   reachable source; it is divided by this distro's CPU count (both distros share the WSL2 VM).
   It is asked only when the busy share could count as hot. It samples about 1 s, the busy share
   a whole interval, so the split is approximate. If it fails, the pausable containers are
   assumed to use their full caps (that errs toward not pausing). Docker probes time out after
   10 s, and a container that was not safe to pause is not probed again for up to 30 s.
3. Never pauses core or the tunnel: core must keep answering /healthz. Never pauses a pausable
   container (Ollama) while:
   - its Docker health is `starting` or `unhealthy`, or its state cannot be read (such a
     container is already short of CPU, e.g. `ollama list` running past its 10 s healthcheck
     timeout during a model load; while paused, `docker compose exec` fails; when unsure, don't);
   - it started less than --start-grace seconds ago (default 300: loading a model is its own load);
   - an `ollama pull` / `ollama create` CLI runs in it (`docker top`, which works while paused; no
     exec; if `docker top` fails, it does not pause). A pull through the API (/api/pull) or the
     implicit pull of `ollama run` is not seen;
   - someone else paused it (left alone, logged once; only what `watch` paused is unpaused).
   A container with no healthcheck at all counts as healthy once its grace has passed.
4. On Ctrl+C or SIGTERM it unpauses everything it paused. It also records what it paused in
   core-governor.paused next to the lock file; after a SIGKILL or a WSL shutdown, the next
   `watch` unpauses those containers (if they are still paused) before anything else.
5. Only one `watch` runs at a time: it holds an flock on
   ${XDG_STATE_HOME:-~/.local/state}/lca/core-governor.lock (the file holds its pid). A second
   `watch` (cron @reboot plus the scheduled task, or a manual one) says so and exits 0. The
   kernel drops the lock when the process dies, so a killed governor never blocks the next one.
6. When Docker is not up yet (at boot) or stops answering, it retries with backoff (up to
   60 s between tries) and caps the containers once they appear. It never exits for that.
7. `--log FILE` writes the log there instead of stdout, rotated at 1 MB with one old copy
   (FILE.1), so at most about 2 MB stays on disk.

What `run` does: starts the command with nice 19 and the given CPU affinity, then SIGSTOPs its
whole process group while the host is over the high mark and SIGCONTs it under the low mark.
It refuses `ollama pull` of a model this host must not run (CLAUDE.md: 1.5b/0.5b only).
It throttles processes on this machine only: work done inside a container (a `docker build`, or
`docker compose exec ollama ollama pull`) runs in the daemon or the container, so guard that
with `watch`, which caps and pauses the containers themselves.
"""

from __future__ import annotations

import argparse
import dataclasses
import errno
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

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


LOG_MAX_BYTES = 1024 * 1024   # --log rotates at this size and keeps one old copy (FILE.1)
MAX_BACKOFF_S = 60.0          # longest wait between tries while Docker does not answer
PROBE_TIMEOUT_S = 10.0        # docker inspect/top/stats: read-only probes give up sooner
REPROBE_S = 30.0              # a container that was not safe to pause is probed again after this


class RotatingLog:
    """Append lines to a file; at max_bytes move it to FILE.1 (replacing the old one) and start over."""

    def __init__(self, path: str, max_bytes: int = LOG_MAX_BYTES):
        self.path = os.path.expanduser(path)
        self.max_bytes = max_bytes
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)

    def write(self, line: str) -> None:
        data = (line + "\n").encode("utf-8", "replace")
        try:
            size = os.path.getsize(self.path)
        except OSError:
            size = 0
        if size and size + len(data) > self.max_bytes:
            os.replace(self.path, self.path + ".1")
        with open(self.path, "ab") as f:
            f.write(data)


_SINK: RotatingLog | None = None


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S' if _SINK else '%H:%M:%S')} governor: {msg}"
    if _SINK is not None:
        try:
            _SINK.write(line)
            return
        except OSError:
            pass  # disk full or file gone: fall back to stdout rather than die
    print(line, flush=True)


# ---------------------------------------------------------------- single instance
def default_lock_path() -> str:
    """Same path as scripts/doctor.py governor_lock_path() (tested)."""
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "lca", "core-governor.lock")


def paused_record_path(lock_path: str) -> str:
    """The file next to the lock where `watch` records the containers it paused."""
    return os.path.join(os.path.dirname(lock_path), "core-governor.paused")


def write_paused(path: str | None, paused: dict[str, str]) -> None:
    """Record name -> container id of what this watch paused (empty dict removes the file)."""
    if not path:
        return
    try:
        if not paused:
            if os.path.exists(path):
                os.remove(path)
            return
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(f"{cid} {name}\n" for name, cid in sorted(paused.items()))
        os.replace(tmp, path)
    except OSError as exc:
        log(f"cannot write {path}: {exc}")


def read_paused(path: str | None) -> dict[str, str]:
    """name -> container id from a record left by an earlier watch; {} when there is none."""
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return {}
    out = {}
    for line in lines:
        cid, _, name = line.strip().partition(" ")
        if cid:
            out[name or cid] = cid
    return out


def acquire_lock(path: str) -> int | None:
    """Hold an exclusive flock on path and write our pid there. None when another process holds it.

    The fd stays open for the life of the process; the kernel drops the lock when the process
    exits or is killed, so a stale file from a crash never blocks the next run.
    Where fcntl does not exist (Windows Python) there is no lock and this returns -1.
    """
    try:
        import fcntl
    except ImportError:
        return -1
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)  # no O_TRUNC: the holder's pid stays readable
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
            return None
        raise
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode("ascii"))
    return fd


def lock_holder(path: str) -> str:
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            return f.read().strip() or "?"
    except OSError:
        return "?"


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
    max_pause_s: float = 45.0                  # resume after this long whatever the load (chat deadline 95 s)
    cooldown_s: float = 45.0                   # after any resume, do not pause again for this long
    load_needs_busy: bool = False              # load is hot only with busy above low_busy too (watch sets it)
    start_grace_s: float = 300.0               # watch: never pause a container younger than this

    def validate(self) -> None:
        if not 0 < self.low_load < self.high_load:
            raise ValueError("need 0 < --low-load < --high-load")
        if not 0 < self.low_busy < self.high_busy <= 100:
            raise ValueError("need 0 < --low-busy < --high-busy <= 100")
        if self.sustain < 1 or self.max_pause_s <= 0:
            raise ValueError("--sustain must be >= 1 and --max-pause > 0")
        if self.start_grace_s < 0:
            raise ValueError("--start-grace must be >= 0")


@dataclass
class State:
    paused: bool = False
    hot: int = 0
    paused_at: float = 0.0
    cooldown_until: float = 0.0
    history: list = field(default_factory=list)


def decide(policy: Policy, st: State, load: float, busy: float, now: float) -> str:
    """Return "pause", "resume" or "" and update the state."""
    load_hot = load > policy.high_load and (not policy.load_needs_busy or busy > policy.low_busy)
    hot = load_hot or busy > policy.high_busy
    cool = load < policy.low_load and busy < policy.low_busy
    if st.paused:
        if cool or now - st.paused_at >= policy.max_pause_s:
            st.paused, st.hot = False, 0
            st.cooldown_until = now + policy.cooldown_s
            return "resume"
        return ""
    st.hot = st.hot + 1 if hot else 0
    if st.hot >= policy.sustain and now >= st.cooldown_until:
        st.paused, st.paused_at = True, now
        return "pause"
    return ""


# ---------------------------------------------------------------- pause gating (pure, tested)
_DOCKER_TIME = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)$")
_PULLING = re.compile(r"\bollama\s+(?:pull|create)\b")


def parse_docker_time(text: str) -> float | None:
    """Unix time from Docker's RFC 3339 time (nanoseconds allowed); None for empty, zero or bad input."""
    m = _DOCKER_TIME.match((text or "").strip())
    if not m or m.group(1).startswith("0001-"):
        return None
    if m.group(3) == "Z":
        tz = timezone.utc
    else:
        sign = 1 if m.group(3)[0] == "+" else -1
        tz = timezone(sign * timedelta(hours=int(m.group(3)[1:3]), minutes=int(m.group(3)[4:6])))
    base = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=tz)
    return base.timestamp() + float(m.group(2) or 0)


def pulling(procs: str) -> bool:
    """True when `docker top` output shows an `ollama pull` or `ollama create`."""
    return bool(_PULLING.search(procs))


def pause_blocker(info: dict | None, procs: str | None, now: float, start_grace: float) -> tuple[str, str]:
    """(key, message) saying why a pausable container must not be paused now; ("", "") = safe.

    The key is stable while the cause lasts (log it once); the message may add detail such as the
    age. Unknown counts as unsafe. info: Docker.pause_state() (health "none" = no healthcheck
    configured); procs: Docker.processes(); now: wall-clock Unix time.
    """
    if info is None:
        return "state unknown", "state unknown (docker inspect failed)"
    if info.get("paused"):
        return "paused by someone else", "paused by someone else; leaving it alone"
    health = info.get("health")
    if health in ("starting", "unhealthy"):
        return f"health {health}", f"health is {health}"
    if health not in ("healthy", "none"):
        return "health unknown", f"health unknown ({health})"
    started = info.get("started")
    if started is None:
        return "start time unknown", "start time unknown"
    age = now - started
    if age < start_grace:
        key = f"starting (grace {start_grace:.0f}s)"
        return key, f"{key}: started {max(age, 0):.0f}s ago"
    if procs is None:
        return "process list unknown", "process list unknown (docker top failed)"
    if pulling(procs):
        return "pulling", "an ollama pull/create is running"
    return "", ""


def reprobe_after(info: dict | None, now: float, start_grace: float, cap: float = 30.0) -> float:
    """Seconds to wait before probing a blocked container again: min(cap, the grace left)."""
    started = (info or {}).get("started")
    if started is not None:
        left = start_grace - (now - started)
        if 0 < left < cap:
            return left
    return cap


def busy_excluding(busy: float, own: float | None, cap: float, min_other: float | None = None) -> float:
    """Busy % of the CPU time left to everything else: (busy - own) / (100 - min(own, cap)).

    own: the pausable containers' measured share of the host (their cap share when unknown);
    cap: their cap share. Normalising keeps the scale 0-100, so with Ollama at a 2-of-4 CPU cap
    the others can still read 100% busy. The room is never smaller than 100 - cap, so an uncapped
    Ollama (a failed `docker update`, or --limit ...=4@0-3) cannot make a sliver of other work
    read as 100%. Others below min_other are returned unscaled, never hot. The default is one CPU,
    or half the room the cap leaves when that is smaller (a big cap, or a 2-CPU host).
    """
    own = cap if own is None else own
    other = max(0.0, busy - own)
    room = 100.0 - min(own, cap)
    if min_other is None:
        min_other = min(100.0 / NCPU, 0.5 * (100.0 - cap))
    if room <= 0 or other < min_other:
        return round(other, 1)
    return round(min(100.0, 100.0 * other / room), 1)


# ---------------------------------------------------------------- docker helpers
class Docker:
    def __init__(self, dry_run: bool = False, runner=subprocess.run):
        self.dry_run = dry_run
        self.runner = runner
        self.ok = True
        self.error = ""
        self.last_missing = False   # the last pause_state() failed because the container is gone

    def _run(self, *args: str, change: bool = True, timeout: float = 30) -> tuple[int, str]:
        cmd = ["docker", *args]
        if change and self.dry_run:
            log("dry-run: " + " ".join(cmd))
            return 0, ""
        try:
            p = self.runner(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 1, type(exc).__name__
        return p.returncode, (p.stdout or "").strip() or (p.stderr or "").strip()

    def running(self) -> dict[str, str]:
        """name -> container id, for running containers. Sets self.ok to whether Docker answered."""
        code, out = self._run("ps", "--format", "{{.Names}} {{.ID}}", change=False)
        self.ok = code == 0
        if code != 0:
            self.error = out[:120]
            return {}
        return dict(line.split(" ", 1) for line in out.splitlines() if " " in line)

    def state(self, name: str) -> str:
        code, out = self._run("inspect", "--format", "{{.State.Status}}", name, change=False)
        return out if code == 0 else "missing"

    def pause_state(self, name: str) -> dict | None:
        """{"paused", "health", "started"} from `docker inspect`; None when Docker or the JSON fails.

        health is the healthcheck status, or "none" when the container has no healthcheck.
        started is State.StartedAt as Unix time (None when missing or unparsable).
        """
        code, out = self._run("inspect", "--format", "{{json .State}}", name, change=False, timeout=PROBE_TIMEOUT_S)
        low = out.lower()
        self.last_missing = code != 0 and ("no such" in low or "not found" in low)
        if code != 0:
            return None
        try:
            st = json.loads(out)
        except ValueError:
            return None
        if not isinstance(st, dict):
            return None
        health = st.get("Health")
        status = health.get("Status") if isinstance(health, dict) else ("none" if health is None else None)
        return {"paused": bool(st.get("Paused")), "health": status or "unknown",
                "started": parse_docker_time(st.get("StartedAt") or "")}

    def processes(self, name: str) -> str | None:
        """`docker top` output (works on a paused container, unlike exec); None on failure."""
        code, out = self._run("top", name, change=False, timeout=PROBE_TIMEOUT_S)
        return out if code == 0 else None

    def cpu_share(self, names: list[str]) -> float | None:
        """These containers' CPU summed, as % of the whole host (CPUPerc / NCPU); None on any failure."""
        if not names:
            return 0.0
        code, out = self._run("stats", "--no-stream", "--format", "{{.Name}} {{.CPUPerc}}", *names, change=False,
                              timeout=PROBE_TIMEOUT_S)
        if code != 0:
            return None
        found: dict[str, float] = {}
        for line in out.splitlines():
            parts = line.split()
            if len(parts) != 2 or parts[0] not in names:
                continue
            try:
                found[parts[0]] = float(parts[1].rstrip("%"))
            except ValueError:
                return None
        if len(found) != len(set(names)):
            return None
        return round(sum(found.values()) / NCPU, 1)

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
        """True when it is not paused any more: unpaused now, "is not paused" (someone else already
        did it), or "no such container/object" (it is gone, so there is nothing left to unpause)."""
        code, out = self._run("unpause", name)
        low = out.lower()
        return code == 0 or any(m in low for m in ("is not paused", "no such container", "no such object"))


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
def backoff(interval: float, failures: int, cap: float = MAX_BACKOFF_S) -> float:
    """Seconds to wait after `failures` Docker failures in a row: interval doubled each time, at most cap."""
    return min(cap, max(interval, 1.0) * (2 ** min(failures - 1, 10)))


def watch(policy: Policy, docker: Docker, limits: dict, pausable: tuple[str, ...], interval: float,
          once: bool = False, sampler: BusySampler | None = None, clock=time.monotonic, sleep=time.sleep,
          wall=time.time, paused_file: str | None = None) -> int:
    # The load average cannot be split per container: here it counts only beside busy-without-pausables.
    policy = dataclasses.replace(policy, load_needs_busy=True)
    sampler = sampler or BusySampler()
    st = State()
    capped: dict[str, str] = {}
    paused_by_me: dict[str, str] = {}   # name -> container id, also kept in paused_file
    by_id: set[str] = set()             # names from an earlier watch's record: unpause by container id
    unpause_failed: set[str] = set()    # names whose failed unpause was logged (retried every sample)
    blocked: dict[str, str] = {}        # last reason key logged per container, so each is logged once
    probe_at: dict[str, float] = {}     # clock() before which a blocked container is not probed again
    recovered = paused_file is None
    stop = {"now": False}

    def on_signal(signum, _frame):
        stop["now"] = True

    if not once:
        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)
    log(f"watching: pause {', '.join(pausable)} above {policy.high_busy}% busy, or load {policy.high_load} "
        f"with {policy.low_busy}% busy, not counting {', '.join(pausable)} ({policy.sustain} samples), "
        f"resume below {policy.low_load} / {policy.low_busy}%, max pause {policy.max_pause_s:.0f}s, "
        f"start grace {policy.start_grace_s:.0f}s, {NCPU} CPUs")
    failures = 0
    try:
        while not stop["now"]:
            running = docker.running()
            if not getattr(docker, "ok", True):
                # Docker is not up yet (boot) or went away: wait longer each time, keep going.
                failures += 1
                wait = backoff(interval, failures)
                if failures == 1 or wait < MAX_BACKOFF_S or failures % 10 == 0:
                    log(f"docker does not answer ({docker.error or 'no output'}); retry in {wait:.0f}s")
                if once:
                    break
                left = wait
                while left > 0 and not stop["now"]:  # 1 s slices so SIGTERM is not held up to 60 s
                    sleep(min(1.0, left))
                    left -= 1.0
                continue
            if failures:
                log(f"docker answers again after {failures} failed tries; re-applying caps")
                failures = 0
                capped.clear()  # the daemon may have restarted: cheap and idempotent to cap again
            if not recovered:
                # A watch killed while it held a pause (SIGKILL, WSL shutdown) left its record here.
                for name, cid in sorted(read_paused(paused_file).items()):
                    info = docker.pause_state(cid)
                    if info is None and getattr(docker, "last_missing", False):
                        log(f"dropped {name} ({cid}) from the paused record: the container is gone")
                    elif info is None or info.get("paused"):
                        if info is not None and docker.unpause(cid):
                            log(f"unpaused {name} ({cid}): paused by an earlier watch that did not exit cleanly")
                        else:   # cannot tell, or the unpause failed: retried below every sample
                            paused_by_me[name] = cid
                            by_id.add(name)
                write_paused(paused_file, paused_by_me)
                recovered = True
            if paused_by_me and not st.paused:
                # unpauses that failed earlier (resume, or an earlier watch's record): retry each sample
                for name in sorted(paused_by_me):
                    if docker.unpause(paused_by_me[name] if name in by_id else name):
                        log(f"unpaused {name}" + (" after a failed try" if name in unpause_failed else ""))
                        del paused_by_me[name]
                        by_id.discard(name)
                        unpause_failed.discard(name)
                    elif name not in unpause_failed:
                        log(f"could not unpause {name}; retrying every {interval:g}s")
                        unpause_failed.add(name)
                write_paused(paused_file, paused_by_me)
            for name, (cpus, cpuset) in limits.items():
                cid = running.get(name)
                if cid and capped.get(name) != cid and docker.limit(name, cpus, cpuset):
                    capped[name] = cid
                    log(f"capped {name}: {cpus} CPU on cores {clamp_cpuset(cpuset)}")
            load, busy = load1(), sampler.sample()
            now = clock()
            live = [n for n in pausable if n in running]
            if not st.paused and live and all(now < probe_at.get(n, now) for n in live):
                # every pausable container was just found unsafe: no stats/inspect/top until it is due
                if busy <= policy.low_busy:
                    st.hot = 0        # a cool sample breaks the run, so --sustain still holds later
                if once:
                    break
                sleep(interval)
                continue
            other = busy
            if not st.paused and busy > policy.low_busy:  # only then can it count as hot: ask docker stats
                caps = sum(limits.get(n, (NCPU, ""))[0] for n in live) * 100.0 / NCPU
                other = busy_excluding(busy, docker.cpu_share(live), caps)
            action = decide(policy, st, load, other, now)
            if action == "pause":
                paused_now = []
                for name in live:
                    if name in paused_by_me or now < probe_at.get(name, now):
                        continue      # ours and still paused (a failed unpause is retried above)
                    info = docker.pause_state(name)
                    key, why = pause_blocker(info, docker.processes(name), wall(), policy.start_grace_s)
                    if key:
                        if blocked.get(name) != key:
                            log(f"not pausing {name}: {why}")
                        blocked[name] = key
                        probe_at[name] = now + reprobe_after(info, wall(), policy.start_grace_s, REPROBE_S)
                    elif docker.pause(name):
                        paused_now.append(name)
                        paused_by_me[name] = running[name]
                        write_paused(paused_file, paused_by_me)
                        blocked.pop(name, None)
                        probe_at.pop(name, None)
                if paused_now:
                    log(f"PAUSE {', '.join(sorted(paused_now))}: load {load:.2f}, busy {busy}% "
                        f"({other}% without {', '.join(pausable)})")
                else:
                    st.paused = False  # nothing was paused: stay hot and look again next sample
            elif action == "resume":
                # by_id only matters with several pausable containers (--pause): a recovered entry that is
                # still stuck when another container is paused and resumed. With one, it is skipped above.
                done = [n for n in sorted(paused_by_me) if docker.unpause(paused_by_me[n] if n in by_id else n)]
                log(f"RESUME {', '.join(done) or '(nothing)'}: load {load:.2f}, busy {busy}%")
                for name in done:
                    del paused_by_me[name]
                    by_id.discard(name)
                for name in sorted(paused_by_me):
                    if name not in unpause_failed:
                        log(f"could not unpause {name}; retrying every {interval:g}s")
                        unpause_failed.add(name)
                write_paused(paused_file, paused_by_me)
            if once:
                break
            sleep(interval)
    finally:
        if paused_by_me:
            for name in sorted(paused_by_me):
                if docker.unpause(paused_by_me[name] if name in by_id else name):
                    log(f"unpaused {name} on exit")
                    del paused_by_me[name]
                else:
                    log(f"could not unpause {name} on exit; the next watch will try again")
            write_paused(paused_file, paused_by_me)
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
               sustain=a.sustain, max_pause_s=a.max_pause, cooldown_s=a.cooldown,
               start_grace_s=getattr(a, "start_grace", Policy.start_grace_s))
    p.validate()
    return p


def main(argv: list[str] | None = None) -> int:
    global _SINK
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
        sp.add_argument("--max-pause", type=float, default=defaults.max_pause_s, help="seconds a pause may last (default %(default)s; a chat waits 95 s at most)")
        sp.add_argument("--cooldown", type=float, default=defaults.cooldown_s, help="no new pause for this long after any resume (default %(default)s)")
        sp.add_argument("--interval", type=float, default=5.0, help="seconds between samples")
        if name == "watch":
            sp.add_argument("--start-grace", type=float, default=defaults.start_grace_s,
                            help="never pause a container that started less than this many seconds ago")
    w = sub.choices["watch"]
    w.add_argument("--limit", action="append", default=[], metavar="NAME=CPUS@CPUSET",
                   help="override a container cap, e.g. lca-core-ollama-1=1@3")
    w.add_argument("--pause", action="append", default=[], metavar="NAME",
                   help="also pause this container under load (core and tunnel are refused)")
    w.add_argument("--dry-run", action="store_true", help="print docker changes instead of making them")
    w.add_argument("--once", action="store_true", help="one sample, then exit")
    w.add_argument("--log", metavar="FILE", help=f"log to FILE instead of stdout, rotated at "
                   f"{LOG_MAX_BYTES // 1024} KB with one old copy (FILE.1)")
    w.add_argument("--lock-file", metavar="FILE", default=None,
                   help="single-instance lock (default ${XDG_STATE_HOME:-~/.local/state}/lca/core-governor.lock)")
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
            limits = parse_limits(a.limit)
            if a.log:
                try:
                    _SINK = RotatingLog(a.log)
                except OSError as exc:
                    print(f"governor: cannot write the log {a.log}: {exc}", file=sys.stderr)
                    return 1
            fd = -1
            if not a.dry_run:  # a dry run changes nothing, so it may run beside the real one
                lock = os.path.expanduser(a.lock_file or default_lock_path())
                try:
                    fd = acquire_lock(lock)
                except OSError as exc:
                    log(f"cannot use the lock file {lock}: {exc}")
                    return 1
                if fd is None:
                    log(f"another watch is already running (pid {lock_holder(lock)}, lock {lock}); exiting")
                    return 0
                if fd == -1:
                    log("no fcntl here: running without the single-instance lock")
            try:
                return watch(policy, Docker(a.dry_run), limits, pausable, a.interval, a.once,
                             paused_file=None if a.dry_run else paused_record_path(lock))
            finally:
                if fd >= 0:
                    os.close(fd)  # releases the lock (the kernel also does this when the process dies)
        cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
        return run(policy, cmd, a.cpus, a.interval)
    except ValueError as exc:
        print(f"governor: {exc}", file=sys.stderr)
        return 2
    finally:
        _SINK = None


if __name__ == "__main__":
    if hasattr(os, "nice"):
        os.nice(10)  # the governor itself stays out of the way
    sys.exit(main())
