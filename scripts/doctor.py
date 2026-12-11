#!/usr/bin/env python3
"""One read-only health check of this checkout and the core pod, with the next command to run.

    python3 scripts/doctor.py            # checklist, no network except 127.0.0.1
    python3 scripts/doctor.py --fetch    # also `git fetch origin main` to see if you are behind
    python3 scripts/doctor.py --json     # one JSON object instead of the checklist

Run it from Windows (PowerShell: `python scripts\\doctor.py`) or inside WSL; checks whose tool
is not there (docker, crontab, ...) say "skip". Standard library only, installs nothing, needs
no admin rights and changes nothing: no docker restart or pull, no file writes.

Checks: git checkout, memory, docker daemon, pod containers, gateway /healthz (inside core),
Ollama models in the pod, data/models.json (LCA AI), deploy/core/.env names, cron jobs,
core governor (scheduled at boot and/or running).
On Windows without Docker (the native core, deploy/windows/setup-native.ps1) the pod rows
become native checks: cloudflared service and its 127.0.0.1:20241/ready, gateway 127.0.0.1:8421/healthz
and Ollama 127.0.0.1:11434/api/tags.
It never prints a secret: deploy/core/.env is read only to see which NAMES are set.

Each line is ok / warn / fail / skip with one fix command. Exit 0 if nothing failed, 1 if any
check failed.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import trained_model  # noqa: E402

COMPOSE = "deploy/core/compose.yml"
DC = ["docker", "compose", "-f", COMPOSE]
HEALTH_URL = "http://127.0.0.1:8421/healthz"
# The gateway binds 127.0.0.1:8421 inside the core container (the pod publishes no ports), so
# /healthz is probed from inside core with its own python, like compose.yml's healthcheck.
# Prints "<status>\n<body>"; exit 3 when nothing answers on the port.
HEALTH_PROBE = (
    "import sys, urllib.error, urllib.request\n"
    "try:\n"
    f"    r = urllib.request.urlopen('{HEALTH_URL}', timeout=5)\n"
    "    s, b = r.status, r.read(4096)\n"
    "except urllib.error.HTTPError as e:\n"
    "    s, b = e.code, e.read(4096)\n"
    "except OSError:\n"
    "    sys.exit(3)\n"
    "print(s)\n"
    "print(b.decode('utf-8', 'replace'))\n"
)
GATEWAY_EXEC = DC + ["exec", "-T", "core", "python", "-c", HEALTH_PROBE]
GIB = 1024 ** 3
WSL_CAP = 5 * GIB          # deploy/core/wslconfig.example
FREE_MIN = 1 * GIB
ALLOWED_MODELS = trained_model.STOCK_MODELS
# Operator-released fine-tunes (LCA AI and the suite): 1.5b/0.5b only, checked at release time.
# A dated tag such as lca-tech:20261210-0000007b is not a "7b" model.
TRAINED_PREFIXES = ("lca-ai:", *(f"{n}:" for n in trained_model.SUITE_NAMES))
REQUIRED_ENV = ("TUNNEL_TOKEN",)  # must be non-empty; the other .env.example names have defaults
GOOGLE_ENV = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REDIRECT_URI")
CRON_FALLBACK = {
    "quota_rollover.py":
        "5 15 * * 3 cd ~/9nammon-git && python3 scripts/quota_rollover.py >> ~/lca-quota.log 2>&1",
    "model_refresh.py":
        "0 15 * * 3 cd ~/9nammon-git && python3 scripts/model_refresh.py weekly --inbox ~/lca-models"
        " --base qwen2.5-coder:1.5b --apply >> ~/lca-model.log 2>&1",
}
GOVERNOR_CRON = "@reboot cd ~/9nammon-git && python3 scripts/core_governor.py watch --log ~/lca-governor.log"
OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"
# Native Windows core (deploy/windows/setup-native.ps1): no Docker, all on loopback.
OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"
TUNNEL_READY_URL = "http://127.0.0.1:20241/ready"
NATIVE_MODEL = "qwen2.5-coder:1.5b"
NATIVE_START = 'Start-ScheduledTask -TaskName "LCA Core"'
NATIVE_LOG = r"%USERPROFILE%\lca\core.log"


def res(name, status, detail, fix=""):
    return {"check": name, "status": status, "detail": detail, "fix": fix}


# ---------------------------------------------------------------- real I/O (replaced in tests)

def real_run(argv, timeout=20):
    """(exit code, stdout). 127 when the program is not installed, 124 on timeout."""
    if shutil.which(argv[0]) is None:
        return 127, ""
    try:
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL)  # localised sc/wmic output
    except subprocess.TimeoutExpired:
        return 124, ""
    except OSError:
        return 127, ""
    return p.returncode, p.stdout or ""


GET_MAX = 64 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A 3xx is returned as an HTTPError with its own code, never followed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def loopback_url(url):
    """True only for http://127.0.0.1[:port]/... with no user or password."""
    try:
        u = urllib.parse.urlsplit(url)
        return (u.scheme == "http" and u.hostname == "127.0.0.1" and u.username is None
                and u.password is None and (u.port is None or u.port > 0))
    except ValueError:
        return False


def real_get(url, timeout=3):
    """(HTTP status, body text) for a loopback GET; (None, "") when nothing answers.

    No proxy (env vars ignored), no redirects, at most 64 KiB of body.
    """
    if not loopback_url(url):
        raise ValueError("doctor only probes http://127.0.0.1")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(url, timeout=timeout) as r:
            return r.status, r.read(GET_MAX).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            body = e.read(GET_MAX).decode("utf-8", "replace")
        except (OSError, http.client.HTTPException):
            body = ""
        return e.code, body
    except (OSError, ValueError, http.client.HTTPException):
        return None, ""


def real_read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


# ---------------------------------------------------------------- checks

def check_git(run, fetch=False):
    name = "git checkout"
    code, out = run(["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"])
    if code == 127:
        return res(name, SKIP, "git is not installed here")
    if code != 0:
        return res(name, SKIP, "this folder is not a git checkout")
    branch = out.strip()
    note = ""
    if fetch:
        fcode, _ = run(["git", "-C", str(ROOT), "fetch", "--quiet", "origin", "main"])
        if fcode != 0:
            note = " (fetch failed: showing the last known origin/main)"
    code, out = run(["git", "-C", str(ROOT), "rev-list", "--count", "HEAD..origin/main"])
    if code != 0 or not out.strip().isdigit():
        return res(name, WARN, f"branch {branch}; origin/main unknown{note}",
                   "python scripts/doctor.py --fetch")
    behind = int(out.strip())
    hint = "" if fetch else " (as of the last fetch; add --fetch to check now)"
    if behind:
        return res(name, WARN, f"branch {branch}, {behind} commit(s) behind origin/main{hint}{note}",
                   "python scripts/update_checkout.py --apply")
    return res(name, OK, f"branch {branch}, up to date with origin/main{hint}{note}")


def _meminfo(text):
    vals = {}
    for line in text.splitlines():
        m = re.match(r"(\w+):\s+(\d+)\s*kB", line)
        if m:
            vals[m.group(1)] = int(m.group(2)) * 1024
    return vals.get("MemTotal"), vals.get("MemAvailable", vals.get("MemFree"))


def check_memory(run, read, platform=sys.platform):
    name = "memory"
    wsl = False
    if platform.startswith("linux"):
        text = read("/proc/meminfo")
        if not text:
            return res(name, SKIP, "/proc/meminfo not readable")
        total, free = _meminfo(text)
        wsl = "microsoft" in (read("/proc/version") or "").lower()
    elif platform.startswith("win"):
        code, out = run(["wmic", "OS", "get", "TotalVisibleMemorySize,FreePhysicalMemory", "/value"])
        if code != 0:
            return res(name, SKIP, "wmic not available; run this inside WSL for the memory check")
        kv = dict(re.findall(r"(\w+)=(\d+)", out))
        total = int(kv["TotalVisibleMemorySize"]) * 1024 if "TotalVisibleMemorySize" in kv else None
        free = int(kv["FreePhysicalMemory"]) * 1024 if "FreePhysicalMemory" in kv else None
    else:
        return res(name, SKIP, f"no memory probe for {platform}")
    if not total or free is None:
        return res(name, SKIP, "could not read total/free memory")
    where = "WSL" if wsl else ("Windows" if platform.startswith("win") else "this machine")
    detail = f"{where}: {total / GIB:.1f} GB total, {free / GIB:.1f} GB free"
    if free < FREE_MIN:
        return res(name, WARN, detail + " (under 1 GB free: chats may fall back or fail)",
                   "close browser tabs/apps, then: docker compose -f deploy/core/compose.yml restart ollama")
    if wsl and total > WSL_CAP + GIB // 4:
        return res(name, WARN, detail + " (WSL is not capped at 5 GB; Windows may run short)",
                   r"copy deploy\core\wslconfig.example to %UserProfile%\.wslconfig, then in PowerShell: wsl --shutdown")
    return res(name, OK, detail)


def check_docker(run):
    code, _ = run(["docker", "info", "--format", "{{.ServerVersion}}"])
    if code == 127:
        return res("docker", SKIP, "docker is not installed here (run this inside WSL for pod checks)")
    if code != 0:
        return res("docker", FAIL, "the Docker daemon does not answer",
                   "start Docker Desktop (or in WSL: sudo service docker start), then run this again")
    return res("docker", OK, "daemon reachable")


def _parse_ps(out):
    out = out.strip()
    if not out:
        return []
    try:
        doc = json.loads(out)
        return doc if isinstance(doc, list) else [doc]
    except ValueError:
        rows = []
        for line in out.splitlines():
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
        return rows


def check_pod(run, docker_ok=True):
    name = "pod containers"
    if not docker_ok:
        return res(name, SKIP, "needs a running Docker daemon")
    code, out = run(DC + ["--profile", "ollama", "ps", "--all", "--format", "json"])
    if code != 0:
        return res(name, FAIL, "docker compose ps failed (is deploy/core/.env there with TUNNEL_TOKEN?)",
                   "cd deploy/core && docker compose ps")
    rows = {r.get("Service"): r for r in _parse_ps(out) if isinstance(r, dict)}
    if not rows:
        return res(name, FAIL, "the pod is not running", "bash scripts/deploy_core.sh")
    bad, parts = [], []
    for svc in ("core", "tunnel", "ollama"):
        r = rows.get(svc)
        if r is None:
            if svc != "ollama":
                bad.append(svc)
            parts.append(f"{svc}=absent")
            continue
        state, health = (r.get("State") or "?").lower(), (r.get("Health") or "").lower()
        parts.append(f"{svc}={state}" + (f"/{health}" if health else ""))
        if state != "running" or health == "unhealthy":
            bad.append(svc)
    detail = ", ".join(parts)
    if bad:
        return res(name, FAIL, detail, "bash scripts/deploy_core.sh   (logs: docker compose -f "
                   f"{COMPOSE} logs --tail 50 {bad[0]})")
    if any("starting" in p for p in parts):
        return res(name, WARN, detail + " (still starting; the i3 can take a few minutes)",
                   "python3 scripts/doctor.py   (again in 3 minutes)")
    if "ollama" not in rows:
        return res(name, WARN, detail + " (no Ollama in the pod)",
                   "set COMPOSE_PROFILES=ollama in deploy/core/.env, then: bash scripts/deploy_core.sh")
    return res(name, OK, detail)


def check_gateway(run, docker_ok=True):
    name = "gateway /healthz"
    if not docker_ok:
        return res(name, SKIP, "the gateway runs inside the core container; needs Docker (see above)")
    code, out = run(GATEWAY_EXEC)
    if code == 127:
        return res(name, SKIP, "docker is not installed here (run this inside WSL for pod checks)")
    if code == 3:
        return res(name, FAIL, f"core is up but nothing answers on {HEALTH_URL} inside it",
                   f"docker compose -f {COMPOSE} logs --tail 50 core")
    status_line, _, body = out.strip().partition("\n")
    if code != 0 or not status_line.strip().isdigit():
        return res(name, FAIL, "could not run the check inside the core container (is core running?)",
                   f"docker compose -f {COMPOSE} ps core   then: bash scripts/deploy_core.sh")
    status = int(status_line.strip())
    label = ""
    try:
        doc = json.loads(body)
        if isinstance(doc, dict) and isinstance(doc.get("status"), str):
            label = f" status={doc['status'][:20]}"
    except ValueError:
        pass
    if status == 200:
        return res(name, OK, f"HTTP 200{label}")
    return res(name, FAIL, f"HTTP {status}{label} (key store unreadable or chat slot stuck)",
               f"docker compose -f {COMPOSE} logs --tail 50 core   then: bash scripts/watchdog_core.sh")


def _size_b(tag):
    m = re.search(r":(?:.*?[-_])?(\d+(?:\.\d+)?)b\b", tag.lower())
    return float(m.group(1)) if m else None


def check_models(run, docker_ok=True):
    name = "ollama models"
    if not docker_ok:
        return res(name, SKIP, "needs a running Docker daemon")
    code, out = run(DC + ["--profile", "ollama", "exec", "-T", "ollama", "ollama", "list"])
    if code != 0:
        return res(name, SKIP, "Ollama is not running in the pod")
    tags = [ln.split()[0] for ln in out.strip().splitlines()[1:] if ln.strip()]
    big = [t for t in tags if not t.startswith(TRAINED_PREFIXES) and (_size_b(t) or 0) >= 7]
    stock = [t for t in tags if t in ALLOWED_MODELS]
    lca = [t for t in tags if t.startswith(TRAINED_PREFIXES)]
    detail = "models: " + (", ".join(tags) or "none")
    if big:
        return res(name, WARN, detail + f" ({', '.join(big)} is too big for this 8 GB host)",
                   f"docker compose -f {COMPOSE} exec -T ollama ollama rm {big[0]}")
    if not stock:
        return res(name, WARN, detail + " (no qwen2.5-coder:1.5b or 0.5b)",
                   f"docker compose -f {COMPOSE} exec -T ollama ollama pull qwen2.5-coder:1.5b")
    if lca:
        detail += f" (LCA AI: {', '.join(lca)})"
    return res(name, OK, detail)


def _health_fields(body):
    """{status, model_backend, store} as short words from a /healthz body; missing ones are ""."""
    try:
        doc = json.loads(body)
    except ValueError:
        doc = None
    doc = doc if isinstance(doc, dict) else {}
    out = {}
    for k in ("status", "model_backend", "store"):
        v = doc.get(k)
        out[k] = re.sub(r"[^A-Za-z0-9_-]", "", v)[:20] if isinstance(v, str) else ""
    return out


def check_native_gateway(get):
    name = "gateway /healthz"
    fix = f"{NATIVE_START}   (log: {NATIVE_LOG})"
    status, body = get(HEALTH_URL)
    if status is None:
        return res(name, FAIL, f"nothing answers on {HEALTH_URL} (native core)", fix)
    # The gateway answers 200 ok/degraded and 503 fail/draining (app_server.example.py health()).
    f = _health_fields(body)
    label = f["status"]
    shown = f" status={label}" if label else ""
    if status == 200 and label == "ok":
        return res(name, OK, f"HTTP 200{shown} (native core)")
    if status == 200 and label == "degraded":
        return res(name, WARN, f"HTTP 200{shown} (model_backend={f['model_backend'] or '?'}, "
                   f"store={f['store'] or '?'})",
                   "start Ollama from the Start menu (or: ollama serve), then run this again")
    if status == 503 and label == "draining":
        return res(name, WARN, f"HTTP 503{shown} (stopping or restarting; check again in 2 minutes)",
                   "python scripts/doctor.py   (again in 2 minutes)")
    return res(name, FAIL, f"HTTP {status}{shown} (key store unreadable, chat slot stuck, "
               "or not the gateway)", fix)


def check_native_models(get):
    name = "ollama models"
    status, body = get(OLLAMA_TAGS_URL)
    if status is None:
        return res(name, FAIL, "Ollama does not answer on 127.0.0.1:11434",
                   "start Ollama from the Start menu (or: ollama serve), then run this again")
    try:
        doc = json.loads(body) if status == 200 else None
        tags = [m["name"] for m in doc["models"] if isinstance(m.get("name"), str)]
    except (ValueError, TypeError, KeyError, AttributeError):
        return res(name, FAIL, f"Ollama answered HTTP {status} without a model list",
                   "restart Ollama, then run this again")
    big = [t for t in tags if not t.startswith(TRAINED_PREFIXES) and (_size_b(t) or 0) >= 7]
    lca = [t for t in tags if t.startswith(TRAINED_PREFIXES)]
    detail = "models: " + (", ".join(tags) or "none")
    if big:  # WARN, as in check_models: it only wastes disk until something loads it
        return res(name, WARN, detail + f" ({', '.join(big)} is too big for this 8 GB host)",
                   f"ollama rm {big[0]}")
    # FAIL, not WARN as in check_models: setup-native.ps1 makes qwen2.5-coder:1.5b the base,
    # and the gateway falls back to it, so without it chat has no model to fall back to.
    if NATIVE_MODEL not in tags:
        return res(name, FAIL, detail + f" (no {NATIVE_MODEL})", f"ollama pull {NATIVE_MODEL}")
    if lca:
        detail += f" (LCA AI: {', '.join(lca)})"
    return res(name, OK, detail)


SC_RUNNING = 4  # SERVICE_RUNNING; sc prints a localised word after it


def sc_state(out):
    """The numeric service state from `sc query` output, or None. Reads the number, not the word."""
    lines = out.splitlines()
    for ln in lines:
        m = re.match(r"\s*STATE\s*:\s*(\d+)\b", ln, re.IGNORECASE)
        if m:
            return int(m.group(1))
    # localised field names: the state is the "<label> : <1-7> <word>" line (TYPE is 10/20/110)
    for ln in lines:
        m = re.match(r"\s*\S[^:]*:\s*([1-7])\s+\S", ln)
        if m:
            return int(m.group(1))
    return None


def check_native_tunnel(run, get, platform=sys.platform):
    name = "tunnel (cloudflared)"
    if platform != "win32":
        return res(name, SKIP, "no Docker and not Windows: the native tunnel check runs on Windows")
    code, out = run(["sc", "query", "cloudflared"])
    if code == 127:
        return res(name, SKIP, "sc is not available here")
    start = "Start-Service cloudflared   (admin PowerShell; if missing: deploy/windows/setup-native.ps1)"
    if code == 124:
        return res(name, FAIL, "sc timed out", start)
    state = sc_state(out)
    if code != 0 or state != SC_RUNNING:
        if code != 0:
            what = f"sc query exit {code} (service not installed?)"
        else:
            what = f"service state {state}" if state is not None else "service state unknown"
        return res(name, FAIL, f"cloudflared: {what}", start)
    status, _ = get(TUNNEL_READY_URL)
    if status == 200:
        return res(name, OK, "service RUNNING, /ready 200")
    if status is None:
        return res(name, WARN, "service RUNNING; metrics on 127.0.0.1:20241 do not answer",
                   "Restart-Service cloudflared   (admin PowerShell)")
    return res(name, FAIL, f"service RUNNING but /ready answers HTTP {status} (no connection to Cloudflare)",
               "Restart-Service cloudflared   (admin PowerShell)")


def check_trained_model(read, data_dir):
    name = "data/models.json"
    path = trained_model.models_file(data_dir)
    raw = read(path)
    if raw is None:
        return res(name, OK, "absent: stock models only (LCA AI not released)")
    rec = trained_model.parse(raw)
    if rec is None:
        return res(name, WARN, f"{path} is invalid; the gateway ignores it (stock models only)",
                   "python3 scripts/model_refresh.py rollback --apply")
    parts = [f"LCA AI {rec['tag']} on {rec['base']}" + (" (default)" if rec["default"] else "")] if rec["tag"] else []
    parts += [f"{e['tag']} on {e['base']}" + (" (default)" if e["default"] else "")
              for e in rec.get("suite", {}).values()]
    return res(name, OK, "; ".join(parts))


def env_names(text):
    """{NAME: has a non-empty value}. Values are looked at only to test emptiness, never kept."""
    names = {}
    for line in text.replace("\r", "").splitlines():
        m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", line)
        if m and not line.lstrip().startswith("#"):
            names[m.group(1)] = bool(m.group(2).strip().strip("'\""))
    return names


def check_env(read):
    name = "deploy/core/.env"
    env = read(ROOT / "deploy" / "core" / ".env")
    if env is None:
        return res(name, FAIL, "missing",
                   "cd deploy/core && cp .env.example .env   then fill in TUNNEL_TOKEN and run: "
                   "python3 scripts/fix_core_env.py")
    have = env_names(env)
    expected = list(env_names(read(ROOT / "deploy" / "core" / ".env.example") or ""))
    empty = [n for n in REQUIRED_ENV if not have.get(n)]
    if empty:
        return res(name, FAIL, f"{', '.join(empty)} missing or empty",
                   "edit deploy/core/.env, then: python3 scripts/fix_core_env.py")
    missing = [n for n in expected if n not in have]
    g = [have.get(n, False) for n in GOOGLE_ENV]
    notes = []
    if missing:
        notes.append("not listed (defaults used): " + ", ".join(missing))
    if any(g) and not all(g):
        notes.append("Google sign-in stays off until all of " + ", ".join(GOOGLE_ENV) + " are set")
    if notes:
        return res(name, WARN, "; ".join(notes), "python3 scripts/fix_core_env.py")
    return res(name, OK, f"{len(have)} names set, TUNNEL_TOKEN present (values not shown)")


def cron_line(read, script):
    text = read(ROOT / "scripts" / script) or ""
    for line in text.splitlines():
        if re.match(r"\s+[\d*]+ [\d*]+ [\d*]+ [\d*]+ [\d*]+ cd .*scripts/" + re.escape(script), line):
            return line.strip()
    return CRON_FALLBACK[script]


def check_cron(run, read):
    name = "cron jobs"
    code, out = run(["crontab", "-l"])
    if code == 127:
        return res(name, SKIP, "crontab is not installed here (cron runs inside WSL)")
    if code != 0:
        out = ""  # "no crontab for <user>"
    missing = [s for s in CRON_FALLBACK if not any(
        s in ln and not ln.lstrip().startswith("#") for ln in out.splitlines())]
    if missing:
        lines = " ; ".join(cron_line(read, s) for s in missing)
        return res(name, WARN, "no cron line for " + ", ".join(missing),
                   "crontab -e   and add: " + lines)
    return res(name, OK, "quota_rollover.py and model_refresh.py are scheduled")


def governor_lock_path(environ=None):
    """Same path as scripts/core_governor.py default_lock_path() (tested)."""
    environ = os.environ if environ is None else environ
    base = environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "lca", "core-governor.lock")


def governor_pid(read, environ=None):
    """pid of a live `core_governor.py watch`, from its lock file and /proc; None if none is alive.

    Read-only: the lock file is read, never locked or written. A pid left behind by a killed
    governor does not count unless that pid is still a core_governor.py watch process.
    """
    pid = (read(governor_lock_path(environ)) or "").strip()
    if not pid.isdigit():
        return None
    cmdline = read(f"/proc/{pid}/cmdline") or ""
    words = cmdline.replace("\0", " ").split()
    if any(w.endswith("core_governor.py") for w in words) and "watch" in words:
        return int(pid)
    return None


def check_governor(run, read, environ=None):
    name = "core governor"
    pid = governor_pid(read, environ)
    code, out = run(["crontab", "-l"])
    if code == 127:
        if pid:
            return res(name, OK, f"watch running (pid {pid})")
        return res(name, SKIP, "crontab is not installed here (the governor runs inside WSL)")
    if code != 0:
        out = ""  # "no crontab for <user>"
    scheduled = any("core_governor.py watch" in ln and not ln.lstrip().startswith("#")
                    for ln in out.splitlines())
    if scheduled and pid:
        return res(name, OK, f"scheduled in cron and running (pid {pid})")
    if pid:
        return res(name, OK, f"watch running (pid {pid}); not in cron (fine if the Windows task starts it)")
    if scheduled:
        return res(name, WARN, "in cron but not running (is the cron service started at WSL boot?)",
                   "sudo service cron start   then: cd ~/9nammon-git && nohup python3 scripts/core_governor.py "
                   "watch --log ~/lca-governor.log >/dev/null 2>&1 &   (boot setup: deploy/README.md)")
    return res(name, WARN, "core_governor.py watch is not scheduled at boot and not running",
               "crontab -e   and add: " + GOVERNOR_CRON + "   (and start cron at WSL boot: deploy/README.md)")


# ---------------------------------------------------------------- report

def run_all(run=real_run, read=real_read, fetch=False,
            platform=sys.platform, data_dir=ROOT / "deploy" / "core" / "data", get=real_get):
    results = [check_git(run, fetch), check_memory(run, read, platform)]
    docker = check_docker(run)
    if docker["status"] == FAIL and platform == "win32":
        # Docker Desktop installed but stopped: setup-native.ps1 runs the core without it, so the
        # native rows below decide (a stopped native gateway still FAILs there).
        docker = res("docker", SKIP, "Docker does not answer; checking the native Windows core instead")
    results.append(docker)
    if docker["status"] == SKIP and platform == "win32":  # no Docker on Windows: the native core
        results.append(check_native_tunnel(run, get, platform))
        results.append(check_native_gateway(get))
        results.append(check_native_models(get))
    else:
        docker_ok = docker["status"] == OK
        results.append(check_pod(run, docker_ok))
        results.append(check_gateway(run, docker_ok))
        results.append(check_models(run, docker_ok))
    results.append(check_trained_model(read, data_dir))
    results.append(check_env(read))
    results.append(check_cron(run, read))
    results.append(check_governor(run, read))
    return results


def summary(results):
    counts = {s: sum(r["status"] == s for r in results) for s in (OK, WARN, FAIL, SKIP)}
    return {"ok": counts[FAIL] == 0, "counts": counts, "checks": results}


def render(results):
    lines = ["LCA doctor (read-only)", ""]
    for r in results:
        lines.append(f"[{r['status'].upper():4}] {r['check']}: {r['detail']}")
        if r["fix"] and r["status"] in (WARN, FAIL):
            lines.append(f"       fix: {r['fix']}")
    c = summary(results)["counts"]
    lines += ["", f"{c[OK]} ok, {c[WARN]} warn, {c[FAIL]} fail, {c[SKIP]} skip"]
    return "\n".join(lines)


def main(argv=None, run=real_run, read=real_read, out=None,
         platform=sys.platform, get=real_get):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    p.add_argument("--json", action="store_true", help="print one JSON object")
    p.add_argument("--fetch", action="store_true", help="git fetch origin main first (network)")
    p.add_argument("--data-dir", type=Path, default=ROOT / "deploy" / "core" / "data")
    a = p.parse_args(argv)
    out = out or sys.stdout
    results = run_all(run, read, a.fetch, platform, a.data_dir, get)
    if a.json:
        out.write(json.dumps(summary(results), ensure_ascii=False) + "\n")
    else:
        out.write(render(results) + "\n")
    return 0 if summary(results)["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
