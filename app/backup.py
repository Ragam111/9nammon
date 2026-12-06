"""Encrypted backups of the core's SQLite stores: ``data/lca.db`` and ``data/dev.db``.

Run inside the core container (it has ``cryptography`` and the data volume):

    docker compose exec -e LCA_BACKUP_PASSPHRASE core python -m app.backup create --keep 14
    docker compose exec core python -m app.backup verify /data/backups/lca-backup-....lcabak
    docker compose exec core python -m app.backup restore /data/backups/lca-backup-....lcabak --out /data/restore

``create`` takes an online snapshot with SQLite's backup API (safe while the gateway writes,
WAL included), zips the snapshots with a manifest (sha256 of each file), and encrypts the zip
with AES-256-GCM under a key derived from a passphrase with scrypt. The passphrase comes from
the environment variable named by ``--passphrase-env`` (default ``LCA_BACKUP_PASSPHRASE``) or,
when that is unset, from a prompt. It is never written anywhere, so a lost passphrase means a
lost backup: keep it in a password manager, not next to the backups.

``restore`` only writes into a new folder; it never touches the live ``data/`` files.
Swapping a restored file in is a manual, stopped-gateway step (deploy/BACKUP.md).
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import hashlib
import io
import json
import os
import sqlite3
import sys
import zipfile
from pathlib import Path

MAGIC = b"LCABAK1\n"
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1  # ~32 MB of memory, well under the 512 MB limit
SALT_LEN, NONCE_LEN = 16, 12
HEADER_LEN = len(MAGIC) + SALT_LEN + NONCE_LEN
MAX_PLAIN_BYTES = 128 * 1024 * 1024  # the whole backup is held in memory once; refuse bigger
MIN_PASSPHRASE = 12
STORES = (Path("data") / "lca.db", Path("data") / "dev.db")
SUFFIX = ".lcabak"


class BackupError(RuntimeError):
    """Safe to print: never holds the passphrase or file contents."""


# ---------- crypto ----------

def _key(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    return Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(passphrase.encode("utf-8"))


def encrypt(plain: bytes, passphrase: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, nonce = os.urandom(SALT_LEN), os.urandom(NONCE_LEN)
    header = MAGIC + salt + nonce
    return header + AESGCM(_key(passphrase, salt)).encrypt(nonce, plain, header)


def decrypt(blob: bytes, passphrase: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if len(blob) <= HEADER_LEN or not blob.startswith(MAGIC):
        raise BackupError("not an LCA backup file")
    salt = blob[len(MAGIC):len(MAGIC) + SALT_LEN]
    nonce = blob[len(MAGIC) + SALT_LEN:HEADER_LEN]
    try:
        return AESGCM(_key(passphrase, salt)).decrypt(nonce, blob[HEADER_LEN:], blob[:HEADER_LEN])
    except InvalidTag as exc:
        raise BackupError("wrong passphrase, or the file was changed or cut short") from exc


# ---------- snapshot ----------

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _snapshot(src: Path, work: Path) -> bytes:
    """Consistent copy of a live SQLite file (WAL included) via the online backup API."""
    tmp = work / (src.name + ".snapshot")
    tmp.unlink(missing_ok=True)
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
    try:
        dest = sqlite3.connect(tmp)
        try:
            source.backup(dest)
            dest.execute("PRAGMA journal_mode=DELETE")  # one self-contained file, no -wal beside it
        finally:
            dest.close()
    finally:
        source.close()
    try:
        return tmp.read_bytes()
    finally:
        tmp.unlink(missing_ok=True)


def _integrity(data: bytes, work: Path, name: str) -> str:
    tmp = work / (name + ".check")
    tmp.write_bytes(data)
    try:
        conn = sqlite3.connect(f"file:{tmp}?mode=ro", uri=True)
        try:
            return conn.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            conn.close()
    finally:
        tmp.unlink(missing_ok=True)


def build_archive(project_root: Path, work: Path, now: dt.datetime | None = None) -> bytes:
    """Zip of every store that exists, plus manifest.json. Raises if there is nothing to back up."""
    now = now or dt.datetime.now(dt.UTC)
    manifest = {"format": 1, "created_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "files": []}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in STORES:
            src = Path(project_root) / rel
            if not src.is_file():
                continue
            data = _snapshot(src, work)
            if len(data) > MAX_PLAIN_BYTES:
                raise BackupError(f"{rel} is larger than {MAX_PLAIN_BYTES // 2**20} MB; use a disk-level backup")
            z.writestr(rel.as_posix(), data)
            manifest["files"].append({"path": rel.as_posix(), "bytes": len(data), "sha256": _sha256(data)})
        if not manifest["files"]:
            raise BackupError(f"no store found under {project_root}/data (lca.db, dev.db)")
        z.writestr("manifest.json", json.dumps(manifest, indent=2))
    out = buf.getvalue()
    if len(out) > MAX_PLAIN_BYTES:
        raise BackupError("backup archive too large")
    return out


def read_archive(plain: bytes, work: Path) -> tuple[dict, dict[str, bytes]]:
    """(manifest, {path: bytes}) after checking every hash and SQLite's integrity_check."""
    try:
        z = zipfile.ZipFile(io.BytesIO(plain))
        manifest = json.loads(z.read("manifest.json"))
        files = {}
        for entry in manifest["files"]:
            path = entry["path"]
            if path not in {rel.as_posix() for rel in STORES}:
                raise BackupError(f"unexpected file in backup: {path!r}")
            data = z.read(path)
            if _sha256(data) != entry["sha256"]:
                raise BackupError(f"{path}: checksum does not match the manifest")
            result = _integrity(data, work, Path(path).name)
            if result != "ok":
                raise BackupError(f"{path}: integrity_check says {result!r}")
            files[path] = data
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError) as exc:
        raise BackupError(f"backup contents are damaged ({type(exc).__name__})") from exc
    return manifest, files


# ---------- commands ----------

def create(project_root: Path, out_dir: Path, passphrase: str, keep: int = 0,
           now: dt.datetime | None = None) -> Path:
    now = now or dt.datetime.now(dt.UTC)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = out_dir / ".work"
    work.mkdir(exist_ok=True)
    blob = encrypt(build_archive(project_root, work, now), passphrase)
    target = out_dir / f"lca-backup-{now.strftime('%Y%m%d-%H%M%S')}{SUFFIX}"
    tmp = target.with_suffix(".partial")
    with open(tmp, "wb") as fh:
        fh.write(blob)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)
    if keep > 0:
        for old in sorted(out_dir.glob(f"lca-backup-*{SUFFIX}"))[:-keep]:
            old.unlink()
    return target


def verify(path: Path, passphrase: str, work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    manifest, _ = read_archive(decrypt(Path(path).read_bytes(), passphrase), work)
    return manifest


def restore(path: Path, passphrase: str, out: Path, project_root: Path | None = None) -> list[Path]:
    out = Path(out).resolve()
    if project_root is not None and out == (Path(project_root) / "data").resolve():
        raise BackupError("refusing to restore over the live data folder; pick a new folder")
    if out.exists() and any(out.iterdir()):
        raise BackupError(f"{out} is not empty; restore into a new folder")
    out.mkdir(parents=True, exist_ok=True)
    _, files = read_archive(decrypt(Path(path).read_bytes(), passphrase), out)
    written = []
    for rel, data in files.items():
        target = out / Path(rel).name
        target.write_bytes(data)
        os.chmod(target, 0o600)
        written.append(target)
    return written


def _passphrase(env_name: str, confirm: bool) -> str:
    value = os.environ.get(env_name)
    if value is None:
        if not sys.stdin.isatty():
            raise BackupError(f"set {env_name} or run with a terminal (docker compose exec, not -T)")
        value = getpass.getpass("backup passphrase: ")
        if confirm and getpass.getpass("again: ") != value:
            raise BackupError("the two passphrases differ")
    if len(value) < MIN_PASSPHRASE:
        raise BackupError(f"passphrase must be at least {MIN_PASSPHRASE} characters")
    return value


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.backup", description=__doc__.split("\n\n")[0])
    ap.add_argument("--project-dir", default="/data", help="folder holding data/lca.db (default /data)")
    ap.add_argument("--passphrase-env", default="LCA_BACKUP_PASSPHRASE",
                    help="environment variable with the passphrase (else a prompt)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="snapshot + encrypt into <project-dir>/backups")
    c.add_argument("--out-dir", help="default <project-dir>/backups")
    c.add_argument("--keep", type=int, default=14, help="keep the newest N backups there (0 = all)")
    v = sub.add_parser("verify", help="decrypt in memory and check hashes and integrity")
    v.add_argument("file")
    r = sub.add_parser("restore", help="decrypt into a NEW folder (never the live data/)")
    r.add_argument("file")
    r.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    root = Path(a.project_dir)
    try:
        if a.cmd == "create":
            out_dir = Path(a.out_dir) if a.out_dir else root / "backups"
            path = create(root, out_dir, _passphrase(a.passphrase_env, confirm=True), keep=a.keep)
            print(path)
        elif a.cmd == "verify":
            m = verify(Path(a.file), _passphrase(a.passphrase_env, confirm=False), root / "backups" / ".work")
            print(f"ok: {a.file} created {m['created_utc']}")
            for f in m["files"]:
                print(f"  {f['path']}  {f['bytes']} bytes  sha256 {f['sha256'][:16]}…  integrity ok")
        else:
            for p in restore(Path(a.file), _passphrase(a.passphrase_env, confirm=False), Path(a.out), root):
                print(p)
    except BackupError as exc:
        print(f"backup: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
