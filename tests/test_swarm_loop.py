"""swarm_telemetry.loop: rounds, governance feedback, halting, domain boundary. No real model."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from swarm_telemetry import Budget, TelemetryStore  # noqa: E402
from swarm_telemetry.loop import (  # noqa: E402
    DOMAIN_A_DIR,
    ROOT,
    LoopConfig,
    LoopError,
    Telemetry,
    check_boundary,
    run_loop,
)
from swarm_telemetry.server import build_server  # noqa: E402


class Daemon:
    def __init__(self, budget=Budget()):
        self.tmp = tempfile.TemporaryDirectory()
        store = TelemetryStore(Path(self.tmp.name) / "t.db", sample_hw=lambda: (5.0, 30.0),
                               price=lambda *a: None)
        self.server = build_server("127.0.0.1", 0, store, budget=budget, token="")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.tel = Telemetry(f"http://127.0.0.1:{self.server.server_address[1]}")

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()


def brain(tokens_in=100, tokens_out=50):
    seen = []

    def call(messages):
        seen.append(messages)
        return "Do the thing in lca_core/rag.py. Done when tests pass.", tokens_in, tokens_out
    call.seen = seen
    return call


def engineer(final: bool):
    def run(root, task, ws, model, max_steps, approvals_root, generate_fn):
        generate_fn([{"role": "user", "content": task}])  # one logged model call
        return {"final": "ok" if final else None, "steps": [{}],
                "stopped_reason": "final" if final else "max_steps"}
    return run


class BoundaryTests(unittest.TestCase):
    def test_domains(self):
        self.assertEqual(check_boundary("A", DOMAIN_A_DIR / "src"), (DOMAIN_A_DIR / "src").resolve())
        self.assertTrue(check_boundary("B", ROOT / "lca_core"))
        for domain, ws in (("A", ROOT / "lca_core"), ("B", DOMAIN_A_DIR), ("B", ROOT),
                           ("B", ROOT.parent), ("C", ROOT / "lca_core"), ("B", ROOT / "nope")):
            with self.assertRaises(LoopError, msg=(domain, ws)):
                check_boundary(domain, ws)

    def test_telemetry_must_be_loopback(self):
        with self.assertRaises(LoopError):
            Telemetry("http://10.0.0.5:3000")


class LoopTests(unittest.TestCase):
    def cfg(self, **kw):
        return LoopConfig(objective="Make RAG faster", domain="B", workspace=ROOT / "lca_core", **kw)

    def test_done_in_one_round_and_everything_logged(self):
        d = Daemon()
        try:
            report = run_loop(self.cfg(), brain(), d.tel, engineer=engineer(True), spawn_daemon=False)
            self.assertEqual(report["stopped"], "done")
            self.assertEqual(len(report["rounds"]), 1)
            summary = d.tel._req(f"/api/summary?cycle={report['rounds'][0]['cycle']}")
            agents = {a["agent"] for a in summary["agents"]}
            self.assertEqual(agents, {"prompt_engineer", "engineer", "governance"})
        finally:
            d.close()

    def test_findings_feed_back_and_halt(self):
        # Every call is bloated (input 50x output), so governance flags each round.
        d = Daemon(Budget(max_input_output_ratio=2.0, min_calls_for_rates=1))
        try:
            b = brain(tokens_in=5000, tokens_out=100)
            report = run_loop(self.cfg(rounds=5, halt_after=2), b, d.tel,
                              engineer=engineer(True), spawn_daemon=False)
            self.assertEqual(report["stopped"], "halted")
            self.assertEqual(len(report["rounds"]), 2)
            self.assertEqual({f["code"] for f in report["rounds"][0]["findings"]}, {"prompt_bloat"})
            # round 2's Prompt Engineer call carried the governance directive
            pe_round2 = b.seen[2][1]["content"]
            self.assertIn("Constraints from governance", pe_round2)
        finally:
            d.close()

    def test_max_rounds_and_round_cap(self):
        d = Daemon()
        try:
            report = run_loop(self.cfg(rounds=2), brain(), d.tel, engineer=engineer(False), spawn_daemon=False)
            self.assertEqual((report["stopped"], len(report["rounds"])), ("max_rounds", 2))
            with self.assertRaises(LoopError):
                run_loop(self.cfg(rounds=21), brain(), d.tel, engineer=engineer(True), spawn_daemon=False)
        finally:
            d.close()

    def test_hard_breach_halts_at_once_and_carries_into_next_run(self):
        d = Daemon(Budget(max_tokens_per_cycle=100))  # every round blows the token budget
        try:
            report = run_loop(self.cfg(rounds=5, halt_after=3), brain(tokens_in=500), d.tel,
                              engineer=engineer(False), spawn_daemon=False)
            self.assertEqual((report["stopped"], len(report["rounds"])), ("halted", 1))
            self.assertEqual(report["rounds"][0]["findings"][0]["severity"], "hard")
            self.assertEqual(report["carried_constraints"], [])

            b = brain(tokens_in=10)
            nxt = run_loop(self.cfg(rounds=1), b, d.tel, engineer=engineer(True), spawn_daemon=False)
            self.assertEqual(len(nxt["carried_constraints"]), 1)
            self.assertIn("Cut the next cycle's context", b.seen[0][1]["content"])
            fresh = brain(tokens_in=10)
            run_loop(self.cfg(rounds=1, carry_constraints=False), fresh, d.tel,
                     engineer=engineer(True), spawn_daemon=False)
            self.assertNotIn("Constraints from governance", fresh.seen[0][1]["content"])
        finally:
            d.close()

    def test_round_error_is_recovered_then_halts_if_it_repeats(self):
        calls = []

        def flaky(root, task, ws, model, max_steps, approvals_root, generate_fn):
            calls.append(task)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return engineer(True)(root, task, ws, model, max_steps, approvals_root, generate_fn)

        d = Daemon()
        try:
            b = brain()
            report = run_loop(self.cfg(rounds=3), b, d.tel, engineer=flaky, spawn_daemon=False)
            self.assertEqual(report["stopped"], "done")
            self.assertEqual(report["rounds"][0]["error"], "RuntimeError")
            self.assertIn("failed with RuntimeError", b.seen[-2][1]["content"])  # round 2 PE call

            def broken(*a, **kw):
                raise RuntimeError("always")
            report = run_loop(self.cfg(rounds=5, halt_after=2, carry_constraints=False), brain(), d.tel,
                              engineer=broken, spawn_daemon=False)
            self.assertEqual((report["stopped"], len(report["rounds"])), ("halted", 2))
        finally:
            d.close()

    def test_rag_context_reaches_prompt_engineer_within_budget(self):
        d = Daemon()
        try:
            b = brain()
            cfg = LoopConfig(objective="access key bearer gate", domain="B",
                             workspace=ROOT / "lca_core", rag_budget=300)
            run_loop(cfg, b, d.tel, engineer=engineer(True), spawn_daemon=False)
            user = b.seen[0][1]["content"]
            self.assertIn("### access_gate.py", user)
            block = user.split("Relevant code", 1)[1]
            self.assertLessEqual(len(block), 300 * 4 + 80)
            off = brain()
            run_loop(LoopConfig(objective="access key", domain="B", workspace=ROOT / "lca_core",
                                rag_budget=0), off, d.tel, engineer=engineer(True), spawn_daemon=False)
            self.assertNotIn("Relevant code", off.seen[0][1]["content"])
            with self.assertRaises(LoopError):
                run_loop(LoopConfig(objective="x", domain="B", workspace=ROOT / "lca_core", rag_budget=10**6),
                         brain(), d.tel, engineer=engineer(True), spawn_daemon=False)
        finally:
            d.close()

    def test_daemon_down_stops_before_any_model_call(self):
        b = brain()
        tel = Telemetry("http://127.0.0.1:9")  # nothing listens on the discard port
        report = run_loop(self.cfg(), b, tel, engineer=engineer(True), spawn_daemon=False)
        self.assertEqual(report["stopped"], "telemetry_down")
        self.assertEqual(b.seen, [])


if __name__ == "__main__":
    unittest.main()
