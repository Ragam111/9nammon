#!/usr/bin/env python3
"""Put a Google account on a weekly package, or show its package (operator only).

    python3 scripts/account_plan.py show ann@example.com
    python3 scripts/account_plan.py set ann@example.com paid     # free | paid (50M) | max (1000M)
    python3 scripts/account_plan.py --data-dir /path/to/data set ann@example.com max

Packages are per week (resets Wednesday 15:00 Asia/Bangkok) with a 5-hour anti-burst window, and
apply to each of the account's two buckets: Chat AI (web keys) and API (terminal and agent keys).
The one-time sign-up bonus is shared by both buckets and kept when the package changes.
There is no command that moves tokens between accounts. Prints one JSON line, never a key.
Exit 1 if the store cannot be opened, 2 for a bad package or account.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import db, org_store  # noqa: E402


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    p.add_argument("--data-dir", type=Path, default=ROOT / "deploy" / "core" / "data",
                   help="the core's LCA_DATA_DIR (lca.db is in its data/)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set")
    s.add_argument("username")
    s.add_argument("tier")
    sh = sub.add_parser("show")
    sh.add_argument("username")
    a = p.parse_args(argv)
    if not db.db_path(a.data_dir).is_file():
        print(json.dumps({"ok": False, "error": f"no lca.db under {a.data_dir}"}))
        return 1
    try:
        if a.cmd == "set":
            out = org_store.set_account_plan(a.data_dir, a.username.strip().lower(), a.tier)
        else:
            out = org_store.account_plan(a.data_dir, a.username.strip().lower())
            if out is None:
                raise ValueError("ไม่มีบัญชีนี้")
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    except (sqlite3.Error, OSError, db.MigrationError) as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__}))
        return 1
    print(json.dumps({"ok": True, **out}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
