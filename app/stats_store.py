"""
stats_store.py — บันทึกสถิติ request/response ต่อ endpoint (SQLite, stdlib only)

record() เรียกทุกครั้งที่ _send_json ตอบ — ไม่ block request จริง (try/except ทั้งหมด)
get_stats() เรียกจาก GET /api/admin/stats (ADMIN+) — คืน snapshot ล่าสุด
"""

import sqlite3
import threading
from pathlib import Path

try:
    from app.db import skip_close_checkpoint
except ImportError:  # imported as stats_store with app/ itself on sys.path
    from db import skip_close_checkpoint  # type: ignore

_DB_NAME = "stats.db"
# Stats are best-effort: a locked stats.db must never hold a reply for long.
_BUSY_TIMEOUT_S = 0.5

# record() runs for every JSON reply, right after the reply is written (server.py; /api/admin/stats
# waits for writes still in progress). It used to run CREATE TABLE,
# CREATE INDEX and INSERT as three rollback-journal transactions, so each reply created and
# deleted three stats.db-journal files. On the Windows CI runner creating a file in %TEMP% can
# stall for seconds (seen: 5.9 s on a fresh sqlite file), longer than the tests' 5 s client
# timeout. Now the schema is created once per file per process, and WAL keeps one -wal file
# (no checkpoint on close), so a reply after the first one creates no file.
_READY: set[str] = set()
_READY_LOCK = threading.Lock()

_SCHEMA = (
    """
        CREATE TABLE IF NOT EXISTS request_log (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            endpoint TEXT    NOT NULL,
            status   INTEGER NOT NULL,
            ts       INTEGER NOT NULL DEFAULT (CAST(strftime('%s','now') AS INTEGER))
        )
    """,
    "CREATE INDEX IF NOT EXISTS idx_ep ON request_log(endpoint)",
)


def _open(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db), timeout=_BUSY_TIMEOUT_S, isolation_level=None,
                           check_same_thread=False)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        skip_close_checkpoint(conn)
    except BaseException:
        conn.close()  # never leave a handle open: it locks stats.db on Windows until GC
        raise
    return conn


def _connect(project_root: Path) -> sqlite3.Connection:
    db = Path(project_root) / _DB_NAME
    key = str(db)
    conn = _open(db)
    try:
        if key not in _READY or not db.exists():
            with _READY_LOCK:
                for sql in _SCHEMA:
                    conn.execute(sql)
                _READY.add(key)
    except BaseException:
        conn.close()
        raise
    return conn


def init(project_root: Path) -> None:
    """Create stats.db and its schema now (server start), not inside the first request."""
    _connect(project_root).close()


def record(project_root: Path, endpoint: str, status: int) -> None:
    """บันทึก 1 request — ล้มเหลว silent (ห้าม raise ออกไปหยุด request จริง)"""
    try:
        conn = _connect(project_root)
    except Exception:
        return
    try:
        conn.execute(
            "INSERT INTO request_log(endpoint, status) VALUES (?, ?)",
            (endpoint, int(status)),
        )
    except Exception:
        pass
    finally:
        conn.close()


def get_stats(project_root: Path) -> dict:
    """snapshot สถิติ: total, errors, error_rate, last_24h, by_endpoint (top 20)"""
    try:
        conn = _connect(project_root)
    except Exception as exc:
        return {"error": str(exc)}
    try:
        total = conn.execute("SELECT COUNT(*) FROM request_log").fetchone()[0]
        errors = conn.execute(
            "SELECT COUNT(*) FROM request_log WHERE status >= 400"
        ).fetchone()[0]
        by_endpoint = [
            {
                "endpoint": row["endpoint"],
                "count": row["cnt"],
                "errors": row["err"],
            }
            for row in conn.execute("""
                SELECT endpoint,
                       COUNT(*) AS cnt,
                       SUM(CASE WHEN status >= 400 THEN 1 ELSE 0 END) AS err
                FROM request_log
                GROUP BY endpoint
                ORDER BY cnt DESC
                LIMIT 20
            """).fetchall()
        ]
        last_24h = conn.execute(
            "SELECT COUNT(*) FROM request_log "
            "WHERE ts >= CAST(strftime('%s','now') AS INTEGER) - 86400"
        ).fetchone()[0]
        return {
            "total_requests": total,
            "total_errors": errors,
            "error_rate": round(errors / total, 4) if total else 0.0,
            "last_24h": last_24h,
            "by_endpoint": by_endpoint,
        }
    except Exception as exc:
        return {"error": str(exc)}
    finally:
        conn.close()
