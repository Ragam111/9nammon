"""
org_store.py — ระบบองค์กร: ผู้ใช้ (User) + บทบาท (Role) + API key แบบมี tier/quota
เก็บใน SQLite (WAL) ต่อโปรเจกต์: ``data/lca.db`` ตาราง org_users / org_api_keys /
org_user_usage / org_meta (migration ``0012_org_auth``) และ usage_events
(``0013_usage_events``: token จริงต่อคำขอ) ผ่าน app/db.py

ทำไมย้ายจาก org.json:
    org.json ต้อง read-modify-write ทั้งไฟล์ทุกครั้ง (ช้าเมื่อ key เยอะ, verify_api_key ไล่ทุก key)
    และ lock อยู่แค่ใน process เดียว — หลายโปรเซสหักโควตาพร้อมกันแล้วนับเพี้ยนได้.
    SQLite: index ที่ key_hash, หักโควตาด้วย UPDATE เดียวแบบ atomic (ข้ามโปรเซสได้)

ย้ายข้อมูล (ครั้งเดียว):
    ครั้งแรกที่เปิด store ของโปรเจกต์ ถ้ามี org.json และยังไม่เคย import → copy ไป
    ``backups/org.json.<เวลา>.bak`` ก่อน แล้ว import users / api_keys / used_today / usage
    บันทึกใน org_meta('org_json_imported'). ไม่ลบ/ไม่แก้ org.json เดิม (หลัง import ไม่ถูกอ่านอีก)

บทบาท (สูง -> ต่ำ):   CEO > ADMIN > USER
    USER  : แชท/ใช้งาน AI ได้ (กินโควตาตาม tier ของ API key)
    ADMIN : ทุกอย่างของ USER + สร้าง/ปิด user ระดับ USER + ออก/ยกเลิก API key
    CEO   : ทุกอย่างของ ADMIN + ตั้ง ADMIN + ดูภาพรวมทั้งองค์กร

ความปลอดภัย (Rule ข้อ 23 — secret ห้าม commit/ห้าม print เต็มๆ):
    - รหัสผ่านเก็บเป็น pbkdf2_hmac(sha256) + salt สุ่ม ไม่เคยเก็บ plaintext
    - API key สุ่มด้วย secrets, เก็บเฉพาะ sha256 hash + prefix ไว้โชว์ระบุตัว
    - คืนค่า key เต็มๆ "ครั้งเดียวตอนสร้าง" เท่านั้น หลังจากนั้นกู้คืนไม่ได้ (by design)
    - data/ และ backups/ อยู่ใน .gitignore

Interface หลักที่ server.py เรียกใช้ (เหมือนเดิม):
    bootstrap_needed(project_root) -> bool
    create_user(project_root, username, password, role, created_by_role) -> dict
    verify_password(project_root, username, password) -> dict | None
    set_user_active(project_root, username, active, actor_role) -> bool
    list_users(project_root) -> list[dict]            # ไม่คืน hash

    create_api_key(project_root, owner, tier, actor_role) -> dict   # มี "key" เต็มครั้งเดียว
    verify_api_key(project_root, raw_key) -> dict | None            # คืน record (ไม่มี hash)
    revoke_api_key(project_root, key_id, actor_role) -> bool
    consume_quota(project_root, key_id) -> tuple[bool, int]         # (ผ่านไหม, เหลือเท่าไร)
    refund_quota(project_root, key_id) -> RefundResult               # คืน 1 ที่จองไว้เมื่อแชทล้ม
    record_usage_event(project_root, key_id, owner, tier, model, usage) -> dict  # token จริงต่อคำขอ
    drop_usage_event(project_root, event_id) -> bool                             # ส่งคำตอบไม่ถึง = ไม่นับ
    token_totals(project_root, key_id, since_ms, until_ms=None) -> dict          # รวม token ช่วงเวลา (F3)
    quota_reserve(project_root, key_id, estimate) -> dict    # จอง token 2 หน้าต่าง + คำขอรายวัน (F3)
    quota_settle(project_root, reservation, owner, tier, model, usage) -> dict  # จองเป็นยอดจริง + event
    quota_release(project_root, reservation) -> bool          # แชทล้ม/ไม่ว่าง: คืนทั้งหมด
    quota_status(project_root, key_id) -> dict | None          # telemetry ของ key (ไม่มีความลับ)
    quota_rollover(project_root) -> dict                       # cron พุธ 15:00: ปิดสัปดาห์ + เก็บกวาด
    store_health(project_root) -> dict                              # อ่าน key store ได้ไหม (healthcheck)
    list_api_keys(project_root) -> list[dict]                       # ไม่คืน key/hash
บัญชี Google บนเว็บ (F5b, migration 0015):
    create_or_update_google_user(project_root, email, name) -> dict  # ไม่เปิดบัญชีที่ถูกปิดคืน
    create_account_session / account_session / end_account_session  # token lca_s_ (เก็บแค่ hash)
    create_account_key / list_account_keys / revoke_account_key      # คีย์ของบัญชีตัวเอง ติดป้ายตามงาน
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import json
import secrets
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from app import db
except ImportError:  # imported as org_store with app/ itself on sys.path
    import db  # type: ignore

ORG_FILE_NAME = "org.json"
# A broken store (corrupt file, failed migration, disk error) must refuse, never crash a request.
_STORE_ERRORS = (sqlite3.Error, OSError, db.MigrationError)
IMPORT_META = "org_json_imported"

# ลำดับชั้นบทบาท — ตัวเลขมากกว่า = สิทธิ์สูงกว่า
ROLE_LEVEL = {"USER": 1, "ADMIN": 2, "CEO": 3}
VALID_ROLES = set(ROLE_LEVEL)

# Asia/Bangkok ไม่มี DST — ใช้ offset คงที่ (ไม่ต้องพึ่ง tzdata ใน container slim)
BANGKOK = timezone(timedelta(hours=7), "Asia/Bangkok")

# Quota (F3 + weekly packages): token ต่อหน้าต่าง 5 ชั่วโมง (กันยิงรัว) และเพดานรายสัปดาห์
# (รีเซ็ตทุกพุธ 15:00 เวลาไทย = week_start_ms). บัญชี Google มีโควตา 2 ก้อนแยกกัน (QUOTA_BUCKETS):
# "chat" = คีย์ purpose web (Chat AI บนเว็บ) และ "api" = คีย์ terminal / agent — ใช้ก้อนหนึ่งไม่กินอีกก้อน.
# ตัวเลขเป็นต่อก้อนต่อสัปดาห์: free = ฟรี 50M + 50M; paid / max ยังไม่ประกาศราคา (เลขเดิม แต่นับรายสัปดาห์ต่อก้อน)
TIER_TOKEN_LIMITS = {
    "free": {"burst": 2_000_000, "weekly": 50_000_000},
    "paid": {"burst": 2_000_000, "weekly": 50_000_000},
    "max": {"burst": 2_000_000, "weekly": 1_000_000_000},
}
# purpose ของคีย์บัญชี -> ก้อนโควตา (purpose อื่นที่ไม่ใช่ web นับเป็น "api")
QUOTA_BUCKETS = {"web": "chat", "terminal": "api", "agent": "api"}
# โบนัสครั้งเดียวต่อบัญชี Google ใช้ร่วมกันทั้ง 2 ก้อน (ใช้เมื่อเพดานรายสัปดาห์ของก้อนนั้นเต็ม;
# ไม่หมดอายุ; โอนให้ใครไม่ได้)
ACCOUNT_BONUS_TOKENS = 5_000_000
BURST_WINDOW_MS = 5 * 3600 * 1000
WEEK_MS = 7 * 24 * 3600 * 1000
RESERVATION_TTL_MS = 15 * 60 * 1000   # จองค้างนานกว่านี้ (process ตายกลางทาง) = ไม่นับ

# tier ของ API key -> โควตาต่อวัน (จำนวน request). 0 = ไม่จำกัด (paid)
TIER_DAILY_LIMIT = {
    "free": 1000,  # ฟรี: จำกัดกันคนยิงถล่ม (คีย์บัญชี: ต่อก้อน)
    "paid": 0,     # จ่ายเงิน/ซื้อ API: ไม่จำกัดโควตารายวัน
    "max": 0,
}
VALID_TIERS = set(TIER_DAILY_LIMIT)

_PBKDF2_ITERATIONS = 200_000
_KEY_PREFIX = "lca"          # รูปแบบ key: lca_<tier>_<random>
_KEY_PREFIX_SHOW = 12        # จำนวนอักษรหัว key ที่เก็บไว้โชว์ระบุตัว (ปลอดภัย)

_WRITE_ATTEMPTS = 5          # retry เมื่อ db ถูก lock ชั่วคราว (หลังหมด busy_timeout)
_WRITE_BACKOFF_S = 0.02

_PREPARED: set[str] = set()
_PREPARE_LOCK = threading.Lock()


# ---------- storage (SQLite ผ่าน app/db.py) ----------

def _org_path(project_root: Path) -> Path:
    return Path(project_root) / ORG_FILE_NAME


def _open(path: Path) -> sqlite3.Connection:
    """จุดเดียวที่เปิด connection (tests patch ตรงนี้เพื่อจำลอง db ล้ม)"""
    return db.connect_light(path)


def _is_busy(err: sqlite3.Error) -> bool:
    msg = str(err).lower()
    return "locked" in msg or "busy" in msg


@contextmanager
def _txn(project_root: Path, path: Path):
    """BEGIN IMMEDIATE ... COMMIT; ใช้ write_lock เดียวกับ db.write_txn (ทีละ writer ใน process)"""
    with db.write_lock(project_root):
        conn = _open(path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()


def _prepare(project_root: Path) -> Path:
    """migrate + import org.json ครั้งเดียวต่อ db ต่อ process → คืน path ของ db"""
    path = db.db_path(project_root)
    key = str(path)
    with _PREPARE_LOCK:
        if key in _PREPARED and path.exists():
            return path
        db.ensure_ready(project_root)
        _import_org_json(Path(project_root), path)
        _PREPARED.add(key)
    return path


def _write(project_root: Path, fn):
    """รัน fn(conn) ใน write transaction — retry เมื่อ db busy/locked ชั่วคราว"""
    path = _prepare(project_root)
    for i in range(_WRITE_ATTEMPTS):
        try:
            with _txn(project_root, path) as conn:
                return fn(conn)
        except sqlite3.OperationalError as e:
            if i == _WRITE_ATTEMPTS - 1 or not _is_busy(e):
                raise
            time.sleep(_WRITE_BACKOFF_S * (i + 1))
    raise RuntimeError("unreachable")  # pragma: no cover


def _read(project_root: Path, sql: str, params: tuple = (), one: bool = False):
    path = _prepare(project_root)
    conn = _open(path)
    try:
        cur = conn.execute(sql, params)
        return cur.fetchone() if one else cur.fetchall()
    finally:
        conn.close()


# ---------- one-time import from org.json ----------

def _backup_org_json(project_root: Path, src: Path) -> Path:
    dest_dir = project_root / "backups"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = dest_dir / f"org.json.{stamp}.bak"
    n = 1
    while dest.exists():
        dest = dest_dir / f"org.json.{stamp}-{n}.bak"
        n += 1
    shutil.copy2(src, dest)
    return dest


def _int(value, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _import_rows(conn: sqlite3.Connection, data: dict) -> dict:
    users = data.get("users") if isinstance(data.get("users"), dict) else {}
    keys = data.get("api_keys") if isinstance(data.get("api_keys"), dict) else {}
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    done = {"users": 0, "keys": 0, "usage": 0, "skipped": 0}
    for name, u in users.items():
        if not isinstance(u, dict) or u.get("role") not in VALID_ROLES:
            done["skipped"] += 1
            continue
        cur = conn.execute(
            "INSERT OR IGNORE INTO org_users(username, role, password, active, created_at,"
            " display_name, google_email) VALUES (?,?,?,?,?,?,?)",
            (name, u["role"], u.get("password") or "", 1 if u.get("active", False) else 0,
             u.get("created_at"), u.get("display_name"), u.get("google_email")))
        done["users"] += cur.rowcount
    for key_id, k in keys.items():
        if not isinstance(k, dict) or not k.get("key_hash") or not k.get("owner"):
            done["skipped"] += 1
            continue
        cur = conn.execute(
            "INSERT OR IGNORE INTO org_api_keys(key_id, key_hash, prefix, owner, tier,"
            " daily_limit, used_today, usage_date, active, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (key_id, k["key_hash"], k.get("prefix"), k["owner"], k.get("tier") or "free",
             _int(k.get("daily_limit", 0)), _int(k.get("used_today", 0)), k.get("usage_date"),
             1 if k.get("active", False) else 0, k.get("created_at")))
        done["keys"] += cur.rowcount
    for name, entry in usage.items():
        if isinstance(entry, dict) and entry.get("date"):
            cur = conn.execute(
                "INSERT OR IGNORE INTO org_user_usage(username, usage_date, count) VALUES (?,?,?)",
                (name, str(entry["date"]), _int(entry.get("count", 0))))
            done["usage"] += cur.rowcount
    return done


def _import_org_json(project_root: Path, path: Path) -> dict | None:
    """import org.json ครั้งเดียว (backup ก่อนเสมอ, ไม่ลบไฟล์เดิม) — คืนสรุปหรือ None"""
    src = _org_path(project_root)
    if not src.is_file():
        return None
    conn = _open(path)
    try:
        if conn.execute("SELECT 1 FROM org_meta WHERE name=?", (IMPORT_META,)).fetchone():
            return None
    finally:
        conn.close()
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"[org][warn] อ่าน {ORG_FILE_NAME} เพื่อ import ไม่ได้: {e} — ข้าม (ยังไม่ทำเครื่องหมาย)")
        return None
    if not isinstance(data, dict):
        print(f"[org][warn] {ORG_FILE_NAME} รูปแบบผิด — ข้าม import")
        return None
    backup = _backup_org_json(project_root, src)
    with _txn(project_root, path) as conn:
        if conn.execute("SELECT 1 FROM org_meta WHERE name=?", (IMPORT_META,)).fetchone():
            return None  # อีกโปรเซส import ไปแล้ว
        done = _import_rows(conn, data)
        info = {**done, "backup": str(backup.relative_to(project_root)),
                "at": datetime.now().isoformat(timespec="seconds")}
        conn.execute("INSERT INTO org_meta(name, value) VALUES (?,?)",
                     (IMPORT_META, json.dumps(info, ensure_ascii=False)))
    print(f"[org] import {ORG_FILE_NAME} -> lca.db: users={done['users']} keys={done['keys']} "
          f"skipped={done['skipped']} backup={info['backup']}")
    return info


def store_health(project_root: Path) -> dict:
    """For /healthz: can the key store be read? ok=False means every key would be refused.

    source: "lca.db" when a read works, "unreadable" when the database cannot be opened
    or migrated (disk full, corrupt file, permissions)."""
    try:
        _read(Path(project_root), "SELECT count(*) FROM org_api_keys", one=True)
    except _STORE_ERRORS as e:
        print(f"[org][warn] key store unreadable: {type(e).__name__}")
        return {"ok": False, "source": "unreadable"}
    return {"ok": True, "source": "lca.db"}


def init_storage(project_root: Path) -> dict | None:
    """เรียกตอน server เริ่ม: migrate + import org.json (ครั้งแรก) — คืนข้อมูลการ import ถ้ามี"""
    _prepare(Path(project_root))
    row = _read(Path(project_root), "SELECT value FROM org_meta WHERE name=?", (IMPORT_META,), one=True)
    return json.loads(row["value"]) if row else None


# ---------- password hashing ----------

def _hash_password(password: str, salt: str | None = None) -> str:
    """คืนสตริง 'pbkdf2_sha256$iterations$salt$hash' — เก็บลงไฟล์ได้ตรงๆ"""
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                             salt.encode("utf-8"), _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def _verify_password_hash(password: str, stored: str) -> bool:
    try:
        algo, iters, salt, _ = stored.split("$", 3)
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    candidate = _hash_password(password, salt)
    # compare_digest กัน timing attack
    return hmac.compare_digest(candidate, stored)


# ---------- api key hashing ----------

def _hash_key(raw_key: str) -> str:
    # key เป็น random entropy สูง → sha256 ครั้งเดียวพอ (ไม่ต้อง pbkdf2 แบบรหัสผ่าน)
    return "sha256:" + hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


# ---------- role helpers ----------

def role_at_least(role: str, required: str) -> bool:
    """True ถ้า role มีสิทธิ์ >= required (ใช้เช็ค permission ที่ server)"""
    return ROLE_LEVEL.get(role, 0) >= ROLE_LEVEL.get(required, 99)


# ---------- users ----------

def bootstrap_needed(project_root: Path) -> bool:
    """ยังไม่มี user เลย = ต้อง bootstrap. db ล้ม → False (fail-closed: ไม่เปิดให้สร้าง CEO)"""
    try:
        row = _read(project_root, "SELECT COUNT(*) AS n FROM org_users", one=True)
    except _STORE_ERRORS as e:
        print(f"[org][error] อ่าน org_users ไม่ได้: {e}")
        return False
    return row["n"] == 0


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create_user(project_root: Path, username: str, password: str, role: str,
                created_by_role: str | None = None) -> dict:
    """สร้าง user ใหม่ คืน record (ไม่มี hash)

    กติกาสิทธิ์:
      - ถ้ายังไม่มี user เลย (bootstrap) → สร้าง CEO คนแรกได้เท่านั้น ไม่ต้องมีสิทธิ์
      - หลังจากนั้นต้องมี actor: ADMIN สร้างได้ถึงระดับ USER, CEO สร้างได้ทุกระดับ
    raise ValueError ถ้า input ผิด/ชื่อซ้ำ/สิทธิ์ไม่พอ (ผู้เรียกแปลงเป็น HTTP error)
    """
    username = (username or "").strip()
    if not username:
        raise ValueError("ต้องระบุ username")
    if not password or len(password) < 8:
        raise ValueError("รหัสผ่านต้องยาวอย่างน้อย 8 ตัวอักษร")
    if role not in VALID_ROLES:
        raise ValueError(f"role ไม่ถูกต้อง: {role} (ต้องเป็น {sorted(VALID_ROLES)})")
    hashed = _hash_password(password)  # ช้า (PBKDF2) — ทำก่อนจับ write lock

    def op(conn):
        if conn.execute("SELECT 1 FROM org_users WHERE username=?", (username,)).fetchone():
            raise ValueError(f"มี user ชื่อ {username} อยู่แล้ว")
        is_bootstrap = conn.execute("SELECT COUNT(*) FROM org_users").fetchone()[0] == 0
        if is_bootstrap:
            if role != "CEO":
                raise ValueError("user คนแรกต้องเป็น CEO (bootstrap)")
        else:
            if created_by_role is None:
                raise ValueError("ต้องมีสิทธิ์ผู้สร้าง (actor) เพื่อสร้าง user")
            if not role_at_least(created_by_role, "ADMIN"):
                raise ValueError("ต้องเป็น ADMIN ขึ้นไปจึงสร้าง user ได้")
            # ห้ามสร้าง role ที่สูงกว่าหรือเท่ากับตัวเอง (ADMIN สร้าง CEO/ADMIN ไม่ได้)
            if ROLE_LEVEL[role] >= ROLE_LEVEL[created_by_role] and created_by_role != "CEO":
                raise ValueError(f"{created_by_role} สร้าง role {role} ไม่ได้ (สิทธิ์ไม่พอ)")
        conn.execute("INSERT INTO org_users(username, role, password, active, created_at)"
                     " VALUES (?,?,?,1,?)", (username, role, hashed, _now_iso()))

    _write(project_root, op)
    return {"username": username, "role": role, "active": True}


def verify_password(project_root: Path, username: str, password: str) -> dict | None:
    """ตรวจ username/password — คืน record (ไม่มี hash) ถ้าถูกและ active, ไม่งั้น None"""
    try:
        user = _read(project_root, "SELECT role, password, active FROM org_users WHERE username=?",
                     (username,), one=True)
    except _STORE_ERRORS as e:
        print(f"[org][error] อ่าน user ไม่ได้: {e}")
        return None
    if not user or not user["active"]:
        return None
    if not _verify_password_hash(password, user["password"] or ""):
        return None
    return {"username": username, "role": user["role"], "active": True}


def set_user_active(project_root: Path, username: str, active: bool, actor_role: str) -> bool:
    """เปิด/ปิด user — ต้องเป็น ADMIN ขึ้นไป คืน True ถ้าเจอและแก้สำเร็จ"""
    if not role_at_least(actor_role, "ADMIN"):
        raise ValueError("ต้องเป็น ADMIN ขึ้นไปจึงเปิด/ปิด user ได้")

    def op(conn):
        row = conn.execute("SELECT role FROM org_users WHERE username=?", (username,)).fetchone()
        if not row:
            return False
        # ADMIN ปิด CEO ไม่ได้
        if ROLE_LEVEL[row["role"]] >= ROLE_LEVEL["CEO"] and actor_role != "CEO":
            raise ValueError("ADMIN ปิดบัญชี CEO ไม่ได้")
        conn.execute("UPDATE org_users SET active=? WHERE username=?",
                     (1 if active else 0, username))
        return True

    return _write(project_root, op)


def list_users(project_root: Path) -> list:
    """คืนรายชื่อ user (ไม่มี password hash) — เรียงตามชื่อ"""
    rows = _read(project_root, "SELECT username, role, active, created_at FROM org_users"
                               " ORDER BY username")
    return [{"username": r["username"], "role": r["role"], "active": bool(r["active"]),
             "created_at": r["created_at"]} for r in rows]


# ---------- api keys ----------

def _today_str() -> str:
    """วันปัจจุบันตามเวลา Asia/Bangkok (ตัวนับคำขอรายวันรีเซ็ตเที่ยงคืนไทย ไม่ใช่ UTC)"""
    return datetime.now(BANGKOK).date().isoformat()


def _key_letter(tier: str) -> str:
    """The letter after ``lca_``. Only ``f`` and ``p`` pass the Access Key shape check (the gate
    and the hub), so every paying tier ("paid", "max") is a ``p`` key; the tier itself is read
    from the key's row, never from its prefix."""
    return "f" if tier == "free" else "p"


def _insert_key(conn, key_id: str, raw_key: str, owner: str, tier: str) -> None:
    conn.execute(
        "INSERT INTO org_api_keys(key_id, key_hash, prefix, owner, tier, daily_limit,"
        " used_today, usage_date, active, created_at) VALUES (?,?,?,?,?,?,0,?,1,?)",
        (key_id, _hash_key(raw_key), raw_key[:_KEY_PREFIX_SHOW], owner, tier,
         TIER_DAILY_LIMIT[tier], _today_str(), _now_iso()))


def create_api_key(project_root: Path, owner: str, tier: str, actor_role: str) -> dict:
    """ออก API key ใหม่ให้ owner — ต้องเป็น ADMIN ขึ้นไป

    คืน dict ที่มี field 'key' = ค่าเต็ม (โชว์ครั้งเดียวเท่านั้น!) + metadata
    หลังจากนี้ระบบเก็บแค่ hash กู้ค่าเต็มคืนไม่ได้
    """
    if not role_at_least(actor_role, "ADMIN"):
        raise ValueError("ต้องเป็น ADMIN ขึ้นไปจึงออก API key ได้")
    if tier not in VALID_TIERS:
        raise ValueError(f"tier ไม่ถูกต้อง: {tier} (ต้องเป็น {sorted(VALID_TIERS)})")

    raw_key = f"{_KEY_PREFIX}_{_key_letter(tier)}_{secrets.token_urlsafe(32)}"
    key_id = secrets.token_hex(8)

    def op(conn):
        if not conn.execute("SELECT 1 FROM org_users WHERE username=?", (owner,)).fetchone():
            raise ValueError(f"ไม่พบ user เจ้าของ key: {owner}")
        _insert_key(conn, key_id, raw_key, owner, tier)

    _write(project_root, op)
    return {
        "key_id": key_id,
        "key": raw_key,                 # <<< โชว์ครั้งเดียว
        "owner": owner,
        "tier": tier,
        "daily_limit": TIER_DAILY_LIMIT[tier],
        "prefix": raw_key[:_KEY_PREFIX_SHOW],
    }


_VERIFY_SQL = (
    "SELECT k.key_id, k.key_hash, k.owner, k.tier, k.daily_limit,"
    " u.role AS role, u.active AS user_active"
    " FROM org_api_keys k LEFT JOIN org_users u ON u.username = k.owner"
    " WHERE k.key_hash = ? AND k.active = 1 LIMIT 1"
)


def verify_api_key(project_root: Path, raw_key: str) -> dict | None:
    """ตรวจ API key ดิบ — คืน record (key_id/owner/tier/role ฯลฯ ไม่มี hash) ถ้าใช้ได้

    ใช้ได้ = key มีอยู่ + active + เจ้าของยังมีตัวตนและ active. ค้นด้วย index key_hash
    db ล้ม → None (fail-closed)
    """
    if not raw_key:
        return None
    target = _hash_key(raw_key)
    try:
        rec = _read(project_root, _VERIFY_SQL, (target,), one=True)
    except _STORE_ERRORS as e:
        print(f"[org][error] ตรวจ API key ไม่ได้: {e}")
        return None
    if rec is None or not hmac.compare_digest(rec["key_hash"], target):
        return None
    if not rec["role"] or not rec["user_active"]:
        return None  # เจ้าของถูกปิด/ไม่มีตัวตน → key ใช้ไม่ได้
    return {
        "key_id": rec["key_id"],
        "username": rec["owner"],   # ให้ identity มี field เดียวกับ master/local (/api/me)
        "owner": rec["owner"],
        "role": rec["role"],
        "tier": rec["tier"],
        "daily_limit": rec["daily_limit"],
    }


def _account_daily(conn, key_id: str) -> dict | None:
    """คีย์ของบัญชี Google (มี purpose): โควตาคำขอรายวันเป็นของก้อน (chat / api) ของบัญชี
    ตาม TIER_DAILY_LIMIT[tier ของแพ็กเกจ] ที่อ่านตอนนี้ — ไม่ใช่ daily_limit ที่เก็บไว้ในคีย์
    (คีย์ที่สร้างก่อน #303 เก็บ 100 ไว้). คืน None สำหรับคีย์ที่ผู้ดูแลออก (purpose NULL)
    ซึ่งใช้ daily_limit ของตัวเองเหมือนเดิม. คืน {"scope", "limit", "used"}; limit 0 = ไม่จำกัด"""
    scope = _scope(conn, key_id)
    if scope is None or scope["account"] is None:
        return None
    limit = TIER_DAILY_LIMIT.get(scope["tier"], 0)
    used = _account_daily_used(conn, scope) if limit > 0 else 0
    return {"scope": scope, "limit": limit, "used": used}


def has_quota(project_root: Path, key_id: str) -> bool:
    """เช็คว่า key นี้ยังมีโควตาเหลือวันนี้ไหม โดย 'ไม่หัก' (peek อย่างเดียว)

    ใช้ที่ server เพื่อปฏิเสธเร็วก่อนอ่าน body. การหักจริงคือ consume_quota (จองแบบ atomic
    ก่อนเรียกโมเดล) และถ้าโมเดล/แชทล้มเหลว server จะเรียก refund_quota คืนให้
    คีย์ของบัญชี Google ใช้เพดานของก้อนบัญชี (เหมือน quota_reserve ของ gateway)
    """
    try:
        conn = _open(_prepare(project_root))
        try:
            rec = conn.execute("SELECT active, daily_limit, used_today, usage_date"
                               " FROM org_api_keys WHERE key_id=?", (key_id,)).fetchone()
            account = _account_daily(conn, key_id) if rec and rec["active"] else None
        finally:
            conn.close()
    except _STORE_ERRORS as e:
        print(f"[org][error] อ่านโควตาไม่ได้: {e}")
        return False
    if not rec or not rec["active"]:
        return False
    if account is not None:
        return account["limit"] == 0 or account["used"] < account["limit"]
    if rec["daily_limit"] == 0:
        return True  # paid = ไม่จำกัด
    if rec["usage_date"] != _today_str():
        return True  # ข้ามวันแล้ว โควตารีเซ็ต
    return rec["used_today"] < rec["daily_limit"]


# หัก 1 แบบ atomic ในคำสั่งเดียว: ข้ามวัน = เริ่มนับ 1 ใหม่, ไม่งั้น +1 เฉพาะเมื่อยังไม่ถึง limit
_CONSUME_SQL = (
    "UPDATE org_api_keys SET"
    " used_today = CASE WHEN usage_date = :today THEN used_today + 1 ELSE 1 END,"
    " usage_date = :today"
    " WHERE key_id = :key_id AND active = 1 AND daily_limit > 0"
    " AND (usage_date IS NOT :today OR used_today < daily_limit)"
    " RETURNING used_today, daily_limit"
)
# Account keys share one daily count per bucket (chat / api), checked over all of that bucket's
# keys before this runs.
_ACCOUNT_CONSUME_SQL = (
    "UPDATE org_api_keys SET"
    " used_today = CASE WHEN usage_date = :today THEN used_today + 1 ELSE 1 END,"
    " usage_date = :today WHERE key_id = :key_id AND active = 1"
)


def consume_quota(project_root: Path, key_id: str) -> tuple:
    """หัก 1 โควตาของ key — คืน (ok, remaining)

    - tier paid (daily_limit=0) → ไม่จำกัด ok=True, remaining=-1 (แทน unlimited)
    - รีเซ็ตตัวนับอัตโนมัติเมื่อข้ามวัน
    - เกินโควตา → ok=False ไม่หักเพิ่ม
    - บันทึกลง db ไม่สำเร็จ → ok=False (fail-closed; ไม่ปล่อยผ่านทั้งที่ไม่ได้นับ)
    - server เรียกเพื่อ "จอง" ก่อนเรียกโมเดล และเรียก refund_quota เมื่อไม่ได้คำตอบ
    """
    params = {"today": _today_str(), "key_id": key_id}

    def op(conn):
        active = conn.execute("SELECT 1 FROM org_api_keys WHERE key_id=? AND active=1",
                              (key_id,)).fetchone()
        account = _account_daily(conn, key_id) if active else None
        if account is not None:  # คีย์ของบัญชี: นับรวมทั้งก้อน เพดาน = tier ของแพ็กเกจ
            if account["limit"] == 0:
                return (True, -1)
            if account["used"] >= account["limit"]:
                return (False, 0)
            conn.execute(_ACCOUNT_CONSUME_SQL, params)
            return (True, account["limit"] - account["used"] - 1)
        row = conn.execute(_CONSUME_SQL, params).fetchone()
        if row is not None:
            return (True, row["daily_limit"] - row["used_today"])
        rec = conn.execute("SELECT active, daily_limit FROM org_api_keys WHERE key_id=?",
                           (key_id,)).fetchone()
        if rec and rec["active"] and rec["daily_limit"] == 0:
            return (True, -1)  # unlimited (paid)
        return (False, 0)      # ไม่มี key / ปิดแล้ว / เต็มโควตา

    try:
        return _write(project_root, op)
    except _STORE_ERRORS as e:
        print(f"[org][error] หักโควตาไม่สำเร็จ: {e}")
        return (False, 0)


class RefundResult(enum.Enum):
    """ผลของ refund_quota — bool() เป็น True เฉพาะ REFUNDED (เข้ากันได้กับโค้ดเดิมที่เช็ค bool)"""
    REFUNDED = "refunded"        # คืนแล้วและบันทึกสำเร็จ
    NOTHING = "nothing"          # ไม่มีอะไรต้องคืน (ไม่มี key / paid / ข้ามวัน / used=0)
    SAVE_FAILED = "save_failed"  # บันทึกการคืนลง db ไม่สำเร็จ

    def __bool__(self) -> bool:
        return self is RefundResult.REFUNDED


def refund_quota(project_root: Path, key_id: str) -> RefundResult:
    """คืน 1 โควตาที่ consume_quota จองไว้ (ใช้เมื่อโมเดล/แชทล้มเหลว)

    - ไม่ติดลบ (used_today ต่ำสุด 0); tier paid/ข้ามวันแล้ว = NOTHING
    - บันทึกไม่สำเร็จ = SAVE_FAILED (ผู้เรียกควร log warn)
    """
    def op(conn):
        account = _account_daily(conn, key_id)
        if account is not None and account["limit"] == 0:
            return RefundResult.NOTHING  # แพ็กเกจไม่จำกัด: consume_quota ไม่ได้นับ
        # คีย์ของบัญชีนับลง used_today ของคีย์นั้นเสมอ (ไม่ขึ้นกับ daily_limit ที่เก็บไว้)
        guard = "" if account is not None else " AND daily_limit > 0"
        cur = conn.execute(
            "UPDATE org_api_keys SET used_today = used_today - 1"
            f" WHERE key_id=?{guard} AND usage_date=? AND used_today > 0",
            (key_id, _today_str()))
        return RefundResult.REFUNDED if cur.rowcount == 1 else RefundResult.NOTHING

    try:
        return _write(project_root, op)
    except _STORE_ERRORS as e:
        print(f"[org][error] คืนโควตาไม่สำเร็จ: {e}")
        return RefundResult.SAVE_FAILED



def _token_count(value) -> int | None:
    """จำนวน token จาก backend: int >= 0 เท่านั้น, อย่างอื่น = None (ไม่เดา)"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def record_usage_event(project_root: Path, key_id: str | None, owner: str | None,
                       tier: str | None, model: str | None, usage: dict | None,
                       endpoint: str = "chat", at_ms: int | None = None) -> dict:
    """บันทึก 1 คำขอที่ส่งคำตอบสำเร็จ พร้อม token จริงจากโมเดล (usage_events, F2)

    usage = {"prompt_tokens": int, "completion_tokens": int}; ค่าที่ไม่มี/ผิดรูป = NULL
    total_tokens = ผลรวมเมื่อมีครบทั้งสองค่า. เขียนใน transaction เดียว (BEGIN IMMEDIATE)
    raise error ของ store ให้ผู้เรียกตัดสินใจ (gateway: log warn, ไม่ทำให้คำตอบพัง)
    """
    usage = usage if isinstance(usage, dict) else {}
    prompt = _token_count(usage.get("prompt_tokens"))
    completion = _token_count(usage.get("completion_tokens"))
    total = prompt + completion if prompt is not None and completion is not None else None
    row = {"at_ms": int(time.time() * 1000) if at_ms is None else int(at_ms),
           "key_id": key_id, "owner": owner, "tier": tier or None,
           "endpoint": (endpoint or "chat").strip() or "chat", "model": model or None,
           "prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}

    def op(conn):
        cur = conn.execute(
            "INSERT INTO usage_events(at_ms, key_id, owner, tier, endpoint, model,"
            " prompt_tokens, completion_tokens, total_tokens) VALUES (?,?,?,?,?,?,?,?,?)",
            tuple(row.values()))
        return {"id": cur.lastrowid, **row}

    return _write(project_root, op)



def drop_usage_event(project_root: Path, event_id: int) -> bool:
    """ลบ event ที่เพิ่งบันทึก เมื่อส่งคำตอบไม่ถึงผู้เรียก (คู่กับ refund_quota) — ไม่ raise

    The sign-up bonus that quota_settle took for this event goes back to the account too, so an
    answer the caller never received costs neither the weekly window nor the bonus."""
    def op(conn):
        row = conn.execute("SELECT e.bonus_tokens, k.owner, k.purpose FROM usage_events e"
                           " LEFT JOIN org_api_keys k ON k.key_id = e.key_id WHERE e.id=?",
                           (int(event_id),)).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM usage_events WHERE id=?", (int(event_id),))
        bonus = int(row["bonus_tokens"] or 0)
        if bonus > 0 and row["owner"] and row["purpose"] is not None:
            conn.execute("UPDATE account_plans SET bonus_used = MAX(0, bonus_used - ?), updated_ms=?"
                         " WHERE username=?", (bonus, _now_ms(), row["owner"]))
        return True

    try:
        return _write(project_root, op)
    except _STORE_ERRORS as e:
        print(f"[org][error] ลบ usage event ไม่สำเร็จ: {type(e).__name__}")
        return False

def token_totals(project_root: Path, key_id: str, since_ms: int,
                 until_ms: int | None = None) -> dict:
    """รวม token และจำนวนคำขอของ key ในช่วง [since_ms, until_ms) — ฐานของ burst/weekly window (F3, quota_rollover)

    unknown_requests = คำขอที่ backend ไม่ได้บอกจำนวน token (นับใน requests แต่ไม่อยู่ใน tokens)
    """
    sql = ("SELECT COALESCE(SUM(total_tokens), 0) AS tokens,"
           " COALESCE(SUM(requests), 0) AS requests,"
           " COALESCE(SUM(CASE WHEN total_tokens IS NULL THEN requests ELSE 0 END), 0) AS unknown"
           " FROM usage_events WHERE key_id=? AND at_ms >= ?")
    params: tuple = (key_id, int(since_ms))
    if until_ms is not None:
        sql += " AND at_ms < ?"
        params += (int(until_ms),)
    r = _read(project_root, sql, params, one=True)
    return {"tokens": int(r["tokens"]), "requests": int(r["requests"]),
            "unknown_requests": int(r["unknown"])}


# ---------- Hybrid Dual-Window Quota (F3) ----------
# ยอดใช้ของแต่ละหน้าต่าง = SUM(usage_events ที่คิดเงิน) + การจองที่ยังเปิดอยู่ ตั้งแต่ต้นหน้าต่าง
# จึงไม่มีตัวนับให้รีเซ็ต: ข้ามพุธ 15:00 แล้ว week_start ใหม่ก็เริ่มรวมจาก 0 เอง (แม้เครื่องปิดอยู่)

def _now_ms() -> int:
    return int(time.time() * 1000)


def _iso_bkk(ms: int | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, BANGKOK).isoformat(timespec="seconds")


def week_start_ms(now_ms: int) -> int:
    """ต้นสัปดาห์โควตา = พุธ 15:00 Asia/Bangkok ล่าสุดที่ <= now (พุธ 08:00 UTC)"""
    now = datetime.fromtimestamp(now_ms / 1000, BANGKOK)
    start = (now - timedelta(days=(now.weekday() - 2) % 7)).replace(hour=15, minute=0, second=0,
                                                                     microsecond=0)
    if start > now:
        start -= timedelta(days=7)
    return int(start.timestamp() * 1000)


def next_week_start_ms(now_ms: int) -> int:
    """รอบรีเซ็ตโควตารายสัปดาห์ถัดไป = พุธ 15:00 Asia/Bangkok ถัดจาก now"""
    return week_start_ms(now_ms) + WEEK_MS


def next_midnight_ms(now_ms: int) -> int:
    """เที่ยงคืนถัดไปตามเวลาไทย (รีเซ็ตตัวนับคำขอรายวันของ free)"""
    now = datetime.fromtimestamp(now_ms / 1000, BANGKOK)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(nxt.timestamp() * 1000)


def _quota_since(conn) -> int:
    row = conn.execute("SELECT value FROM org_meta WHERE name='quota_since_ms'").fetchone()
    try:
        return int(row["value"]) if row else 0
    except (TypeError, ValueError):
        return 0


# คีย์ของบัญชีในก้อนเดียวกัน (รวมคีย์ที่ยกเลิกแล้ว) — เงื่อนไขเป็นค่าคงที่ ไม่มีค่าจากผู้ใช้
_BUCKET_KEYS = {
    "chat": "SELECT key_id FROM org_api_keys WHERE owner=? AND purpose = 'web'",
    "api": "SELECT key_id FROM org_api_keys WHERE owner=? AND purpose IS NOT NULL AND purpose <> 'web'",
}


def _scope(conn, key_id: str) -> dict | None:
    """Who a key's quota belongs to.

    A Google account has two buckets: "chat" (purpose web, the hub's Chat AI) and "api"
    (terminal, agent). Each bucket has its own 5-hour window and weekly window, summed over all
    of the account's keys in that bucket, revoked ones included; use in one bucket never counts
    against the other. The package and the one-time sign-up bonus are the account's, shared by
    both buckets. Making more keys, or revoking and re-creating one, never adds tokens.
    A key an admin issued (purpose NULL) keeps its own quota, as before."""
    key = conn.execute("SELECT owner, purpose, tier, daily_limit, used_today, usage_date, active"
                       " FROM org_api_keys WHERE key_id=?", (key_id,)).fetchone()
    if key is None:
        return None
    if key["purpose"] is not None and key["owner"]:
        plan = conn.execute("SELECT tier, bonus_tokens, bonus_used FROM account_plans WHERE username=?",
                            (key["owner"],)).fetchone()
        tier = plan["tier"] if plan is not None else "free"
        bonus = (int(plan["bonus_tokens"]), max(0, int(plan["bonus_tokens"]) - int(plan["bonus_used"]))) \
            if plan is not None else (0, 0)
        bucket = QUOTA_BUCKETS.get(key["purpose"], "api")
        return {"key_id": key_id, "key": key, "account": key["owner"], "tier": tier, "bucket": bucket,
                "burst_id": f"acct:{key['owner']}:{bucket}", "bonus": bonus,
                "where": f"key_id IN ({_BUCKET_KEYS[bucket]})", "arg": key["owner"]}
    return {"key_id": key_id, "key": key, "account": None, "tier": key["tier"], "bucket": None,
            "burst_id": key_id, "bonus": None, "where": "key_id=?", "arg": key_id}


def _window_parts(conn, scope: dict, start_ms: int, since_ms: int, now_ms: int) -> tuple[int, int]:
    """(charged, held): token ที่คิดแล้ว และที่จองค้างอยู่ ในหน้าต่างนี้"""
    charged = conn.execute(
        "SELECT COALESCE(SUM(COALESCE(charged_tokens, total_tokens, 0)), 0) FROM usage_events"
        f" WHERE {scope['where']} AND at_ms >= ?", (scope["arg"], max(start_ms, since_ms))).fetchone()[0]
    held = conn.execute(
        "SELECT COALESCE(SUM(tokens), 0) FROM quota_reservations"
        f" WHERE {scope['where']} AND at_ms >= ? AND at_ms > ?",
        (scope["arg"], start_ms, now_ms - RESERVATION_TTL_MS)).fetchone()[0]
    return int(charged), int(held)


def _window_used(conn, scope: dict, start_ms: int, since_ms: int, now_ms: int) -> int:
    charged, held = _window_parts(conn, scope, start_ms, since_ms, now_ms)
    return charged + held


def _other_bucket_bonus_held(conn, scope: dict, limit: int, start_ms: int, since_ms: int,
                             now_ms: int) -> int:
    """โบนัสที่อีกก้อนของบัญชีเดียวกันจองค้างไว้ (ส่วนของการจองที่เกินเพดานรายสัปดาห์ของก้อนนั้น)

    โบนัสใช้ร่วมกันทั้ง 2 ก้อน แต่ bonus_used ถูกหักตอน settle เท่านั้น — ถ้าไม่หักส่วนที่อีกก้อน
    จองค้างไว้ ทั้ง 2 ก้อนจะเห็นโบนัสเต็มและจองเกินโบนัสที่มีจริงได้พร้อมกัน"""
    other = "api" if scope["bucket"] == "chat" else "chat"
    view = dict(scope, bucket=other, where=f"key_id IN ({_BUCKET_KEYS[other]})")
    charged, held = _window_parts(conn, view, start_ms, since_ms, now_ms)
    return max(0, charged + held - limit) - max(0, charged - limit)


def _account_daily_used(conn, scope: dict) -> int:
    """คำขอวันนี้ของก้อนนี้ของบัญชี (chat กับ api นับแยกกัน)"""
    return int(conn.execute(f"SELECT COALESCE(SUM(used_today), 0) FROM org_api_keys"
                            f" WHERE {scope['where']} AND usage_date=?",
                            (scope["arg"], _today_str())).fetchone()[0])


def _meter(used: int, limit: int, resets_ms: int | None) -> dict:
    percent = min(100, round(used * 100 / limit)) if limit > 0 else 0
    return {"used": used, "limit": limit, "percent": percent, "resets_at": _iso_bkk(resets_ms)}


def _quota_view(conn, key_id: str, now_ms: int, scope: dict | None = None) -> dict | None:
    """telemetry ของ key ณ now — burst / weekly / daily_requests / plan (ไม่มี key/hash)"""
    scope = scope or _scope(conn, key_id)
    if scope is None:
        return None
    key = scope["key"]
    limits = TIER_TOKEN_LIMITS.get(scope["tier"], TIER_TOKEN_LIMITS["free"])
    since = _quota_since(conn)
    row = conn.execute("SELECT start_ms FROM quota_burst WHERE key_id=?", (scope["burst_id"],)).fetchone()
    if row is not None and now_ms < row["start_ms"] + BURST_WINDOW_MS:
        burst = _meter(_window_used(conn, scope, row["start_ms"], since, now_ms), limits["burst"],
                       row["start_ms"] + BURST_WINDOW_MS)
    else:  # ยังไม่มีหน้าต่าง: คำขอถัดไปจะเปิดหน้าต่างใหม่ 5 ชั่วโมง
        burst = _meter(0, limits["burst"], None)
    ws = week_start_ms(now_ms)
    weekly = _meter(_window_used(conn, scope, ws, since, now_ms), limits["weekly"], ws + WEEK_MS)
    daily = None
    if scope["account"] is not None:
        limit = TIER_DAILY_LIMIT.get(scope["tier"], 0)
        if limit > 0:
            daily = {"used": _account_daily_used(conn, scope), "limit": limit,
                     "resets_at": _iso_bkk(next_midnight_ms(now_ms))}
    elif key["daily_limit"] > 0:
        used = key["used_today"] if key["usage_date"] == _today_str() else 0
        daily = {"used": used, "limit": key["daily_limit"], "resets_at": _iso_bkk(next_midnight_ms(now_ms))}
    bonus = None
    if scope["bonus"] is not None:
        # remaining = โบนัสที่ก้อนนี้ใช้ได้จริงตอนนี้ (หักส่วนที่อีกก้อนจองค้างไว้แล้ว)
        held = _other_bucket_bonus_held(conn, scope, limits["weekly"], ws, since, now_ms) \
            if scope["bonus"][1] > 0 else 0
        bonus = {"granted": scope["bonus"][0], "remaining": max(0, scope["bonus"][1] - held)}
    plan = {"tier": scope["tier"], "scope": "account" if scope["account"] else "key",
            "bucket": scope["bucket"], "bonus": bonus}
    return {"burst": burst, "weekly": weekly, "daily_requests": daily, "plan": plan, "blocked_by": None}


def _blocked(view: dict, estimate: int) -> str | None:
    burst, weekly = view["burst"], view["weekly"]
    if burst["resets_at"] is not None and burst["used"] + estimate > burst["limit"]:
        return "burst"
    if burst["resets_at"] is None and estimate > burst["limit"]:
        return "burst"
    bonus_left = (view["plan"]["bonus"] or {}).get("remaining", 0)
    if weekly["used"] + estimate > weekly["limit"] + bonus_left:
        return "weekly"
    daily = view["daily_requests"]
    if daily is not None and daily["used"] >= daily["limit"]:
        return "daily_requests"
    return None


def credit_cost(tokens: int, satang_per_1k: int) -> int:
    """ราคาเป็นสตางค์ของ token จำนวนนี้ ปัดขึ้น (1 token ก็คิดอย่างน้อย 1 สตางค์ เมื่อเปิดคิดเงิน)"""
    tokens, price = max(0, int(tokens)), max(0, int(satang_per_1k))
    return (tokens * price + 999) // 1000


def _credit_view(conn, username: str, now_ms: int) -> dict | None:
    """ยอดของบัญชี: balance = ในบัญชี, held = จองไว้ให้แชทที่กำลังตอบ, available = ใช้ได้จริง"""
    row = conn.execute("SELECT balance_satang FROM wallets WHERE username=?", (username,)).fetchone()
    if row is None:
        return None
    held = conn.execute(
        "SELECT COALESCE(SUM(credit_satang), 0) FROM quota_reservations"
        " WHERE credit_owner=? AND at_ms > ?", (username, now_ms - RESERVATION_TTL_MS)).fetchone()[0]
    balance = int(row["balance_satang"])
    return {"balance_satang": balance, "held_satang": int(held), "available_satang": balance - int(held)}


def _credit_payer(conn, key_id: str) -> str | None:
    """คีย์ของบัญชี Google (สร้างจาก Console, มี purpose) จ่ายด้วยเครดิตของเจ้าของ
    คีย์ที่ผู้ดูแลออกให้ไม่ถูกคิดเครดิต (เหมือนเดิม)"""
    row = conn.execute("SELECT owner, purpose FROM org_api_keys WHERE key_id=?", (key_id,)).fetchone()
    return row["owner"] if row is not None and row["purpose"] is not None else None


def quota_reserve(project_root: Path, key_id: str, estimate: int, now_ms: int | None = None,
                  credit_satang_per_1k: int = 0) -> dict:
    """จอง token = estimate ในทั้งหน้าต่าง 5 ชั่วโมงและรายสัปดาห์ + หัก 1 คำขอรายวัน (free) — atomic

    คีย์ของบัญชี Google นับรวมทั้งบัญชีแยกตามก้อน chat / api (ดู _scope);
    เพดานรายสัปดาห์ของก้อนเต็มแล้วใช้โบนัสที่เหลือ (ของบัญชี ใช้ร่วมกันทั้ง 2 ก้อน) ต่อได้

    เมื่อเปิดคิดเครดิต (credit_satang_per_1k > 0) และเป็นคีย์ของบัญชี Google: จองค่า estimate
    เป็นสตางค์จาก wallet ด้วยใน transaction เดียวกัน

    คืน {"ok", "reservation", "blocked_by", "quota", "credit"}:
      ok=False + blocked_by "burst" | "weekly" | "daily_requests" = เต็ม (quota บอกเวลาปลดล็อก)
      ok=False + blocked_by "credit" = เครดิตไม่พอ (credit บอกยอด, None = ยังไม่มี wallet)
      ok=False + blocked_by "unavailable" = store ใช้ไม่ได้ (fail closed)
    """
    now_ms = _now_ms() if now_ms is None else int(now_ms)
    estimate = max(0, int(estimate))
    price = max(0, int(credit_satang_per_1k or 0))

    def op(conn):
        conn.execute("DELETE FROM quota_reservations WHERE key_id=? AND at_ms <= ?",
                     (key_id, now_ms - RESERVATION_TTL_MS))
        scope = _scope(conn, key_id)
        view = _quota_view(conn, key_id, now_ms, scope) if scope is not None else None
        if view is None:
            return {"ok": False, "reservation": None, "blocked_by": "unavailable", "quota": None}
        blocked = _blocked(view, estimate)
        if blocked:
            view["blocked_by"] = blocked
            return {"ok": False, "reservation": None, "blocked_by": blocked, "quota": view, "credit": None}
        payer = _credit_payer(conn, key_id) if price > 0 else None
        cost, credit = 0, None
        if payer is not None:
            cost = credit_cost(estimate, price)
            credit = _credit_view(conn, payer, now_ms)
            if credit is None or credit["available_satang"] < cost:
                return {"ok": False, "reservation": None, "blocked_by": "credit", "quota": view,
                        "credit": credit}
        daily = 0
        if view["daily_requests"] is not None and scope["account"] is not None:
            if view["daily_requests"]["used"] >= view["daily_requests"]["limit"]:
                view["blocked_by"] = "daily_requests"
                return {"ok": False, "reservation": None, "blocked_by": "daily_requests", "quota": view,
                        "credit": None}
            conn.execute(_ACCOUNT_CONSUME_SQL, {"today": _today_str(), "key_id": key_id})
            daily = 1
        elif view["daily_requests"] is not None:
            if conn.execute(_CONSUME_SQL, {"today": _today_str(), "key_id": key_id}).fetchone() is None:
                view["blocked_by"] = "daily_requests"
                return {"ok": False, "reservation": None, "blocked_by": "daily_requests", "quota": view,
                        "credit": None}
            daily = 1
        if view["burst"]["resets_at"] is None:  # เปิดหน้าต่าง 5 ชั่วโมงใหม่ที่คำขอนี้
            conn.execute("INSERT OR REPLACE INTO quota_burst(key_id, start_ms) VALUES (?,?)",
                         (scope["burst_id"], now_ms))
        cur = conn.execute("INSERT INTO quota_reservations(key_id, at_ms, tokens, daily, credit_owner,"
                           " credit_satang) VALUES (?,?,?,?,?,?)",
                           (key_id, now_ms, estimate, daily, payer, cost))
        return {"ok": True, "reservation": cur.lastrowid, "blocked_by": None,
                "quota": _quota_view(conn, key_id, now_ms),
                "credit": _credit_view(conn, payer, now_ms) if payer else None}

    try:
        return _write(project_root, op)
    except _STORE_ERRORS as e:
        print(f"[org][error] จองโควตาไม่สำเร็จ: {type(e).__name__}")
        return {"ok": False, "reservation": None, "blocked_by": "unavailable", "quota": None, "credit": None}


def quota_release(project_root: Path, reservation: int, now_ms: int | None = None) -> bool:
    """แชทไม่ได้คำตอบ (ล้ม / ไม่ว่าง / ผู้เรียกหายไป): คืน token ที่จอง + คืนคำขอรายวัน

    ถ้าคำขอนี้เป็นคนเปิดหน้าต่าง 5 ชั่วโมงและยังไม่มีอะไรถูกคิดในหน้าต่างนั้น → ปิดหน้าต่างทิ้ง
    (คำขอที่ล้มไม่ควรเริ่มนับเวลา 5 ชั่วโมง). คืน True เมื่อคืนสำเร็จ — ไม่ raise
    """
    now_ms = _now_ms() if now_ms is None else int(now_ms)

    def op(conn):
        res = conn.execute("SELECT key_id, at_ms, daily FROM quota_reservations WHERE id=?",
                           (int(reservation),)).fetchone()
        if res is None:
            return False
        conn.execute("DELETE FROM quota_reservations WHERE id=?", (int(reservation),))
        if res["daily"]:
            conn.execute("UPDATE org_api_keys SET used_today = used_today - 1"
                         " WHERE key_id=? AND usage_date=? AND used_today > 0",
                         (res["key_id"], _today_str()))
        scope = _scope(conn, res["key_id"])
        if scope is None:
            return True
        burst = conn.execute("SELECT start_ms FROM quota_burst WHERE key_id=?", (scope["burst_id"],)).fetchone()
        if burst is not None and burst["start_ms"] == res["at_ms"]:
            busy = conn.execute(
                f"SELECT (SELECT COUNT(*) FROM usage_events WHERE {scope['where']} AND at_ms >= ?)"
                f" + (SELECT COUNT(*) FROM quota_reservations WHERE {scope['where']} AND at_ms >= ?"
                " AND at_ms > ?)",
                (scope["arg"], burst["start_ms"], scope["arg"], burst["start_ms"],
                 now_ms - RESERVATION_TTL_MS)).fetchone()[0]
            if not busy:
                conn.execute("DELETE FROM quota_burst WHERE key_id=?", (scope["burst_id"],))
        return True

    try:
        return _write(project_root, op)
    except _STORE_ERRORS as e:
        print(f"[org][error] คืนโควตาไม่สำเร็จ: {type(e).__name__}")
        return False


def quota_settle(project_root: Path, reservation: int, owner: str | None, tier: str | None,
                 model: str | None, usage: dict | None, endpoint: str = "chat",
                 now_ms: int | None = None, credit_satang_per_1k: int = 0) -> dict:
    """แชทได้คำตอบ: เปลี่ยนการจองเป็นยอดจริง + บันทึก usage_events ใน transaction เดียว

    ถ้าการจองนี้ถือเครดิตไว้: หักเครดิตตาม token จริง (ledger reason "chat", ref = event id,
    idempotency "chat:<reservation>") ใน transaction เดียวกัน — settle ซ้ำไม่หักซ้ำ

    charged_tokens = token จริงจากโมเดล (prompt + completion) หรือ estimate ที่จองไว้ถ้าโมเดลไม่บอก
    (ยอดจริงเกิน estimate ก็บันทึกตามจริง — หน้าต่างอาจเกิน 100% เล็กน้อย คำขอถัดไปจะถูกปฏิเสธ)
    คืน {"event_id", "quota"}; raise error ของ store ให้ผู้เรียก log (คำตอบยังส่งได้)
    """
    now_ms = _now_ms() if now_ms is None else int(now_ms)
    usage = usage if isinstance(usage, dict) else {}
    prompt = _token_count(usage.get("prompt_tokens"))
    completion = _token_count(usage.get("completion_tokens"))
    total = prompt + completion if prompt is not None and completion is not None else None

    def op(conn):
        res = conn.execute("SELECT key_id, tokens, credit_owner FROM quota_reservations WHERE id=?",
                           (int(reservation),)).fetchone()
        if res is None:
            raise ValueError("reservation not found (expired or already settled)")
        conn.execute("DELETE FROM quota_reservations WHERE id=?", (int(reservation),))
        charged = total if total is not None else int(res["tokens"])
        bonus = 0
        scope = _scope(conn, res["key_id"])
        if scope is not None and scope["bonus"] is not None and scope["bonus"][1] > 0:
            limit = TIER_TOKEN_LIMITS.get(scope["tier"], TIER_TOKEN_LIMITS["free"])["weekly"]
            before = _window_used(conn, scope, week_start_ms(now_ms), _quota_since(conn), now_ms)
            over = max(0, before + charged - limit) - max(0, before - limit)
            bonus = min(over, scope["bonus"][1])
            if bonus:
                conn.execute("UPDATE account_plans SET bonus_used = bonus_used + ?, updated_ms=?"
                             " WHERE username=?", (bonus, now_ms, scope["account"]))
        cur = conn.execute(
            "INSERT INTO usage_events(at_ms, key_id, owner, tier, endpoint, model, prompt_tokens,"
            " completion_tokens, total_tokens, charged_tokens, bonus_tokens) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (now_ms, res["key_id"], owner, tier or None, (endpoint or "chat").strip() or "chat",
             model or None, prompt, completion, total, charged, bonus))
        event_id = cur.lastrowid
        credit = None
        if res["credit_owner"]:
            cost = credit_cost(charged, credit_satang_per_1k)
            if cost:
                _ledger_add(conn, res["credit_owner"], -cost, "chat", str(event_id), res["key_id"],
                            charged, f"chat:{int(reservation)}", now_ms)
            credit = _credit_view(conn, res["credit_owner"], now_ms)
        return {"event_id": event_id, "charged_tokens": charged,
                "quota": _quota_view(conn, res["key_id"], now_ms), "credit": credit}

    return _write(project_root, op)


def quota_status(project_root: Path, key_id: str, now_ms: int | None = None) -> dict | None:
    """telemetry ของ key สำหรับ /api/whoami และ /api/quota — None ถ้าไม่มี key หรืออ่าน store ไม่ได้"""
    now_ms = _now_ms() if now_ms is None else int(now_ms)
    try:
        path = _prepare(project_root)
        conn = _open(path)
        try:
            return _quota_view(conn, key_id, now_ms)
        finally:
            conn.close()
    except _STORE_ERRORS as e:
        print(f"[org][warn] อ่านโควตาไม่ได้: {type(e).__name__}")
        return None


def quota_rollover(project_root: Path, now_ms: int | None = None, keep_weeks: int = 8) -> dict:
    """งาน cron พุธ 15:00 (Asia/Bangkok): สรุปสัปดาห์ที่จบแล้วลง quota_weeks + เก็บกวาด

    - ปิดทุกสัปดาห์ที่จบแล้วซึ่งยังไม่มีสรุป (พลาดรอบ cron ก็ตามเก็บได้รอบหน้า; รันซ้ำได้)
    - ลบการจองที่ค้างเกิน TTL และหน้าต่าง 5 ชั่วโมงที่หมดอายุ
    - ลบสรุปสัปดาห์ที่เก่ากว่า keep_weeks (usage_events ไม่ถูกลบ)
    ความถูกต้องของโควตาไม่ขึ้นกับงานนี้: หน้าต่างรีเซ็ตเองตามเวลา
    """
    now_ms = _now_ms() if now_ms is None else int(now_ms)
    current = week_start_ms(now_ms)

    def op(conn):
        since = _quota_since(conn)
        oldest = current - keep_weeks * WEEK_MS
        closed = 0
        week = max(oldest, week_start_ms(since) if since else oldest)
        while week < current:
            rows = conn.execute(
                "SELECT key_id, COALESCE(SUM(COALESCE(charged_tokens, total_tokens, 0)), 0) AS tokens,"
                " COALESCE(SUM(requests), 0) AS requests FROM usage_events"
                " WHERE key_id IS NOT NULL AND at_ms >= ? AND at_ms < ? GROUP BY key_id",
                (max(week, since), week + WEEK_MS)).fetchall()
            for r in rows:
                closed += conn.execute(
                    "INSERT OR IGNORE INTO quota_weeks(key_id, week_start_ms, tokens, requests, closed_at_ms)"
                    " VALUES (?,?,?,?,?)", (r["key_id"], week, int(r["tokens"]), int(r["requests"]),
                                            now_ms)).rowcount
            week += WEEK_MS
        stale = conn.execute("DELETE FROM quota_reservations WHERE at_ms <= ?",
                             (now_ms - RESERVATION_TTL_MS,)).rowcount
        expired = conn.execute("DELETE FROM quota_burst WHERE start_ms + ? <= ?",
                               (BURST_WINDOW_MS, now_ms)).rowcount
        pruned = conn.execute("DELETE FROM quota_weeks WHERE week_start_ms < ?", (oldest,)).rowcount
        return {"week_start": _iso_bkk(current), "weeks_closed": closed, "stale_reservations": stale,
                "expired_bursts": expired, "pruned_weeks": pruned}

    return _write(project_root, op)

def revoke_api_key(project_root: Path, key_id: str, actor_role: str) -> bool:
    """ยกเลิก API key (ปิดใช้งาน ไม่ลบประวัติ) — ต้องเป็น ADMIN ขึ้นไป"""
    if not role_at_least(actor_role, "ADMIN"):
        raise ValueError("ต้องเป็น ADMIN ขึ้นไปจึงยกเลิก API key ได้")

    def op(conn):
        cur = conn.execute("UPDATE org_api_keys SET active=0 WHERE key_id=?", (key_id,))
        return cur.rowcount == 1

    return _write(project_root, op)


def list_api_keys(project_root: Path) -> list:
    """คืนรายการ key (prefix เท่านั้น ไม่มี key เต็ม/hash ตาม Rule 23) — เรียงตามวันที่สร้าง"""
    rows = _read(project_root,
                 "SELECT key_id, prefix, owner, tier, daily_limit, used_today, usage_date,"
                 " active, created_at FROM org_api_keys ORDER BY COALESCE(created_at, ''), rowid")
    return [{
        "key_id": r["key_id"],
        "prefix": r["prefix"],
        "owner": r["owner"],
        "tier": r["tier"],
        "daily_limit": r["daily_limit"],
        "used_today": r["used_today"],
        "usage_date": r["usage_date"],
        "active": bool(r["active"]),
        "created_at": r["created_at"],
    } for r in rows]


_ONCE_PREFIX = "once:"


def claim_once(project_root: Path, name: str, now_ms: int, keep_ms: int) -> bool:
    """Record ``name`` as used, durably (org_meta), in one transaction. True the first time,
    False if it was already claimed within ``keep_ms``. Survives a restart, unlike an in-memory
    set, so a signed request cannot be replayed just after the core comes back up.
    Store errors are raised to the caller (fail closed)."""
    if not isinstance(name, str) or not 0 < len(name) <= 200:
        raise ValueError("bad name")
    now_ms, keep_ms = int(now_ms), max(0, int(keep_ms))

    def op(conn):
        conn.execute("DELETE FROM org_meta WHERE substr(name, 1, ?) = ? AND CAST(value AS INTEGER) <= ?",
                     (len(_ONCE_PREFIX), _ONCE_PREFIX, now_ms - keep_ms))
        return conn.execute("INSERT OR IGNORE INTO org_meta(name, value) VALUES (?, ?)",
                            (_ONCE_PREFIX + name, str(now_ms))).rowcount == 1

    return _write(project_root, op)


# ---------- test compatibility helpers ----------

def get_user_by_api_key(raw_key: str, project_root: Path | str | None = None) -> dict | None:
    """Compatibility wrapper for Phase 1 auth tests.

    Supports the simplified API used in tests: get_user_by_api_key(raw_key) and
    fail-closed semantics when the key is missing, revoked, or owned by an inactive user.
    """
    root = Path(project_root) if project_root is not None else Path.cwd()
    rec = verify_api_key(root, raw_key)
    if not rec:
        return None
    out = dict(rec)
    out["username"] = rec.get("username") or rec.get("owner")
    out["active"] = True  # verify_api_key คืนเฉพาะเมื่อเจ้าของ active
    return out


def check_and_consume_quota(username: str, tier: str = "free", project_root: Path | str | None = None) -> bool:
    """Compatibility wrapper used by Phase 1 tests.

    Per-user daily bucket, atomic in one UPSERT. Fail-closed: a free-tier user over
    the daily limit, or a db error, is rejected.
    """
    root = Path(project_root) if project_root is not None else Path.cwd()
    if tier not in VALID_TIERS:
        return True
    if TIER_DAILY_LIMIT[tier] == 0:
        return True
    params = {"u": username, "today": _today_str(), "limit": TIER_DAILY_LIMIT[tier]}

    def op(conn):
        cur = conn.execute(
            "INSERT INTO org_user_usage(username, usage_date, count) VALUES (:u, :today, 1)"
            " ON CONFLICT(username) DO UPDATE SET"
            " count = CASE WHEN usage_date = excluded.usage_date THEN count + 1 ELSE 1 END,"
            " usage_date = excluded.usage_date"
            " WHERE usage_date <> excluded.usage_date OR count < :limit", params)
        return cur.rowcount == 1

    try:
        return _write(root, op)
    except _STORE_ERRORS as e:
        print(f"[org][error] หักโควตาผู้ใช้ไม่สำเร็จ: {e}")
        return False


# ---------- google oauth ----------

def _grant_signup_bonus(conn, username: str) -> None:
    """One plan row per Google account, created once with the sign-up bonus. The row is never
    deleted, so the bonus cannot be claimed twice by the same account."""
    conn.execute("INSERT OR IGNORE INTO account_plans(username, tier, bonus_tokens, updated_ms)"
                 " VALUES (?, 'free', ?, ?)", (username, ACCOUNT_BONUS_TOKENS, _now_ms()))


ACCOUNT_TIERS = tuple(TIER_TOKEN_LIMITS)


def set_account_plan(project_root: Path, username: str, tier: str) -> dict:
    """Operator: put an account on a package (after it has paid). The sign-up bonus is kept."""
    if tier not in ACCOUNT_TIERS:
        raise ValueError(f"tier ต้องเป็น {', '.join(ACCOUNT_TIERS)}")

    def op(conn):
        if not conn.execute("SELECT 1 FROM org_users WHERE username=?", (username,)).fetchone():
            raise ValueError("ไม่มีบัญชีนี้")
        conn.execute("INSERT INTO account_plans(username, tier, bonus_tokens, updated_ms) VALUES (?,?,?,?)"
                     " ON CONFLICT(username) DO UPDATE SET tier=excluded.tier, updated_ms=excluded.updated_ms",
                     (username, tier, ACCOUNT_BONUS_TOKENS, _now_ms()))
        return conn.execute("SELECT tier, bonus_tokens, bonus_used FROM account_plans WHERE username=?",
                            (username,)).fetchone()

    row = _write(project_root, op)
    return {"username": username, "tier": row["tier"],
            "weekly_tokens_per_bucket": TIER_TOKEN_LIMITS[row["tier"]]["weekly"],
            "bonus": {"granted": row["bonus_tokens"], "remaining": row["bonus_tokens"] - row["bonus_used"]}}


def account_plan(project_root: Path, username: str) -> dict | None:
    """The account's package and bonus, or None when there is no such account."""
    def op(conn):
        if not conn.execute("SELECT 1 FROM org_users WHERE username=?", (username,)).fetchone():
            return None
        row = conn.execute("SELECT tier, bonus_tokens, bonus_used FROM account_plans WHERE username=?",
                           (username,)).fetchone()
        return row if row is not None else {"tier": "free", "bonus_tokens": 0, "bonus_used": 0}

    row = _write(project_root, op)
    if row is None:
        return None
    return {"username": username, "tier": row["tier"],
            "weekly_tokens_per_bucket": TIER_TOKEN_LIMITS[row["tier"]]["weekly"],
            "bonus": {"granted": row["bonus_tokens"], "remaining": row["bonus_tokens"] - row["bonus_used"]}}


def create_or_update_google_user(project_root: Path, email: str, display_name: str) -> dict:
    """Create or update a Google-authenticated user (role USER for new accounts)."""
    email = (email or "").strip().lower()
    if not email or "@" not in email:
        raise ValueError("อีเมล Google ไม่ถูกต้อง")
    username = email
    display = (display_name or email.split("@")[0]).strip() or email.split("@")[0]
    random_pw = _hash_password(secrets.token_urlsafe(24))

    def op(conn):
        row = conn.execute("SELECT role, active FROM org_users WHERE username=?", (username,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO org_users(username, role, password, active, display_name,"
                " google_email, created_at) VALUES (?, 'USER', ?, 1, ?, ?, ?)",
                (username, random_pw, display, email, _now_iso()))
            _grant_signup_bonus(conn, username)
            return "USER", True
        # Signing in again never re-opens an account an admin closed (F5b).
        conn.execute("UPDATE org_users SET display_name=?, google_email=? WHERE username=?",
                     (display, email, username))
        _grant_signup_bonus(conn, username)
        return row["role"] or "USER", bool(row["active"])

    role, active = _write(project_root, op)
    return {"username": username, "role": role, "tier": "free", "active": active,
            "display_name": display, "email": email}


def issue_google_internal_token(project_root: Path, username: str, tier: str = "free") -> str:
    """Issue a fresh internal LCA key for a Google-authenticated user.

    Unlike create_api_key(), this path does not require an ADMIN/CEO actor because
    the user is authenticating through OAuth and needs an internal token immediately.
    """
    project_root = Path(project_root)
    if tier not in VALID_TIERS:
        raise ValueError(f"tier ไม่ถูกต้อง: {tier} (ต้องเป็น {sorted(VALID_TIERS)})")
    # Must pass the Access Key shape (lca_[fp]_ + 32-64 url-safe chars) or the gate refuses it.
    raw_key = f"{_KEY_PREFIX}_{_key_letter(tier)}_g{secrets.token_urlsafe(32)}"
    key_id = secrets.token_hex(8)

    def op(conn):
        if not conn.execute("SELECT 1 FROM org_users WHERE username=?", (username,)).fetchone():
            raise ValueError(f"ไม่พบ user: {username}")
        _insert_key(conn, key_id, raw_key, username, tier)

    _write(project_root, op)
    return raw_key


# ---------- hub accounts (F5b): sessions and the account's own keys ----------

ACCOUNT_SESSION_PREFIX = "lca_s_"
ACCOUNT_SESSION_TTL_MS = 30 * 24 * 3600 * 1000   # sign in again after 30 days
ACCOUNT_KEY_PURPOSES = ("web", "terminal", "agent")
ACCOUNT_MAX_KEYS = 10                             # active keys per account
ACCOUNT_KEY_LABEL_MAX = 60


def account_user(project_root: Path, username: str) -> dict | None:
    """The active account behind a session, or None (closed accounts sign out everywhere)."""
    try:
        row = _read(project_root, "SELECT username, role, active, display_name, google_email"
                                  " FROM org_users WHERE username=?", (username,), one=True)
    except _STORE_ERRORS as e:
        print(f"[org][error] อ่านบัญชีไม่ได้: {e}")
        return None
    if row is None or not row["active"]:
        return None
    return {"username": row["username"], "role": row["role"],
            "name": row["display_name"] or row["username"],
            "email": row["google_email"] or row["username"]}


def create_account_session(project_root: Path, username: str, now_ms: int | None = None) -> dict:
    """New hub session. Returns {"token", "expires_ms"}; the token is shown this once."""
    now = _now_ms() if now_ms is None else now_ms
    token = ACCOUNT_SESSION_PREFIX + secrets.token_urlsafe(32)
    expires = now + ACCOUNT_SESSION_TTL_MS

    def op(conn):
        conn.execute("DELETE FROM account_sessions WHERE expires_ms <= ?", (now,))
        conn.execute("INSERT INTO account_sessions(token_hash, username, created_ms, expires_ms)"
                     " VALUES (?,?,?,?)", (_hash_key(token), username, now, expires))

    _write(project_root, op)
    return {"token": token, "expires_ms": expires}


def account_session(project_root: Path, token: str, now_ms: int | None = None) -> dict | None:
    """{"username", "expires_ms", ...account} for a live session of an active account, else None."""
    if not isinstance(token, str) or not token.startswith(ACCOUNT_SESSION_PREFIX) or len(token) > 128:
        return None
    now = _now_ms() if now_ms is None else now_ms
    try:
        row = _read(project_root, "SELECT username, expires_ms FROM account_sessions"
                                  " WHERE token_hash=?", (_hash_key(token),), one=True)
    except _STORE_ERRORS as e:
        print(f"[org][error] อ่าน session บัญชีไม่ได้: {e}")
        return None
    if row is None or row["expires_ms"] <= now:
        return None
    user = account_user(project_root, row["username"])
    return {**user, "expires_ms": row["expires_ms"]} if user else None


def end_account_session(project_root: Path, token: str) -> None:
    if not isinstance(token, str) or not token.startswith(ACCOUNT_SESSION_PREFIX):
        return
    _write(project_root, lambda conn: conn.execute(
        "DELETE FROM account_sessions WHERE token_hash=?", (_hash_key(token),)))


def _account_key_row(r) -> dict:
    return {"id": r["key_id"], "prefix": r["prefix"], "label": r["label"] or "",
            "purpose": r["purpose"], "tier": r["tier"], "created_at": r["created_at"]}


def list_account_keys(project_root: Path, username: str) -> list:
    """The account's active keys, newest first. Never the key or its hash."""
    rows = _read(project_root,
                 "SELECT key_id, prefix, label, purpose, tier, created_at FROM org_api_keys"
                 " WHERE owner=? AND active=1 ORDER BY COALESCE(created_at, '') DESC, rowid DESC",
                 (username,))
    return [_account_key_row(r) for r in rows]


def create_account_key(project_root: Path, username: str, label: str, purpose: str) -> dict:
    """A new free-tier key for the account's own use. The full key is returned this once.

    raise ValueError for a bad purpose/label or when the account already has ACCOUNT_MAX_KEYS.
    """
    if purpose not in ACCOUNT_KEY_PURPOSES:
        raise ValueError(f"purpose ต้องเป็น {', '.join(ACCOUNT_KEY_PURPOSES)}")
    label = " ".join((label or "").split())[:ACCOUNT_KEY_LABEL_MAX]
    raw_key = f"{_KEY_PREFIX}_f_{secrets.token_urlsafe(32)}"
    key_id = secrets.token_hex(8)

    def op(conn):
        if not conn.execute("SELECT 1 FROM org_users WHERE username=? AND active=1", (username,)).fetchone():
            raise ValueError("บัญชีนี้ใช้งานไม่ได้")
        count = conn.execute("SELECT COUNT(*) FROM org_api_keys WHERE owner=? AND active=1",
                             (username,)).fetchone()[0]
        if count >= ACCOUNT_MAX_KEYS:
            raise ValueError(f"มีคีย์ครบ {ACCOUNT_MAX_KEYS} อันแล้ว เพิกถอนคีย์ที่ไม่ใช้ก่อน")
        _insert_key(conn, key_id, raw_key, username, "free")
        conn.execute("UPDATE org_api_keys SET label=?, purpose=? WHERE key_id=?",
                     (label or None, purpose, key_id))
        return conn.execute("SELECT key_id, prefix, label, purpose, tier, created_at FROM org_api_keys"
                            " WHERE key_id=?", (key_id,)).fetchone()

    row = _write(project_root, op)
    return {**_account_key_row(row), "key": raw_key}   # <<< โชว์ครั้งเดียว


def revoke_account_key(project_root: Path, username: str, key_id: str) -> bool:
    """Revoke one of the account's own keys. False when it is not theirs or already revoked."""
    def op(conn):
        cur = conn.execute("UPDATE org_api_keys SET active=0 WHERE key_id=? AND owner=? AND active=1",
                           (key_id, username))
        return cur.rowcount == 1

    return _write(project_root, op)


# ---------------------------------------------------------------------------
# F5b PR 2: เครดิตแบบเติมเงินล่วงหน้า (wallets + ledger, migration 0016)
# ---------------------------------------------------------------------------
LEDGER_REASONS = ("topup", "chat", "refund", "adjust")
WALLET_HISTORY_MAX = 100


def _ledger_add(conn, username: str, delta: int, reason: str, ref: str | None, key_id: str | None,
                tokens: int | None, idempotency_key: str, now_ms: int) -> bool:
    """เพิ่ม 1 แถวใน ledger และปรับยอดใน wallet — False ถ้า idempotency_key นี้เคยลงแล้ว (ไม่ทำซ้ำ)"""
    if conn.execute("SELECT 1 FROM ledger WHERE idempotency_key=?", (idempotency_key,)).fetchone():
        return False
    conn.execute("INSERT INTO ledger(username, delta_satang, reason, ref, key_id, tokens, idempotency_key,"
                 " created_ms) VALUES (?,?,?,?,?,?,?,?)",
                 (username, int(delta), reason, ref, key_id, tokens, idempotency_key, now_ms))
    conn.execute("INSERT INTO wallets(username, balance_satang, updated_ms) VALUES (?,?,?)"
                 " ON CONFLICT(username) DO UPDATE SET balance_satang = balance_satang + excluded.balance_satang,"
                 " updated_ms = excluded.updated_ms", (username, int(delta), now_ms))
    return True


def wallet_topup(project_root: Path, username: str, satang: int, idempotency_key: str,
                 reason: str = "topup", note: str | None = None, now_ms: int | None = None) -> dict:
    """ผู้ดูแลเติม (หรือปรับ) เครดิต — idempotency_key เดิม (เช่น เลขใบเสร็จ) ซ้ำได้โดยไม่เติมซ้ำ

    คืน {"applied": bool, "balance_satang": int}; raise ValueError เมื่อข้อมูลไม่ถูกต้อง
    """
    now_ms = _now_ms() if now_ms is None else int(now_ms)
    if reason not in ("topup", "adjust"):
        raise ValueError("reason ต้องเป็น topup หรือ adjust")
    if not isinstance(satang, int) or isinstance(satang, bool) or satang == 0:
        raise ValueError("จำนวนสตางค์ต้องเป็นจำนวนเต็มที่ไม่ใช่ 0")
    if reason == "topup" and satang < 0:
        raise ValueError("topup ต้องเป็นยอดบวก ใช้ adjust เพื่อลดยอด")
    key = (idempotency_key or "").strip()
    if not 0 < len(key) <= 120:
        raise ValueError("ต้องมี idempotency key (เช่น เลขใบเสร็จ) ยาวไม่เกิน 120 ตัว")

    def op(conn):
        if not conn.execute("SELECT 1 FROM org_users WHERE username=?", (username,)).fetchone():
            raise ValueError("ไม่พบบัญชีนี้")
        applied = _ledger_add(conn, username, satang, reason, (note or "")[:200] or None, None, None,
                              f"{reason}:{key}", now_ms)
        return {"applied": applied, "balance_satang": _credit_view(conn, username, now_ms)["balance_satang"]}

    return _write(project_root, op)


def refund_chat_credit(project_root: Path, event_id: int, now_ms: int | None = None) -> bool:
    """คำตอบส่งไม่ถึงผู้ใช้หลังหักเครดิตแล้ว: คืนยอดที่หักของ event นี้ (ทำซ้ำได้ ไม่คืนซ้ำ)"""
    now_ms = _now_ms() if now_ms is None else int(now_ms)

    def op(conn):
        row = conn.execute("SELECT username, delta_satang, key_id, tokens FROM ledger"
                           " WHERE reason='chat' AND ref=?", (str(int(event_id)),)).fetchone()
        if row is None:
            return False
        return _ledger_add(conn, row["username"], -int(row["delta_satang"]), "refund", str(int(event_id)),
                           row["key_id"], row["tokens"], f"refund:{int(event_id)}", now_ms)

    try:
        return _write(project_root, op)
    except _STORE_ERRORS as e:
        print(f"[org][error] คืนเครดิตไม่สำเร็จ: {type(e).__name__}")
        return False


def account_wallet(project_root: Path, username: str, limit: int = 50, now_ms: int | None = None) -> dict:
    """ยอดและประวัติของบัญชี (ใหม่สุดก่อน) — ไม่มี wallet = ยอด 0 และยังไม่มีประวัติ"""
    now_ms = _now_ms() if now_ms is None else int(now_ms)
    limit = max(1, min(int(limit), WALLET_HISTORY_MAX))

    def op(conn):
        view = _credit_view(conn, username, now_ms) or {"balance_satang": 0, "held_satang": 0,
                                                       "available_satang": 0}
        rows = conn.execute(
            "SELECT l.id, l.created_ms, l.delta_satang, l.reason, l.key_id, l.tokens, k.prefix, k.label"
            " FROM ledger l LEFT JOIN org_api_keys k ON k.key_id = l.key_id"
            " WHERE l.username=? ORDER BY l.id DESC LIMIT ?", (username, limit)).fetchall()
        history = [{"id": r["id"], "at_ms": r["created_ms"], "delta_satang": r["delta_satang"], "reason": r["reason"],
                    "key_id": r["key_id"], "key_prefix": r["prefix"], "key_label": r["label"] or "",
                    "tokens": r["tokens"]} for r in rows]
        return {**view, "history": history}

    return _write(project_root, op)


def account_key_usage(project_root: Path, username: str, key_id: str, limit: int = 50) -> dict | None:
    """ประวัติการใช้ของคีย์หนึ่งของบัญชี (ใหม่สุดก่อน) พร้อมยอดรวม — None ถ้าไม่ใช่คีย์ของบัญชีนี้"""
    limit = max(1, min(int(limit), WALLET_HISTORY_MAX))

    def op(conn):
        key = conn.execute("SELECT key_id, prefix, label, purpose, tier, created_at FROM org_api_keys"
                           " WHERE key_id=? AND owner=? AND purpose IS NOT NULL", (key_id, username)).fetchone()
        if key is None:
            return None
        spent = ("SELECT COALESCE(-SUM(delta_satang), 0) FROM ledger"
                 " WHERE key_id=? AND reason IN ('chat','refund')")
        totals = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(charged_tokens), 0) AS t FROM usage_events WHERE key_id=?",
            (key_id,)).fetchone()
        rows = conn.execute(
            "SELECT e.id, e.at_ms, e.model, e.prompt_tokens, e.completion_tokens, e.charged_tokens,"
            " COALESCE((SELECT -SUM(l.delta_satang) FROM ledger l WHERE l.ref = CAST(e.id AS TEXT)"
            "   AND l.reason IN ('chat','refund')), 0) AS satang"
            " FROM usage_events e WHERE e.key_id=? ORDER BY e.id DESC LIMIT ?", (key_id, limit)).fetchall()
        return {
            "key": _account_key_row(key),
            "totals": {"requests": int(totals["n"]), "tokens": int(totals["t"]),
                       "satang": int(conn.execute(spent, (key_id,)).fetchone()[0])},
            "events": [{"id": r["id"], "at_ms": r["at_ms"], "model": r["model"], "prompt_tokens": r["prompt_tokens"],
                        "completion_tokens": r["completion_tokens"], "charged_tokens": r["charged_tokens"],
                        "satang": int(r["satang"])} for r in rows],
        }

    return _write(project_root, op)
