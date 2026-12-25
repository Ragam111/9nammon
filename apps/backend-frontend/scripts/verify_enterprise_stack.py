"""Read-only HTTP verification for the Enterprise Agentic Core stack."""

from __future__ import annotations

import json
import sys
from urllib.request import urlopen


def check(name: str, url: str) -> dict[str, object]:
    try:
        with urlopen(url, timeout=3) as response:
            payload = json.loads(response.read().decode("utf-8"))
            return {"name": name, "status": "ok", "http": response.status, "payload": payload}
    except Exception as exc:
        return {"name": name, "status": "error", "error": type(exc).__name__}


def main() -> int:
    checks = [
        check("web", "http://127.0.0.1:8080/"),
        check("api", "http://127.0.0.1:8080/api/health"),
    ]
    print(json.dumps(checks, ensure_ascii=False))
    return 0 if all(item["status"] == "ok" for item in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
