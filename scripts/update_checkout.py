#!/usr/bin/env python3
"""Update this checkout in place (e.g. E:\\9nammon-git), rehearsing the update first.

    python scripts/update_checkout.py              # rehearse only: nothing in this folder changes
    python scripts/update_checkout.py --apply      # rehearse, then update this folder in place
    python scripts/update_checkout.py --rollback   # go back to the commit before the last update

Needs only git and this Python. Installs nothing, needs no admin rights.

1. Fetch origin/<branch>. List the commits and the files that would change.
2. Rehearse: check the new version out into a temporary folder (git worktree) and run the checks
   there: domain boundary, secret scan, then the Python unit tests. Your folder is not touched.
3. --apply, only if the rehearsal passed:
   - refuses if a tracked file has uncommitted changes (lists them; commit or stash first);
   - an untracked file in the way of a new file is moved to backups/update-<time>/, not deleted;
   - fast-forwards this folder (files are updated over the old ones; untracked files,
     .env files and data/ stay as they are);
   - runs the quick checks again here; if they fail, goes back to the old commit.
4. Records the old and new commit in .git/lca-update.json for --rollback.

Prints one JSON line at the end. Exit 0 done or nothing new, 1 a check or step failed, 2 refused.
The public hub (npm) tests are not run here: they need node_modules; CI runs them.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUICK = (["scripts/check_domain_boundary.py"], ["scripts/scan_secrets.py"])
FULL = QUICK + (["-m", "unittest", "discover", "-s", "tests", "-q"],)
# Read git and check output as UTF-8 whatever the console code page (cp1252/cp874 on Windows),
# and make the child Pythons write UTF-8 to our pipes so a Thai/arrow print cannot crash them.
TEXT = {"text": True, "encoding": "utf-8", "errors": "replace"}
CHECK_ENV = {"PYTHONIOENCODING": "utf-8"}


class Refused(RuntimeError):
    pass


class Failed(RuntimeError):
    pass


def git(root: Path, *args: str, check: bool = True, strip: bool = True) -> str:
    p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, **TEXT)
    if check and p.returncode != 0:
        raise Failed(f"git {' '.join(args)}: {(p.stderr or p.stdout).strip()}")
    return p.stdout.strip() if strip else p.stdout


def run_checks(where: Path, checks, log) -> None:
    for argv in checks:
        name = " ".join(argv)
        log(f"  check: {name}")
        p = subprocess.run([sys.executable, *argv], cwd=where, capture_output=True,
                           env={**os.environ, **CHECK_ENV}, **TEXT)
        if p.returncode != 0:
            tail = "\n".join((p.stdout + p.stderr).strip().splitlines()[-15:])
            raise Failed(f"check failed: {name}\n{tail}")


def state_file(root: Path) -> Path:
    return Path(git(root, "rev-parse", "--absolute-git-dir")) / "lca-update.json"


def plan(root: Path, branch: str | None) -> dict:
    branch = branch or git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if branch == "HEAD":
        raise Refused("this checkout is not on a branch (detached HEAD)")
    git(root, "fetch", "-q", "origin", branch)
    old, new = git(root, "rev-parse", "HEAD"), git(root, "rev-parse", f"origin/{branch}")
    if old != new and subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", old, new]).returncode:
        raise Refused(f"origin/{branch} is not a fast-forward of this checkout (local commits?)")
    changes = []
    if old != new:
        for line in git(root, "diff", "--name-status", "--no-renames", old, new).splitlines():
            status, _, path = line.partition("\t")
            changes.append((status, path))
    return {"branch": branch, "old": old, "new": new, "changes": changes,
            "commits": git(root, "log", "--oneline", f"{old}..{new}").splitlines() if old != new else []}


def _clear_readonly_and_retry(func, path, _exc) -> None:
    """rmtree error handler: Windows cannot delete read-only files (git's .git/objects/pack/*),
    so clear the read-only bit and try once more. Anything else is left behind, not raised."""
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        pass


def remove_tree(path: Path) -> None:
    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_clear_readonly_and_retry)
    else:
        shutil.rmtree(path, onerror=_clear_readonly_and_retry)


def rehearse(root: Path, new: str, checks, log) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="lca-rehearse-"))
    work = tmp / "tree"
    try:
        git(root, "worktree", "add", "-q", "--detach", str(work), new)
        log(f"rehearsal in {work}")
        run_checks(work, checks, log)
    finally:
        git(root, "worktree", "remove", "--force", str(work), check=False)
        git(root, "worktree", "prune", check=False)
        remove_tree(tmp)


def dirty_tracked(root: Path) -> list[str]:
    out = git(root, "status", "--porcelain", "--untracked-files=no", strip=False)  # "XY path"
    return [line[3:] for line in out.splitlines() if line.strip()]


def move_blockers(root: Path, changes, log) -> list[str]:
    """Untracked files where the update adds a file: move them to backups/ so git can write."""
    added = [p for s, p in changes if s == "A"]
    moved = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for rel in added:
        src = root / rel
        if src.exists() and git(root, "ls-files", "--", rel) == "":
            dst = root / "backups" / f"update-{stamp}" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            moved.append(rel)
            log(f"  moved untracked {rel} -> {dst.relative_to(root)}")
    return moved


def refuse_if_dirty(root: Path) -> None:
    dirty = dirty_tracked(root)
    if dirty:
        raise Refused("uncommitted changes to tracked files (commit or `git stash` them first): "
                      + ", ".join(dirty[:20]))


def apply(root: Path, p: dict, quick, log) -> dict:
    refuse_if_dirty(root)
    moved = move_blockers(root, p["changes"], log)
    git(root, "merge", "-q", "--ff-only", p["new"])
    state_file(root).write_text(json.dumps({"branch": p["branch"], "previous": p["old"],
                                            "current": p["new"], "at": int(time.time())}), "utf-8")
    try:
        run_checks(root, quick, log)
    except Failed:
        git(root, "reset", "-q", "--keep", p["old"])
        log(f"  checks failed here: back at {p['old'][:7]}")
        raise
    return {"moved": moved}


def rollback(root: Path, log) -> dict:
    try:
        st = json.loads(state_file(root).read_text("utf-8"))
    except (OSError, ValueError):
        raise Refused("no update recorded in this checkout")
    if git(root, "rev-parse", "HEAD") != st["current"]:
        raise Refused(f"HEAD is not the commit the last update made ({st['current'][:7]}); not touching it")
    git(root, "reset", "-q", "--keep", st["previous"])
    st["current"], st["previous"] = st["previous"], st["current"]
    state_file(root).write_text(json.dumps(st), "utf-8")
    log(f"back at {st['current'][:7]}")
    return {"status": "rolled_back", "head": st["current"]}


def main(argv=None, *, root: Path = ROOT, checks=FULL, quick=QUICK, log=print) -> int:
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("--apply", action="store_true", help="update this folder after the rehearsal passes")
    a.add_argument("--rollback", action="store_true", help="go back to the commit before the last update")
    a.add_argument("--branch", help="branch to follow (default: the current one)")
    a.add_argument("--skip-tests", action="store_true", help="rehearse with the quick checks only")
    a = a.parse_args(argv)
    result: dict = {}
    try:
        if a.rollback:
            result = rollback(root, log)
            return 0
        p = plan(root, a.branch)
        result = {"branch": p["branch"], "from": p["old"][:7], "to": p["new"][:7],
                  "files": len(p["changes"])}
        if p["old"] == p["new"]:
            log(f"already up to date with origin/{p['branch']} ({p['old'][:7]})")
            result["status"] = "unchanged"
            return 0
        log(f"{len(p['commits'])} new commit(s) on origin/{p['branch']}:")
        for c in p["commits"][:30]:
            log(f"  {c}")
        log(f"{len(p['changes'])} file(s) would change:")
        for s, path in p["changes"][:60]:
            log(f"  {s} {path}")
        if a.apply:
            refuse_if_dirty(root)
        rehearse(root, p["new"], quick if a.skip_tests else checks, log)
        log("rehearsal passed")
        if not a.apply:
            result["status"] = "rehearsed"
            log("nothing changed here; run again with --apply to update this folder")
            return 0
        result.update(apply(root, p, quick, log))
        result["status"] = "updated"
        log(f"updated to {p['new'][:7]}; undo with --rollback")
        return 0
    except Refused as e:
        result.update(status="refused", reason=str(e))
        log(f"refused: {e}")
        return 2
    except Failed as e:
        result.update(status="failed", reason=str(e).splitlines()[0])
        log(str(e))
        return 1
    finally:
        log(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
