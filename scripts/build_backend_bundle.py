#!/usr/bin/env python3
"""Build a LOCAL-ONLY backend.zip: the Domain B core pod + operator scripts + Agent HQ.

    python3 scripts/build_backend_bundle.py                 # -> dist/backend-<shortsha>.zip
    python3 scripts/build_backend_bundle.py --out PATH.zip
    python3 scripts/build_backend_bundle.py --dry-run       # list files, sizes, total; write nothing
    python3 scripts/build_backend_bundle.py --allow-dirty   # bundle working-tree edits anyway
    python3 scripts/build_backend_bundle.py verify ZIP      # recheck every hash in MANIFEST.json

For copying onto the operator's own PC only. It is not wired into CI or GitHub releases.
Standard library only; runs with the WSL or the Windows python.

Safety:
- Only files `git ls-files` lists are candidates, so untracked .env files, data and state
  never get in. With a clean tree the bytes come from the Git blobs (no CRLF from a Windows
  checkout), so the same commit always gives the same zip and the same sha256.
- Hard exclusions apply whatever the include list says (.env, *.db, keys, data/, state/ ...);
  each skipped file is printed with the reason.
- The exact set of files to be zipped goes through scripts/scan_secrets.py. Any finding
  stops the build; only file:line and the rule name are printed, never the matched text.
"""

from __future__ import annotations

import argparse
import datetime
import fnmatch
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FIXED_TIME = (1980, 1, 1, 0, 0, 0)  # zip's earliest date: fixed, so the bytes never change
MANIFEST = "MANIFEST.json"
README = "BUNDLE_README.md"
GENERATED = (MANIFEST, README)

# Everything deploy/core/Dockerfile COPYs (the image needs nothing else; psutil and
# cryptography are pip-installed inline there, so no requirements.txt and no migrations).
IMAGE_FILES = ["org_store.py", "lca_gateway.py", "local_coder.py", "VERSION"]
IMAGE_DIRS = ["app/", "lca_core/", "local_dashboard/web/"]

REQUIRED_DIRS = [
    "deploy/core/",        # compose.yml, Dockerfile, Dockerfile.dockerignore, .env.example, wslconfig.example
    "deploy/gateway/",     # app_server.example.py (COPY'd into the image as app_server.py)
    "deploy/cloudflare/",  # ZERO_TRUST.md: which paths bypass Access
    "deploy/cloudflared/", # config.example.yml for the tunnel
    "tools/agent-dashboard/",  # Agent HQ on 127.0.0.1:8430 (state/ and __pycache__ excluded below)
    *IMAGE_DIRS,
]
REQUIRED_FILES = [
    "deploy/README.md", "deploy/CICD.md",
    "deploy/BACKUP.md",    # what scripts/backup_data.sh and app/backup.py do
    "CLAUDE.md",
    *IMAGE_FILES,
    *(f"scripts/{n}" for n in (
        "core_governor.py", "customer_kit.py", "model_refresh.py", "lca_longrun.py",
        "deploy_core.sh", "watchdog_core.sh", "doctor.py", "smoke_core_image.sh",
        "backup_data.sh", "fix_core_env.py", "quota_rollover.py", "account_plan.py",
        "wallet_topup.py", "check_edge.py", "check_domain_boundary.py", "scan_secrets.py",
        "update_checkout.py",
        "build_backend_bundle.py",  # so the operator can run `verify` on the PC
    )),
]
OPTIONAL_GLOBS = ["README*", "LICENSE*"]  # top level only; LICENSE may not exist

# Never bundled, even when inside an included directory.
EXCLUDED_DIRS = {"apps", "tests", "node_modules", "__pycache__", ".git"}

SOURCE_EXTS = {".py", ".sh", ".md", ".js", ".ts", ".ps1"}


def excluded_reason(rel: str) -> str | None:
    """Why a path may never be in the bundle, or None. Applies to every candidate."""
    p = PurePosixPath(rel)
    name = p.name
    low = name.lower()
    parts = p.parts[:-1]
    for d in (x.lower() for x in parts):  # case-insensitive: app/Data/ is data/ on Windows
        if d in EXCLUDED_DIRS:
            return f"excluded directory {d}/"
        if d == "data":
            return "data/ (runtime data)"
        if d == "state":
            return "state/ (runtime state)"
        if d == "backups":
            return "backups/"
    if low.endswith(".pyc"):
        return "*.pyc"
    is_example = low.endswith(".env.example")  # also matches .env.example itself
    if not is_example and (low.endswith(".env") or ".env." in low):
        return ".env file"
    if low in (".envrc", ".npmrc", ".netrc", ".pypirc"):
        return f"{low} (credentials)"
    if fnmatch.fnmatchcase(low, "credentials*.json"):
        return "credentials*.json"
    return _other_hard(low)


def _other_hard(low: str) -> str | None:
    if low.endswith(".db"):
        return "*.db"
    if ".sqlite" in low:
        return "*.sqlite*"
    if low.endswith(".pem"):
        return "*.pem"
    if low.endswith(".key"):
        return "*.key"
    if low.startswith("id_"):
        return "id_* (ssh key)"
    if low == "org.json" or low.startswith("org.json."):
        return "org.json (key hashes)"
    if low.endswith(".log"):
        return "*.log"
    if low == ".wslconfig":
        return ".wslconfig (operator-only)"
    if low.endswith((".bak", ".lcabak")) or ".bak." in low:
        return "backup file"
    # *secret* targets secret *files* (secrets.bin, client_secret.json ...). Source code such as
    # app/secret_store.py or scripts/scan_secrets.py holds no value and still gets the content scan.
    if "secret" in low and PurePosixPath(low).suffix not in SOURCE_EXTS:
        return "*secret* file"
    return None


def git(args: list[str], root: Path, *, binary: bool = False, input_: bytes | None = None):
    p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, input=input_)
    if p.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {p.stderr.decode('utf-8', 'replace').strip()}")
    return p.stdout if binary else p.stdout.decode("utf-8", "replace")


def tracked(root: Path) -> dict[str, tuple[str, str]]:
    """path -> (mode, blob sha) for every file in the index."""
    out = {}
    for rec in git(["ls-files", "-s", "-z"], root).split("\0"):
        if not rec:
            continue
        meta, path = rec.split("\t", 1)
        mode, sha, _stage = meta.split()
        out[path] = (mode, sha)
    return out


def select(files: dict[str, tuple[str, str]]):
    """Return (included paths, skipped [(path, reason)], missing required entries)."""
    included, skipped, missing = [], [], []
    wanted = set()
    for d in REQUIRED_DIRS:
        hits = [p for p in files if p.startswith(d)]
        if not hits:
            missing.append(d)
        wanted.update(hits)
    for f in REQUIRED_FILES:
        if f in files:
            wanted.add(f)
        else:
            missing.append(f)
    for p in files:
        if "/" not in p and any(fnmatch.fnmatchcase(p, g) for g in OPTIONAL_GLOBS):
            wanted.add(p)
    for p in sorted(wanted):
        mode = files[p][0]
        reason = excluded_reason(p)
        if reason is None and mode == "120000":
            reason = "symlink"
        elif reason is None and mode == "160000":
            reason = "submodule"
        elif reason is None and p in GENERATED:
            reason = "name reserved for the generated file"
        if reason:
            skipped.append((p, reason))
        else:
            included.append(p)
    return included, skipped, missing


def dirty_paths(root: Path) -> set[str]:
    out = git(["status", "--porcelain=v1", "-z", "--untracked-files=no"], root)
    paths, recs, i = set(), out.split("\0"), 0
    while i < len(recs):
        rec = recs[i]
        i += 1
        if len(rec) < 4:
            continue
        paths.add(rec[3:])
        if rec[0] in "RC" and i < len(recs):  # rename: the next record is the old name
            paths.add(recs[i])
            i += 1
    return paths


def read_blobs(root: Path, shas: list[str]) -> list[bytes]:
    data = git(["cat-file", "--batch"], root, binary=True, input_="".join(s + "\n" for s in shas).encode())
    out, pos = [], 0
    for _ in shas:
        nl = data.index(b"\n", pos)
        header = data[pos:nl].split()
        size = int(header[2])
        out.append(data[nl + 1:nl + 1 + size])
        pos = nl + 1 + size + 1
    return out


def load_scanner():
    spec = importlib.util.spec_from_file_location("lca_scan_secrets", HERE / "scan_secrets.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def secret_findings(contents: dict[str, bytes]) -> list[str]:
    """Run scripts/scan_secrets.py's rules on the exact bytes that would be zipped."""
    sc = load_scanner()
    findings = []
    for rel, data in contents.items():
        if sc.FORBIDDEN.search(rel) and not sc.FORBIDDEN_OK.search(rel):
            findings.append(f"{rel}: file type that must not be committed")
            continue
        if len(data) > sc.MAX_BYTES or b"\0" in data[:4096]:
            continue
        findings += sc.scan_text(rel, data.decode("utf-8", "replace"))
    return findings


def bundle_readme(short: str, subject: str) -> str:
    return f"""# LCA backend bundle `{short}`

Commit: `{short}` — {subject}

Local-only copy of the core pod (Domain B), the operator scripts and Agent HQ.
No secrets inside: you create `deploy/core/.env` yourself.

## English

1. Check the zip BEFORE unzipping it.

   a. Authenticity: compare its sha256 with the `sha256` line printed when the bundle was
      built. If they differ, STOP: do not unzip or run anything from this zip.

      ```bash
      ZIP=/mnt/c/Users/<you>/Downloads/backend-{short}.zip
      sha256sum "$ZIP"
      ```

   b. Integrity, only after the sha256 matched: run `verify`. Prefer the script from a trusted
      Git checkout:

      ```bash
      python3 ~/9nammon-git/scripts/build_backend_bundle.py verify "$ZIP"
      ```

      Without a checkout, take the script out of the zip. That copy is trusted only because
      the sha256 in step a matched:

      ```bash
      unzip -p "$ZIP" scripts/build_backend_bundle.py > /tmp/verify_bundle.py && \\
        python3 -I /tmp/verify_bundle.py verify "$ZIP"
      ```

   Only if both pass, unzip into WSL (not /mnt/c, builds are faster in the WSL filesystem):

   ```bash
   mkdir -p ~/lca-backend && cd ~/lca-backend
   unzip "$ZIP"
   ```

2. Secrets: `cp deploy/core/.env.example deploy/core/.env`, then fill in the values
   (TUNNEL_TOKEN and the others) yourself. Never send this file to anyone.

3. Deploy the pod: `bash scripts/deploy_core.sh`.
   Note: deploy_core.sh is pull-based and needs a Git checkout (it runs `git fetch` and a
   fast-forward). In a plain unzipped folder it stops at its Git check. Then run its steps
   by hand. There is no automatic rollback on this path; tag the current image first so you
   can go back by hand (`docker tag lca-core:previous lca-core:local && docker compose up -d --no-build`):

   ```bash
   cd ~/lca-backend/deploy/core
   docker tag lca-core:local lca-core:previous   # optional; skip on the first install
   docker compose build core
   bash ../../scripts/smoke_core_image.sh lca-core:local
   docker compose up -d
   ```

4. Keep the i3 responsive (second terminal): `python3 scripts/core_governor.py watch`

5. Agent HQ: `python3 tools/agent-dashboard/server.py`, then open http://127.0.0.1:8430
   (loopback only). The Git, unit-test and domain-boundary panels need the full repo.

## ภาษาไทย

1. ตรวจไฟล์ก่อนแตก zip (`ZIP=/mnt/c/Users/<you>/Downloads/backend-{short}.zip`):
   ก. ความถูกต้องของที่มา: เทียบ `sha256sum "$ZIP"` กับบรรทัด `sha256` ที่แสดงตอน build ถ้าไม่ตรงให้หยุด
      ห้ามแตกไฟล์หรือรันอะไรจาก zip นี้
   ข. ตรวจความครบถ้วน (หลัง sha256 ตรงแล้วเท่านั้น): ถ้ามี Git checkout ที่เชื่อถือได้ให้รัน
      `python3 ~/9nammon-git/scripts/build_backend_bundle.py verify "$ZIP"`
      ถ้าไม่มี: `unzip -p "$ZIP" scripts/build_backend_bundle.py > /tmp/verify_bundle.py && python3 -I /tmp/verify_bundle.py verify "$ZIP"`
      (สคริปต์ชุดนี้เชื่อถือได้เพราะ sha256 ในข้อ ก ตรงเท่านั้น)
   ผ่านทั้งสองข้อแล้วจึงแตกไฟล์ใน WSL: `mkdir -p ~/lca-backend && cd ~/lca-backend && unzip "$ZIP"`
2. `cp deploy/core/.env.example deploy/core/.env` แล้วกรอกค่าลับเอง (เช่น TUNNEL_TOKEN) ห้ามส่งไฟล์นี้ให้ใคร
3. ติดตั้ง pod: `bash scripts/deploy_core.sh` — สคริปต์นี้ต้องใช้ Git checkout ถ้าเป็นโฟลเดอร์ที่แตกจาก zip
   ให้รันขั้นตอนข้างบน (docker tag lca-core:local lca-core:previous ถ้ามี image เดิม, docker compose build core,
   smoke test, docker compose up -d) เอง — ทางนี้ไม่มี rollback อัตโนมัติ ถ้าต้องย้อนกลับให้รันเองใน deploy/core:
   `docker tag lca-core:previous lca-core:local && docker compose up -d --no-build`
4. คุม CPU ของ i3 (อีกเทอร์มินัล): `python3 scripts/core_governor.py watch`
5. Agent HQ: `python3 tools/agent-dashboard/server.py` แล้วเปิด http://127.0.0.1:8430
"""


def zinfo(name: str, executable: bool = False) -> zipfile.ZipInfo:
    zi = zipfile.ZipInfo(name, date_time=FIXED_TIME)
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.create_system = 3  # unix, so the mode bits below are honoured by unzip
    zi.external_attr = ((0o100755 if executable else 0o100644) & 0xFFFF) << 16
    return zi


def write_zip(out: Path, contents: dict[str, bytes], modes: dict[str, str]) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name in sorted(contents):
            zf.writestr(zinfo(name, modes.get(name) == "100755"), contents[name], compresslevel=9)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_bytes(buf.getvalue())
    tmp.replace(out)


def build(args) -> int:
    root = Path(args.repo).resolve() if args.repo else ROOT
    files = tracked(root)
    included, skipped, missing = select(files)
    if missing:
        for m in missing:
            print(f"MISSING required path in git ls-files: {m}", file=sys.stderr)
        return 1

    dirty = sorted(dirty_paths(root) & set(included))
    if dirty and not args.allow_dirty:
        print("refusing: uncommitted changes to bundled files (commit them or pass --allow-dirty):",
              file=sys.stderr)
        for p in dirty:
            print(f"  {p}", file=sys.stderr)
        return 1

    contents: dict[str, bytes] = {}
    clean = [p for p in included if p not in dirty]
    for p, data in zip(clean, read_blobs(root, [files[p][1] for p in clean])):
        contents[p] = data
    for p in dirty:  # only with --allow-dirty: take the working-tree bytes
        fp = root / p
        if fp.is_file():
            contents[p] = fp.read_bytes()
        else:
            skipped.append((p, "deleted in the working tree"))

    sha = git(["rev-parse", "HEAD"], root).strip()
    short = sha[:7]
    subject = git(["log", "-1", "--format=%s"], root).strip()
    commit_ts = int(git(["log", "-1", "--format=%ct"], root).strip())
    commit_date = datetime.datetime.fromtimestamp(commit_ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    describe = subprocess.run(["git", "-C", str(root), "describe", "--tags", "--always"],
                              capture_output=True, text=True).stdout.strip() or short

    contents[README] = bundle_readme(short, subject).encode("utf-8")

    findings = secret_findings(contents)

    total = sum(len(b) for b in contents.values())
    print(f"skipped {len(skipped)} file(s):")
    for p, reason in sorted(skipped):
        print(f"  SKIP {p}  ({reason})")
    if args.dry_run:
        print(f"\nwould bundle {len(contents) + 1} file(s) (incl. {MANIFEST}):")
        for p in sorted(contents):
            print(f"  {len(contents[p]):>9}  {p}")
        print(f"total {total} bytes before {MANIFEST} and compression")

    if findings:
        for f in findings:
            print(f"SECRET? {f}", file=sys.stderr)
        print(f"refusing: {len(findings)} secret-scan finding(s) in bundled files", file=sys.stderr)
        return 1
    print(f"secret scan: OK ({len(contents)} files)")
    if args.dry_run:
        print("dry run: nothing written")
        return 0

    manifest = {
        "bundle": "lca-backend",
        "format": 1,
        "version": describe,
        "git_sha": sha,
        "git_subject": subject,
        "commit_date_utc": commit_date,  # commit date, not build time: keeps the zip reproducible
        "dirty": bool(dirty),
        "file_count": len(contents),
        "total_bytes": total,
        "files": [{"path": p, "sha256": hashlib.sha256(contents[p]).hexdigest(), "size": len(contents[p])}
                  for p in sorted(contents)],
    }
    contents[MANIFEST] = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    out = Path(args.out) if args.out else root / "dist" / f"backend-{short}.zip"
    out = out.resolve()
    try:
        rel_out = out.relative_to(root).as_posix()
        if subprocess.run(["git", "-C", str(root), "check-ignore", "-q", rel_out]).returncode != 0:
            print(f"warning: {rel_out} is inside the repo and not git-ignored; do not commit it",
                  file=sys.stderr)
    except ValueError:
        pass
    write_zip(out, contents, {p: files[p][0] for p in included})
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    print(f"wrote {out}")
    print(f"files {len(contents)}  zip bytes {out.stat().st_size}")
    print(f"sha256 {digest}")
    return 0


def _unsafe_path(p: str) -> bool:
    """Absolute (/x, \\x, C:x) or with a `..` component: unzip could write outside the folder."""
    q = p.replace("\\", "/")
    return q.startswith("/") or (len(q) > 1 and q[1] == ":") or ".." in q.split("/")


def verify(zip_path: str) -> int:
    try:
        return _verify(zip_path)
    except (zipfile.BadZipFile, OSError, zlib.error, EOFError, NotImplementedError) as e:
        print(f"FAIL: cannot read {zip_path}: {e.__class__.__name__}", file=sys.stderr)
        return 1


def _verify(zip_path: str) -> int:
    problems = []
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        if len(names) != len(set(names)):
            problems.append("duplicate entries in the zip")
        for n in names:
            if _unsafe_path(n):
                problems.append(f"unsafe path in zip: {n}")
        try:
            manifest = json.loads(zf.read(MANIFEST))
        except KeyError:
            print(f"FAIL: no {MANIFEST} in {zip_path}", file=sys.stderr)
            return 1
        except (ValueError, RecursionError) as e:  # bad JSON, bad UTF-8, absurd nesting
            print(f"FAIL: {MANIFEST} is not valid JSON ({e.__class__.__name__})", file=sys.stderr)
            return 1
        bad = _manifest_problem(manifest)
        if bad:
            print(f"FAIL: malformed {MANIFEST}: {bad}", file=sys.stderr)
            return 1
        listed = {f["path"]: f for f in manifest["files"]}
        present = set(names) - {MANIFEST}
        for p in sorted(set(listed) - present):
            problems.append(f"missing: {p}")
        for p in sorted(present - set(listed)):
            problems.append(f"extra: {p}")
        for p in sorted(present & set(listed)):
            data = zf.read(p)
            if len(data) != listed[p]["size"] or hashlib.sha256(data).hexdigest() != listed[p]["sha256"]:
                problems.append(f"changed: {p}")
        for p in sorted(present):
            reason = excluded_reason(p)
            if reason:
                problems.append(f"excluded file present: {p} ({reason})")
    for pr in problems:
        print(f"FAIL {pr}", file=sys.stderr)
    if problems:
        return 1
    line = f"verify: OK ({len(listed)} files, {str(manifest.get('git_sha', '?'))[:7]} {manifest.get('git_subject', '')})\n"
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    sys.stdout.write(line.encode(enc, "replace").decode(enc, "replace"))  # safe on a cp1252 console
    sys.stdout.flush()
    return 0


def _manifest_problem(manifest) -> str | None:
    if not isinstance(manifest, dict):
        return "top level is not an object"
    files = manifest.get("files")
    if not isinstance(files, list):
        return "'files' missing or not a list"
    seen = set()
    for i, f in enumerate(files):
        if not isinstance(f, dict):
            return f"files[{i}] is not an object"
        if not isinstance(f.get("path"), str) or not f["path"]:
            return f"files[{i}] has no string 'path'"
        if _unsafe_path(f["path"]):
            return f"files[{i}] has an unsafe path"
        if f["path"] in seen:
            return f"files[{i}] duplicates path {f['path']}"
        seen.add(f["path"])
        size = f.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            return f"files[{i}] has no integer 'size'"
        if not isinstance(f.get("sha256"), str):
            return f"files[{i}] has no string 'sha256'"
    return None


def main(argv: list[str]) -> int:
    if argv[:1] == ["verify"]:
        vp = argparse.ArgumentParser(prog="build_backend_bundle.py verify")
        vp.add_argument("zip")
        return verify(vp.parse_args(argv[1:]).zip)
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", help="zip path (default dist/backend-<shortsha>.zip)")
    ap.add_argument("--dry-run", action="store_true", help="print the file list and total; write nothing")
    ap.add_argument("--allow-dirty", action="store_true", help="bundle uncommitted edits to included files")
    ap.add_argument("--repo", help=argparse.SUPPRESS)  # default: this script's repository
    return build(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
