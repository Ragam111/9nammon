#!/usr/bin/env python3
"""Weekly quota rollover (Hybrid Dual-Window Quota, F3): run Wednesday 15:00 Asia/Bangkok.

    python3 scripts/quota_rollover.py                          # core data in deploy/core/data
    python3 scripts/quota_rollover.py --data-dir /path/to/data # LCA_DATA_DIR elsewhere

What it does (org_store.quota_rollover), in one transaction on <data-dir>/data/lca.db:
  - writes a per-key total for every finished week (Wednesday 15:00 to Wednesday 15:00
    Bangkok) into quota_weeks, catching up any weeks a missed run left open
  - deletes reservations left by a crashed chat and 5-hour windows that have ended
  - deletes weekly totals older than --keep-weeks (usage_events are kept)

Quotas do not depend on this job: every window resets by the clock, so a PC that was off
at 15:00 still gives everyone a fresh week. Safe to run again or at any other time.
Prints one JSON line (counts only, no keys). Exit 1 if the store cannot be written.

Cron inside WSL (crontab -e). If `date` prints +07, Wednesday 15:05 local time:

    5 15 * * 3 cd ~/9nammon-git && python3 scripts/quota_rollover.py >> ~/lca-quota.log 2>&1

If WSL runs on UTC, use `5 8 * * 3` instead (08:05 UTC = 15:05 Bangkok).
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
    p.add_argument("--data-dir", type=Path, default=ROOT / "deploy" / "core" / "data",
                   help="the core's LCA_DATA_DIR (the folder mounted at /data; lca.db is in its data/)")
    p.add_argument("--keep-weeks", type=int, default=8, help="weekly totals to keep (default 8)")
    a = p.parse_args(argv)
    if a.keep_weeks < 1:
        p.error("--keep-weeks must be at least 1")
    if not db.db_path(a.data_dir).is_file():
        print(json.dumps({"ok": False, "error": f"no lca.db under {a.data_dir}"}))
        return 1
    try:
        out = org_store.quota_rollover(a.data_dir, keep_weeks=a.keep_weeks)
    except (sqlite3.Error, OSError, db.MigrationError) as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__}))
        return 1
    print(json.dumps({"ok": True, **out}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
