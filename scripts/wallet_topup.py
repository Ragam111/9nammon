#!/usr/bin/env python3
"""Add (or correct) prepaid credit on a Google account (F5b PR 2). Operator only, on the core host.

    python3 scripts/wallet_topup.py ann@example.com 10000 --ref RCPT-0001
    python3 scripts/wallet_topup.py ann@example.com -500 --ref FIX-0001 --adjust --note "double charge"
    python3 scripts/wallet_topup.py ann@example.com --show

Amounts are satang (100 satang = 1 baht). --ref is required and makes the command safe to repeat:
the same ref is applied once (use the receipt or transfer number). --adjust allows a negative
amount. Every change is one row in the append-only ledger. Prints one JSON line.
Credit is charged only when the core runs with LCA_CREDIT_SATANG_PER_1K above 0.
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
    p = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    p.add_argument("account", help="the account's email (its username)")
    p.add_argument("satang", type=int, nargs="?", help="amount in satang; negative only with --adjust")
    p.add_argument("--ref", help="receipt / transfer number; the same ref is applied once")
    p.add_argument("--adjust", action="store_true", help="a correction (may be negative) instead of a top-up")
    p.add_argument("--note", help="short note kept in the ledger")
    p.add_argument("--show", action="store_true", help="print the balance and recent history only")
    p.add_argument("--data-dir", type=Path, default=ROOT / "deploy" / "core" / "data",
                   help="the core's LCA_DATA_DIR (the folder mounted at /data; lca.db is in its data/)")
    a = p.parse_args(argv)
    account = a.account.strip().lower()
    if not db.db_path(a.data_dir).is_file():
        print(json.dumps({"ok": False, "error": f"no lca.db under {a.data_dir}"}))
        return 1
    try:
        if a.show:
            w = org_store.account_wallet(a.data_dir, account, limit=20)
            print(json.dumps({"ok": True, "account": account, **w}, ensure_ascii=False))
            return 0
        if a.satang is None or not a.ref:
            p.error("an amount and --ref are required (or use --show)")
        out = org_store.wallet_topup(a.data_dir, account, a.satang, a.ref,
                                     reason="adjust" if a.adjust else "topup", note=a.note)
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    except (sqlite3.Error, OSError, db.MigrationError) as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__}))
        return 1
    print(json.dumps({"ok": True, "account": account, **out}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
