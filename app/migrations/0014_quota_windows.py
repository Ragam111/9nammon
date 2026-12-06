"""Migration 0014_quota_windows — burst/weekly token windows (F3) in lca.db

Also stamps org_meta('quota_since_ms'): token usage before this moment does not count
toward any window, so every existing key starts F3 with fresh windows (switch-day rule).
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from pathlib import Path

VERSION = 14
NAME = "0014_quota_windows"


def _now_ms() -> int:
    return int(time.time() * 1000)


def apply(conn, project_root, sql_path) -> None:
    project_root = Path(project_root)
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        from app.db import MigrationError
        raise MigrationError(f"user_version {version} ใหม่กว่า migration {VERSION}")
    if version >= VERSION:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        sql = Path(sql_path).read_text(encoding="utf-8")
        from app.db import split_sql
        for statement in split_sql(sql):
            conn.execute(statement)
        digest = hashlib.sha256(Path(sql_path).read_bytes()).hexdigest()
        conn.execute(
            "INSERT INTO schema_version(version, name, applied_at, checksum) VALUES (?,?,?,?)",
            (VERSION, NAME, _now_ms(), digest),
        )
        conn.execute("INSERT OR IGNORE INTO org_meta(name, value) VALUES ('quota_since_ms', ?)",
                     (str(_now_ms()),))
        conn.execute(f"PRAGMA user_version={VERSION}")
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
