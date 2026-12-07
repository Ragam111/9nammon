"""Migration 0016_wallet — prepaid credit wallets and the append-only ledger (F5b PR 2)."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from pathlib import Path

VERSION = 16
NAME = "0016_wallet"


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
        conn.execute(f"PRAGMA user_version={VERSION}")
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
