#!/usr/bin/env python3
"""Release the operator's own trained model ("LCA AI") to the pod's Ollama, weekly or by hand.

    python3 scripts/model_refresh.py check  PATH.gguf --base qwen2.5-coder:1.5b
    python3 scripts/model_refresh.py release PATH.gguf --base qwen2.5-coder:1.5b [--default] --apply
    python3 scripts/model_refresh.py weekly --inbox ~/lca-models --base qwen2.5-coder:1.5b --apply
    python3 scripts/model_refresh.py rollback --apply
    python3 scripts/model_refresh.py off --apply

Without --apply every command only prints what it would run (dry run).

release:
  1. checks the file: GGUF magic bytes, at most 2 GiB, base qwen2.5-coder 1.5b or 0.5b only
     (CLAUDE.md host limit: nothing bigger runs on the i3)
  2. copies it into the ollama container (docker compose cp), builds a Modelfile that takes the
     chat template and parameters of the base model, and creates lca-ai:<date>-<sha8>
  3. smoke test: one short prompt must answer; otherwise lca-ai:latest stays where it was
  4. points lca-ai:latest at the new tag, keeps the previous one for rollback, removes older ones
  5. writes <data-dir>/data/models.json; the gateway picks it up on the next request
     (no restart, no compose change). --default makes LCA AI the default chat model.

weekly: the newest *.gguf in --inbox, released only if it differs from the current one.
Cron inside WSL, Wednesday 15:00 Asia/Bangkok (if `date` prints +07):

    0 15 * * 3 cd ~/9nammon-git && python3 scripts/model_refresh.py weekly --inbox ~/lca-models --base qwen2.5-coder:1.5b --apply >> ~/lca-model.log 2>&1

(on a UTC clock use `0 8 * * 3`). Use --ollama-host for a desktop Ollama outside Docker.
Prints one JSON line at the end. Exit 0 done or nothing new, 1 a step failed, 2 bad input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import trained_model  # noqa: E402

MAX_GGUF_BYTES = 2 * 1024 ** 3
GGUF_MAGIC = b"GGUF"
IMPORT_DIR = "/root/.ollama/lca-import"     # inside the ollama container (its model volume)
LATEST = "lca-ai:latest"
KEEP_TEMPLATE = ("TEMPLATE", "SYSTEM", "PARAMETER", "LICENSE")
SMOKE_PROMPT = "Reply with the single word OK."
BKK = timezone(timedelta(hours=7))


class StepError(RuntimeError):
    pass


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_gguf(path: Path, base: str) -> dict:
    """Raise ValueError unless the file is a small GGUF built on an allowed base."""
    if base not in trained_model.ALLOWED_BASES:
        raise ValueError(f"base must be one of {', '.join(trained_model.ALLOWED_BASES)}")
    if path.suffix.lower() != ".gguf" or not path.is_file():
        raise ValueError(f"not a .gguf file: {path.name}")
    size = path.stat().st_size
    if size > MAX_GGUF_BYTES:
        raise ValueError(f"{path.name} is {size / 1024 ** 3:.1f} GiB; the i3 limit is 2 GiB (1.5b/0.5b only)")
    with path.open("rb") as f:
        if f.read(4) != GGUF_MAGIC:
            raise ValueError(f"{path.name} is not a GGUF file")
    return {"file": path.name, "bytes": size, "sha256": sha256_of(path), "base": base}


class Ollama:
    """Runs (or, in a dry run, prints) ollama commands in the pod or on the host."""

    def __init__(self, apply: bool, host: bool, compose_file: Path, run=subprocess.run, log=print):
        self.apply, self.host, self.compose, self.run_fn, self.log = apply, host, compose_file, run, log

    def _cmd(self, args: list) -> list:
        if self.host:
            return ["ollama", *args]
        return ["docker", "compose", "-f", str(self.compose), "exec", "-T", "ollama", "ollama", *args]

    def run(self, args: list, *, timeout: int = 600, capture: bool = False, dry_value: str = "") -> str:
        cmd = self._cmd(args)
        self.log("+ " + shlex.join(cmd))
        if not self.apply:
            return dry_value
        out = self.run_fn(cmd, capture_output=True, text=True, timeout=timeout)
        if out.returncode != 0:
            raise StepError(f"{args[0]} failed: {(out.stderr or '').strip()[:200]}")
        return out.stdout if capture else ""

    def put(self, src: Path, name: str) -> str:
        """Make ``src`` readable by ollama; returns the path ollama sees."""
        if self.host:
            return str(src.resolve())
        dest = f"{IMPORT_DIR}/{name}"
        for cmd in (["docker", "compose", "-f", str(self.compose), "exec", "-T", "ollama", "mkdir", "-p", IMPORT_DIR],
                    ["docker", "compose", "-f", str(self.compose), "cp", str(src), f"ollama:{dest}"]):
            self.log("+ " + shlex.join(cmd))
            if self.apply:
                out = self.run_fn(cmd, capture_output=True, text=True, timeout=1800)
                if out.returncode != 0:
                    raise StepError(f"copy failed: {(out.stderr or '').strip()[:200]}")
        return dest


def modelfile(base_modelfile: str, gguf_path: str) -> str:
    """FROM the new weights, with the base model's chat template and parameters."""
    keep, block = [], False
    for line in base_modelfile.splitlines():
        word = line.split(" ", 1)[0].upper()
        if block:
            keep.append(line)
            if line.rstrip().endswith('"""'):
                block = False
            continue
        if word in KEEP_TEMPLATE:
            keep.append(line)
            rest = line.split(" ", 1)[1] if " " in line else ""
            if rest.startswith('"""') and not (len(rest) > 3 and rest.rstrip().endswith('"""')):
                block = True
    return f"FROM {gguf_path}\n" + "\n".join(keep) + "\n"


def write_record(data_dir: Path, record: dict | None) -> None:
    path = trained_model.models_file(data_dir)
    if record is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".models-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_record(data_dir: Path) -> dict | None:
    try:
        return json.loads(trained_model.models_file(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def release(gguf: Path, base: str, *, make_default: bool, data_dir: Path, ollama: Ollama,
            now: datetime | None = None) -> dict:
    info = check_gguf(gguf, base)
    now = (now or datetime.now(BKK)).astimezone(BKK)
    tag = f"lca-ai:{now:%Y%m%d}-{info['sha256'][:8]}"
    current = read_record(data_dir) or {}
    if current.get("sha256") == info["sha256"]:
        return {"ok": True, "action": "unchanged", "tag": current.get("released_tag")}

    dest = ollama.put(gguf, f"{tag.split(':')[1]}.gguf")
    base_mf = ollama.run(["show", "--modelfile", base], capture=True, timeout=120,
                         dry_value='TEMPLATE """{{ .Prompt }}"""\n')
    with tempfile.TemporaryDirectory() as tmp:
        mf_local = Path(tmp) / "Modelfile"
        mf_local.write_text(modelfile(base_mf, dest), encoding="utf-8")
        mf_seen = ollama.put(mf_local, f"{tag.split(':')[1]}.Modelfile")
        ollama.run(["create", tag, "-f", mf_seen], timeout=1800)
    answer = ollama.run(["run", tag, SMOKE_PROMPT], capture=True, timeout=300, dry_value="OK")
    if not answer.strip():
        ollama.run(["rm", tag], timeout=120)
        raise StepError(f"smoke test: {tag} gave no answer; {LATEST} not moved")
    ollama.run(["cp", tag, LATEST], timeout=300)

    previous = current.get("released_tag")
    record = {"v": 1, "tag": LATEST, "base": base, "sha256": info["sha256"],
              "released": now.isoformat(timespec="seconds"), "released_tag": tag,
              "default": make_default, "previous": None}
    if previous and previous != tag:
        record["previous"] = {"tag": previous, "sha256": current.get("sha256"), "base": current.get("base")}
    if ollama.apply:
        write_record(data_dir, record)
        prune(ollama, keep={tag, previous})
    return {"ok": True, "action": "released", "tag": tag, "previous": previous, "default": make_default,
            "bytes": info["bytes"], "sha256": info["sha256"]}


def prune(ollama: Ollama, keep: set) -> list:
    """Remove dated lca-ai tags other than ``keep``."""
    listing = ollama.run(["list"], capture=True, timeout=60)
    removed = []
    for line in listing.splitlines()[1:]:
        name = line.split()[0] if line.split() else ""
        if name.startswith("lca-ai:") and name != LATEST and name not in keep:
            ollama.run(["rm", name], timeout=120)
            removed.append(name)
    return removed


def newest_gguf(inbox: Path) -> Path | None:
    files = [p for p in inbox.glob("*.gguf") if p.is_file()]
    return max(files, key=lambda p: (p.stat().st_mtime, p.name)) if files else None


def rollback(data_dir: Path, ollama: Ollama) -> dict:
    current = read_record(data_dir) or {}
    prev = current.get("previous") or {}
    if not prev.get("tag"):
        raise ValueError("nothing to roll back to")
    ollama.run(["cp", prev["tag"], LATEST], timeout=300)
    record = dict(current, sha256=prev["sha256"], base=prev.get("base") or current.get("base"),
                  released_tag=prev["tag"], previous=None,
                  released=datetime.now(BKK).isoformat(timespec="seconds"))
    if ollama.apply:
        write_record(data_dir, record)
    return {"ok": True, "action": "rolled_back", "tag": prev["tag"]}


def main(argv=None, *, run=subprocess.run, log=print) -> int:
    def common(parser, default):
        # Accepted before or after the subcommand (the docs and cron line put --apply last).
        parser.add_argument("--data-dir", type=Path, default=default(ROOT / "deploy" / "core" / "data"))
        parser.add_argument("--compose-file", type=Path,
                            default=default(ROOT / "deploy" / "core" / "compose.yml"))
        parser.add_argument("--ollama-host", action="store_true", default=default(False),
                            help="use `ollama` on this machine, not the pod")
        parser.add_argument("--apply", action="store_true", default=default(False),
                            help="really run it (default: print only)")

    p = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    common(p, lambda v: v)
    shared = argparse.ArgumentParser(add_help=False)
    common(shared, lambda v: argparse.SUPPRESS)  # only overrides when given after the subcommand
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", parents=[shared])
    c.add_argument("gguf", type=Path)
    c.add_argument("--base", required=True)
    r = sub.add_parser("release", parents=[shared])
    r.add_argument("gguf", type=Path)
    r.add_argument("--base", required=True)
    r.add_argument("--default", action="store_true")
    w = sub.add_parser("weekly", parents=[shared])
    w.add_argument("--inbox", type=Path, required=True)
    w.add_argument("--base", required=True)
    w.add_argument("--default", action="store_true")
    sub.add_parser("rollback", parents=[shared])
    sub.add_parser("off", parents=[shared])
    a = p.parse_args(argv)
    ollama = Ollama(a.apply, a.ollama_host, a.compose_file, run=run, log=log)
    try:
        if a.cmd == "check":
            out = {"ok": True, **check_gguf(a.gguf, a.base)}
        elif a.cmd == "release":
            out = release(a.gguf, a.base, make_default=a.default, data_dir=a.data_dir, ollama=ollama)
        elif a.cmd == "weekly":
            found = newest_gguf(a.inbox) if a.inbox.is_dir() else None
            out = ({"ok": True, "action": "nothing_new"} if found is None else
                   release(found, a.base, make_default=a.default, data_dir=a.data_dir, ollama=ollama))
        elif a.cmd == "rollback":
            out = rollback(a.data_dir, ollama)
        else:
            if a.apply:
                write_record(a.data_dir, None)
            out = {"ok": True, "action": "off"}
    except ValueError as exc:
        log(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    except (StepError, OSError, subprocess.TimeoutExpired) as exc:
        log(json.dumps({"ok": False, "error": str(exc)[:300]}, ensure_ascii=False))
        return 1
    if not a.apply and a.cmd != "check":
        out["dry_run"] = True
    log(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
