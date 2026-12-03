#!/usr/bin/env python3
"""Append an entry to the Agent Ops Dashboard activity stream (works with or without the server).

    python3 tools/agent-dashboard/log_event.py "built the hub zip"
    python3 tools/agent-dashboard/log_event.py --actor claude --kind edit "deploy/core/compose.yml: pin cloudflared"
    python3 tools/agent-dashboard/log_event.py --queue build_hub "new hub copy is on main"

The text is redacted before it is written, but do not pass secrets in the first place.
--queue adds an action to the approval queue instead; it still runs only when you approve it
in the dashboard.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("message")
    ap.add_argument("--actor", default="claude")
    ap.add_argument("--kind", default="note")
    ap.add_argument("--queue", metavar="ACTION", choices=sorted(server.ACTIONS),
                    help="queue this action for approval instead of logging a note")
    args = ap.parse_args(argv)
    store = server.Store(server.STATE)
    if args.queue:
        dash = server.Dashboard(store, server.DEFAULT_PORT)
        try:
            item = dash.enqueue(args.queue, args.message, actor=args.actor)
        except PermissionError as exc:
            print(f"not queued: {exc}", file=sys.stderr)
            return 1
        print(f"queued {item['id']}: {item['label']} (approve it in the dashboard)")
        return 0
    rec = server.log_activity(store, args.actor, args.kind, args.message)
    print(f"logged: [{rec['kind']}] {rec['message']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
