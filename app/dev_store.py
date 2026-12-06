"""Developer login store (F5): its own SQLite file, ``data/dev.db``, apart from ``lca.db``.

Holds only what the hardware-key login needs: WebAuthn credentials (public keys, never a
secret), one-time challenges, one-time enrolment codes (stored hashed), developer sessions
(stored hashed) and an audit trail. Accounts themselves stay in ``lca.db`` (``org_store``): a
developer is an active org user who has enrolled at least one key.

Enrolment: the operator issues a one-time code on the PC, inside the core container::

    docker compose exec core python -m app.dev_store enroll-code <username>

The developer then signs in on lcacode.com/#/dev with username + password + that code and
touches the key; the code is used up in the same transaction that stores the key.
"""

from __future__ import annotations

import argparse
import hashlib
import secrets
import sqlite3
import sys
import threading
import time
from pathlib import Path

try:
    from app import db
except ImportError:  # imported with app/ itself on sys.path
    import db  # type: ignore

DB_RELATIVE = Path("data") / "dev.db"
SCHEMA_VERSION = 1
SESSION_PREFIX = "lca_dev_"
SESSION_TTL_MS = 12 * 3600 * 1000
CHALLENGE_TTL_MS = 5 * 60 * 1000
ENROLL_CODE_TTL_MS = 15 * 60 * 1000
MAX_KEYS_PER_USER = 10
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dev_credentials (
  credential_id TEXT PRIMARY KEY,
  username      TEXT NOT NULL,
  public_key    BLOB NOT NULL,
  alg           INTEGER NOT NULL,
  sign_count    INTEGER NOT NULL DEFAULT 0 CHECK (sign_count >= 0),
  label         TEXT NOT NULL DEFAULT '',
  uv            INTEGER NOT NULL DEFAULT 0,
  created_ms    INTEGER NOT NULL,
  last_used_ms  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_dev_cred_user ON dev_credentials(username);
CREATE TABLE IF NOT EXISTS dev_challenges (
  id         TEXT PRIMARY KEY,
  kind       TEXT NOT NULL CHECK (kind IN ('enroll', 'login')),
  username   TEXT NOT NULL,
  challenge  BLOB NOT NULL,
  code_hash  TEXT,
  session    TEXT,
  expires_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS dev_enroll_codes (
  code_hash  TEXT PRIMARY KEY,
  username   TEXT NOT NULL,
  created_ms INTEGER NOT NULL,
  expires_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS dev_sessions (
  token_hash    TEXT PRIMARY KEY,
  username      TEXT NOT NULL,
  credential_id TEXT,
  created_ms    INTEGER NOT NULL,
  expires_ms    INTEGER NOT NULL,
  last_seen_ms  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dev_sess_user ON dev_sessions(username);
CREATE TABLE IF NOT EXISTS dev_audit (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  at_ms    INTEGER NOT NULL,
  username TEXT,
  event    TEXT NOT NULL,
  detail   TEXT NOT NULL DEFAULT ''
);
"""

_LOCK = threading.RLock()
_READY: set[str] = set()


class DevStoreError(RuntimeError):
    """A request the store refuses (expired, used up, not yours). The message is safe to show."""


def db_path(project_root) -> Path:
    return Path(project_root) / DB_RELATIVE


def _now_ms() -> int:
    return int(time.time() * 1000)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _connect(project_root) -> sqlite3.Connection:
    path = db_path(project_root)
    conn = db.connect_raw(path)
    key = str(path.resolve())
    if key not in _READY:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            conn.close()
            raise DevStoreError(f"dev.db is version {version}, newer than this code ({SCHEMA_VERSION})")
        if version < SCHEMA_VERSION:
            with _LOCK:
                conn.executescript(_SCHEMA)
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        _READY.add(key)
    return conn


def _write(project_root, fn):
    with _LOCK:
        conn = _connect(project_root)
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                out = fn(conn)
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
            return out
        finally:
            conn.close()


def _read(project_root, sql: str, params: tuple = (), one: bool = False):
    conn = _connect(project_root)
    try:
        rows = [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()
    return (rows[0] if rows else None) if one else rows


def _audit(conn, username, event: str, detail: str = "") -> None:
    conn.execute("INSERT INTO dev_audit(at_ms, username, event, detail) VALUES (?,?,?,?)",
                 (_now_ms(), username, event, detail[:200]))


def audit(project_root, username, event: str, detail: str = "") -> None:
    _write(project_root, lambda conn: _audit(conn, username, event, detail))


def user_handle(username: str) -> bytes:
    """The WebAuthn user.id: stable per account, not the name itself."""
    return hashlib.sha256(b"lca-dev-user:" + username.encode("utf-8")).digest()[:16]


# ---------- enrolment codes ----------

def _normal_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def issue_enroll_code(project_root, username: str, ttl_ms: int = ENROLL_CODE_TTL_MS) -> dict:
    """A one-time code for ``username`` (any older unused code for them stops working)."""
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(12))
    now = _now_ms()

    def op(conn):
        conn.execute("DELETE FROM dev_enroll_codes WHERE username=? OR expires_ms<=?", (username, now))
        conn.execute("INSERT INTO dev_enroll_codes(code_hash, username, created_ms, expires_ms) VALUES (?,?,?,?)",
                     (_sha(raw), username, now, now + ttl_ms))
        _audit(conn, username, "enroll_code_issued")
    _write(project_root, op)
    return {"code": "-".join(raw[i:i + 4] for i in range(0, 12, 4)), "expires_ms": now + ttl_ms}


def enroll_code_hash(project_root, username: str, code: str) -> str | None:
    """The stored hash if ``code`` is a live code for ``username``, else None. Does not use it up."""
    norm = _normal_code(code)
    if len(norm) != 12:
        return None
    row = _read(project_root, "SELECT username, expires_ms FROM dev_enroll_codes WHERE code_hash=?",
                (_sha(norm),), one=True)
    if not row or row["username"] != username or row["expires_ms"] <= _now_ms():
        return None
    return _sha(norm)


# ---------- challenges ----------

def new_challenge(project_root, kind: str, username: str, *, code_hash: str | None = None,
                  session: str | None = None) -> tuple[str, bytes]:
    cid, challenge, now = secrets.token_urlsafe(16), secrets.token_bytes(32), _now_ms()

    def op(conn):
        conn.execute("DELETE FROM dev_challenges WHERE expires_ms<=?", (now,))
        conn.execute("INSERT INTO dev_challenges(id, kind, username, challenge, code_hash, session, expires_ms)"
                     " VALUES (?,?,?,?,?,?,?)",
                     (cid, kind, username, challenge, code_hash, _sha(session) if session else None,
                      now + CHALLENGE_TTL_MS))
    _write(project_root, op)
    return cid, challenge


def take_challenge(project_root, challenge_id, kind: str) -> dict | None:
    """Use up a challenge (one try only). None when unknown, expired or of another kind."""
    if not isinstance(challenge_id, str) or not 0 < len(challenge_id) <= 64:
        return None

    def op(conn):
        row = conn.execute("SELECT * FROM dev_challenges WHERE id=?", (challenge_id,)).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM dev_challenges WHERE id=?", (challenge_id,))
        row = dict(row)
        return row if row["kind"] == kind and row["expires_ms"] > _now_ms() else None
    return _write(project_root, op)


# ---------- credentials ----------

def add_credential(project_root, username: str, cred: dict, label: str = "", *,
                   code_hash: str | None = None) -> dict:
    """Store a verified key. With ``code_hash`` the enrolment code is used up in the same
    transaction (no code, no key)."""
    label = (label or "").strip()[:60] or "security key"
    now = _now_ms()

    def op(conn):
        if code_hash is not None:
            gone = conn.execute("DELETE FROM dev_enroll_codes WHERE code_hash=? AND username=? AND expires_ms>?",
                                (code_hash, username, now)).rowcount
            if not gone:
                raise DevStoreError("the enrolment code expired or was already used")
        count = conn.execute("SELECT COUNT(*) FROM dev_credentials WHERE username=?", (username,)).fetchone()[0]
        if count >= MAX_KEYS_PER_USER:
            raise DevStoreError(f"at most {MAX_KEYS_PER_USER} keys per account")
        try:
            conn.execute("INSERT INTO dev_credentials(credential_id, username, public_key, alg, sign_count, label,"
                         " uv, created_ms) VALUES (?,?,?,?,?,?,?,?)",
                         (cred["credential_id"], username, cred["public_key"], cred["alg"], cred["sign_count"],
                          label, 1 if cred.get("uv") else 0, now))
        except sqlite3.IntegrityError as exc:
            raise DevStoreError("this key is already registered") from exc
        _audit(conn, username, "key_added", f"{label} via {'code' if code_hash else 'session'}")
        return {"id": cred["credential_id"], "label": label, "created_ms": now}
    return _write(project_root, op)


def credentials_for(project_root, username: str) -> list[dict]:
    return _read(project_root, "SELECT credential_id AS id, label, alg, uv, created_ms, last_used_ms"
                 " FROM dev_credentials WHERE username=? ORDER BY created_ms", (username,))


def credential(project_root, credential_id: str) -> dict | None:
    return _read(project_root, "SELECT * FROM dev_credentials WHERE credential_id=?", (credential_id,), one=True)


def record_use(project_root, credential_id: str, sign_count: int) -> None:
    _write(project_root, lambda conn: conn.execute(
        "UPDATE dev_credentials SET sign_count=?, last_used_ms=? WHERE credential_id=?",
        (sign_count, _now_ms(), credential_id)))


def revoke_credential(project_root, username: str, credential_id: str) -> None:
    """Remove one of ``username``'s keys and end the sessions it opened. The last key stays."""
    def op(conn):
        row = conn.execute("SELECT label FROM dev_credentials WHERE credential_id=? AND username=?",
                           (credential_id, username)).fetchone()
        if row is None:
            raise DevStoreError("no such key on this account")
        count = conn.execute("SELECT COUNT(*) FROM dev_credentials WHERE username=?", (username,)).fetchone()[0]
        if count <= 1:
            raise DevStoreError("this is the last key on the account; add another first")
        conn.execute("DELETE FROM dev_credentials WHERE credential_id=?", (credential_id,))
        conn.execute("DELETE FROM dev_sessions WHERE credential_id=?", (credential_id,))
        _audit(conn, username, "key_removed", row["label"])
    _write(project_root, op)


# ---------- sessions ----------

def create_session(project_root, username: str, credential_id: str | None) -> dict:
    token, now = SESSION_PREFIX + secrets.token_urlsafe(32), _now_ms()

    def op(conn):
        conn.execute("DELETE FROM dev_sessions WHERE expires_ms<=?", (now,))
        conn.execute("INSERT INTO dev_sessions(token_hash, username, credential_id, created_ms, expires_ms,"
                     " last_seen_ms) VALUES (?,?,?,?,?,?)",
                     (_sha(token), username, credential_id, now, now + SESSION_TTL_MS, now))
        _audit(conn, username, "signed_in")
    _write(project_root, op)
    return {"token": token, "expires_ms": now + SESSION_TTL_MS}


def token_hash(token: str) -> str:
    """How a session token is stored (and how a challenge remembers the session that asked)."""
    return _sha(token)


def looks_like_session(token) -> bool:
    return isinstance(token, str) and token.startswith(SESSION_PREFIX) and 40 <= len(token) <= 80


def session(project_root, token) -> dict | None:
    if not looks_like_session(token):
        return None
    row = _read(project_root, "SELECT username, credential_id, expires_ms FROM dev_sessions WHERE token_hash=?",
                (_sha(token),), one=True)
    if not row or row["expires_ms"] <= _now_ms():
        return None
    return row


def end_session(project_root, token) -> bool:
    if not looks_like_session(token):
        return False

    def op(conn):
        row = conn.execute("SELECT username FROM dev_sessions WHERE token_hash=?", (_sha(token),)).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM dev_sessions WHERE token_hash=?", (_sha(token),))
        _audit(conn, row["username"], "signed_out")
        return True
    return _write(project_root, op)


def end_all_sessions(project_root, username: str) -> int:
    return _write(project_root, lambda conn: conn.execute(
        "DELETE FROM dev_sessions WHERE username=?", (username,)).rowcount)


# ---------- operator CLI ----------

def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.dev_store",
                                description="Developer login (hardware keys): operator commands")
    p.add_argument("--project-dir", type=Path, default=Path("/data"),
                   help="folder holding data/lca.db and data/dev.db (default /data, as in the core image)")
    sub = p.add_subparsers(dest="cmd", required=True)
    code = sub.add_parser("enroll-code", help="one-time code (15 min) to register a first key")
    code.add_argument("username")
    sub.add_parser("list", help="developers and their keys (labels only)")
    out = sub.add_parser("sign-out", help="end every session of a developer")
    out.add_argument("username")
    a = p.parse_args(argv)
    root = a.project_dir

    if a.cmd == "enroll-code":
        try:
            import org_store
        except ImportError:
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            import org_store
        user = next((u for u in org_store.list_users(root) if u["username"] == a.username), None)
        if user is None or not user.get("active"):
            print(f"no active user named {a.username!r} in lca.db", file=sys.stderr)
            return 1
        issued = issue_enroll_code(root, a.username)
        mins = ENROLL_CODE_TTL_MS // 60000
        print(f"enrolment code for {a.username}: {issued['code']}  (one use, {mins} minutes)")
        print("give it to the developer in person; it is not stored in readable form")
        return 0
    if a.cmd == "list":
        rows = _read(root, "SELECT username, COUNT(*) AS keys, MAX(last_used_ms) AS last_used_ms"
                     " FROM dev_credentials GROUP BY username ORDER BY username")
        for r in rows:
            print(f"{r['username']}: {r['keys']} key(s)")
        if not rows:
            print("no developer keys yet")
        return 0
    print(f"ended {end_all_sessions(root, a.username)} session(s) of {a.username}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
