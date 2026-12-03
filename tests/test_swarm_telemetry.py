"""swarm_telemetry: ledger, governance findings, loopback HTTP API."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from swarm_telemetry import Budget, TelemetryStore, evaluate  # noqa: E402
from swarm_telemetry.server import build_server, is_loopback  # noqa: E402
from swarm_telemetry.store import EventError  # noqa: E402


def _store(tmp, **kw):
    kw.setdefault("sample_hw", lambda: (12.0, 40.0))
    kw.setdefault("price", lambda p, m, i, o: "0.01" if p == "anthropic" else None)
    return TelemetryStore(Path(tmp) / "t.db", **kw)


EV = {"agent": "architect", "domain": "B", "provider": "anthropic", "model": "claude-x",
      "tokens_in": 1000, "tokens_out": 200, "latency_ms": 900, "cycle": "c1"}


class StoreTests(unittest.TestCase):
    def test_record_and_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = _store(tmp)
            s.record(EV)
            s.record({**EV, "agent": "prompt_engineer", "provider": "ollama", "ok": False})
            summ = s.summary()
            self.assertEqual(summ["total"]["calls"], 2)
            self.assertEqual(summ["total"]["tokens_in"], 2000)
            self.assertEqual(summ["total"]["failures"], 1)
            self.assertEqual(Decimal(summ["total"]["usd"]), Decimal("0.01"))
            self.assertFalse(summ["total"]["usd_complete"])  # ollama row had no price
            self.assertEqual(s.recent(1)[0]["agent"], "prompt_engineer")
            self.assertEqual(s.summary(cycle="nope")["total"]["calls"], 0)

    def test_rejects_bad_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = _store(tmp)
            for bad in ({**EV, "tokens_in": -1}, {**EV, "tokens_in": True}, {**EV, "agent": ""},
                        {**EV, "agent": "x" * 65}, {**EV, "domain": "C"}, {"agent": "a"}, []):
                with self.assertRaises(EventError, msg=bad):
                    s.record(bad)

    def test_real_pricing_table_is_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = TelemetryStore(Path(tmp) / "t.db", sample_hw=lambda: (None, None))
            row = s.record({**EV, "provider": "ollama", "model": "qwen2.5-coder:1.5b"})
            # Ollama runs locally: either priced at zero or left unpriced, never a charge.
            self.assertTrue(row["usd"] is None or Decimal(row["usd"]) == 0, row["usd"])
            row = s.record({**EV, "provider": "nobody", "model": "none"})
            self.assertIsNone(row["usd"])


class GovernanceTests(unittest.TestCase):
    def _summary(self, **agent):
        a = {"agent": "prompt_engineer", "domain": "B", "calls": 10, "tokens_in": 1000, "tokens_out": 1000,
             "failures": 0, "avg_latency_ms": 1, "usd": "0", "usd_complete": True,
             "cpu_pct_max": 10.0, "ram_pct_max": 50.0, **agent}
        return {"cycle": "c1", "total": {"tokens_in": a["tokens_in"], "tokens_out": a["tokens_out"],
                                         "usd": a["usd"], "calls": a["calls"], "failures": a["failures"]},
                "agents": [a]}

    def test_quiet_when_within_budget(self):
        self.assertEqual(evaluate(self._summary()), [])

    def test_each_threshold(self):
        codes = lambda s, b=Budget(): {f["code"] for f in evaluate(s, b)}  # noqa: E731
        self.assertIn("prompt_bloat", codes(self._summary(tokens_in=50_000, tokens_out=100)))
        self.assertIn("failures", codes(self._summary(failures=5)))
        self.assertIn("ram", codes(self._summary(ram_pct_max=97.0)))
        self.assertIn("spend", codes(self._summary(usd="9.50")))
        self.assertIn("cycle_tokens", codes(self._summary(tokens_in=300_000)))
        # rates need enough calls to mean anything
        self.assertNotIn("failures", codes(self._summary(calls=2, failures=2)))
        for f in evaluate(self._summary(failures=5)):
            self.assertTrue(f["directive"])

    def test_severity_and_latency(self):
        sev = {f["code"]: f["severity"] for f in evaluate(self._summary(
            tokens_in=300_000, tokens_out=100, failures=5, usd="9.50", ram_pct_max=97.0))}
        self.assertEqual(sev, {"cycle_tokens": "hard", "spend": "hard", "failures": "hard",
                               "ram": "hard", "prompt_bloat": "soft"})
        slow = self._summary(avg_latency_ms=200_000)
        self.assertEqual([(f["code"], f["severity"]) for f in evaluate(slow)], [("latency", "soft")])
        self.assertEqual(evaluate(self._summary(avg_latency_ms=1_000)), [])


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = build_server("127.0.0.1", 0, _store(self.tmp.name), token="t0ken")
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _call(self, path, body=None, auth=True):
        req = urllib.request.Request(self.base + path, method="POST" if body is not None else "GET",
                                     data=None if body is None else json.dumps(body).encode())
        if auth:
            req.add_header("Authorization", "Bearer t0ken")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_round_trip(self):
        self.assertEqual(self._call("/healthz", auth=False)[0], 200)
        self.assertEqual(self._call("/api/logs", auth=False)[0], 401)
        self.assertEqual(self._call("/api/logs", EV)[0], 201)
        self.assertEqual(self._call("/api/logs", {**EV, "tokens_in": "x"})[0], 400)
        status, body = self._call("/api/logs?limit=5")
        self.assertEqual((status, len(body["events"])), (200, 1))
        status, gov = self._call("/api/governance?cycle=c1")
        self.assertEqual(status, 200)
        self.assertEqual(gov["summary"]["total"]["calls"], 1)
        self.assertIsInstance(gov["findings"], list)
        self.assertEqual(self._call("/nope")[0], 404)

    def test_kept_verdict_is_carried_until_a_clean_cycle(self):
        self.assertEqual(self._call("/api/constraints")[1]["constraints"], [])
        bad = {**EV, "cycle": "r1", "ok": False}
        for _ in range(5):
            self._call("/api/logs", bad)
        self._call("/api/governance?cycle=r1")  # not recorded
        self.assertEqual(self._call("/api/constraints")[1]["constraints"], [])
        status, gov = self._call("/api/governance?cycle=r1&record=1")
        self.assertIn("failures", {f["code"] for f in gov["findings"]})
        carried = self._call("/api/constraints")[1]
        self.assertEqual(carried["cycle"], "r1")
        self.assertEqual({c["code"] for c in carried["constraints"]}, {"failures"})
        self.assertEqual(self._call("/api/constraints?max_age=0")[1]["constraints"], [])
        self._call("/api/logs", {**EV, "cycle": "r2"})
        self._call("/api/governance?cycle=r2&record=1")  # clean
        self.assertEqual(self._call("/api/constraints")[1]["constraints"], [])

    def test_refuses_non_loopback(self):
        self.assertTrue(is_loopback("127.0.0.1") and is_loopback("::1") and is_loopback("localhost"))
        with self.assertRaises(ValueError):
            build_server("0.0.0.0", 0, _store(self.tmp.name))


if __name__ == "__main__":
    unittest.main()
