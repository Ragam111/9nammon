#!/usr/bin/env python3
"""F4 load test: many parallel callers against the real gateway, with a fake model.

    python3 scripts/load_test_gateway.py [--callers 50] [--seconds 4] [--model-ms 50]

Starts the gateway in this process on 127.0.0.1 (a free port, a throwaway project), makes five
paid keys and gives one of them most of the callers ("the greedy key"). Every caller sends
chats back to back for the run. It then checks the F4 goals:

  - threads stay bounded: the server never runs more than LCA_MAX_WORKERS handler threads
  - memory: peak RSS of the whole process stays under the core container's 512 MB
  - every request gets an HTTP answer (200, 429 or 503), never a dropped socket
  - fair order: each key gets about the same number of answers, however many callers it has
    (Jain's fairness index over the keys). The queue is fair among keys that are waiting; with a
    fake model faster than a new connection (under ~20 ms) the greedy key wins the gaps, so keep
    --model-ms near a real answer (seconds on the i3; 50 ms is enough to measure)
  - quota: every answered chat is one usage event; refused ones cost nothing

Prints one JSON line and exits 1 if a check fails. Standard library only, no Ollama needed.
"""

from __future__ import annotations

import argparse
import http.client
import importlib.util
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import org_store  # noqa: E402
from lca_core.middleware import TokenBuckets  # noqa: E402

RSS_LIMIT_MB = 512
KEYS = 5


def _load_gateway():
    spec = importlib.util.spec_from_file_location("lca_app_server", ROOT / "deploy/gateway/app_server.example.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def jain(values: list[int]) -> float:
    total = sum(values)
    squares = sum(v * v for v in values)
    return 1.0 if squares == 0 else total * total / (len(values) * squares)


def _rss_mb() -> float:
    try:
        import resource  # POSIX only
    except ImportError:  # Windows: peak working set from psutil (in requirements.txt)
        import psutil
        info = psutil.Process().memory_info()
        return getattr(info, "peak_wset", info.rss) / (1024 * 1024)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / 1024 if sys.platform != "darwin" else peak / (1024 * 1024)


def run(callers: int = 50, seconds: float = 4.0, model_ms: float = 50.0, max_workers: int = 32) -> dict:
    app = _load_gateway()
    with tempfile.TemporaryDirectory() as tmp:
        project, web = Path(tmp) / "project", Path(tmp) / "web"
        project.mkdir()
        web.mkdir()
        org_store.create_user(project, "boss", "pw-123456789", "CEO")
        keys = []
        for i in range(KEYS):
            org_store.create_user(project, f"dev{i}", "pw-123456789", "USER", created_by_role="CEO")
            keys.append(org_store.create_api_key(project, f"dev{i}", "paid", actor_role="CEO")["key"])
        gw = app.Gateway(project, web, Path(tmp) / "audit.log",
                         env={"LCA_MAX_WORKERS": str(max_workers), "LCA_CHAT_CONCURRENCY": "1"})
        # This run measures the queue, not the per-key rate limit (tests cover that one).
        gw.rate_limits = TokenBuckets({"free": (10_000, 10_000.0), "paid": (10_000, 10_000.0)})

        def fake_generate(*_a, **_k):
            time.sleep(model_ms / 1000)
            return "ok"
        gw.generate = fake_generate
        server = app.build_server(gw, "127.0.0.1", 0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()

        # The greedy key gets half the callers; the other four share the rest.
        owners = [0 if i < callers // 2 else 1 + i % (KEYS - 1) for i in range(callers)]
        served = [0] * KEYS
        statuses: dict[int, int] = {}
        errors: list[str] = []
        lock = threading.Lock()
        stop = time.monotonic() + seconds
        body = json.dumps({"messages": [{"role": "user", "content": "hi"}]})
        peak_threads = [threading.active_count()]

        def caller(owner: int):
            headers = {"Authorization": "Bearer " + keys[owner], "Content-Type": "application/json",
                       "Connection": "close"}
            while time.monotonic() < stop:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                try:
                    conn.request("POST", "/api/chat", body, headers)
                    status = conn.getresponse().status
                except (OSError, http.client.HTTPException) as exc:
                    with lock:
                        errors.append(type(exc).__name__)
                    continue
                finally:
                    conn.close()
                with lock:
                    statuses[status] = statuses.get(status, 0) + 1
                    if status == 200:
                        served[owner] += 1
                if status != 200:
                    time.sleep(0.01)

        def sample():
            while time.monotonic() < stop + 1:
                peak_threads[0] = max(peak_threads[0], threading.active_count())
                time.sleep(0.01)

        workers = [threading.Thread(target=caller, args=(o,)) for o in owners]
        sampler = threading.Thread(target=sample, daemon=True)
        sampler.start()
        for t in workers:
            t.start()
        for t in workers:
            t.join()
        server.shutdown()
        server.server_close()
        events = len(org_store._read(project, "SELECT id FROM usage_events"))
        held = org_store._read(project, "SELECT id FROM quota_reservations")
        gw.close()

    fairness = jain(served)
    rss = _rss_mb()
    checks = {
        "threads bounded": server.peak <= max_workers,
        f"peak RSS under {RSS_LIMIT_MB} MB": rss < RSS_LIMIT_MB,
        "every request answered": not errors and set(statuses) <= {200, 429, 503},
        "fair across keys (Jain >= 0.9)": fairness >= 0.9 and min(served) > 0,
        "one usage event per answer, nothing left reserved": events == sum(served) and not held,
    }
    return {"ok": all(checks.values()), "checks": checks, "callers": callers, "keys": KEYS,
            "callers_per_key": [owners.count(k) for k in range(KEYS)], "served_per_key": served,
            "jain": round(fairness, 3), "statuses": statuses, "errors": len(errors),
            "peak_workers": server.peak, "max_workers": max_workers, "refused_connections": server.refused,
            "peak_threads_in_process": peak_threads[0], "peak_rss_mb": round(rss, 1)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--callers", type=int, default=50)
    p.add_argument("--seconds", type=float, default=4.0)
    p.add_argument("--model-ms", type=float, default=50.0)
    p.add_argument("--max-workers", type=int, default=32)
    a = p.parse_args(argv)
    result = run(a.callers, a.seconds, a.model_ms, a.max_workers)
    print(json.dumps(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
