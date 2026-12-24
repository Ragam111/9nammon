"""Startup guard for the Enterprise Agentic Core runtime."""

from __future__ import annotations

import os
import sys


def _normalized(value: str) -> str:
    return value.replace("\\", "/").rstrip("/").lower()


def main() -> int:
    allowed = _normalized(os.environ.get("SOC2_ALLOWED_ROOT", "/app"))
    forbidden = _normalized(os.environ.get("SOC2_FORBIDDEN_ROOT", "/mnt/c"))
    data_dir = _normalized(os.environ.get("DATA_DIR", "/app/data"))

    if not data_dir.startswith(allowed + "/"):
        print("SOC2 guard rejected DATA_DIR outside /app", file=sys.stderr)
        return 2

    try:
        mounts = open("/proc/mounts", "r", encoding="utf-8").read().lower()
    except OSError:
        print("SOC2 guard could not inspect mounts", file=sys.stderr)
        return 2

    if forbidden in mounts:
        print("SOC2 guard detected a Drive C mount", file=sys.stderr)
        return 2

    print("SOC2 guard: Drive C mounts blocked; persistent runtime paths use /app")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
