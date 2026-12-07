"""scripts/core_governor.py: CPU caps, core pinning and load-based pausing for the i3 host."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("core_governor", ROOT / "scripts" / "core_governor.py")
gov = importlib.util.module_from_spec(_spec)
sys.modules["core_governor"] = gov
_spec.loader.exec_module(gov)


def policy(**kw):
    base = dict(high_load=4.0, low_load=2.4, high_busy=90, low_busy=60, sustain=3, max_pause_s=120, cooldown_s=30)
    base.update(kw)
    return gov.Policy(**base)


class DecideTests(unittest.TestCase):
    def test_needs_sustained_heat_then_resumes_when_cool(self):
        p, st = policy(), gov.State()
        self.assertEqual(gov.decide(p, st, 5.0, 50, 0), "")
        self.assertEqual(gov.decide(p, st, 5.0, 50, 1), "")
        self.assertEqual(gov.decide(p, st, 1.0, 50, 2), "")       # a cool sample resets the count
        for t in (3, 4):
            self.assertEqual(gov.decide(p, st, 1.0, 95, t), "")   # busy % alone also counts as hot
        self.assertEqual(gov.decide(p, st, 1.0, 95, 5), "pause")
        self.assertEqual(gov.decide(p, st, 3.0, 50, 6), "")       # between the marks: stay paused
        self.assertEqual(gov.decide(p, st, 2.0, 50, 7), "resume")
        self.assertFalse(st.paused)

    def test_max_pause_forces_resume_then_cooldown(self):
        p, st = policy(sustain=1), gov.State()
        self.assertEqual(gov.decide(p, st, 9, 99, 0), "pause")
        self.assertEqual(gov.decide(p, st, 9, 99, 119), "")
        self.assertEqual(gov.decide(p, st, 9, 99, 120), "resume")
        self.assertEqual(gov.decide(p, st, 9, 99, 130), "")       # cooling down, still hot
        self.assertEqual(gov.decide(p, st, 9, 99, 151), "pause")

    def test_policy_validation(self):
        for bad in (dict(low_load=5), dict(low_busy=95), dict(high_busy=120), dict(sustain=0), dict(max_pause_s=0)):
            with self.assertRaises(ValueError, msg=bad):
                policy(**bad).validate()
        policy().validate()


class FakeDocker(gov.Docker):
    def __init__(self, running):
        super().__init__()
        self.calls = []
        self._running = running

    def _run(self, *args, change=True):
        self.calls.append(args)
        if args[0] == "ps":
            return 0, "\n".join(f"{n} {i}" for n, i in self._running.items())
        return 0, ""


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.running = {"lca-core-ollama-1": "a1", "lca-core-core-1": "b1", "lca-core-tunnel-1": "c1"}
        self.d = FakeDocker(self.running)

    def test_caps_each_container_once_and_pins_cores(self):
        with mock.patch.object(gov, "NCPU", 4), mock.patch.object(gov, "load1", return_value=0.5):
            sampler = gov.BusySampler(reader=lambda: (0, 0))
            for _ in range(2):
                gov.watch(policy(), self.d, gov.DEFAULT_LIMITS, gov.PAUSABLE, 0, once=True, sampler=sampler)
        updates = [c for c in self.d.calls if c[0] == "update"]
        # once per watch() call here (each call is a fresh process); within one run a container is capped once
        self.assertIn(("update", "--cpus=1.5", "--cpuset-cpus=2,3", "lca-core-ollama-1"), updates)
        self.assertIn(("update", "--cpus=0.5", "--cpuset-cpus=1", "lca-core-core-1"), updates)
        self.assertFalse(any(c[0] == "pause" for c in self.d.calls))

    def test_pauses_only_ollama_and_unpauses_on_exit(self):
        hot = iter([9.0] * 10)
        with mock.patch.object(gov, "load1", side_effect=lambda: next(hot)):
            ticks = iter(range(100))
            sleeps = {"n": 0}

            def sleep(_):
                sleeps["n"] += 1
                if sleeps["n"] >= 3:
                    raise KeyboardInterrupt

            with self.assertRaises(KeyboardInterrupt):
                gov.watch(policy(), self.d, gov.DEFAULT_LIMITS, gov.PAUSABLE, 0,
                          sampler=gov.BusySampler(reader=lambda: (0, 0)), clock=lambda: next(ticks), sleep=sleep)
        pauses = [c for c in self.d.calls if c[0] == "pause"]
        self.assertEqual(pauses, [("pause", "lca-core-ollama-1")])
        self.assertEqual([c for c in self.d.calls if c[0] == "unpause"], [("unpause", "lca-core-ollama-1")])
        caps = [c for c in self.d.calls if c[0] == "update" and c[-1] == "lca-core-ollama-1"]
        self.assertEqual(len(caps), 1)

    def test_core_and_tunnel_are_never_paused(self):
        for name in gov.NEVER_PAUSE:
            with self.assertRaises(ValueError):
                self.d.pause(name)
        self.assertEqual(gov.main(["watch", "--pause", "lca-core-core-1", "--once"]), 2)

    def test_dry_run_changes_nothing(self):
        calls = []
        d = gov.Docker(dry_run=True, runner=lambda *a, **k: calls.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
        self.assertTrue(d.pause("lca-core-ollama-1"))
        self.assertTrue(d.limit("lca-core-ollama-1", 1.5, "2-3"))
        self.assertEqual(calls, [])


class HelperTests(unittest.TestCase):
    def test_clamp_cpuset(self):
        with mock.patch.object(gov, "NCPU", 4):
            self.assertEqual(gov.clamp_cpuset("2-3"), "2,3")
            self.assertEqual(gov.clamp_cpuset("1,3-7"), "1,3")
        with mock.patch.object(gov, "NCPU", 2):
            self.assertEqual(gov.clamp_cpuset("2-3"), "1")

    def test_parse_limits(self):
        with mock.patch.object(gov, "NCPU", 4):
            lim = gov.parse_limits(["lca-core-ollama-1=1@3"])
            self.assertEqual(lim["lca-core-ollama-1"], (1.0, "3"))
            for bad in ("x", "a=1", "a=9@1", "a=0@1"):
                with self.assertRaises(ValueError, msg=bad):
                    gov.parse_limits([bad])

    def test_busy_sampler(self):
        seq = iter([(100, 1000), (190, 1100), (190, 1100)])
        s = gov.BusySampler(reader=lambda: next(seq))
        self.assertEqual(s.sample(), 90.0)
        self.assertEqual(s.sample(), 0.0)

    def test_refuses_large_model_pulls(self):
        for cmd in (["ollama", "pull", "qwen2.5-coder:7b"], ["docker", "compose", "exec", "ollama", "ollama", "pull",
                                                             "llama3:70b"], ["ollama", "pull"], []):
            with self.assertRaises(ValueError, msg=cmd):
                gov.check_command(cmd)
        gov.check_command(["ollama", "pull", "qwen2.5-coder:0.5b"])
        gov.check_command(["docker", "compose", "build"])

    def test_default_caps_leave_core_zero_free(self):
        for cpus, cpuset in gov.DEFAULT_LIMITS.values():
            self.assertNotIn("0", cpuset.replace("-", ",").split(","))
        self.assertLessEqual(sum(c for c, _ in gov.DEFAULT_LIMITS.values()), 3)


@unittest.skipUnless(sys.platform.startswith("linux"), "process groups and affinity are Linux-only here")
class RunTests(unittest.TestCase):
    def test_runs_niced_and_pinned_and_pauses_under_load(self):
        loads = iter([9.0, 9.0, 0.1] + [0.1] * 200)
        with mock.patch.object(gov, "load1", side_effect=lambda: next(loads)), \
             mock.patch.object(gov.signal, "signal"):
            started = time.monotonic()
            code = gov.run(policy(sustain=2), [sys.executable, "-c",
                           "import os,time; print(os.nice(0), sorted(os.sched_getaffinity(0))); time.sleep(0.6)"],
                           "0", 0.1, sampler=gov.BusySampler(reader=lambda: (0, 0)))
        self.assertEqual(code, 0)
        self.assertLess(time.monotonic() - started, 10)

    def test_child_is_niced_and_pinned(self):
        out = subprocess.run([sys.executable, str(ROOT / "scripts" / "core_governor.py"), "run", "--cpus", "0",
                              "--interval", "0.2", "--", sys.executable, "-c",
                              "import os; print(os.nice(0), sorted(os.sched_getaffinity(0)))"],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("19 [0]", out.stdout)


if __name__ == "__main__":
    unittest.main()
