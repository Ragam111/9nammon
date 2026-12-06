#!/usr/bin/env python3
"""What is installed on this machine, against what the repo pins. Read-only, stdlib only.

    python3 scripts/audit_deps.py                 # Markdown report on stdout
    python3 scripts/audit_deps.py --out reports/deps.md

Covers: tools (python, git, docker, compose, node, npm, lftp, sqlite3, ollama), Python
packages against requirements.txt, each app's npm packages against its package.json, and the
Docker images the core pod uses. Run it before moving to a new server: every "missing" or
"differs" row is something to install or pin there. It prints versions only: no environment
variables, paths under $HOME beyond the repo, or file contents.
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = {
    "python3": ["python3", "--version"],
    "git": ["git", "--version"],
    "docker": ["docker", "--version"],
    "docker compose": ["docker", "compose", "version", "--short"],
    "node": ["node", "--version"],
    "npm": ["npm", "--version"],
    "lftp": ["lftp", "--version"],
    "sqlite3": ["sqlite3", "--version"],
    "ollama": ["ollama", "--version"],
}
PIN = re.compile(r"^\s*([A-Za-z0-9_.-]+)(\[[^\]]*\])?\s*==\s*([^\s;#]+)")


def run(cmd: list[str], timeout: int = 15) -> str | None:
    if shutil.which(cmd[0]) is None:
        return None
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    text = (out.stdout or out.stderr).strip().splitlines()
    return text[0].strip() if out.returncode == 0 and text else None


def tools() -> list[tuple[str, str]]:
    return [(name, run(cmd) or "missing") for name, cmd in TOOLS.items()]


def requirement_pins(path: Path) -> dict[str, str]:
    pins = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            m = PIN.match(line)
            if m:
                pins[m.group(1).lower().replace("_", "-")] = m.group(3)
    return pins


def python_rows(pins: dict[str, str], installed=None) -> list[tuple[str, str, str, str]]:
    if installed is None:
        installed = {}
        for dist in metadata.distributions():
            name = (dist.metadata.get("Name") or "").lower().replace("_", "-")
            if name:
                installed[name] = dist.version
    rows = []
    for name, want in sorted(pins.items()):
        have = installed.get(name)
        rows.append((name, want, have or "—", "ok" if have == want else ("missing" if have is None else "differs")))
    return rows


def npm_rows(hub: Path) -> list[tuple[str, str, str, str]]:
    pkg = hub / "package.json"
    if not pkg.is_file():
        return []
    spec = json.loads(pkg.read_text(encoding="utf-8"))
    rows = []
    for section in ("dependencies", "devDependencies"):
        for name, want in sorted(spec.get(section, {}).items()):
            meta = hub / "node_modules" / name / "package.json"
            have = json.loads(meta.read_text(encoding="utf-8")).get("version") if meta.is_file() else None
            want_v = want.lstrip("^~=")
            status = "ok" if have == want_v else ("missing" if have is None else "differs")
            rows.append((name, want, have or "—", status))
    return rows


def node_apps() -> list[tuple[str, Path]]:
    """(name relative to apps/, folder) for each package.json under apps/, outside node_modules."""
    found = []
    for pkg in sorted((ROOT / "apps").glob("**/package.json")):
        rel = pkg.parent.relative_to(ROOT / "apps")
        if "node_modules" not in rel.parts and len(rel.parts) <= 3:
            found.append((rel.as_posix(), pkg.parent))
    return found


def compose_images(compose: Path) -> list[tuple[str, str]]:
    if not compose.is_file():
        return []
    names = re.findall(r"^\s*image:\s*([^\s#]+)", compose.read_text(encoding="utf-8"), re.MULTILINE)
    out = []
    for image in names:
        present = run(["docker", "image", "inspect", "--format", "{{.Id}}", image])
        out.append((image, present[:19] if present else "not pulled/built"))
    return out


def table(head: tuple[str, ...], rows) -> str:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(str(c).replace("|", "\\|") for c in r) + " |" for r in rows]
    return "\n".join(lines)


def report() -> tuple[str, int]:
    py = python_rows(requirement_pins(ROOT / "requirements.txt"))
    npm = [(f"{app}: {r[0]}", *r[1:]) for app, d in node_apps() for r in npm_rows(d)]
    problems = sum(1 for r in py + npm if r[3] != "ok")
    parts = [
        "# Dependency audit",
        "",
        (f"Machine: {platform.system()} {platform.release()} ({platform.machine()}), "
         f"Python {platform.python_version()}"),
        "",
        "## Tools",
        table(("tool", "version"), tools()),
        "",
        "## Python packages (requirements.txt)",
        table(("package", "pinned", "installed", "status"), py) if py else "_no pins found_",
        "",
        "Note: the core container installs its own packages (deploy/core/Dockerfile); this table is",
        "the host Python, used by the scripts and tests.",
        "",
        "## npm packages (every apps/**/package.json)",
        table(("app: package", "wanted", "installed", "status"), npm) if npm else "_no package.json_",
        "",
        "## Core pod images (deploy/core/compose.yml)",
        table(("image", "local id"), compose_images(ROOT / "deploy" / "core" / "compose.yml")),
        "",
        (f"**{problems} package(s) missing or different.** Install on a new server with "
         "`pip install -r requirements.txt` and `npm ci` in each app folder above."),
    ]
    return "\n".join(parts) + "\n", problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", help="write the report here instead of stdout")
    ap.add_argument("--strict", action="store_true", help="exit 1 if any package is missing or differs")
    a = ap.parse_args(argv)
    text, problems = report()
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"wrote {a.out} ({problems} package issue(s))")
    else:
        sys.stdout.write(text)
    return 1 if a.strict and problems else 0


if __name__ == "__main__":
    sys.exit(main())
