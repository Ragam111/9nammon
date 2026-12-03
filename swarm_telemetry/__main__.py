"""python -m swarm_telemetry [--port 3000] [--sync] [--db PATH]"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from swarm_telemetry.server import build_server
from swarm_telemetry.store import TelemetryStore


def default_db() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(Path.home(), ".local", "share")
    return Path(base) / "LocalCodeAssistant" / "swarm_telemetry.db"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="swarm_telemetry", description=__doc__)
    p.add_argument("--host", default="127.0.0.1", help="loopback address only")
    p.add_argument("--port", type=int, default=3000)
    p.add_argument("--db", type=Path, default=None, help="SQLite file (default: per-user app data)")
    p.add_argument("--sync", action="store_true", help="fsync every event (PRAGMA synchronous=FULL)")
    args = p.parse_args(argv)
    store = TelemetryStore(args.db or default_db(), sync=args.sync)
    try:
        server = build_server(args.host, args.port, store)
    except (ValueError, OSError) as exc:
        print(f"swarm_telemetry: {exc}", file=sys.stderr)
        return 2
    print(f"swarm_telemetry on http://{args.host}:{args.port}  db={store.path}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
