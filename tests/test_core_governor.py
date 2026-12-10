"""scripts/core_governor.py: CPU caps, core pinning and load-based pausing for the i3 host."""

from __future__ import annotations

import importlib.util
import io
import json
import os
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

    def test_cooldown_follows_a_cool_resume_too(self):
        p, st = policy(sustain=1), gov.State()
        self.assertEqual(gov.decide(p, st, 9, 99, 0), "pause")
        self.assertEqual(gov.decide(p, st, 1, 10, 5), "resume")    # cool, well before max pause
        self.assertEqual(gov.decide(p, st, 9, 99, 20), "")         # hot again but cooling down (30 s)
        self.assertEqual(gov.decide(p, st, 9, 99, 35), "pause")

    def test_defaults_stay_inside_the_chat_deadline(self):
        p = gov.Policy()
        self.assertEqual((p.max_pause_s, p.cooldown_s, p.start_grace_s), (45.0, 45.0, 300.0))
        self.assertLess(p.max_pause_s, 95)   # LCA_OLLAMA_TIMEOUT_S default in the gateway

    def test_policy_validation(self):
        for bad in (dict(low_load=5), dict(low_busy=95), dict(high_busy=120), dict(sustain=0), dict(max_pause_s=0)):
            with self.assertRaises(ValueError, msg=bad):
                policy(**bad).validate()
        policy().validate()


def hot_sampler(pct):
    """A BusySampler that reads `pct`% busy on every sample."""
    ticks = {"n": 0}

    def reader():
        ticks["n"] += 1
        return pct * ticks["n"], 100 * ticks["n"]

    return gov.BusySampler(reader=reader)


def seq_sampler(values):
    """A BusySampler that reads each busy % in turn (the last one repeats)."""
    vals, state = list(values), {"n": 0, "busy": 0}

    def reader():
        pct = vals[min(state["n"], len(vals) - 1)]
        state["n"] += 1
        state["busy"] += pct
        return state["busy"], 100 * state["n"]

    return gov.BusySampler(reader=reader)


OLD_START = "2020-01-01T00:00:00.123456789Z"   # long past any start grace
TOP_IDLE = "UID PID PPID C STIME TTY TIME CMD\nroot 101 90 0 08:00 ? 00:00:09 /bin/ollama serve"


class FakeDocker(gov.Docker):
    """Answers ps, inspect (State JSON), top and stats; healthy, started long ago, idle by default."""

    def __init__(self, running, health="healthy", started=OLD_START, paused=False, top=TOP_IDLE, cpu="0.00%"):
        super().__init__()
        self.calls = []
        self._running = running
        self.health, self.started, self.paused, self.top, self.cpu = health, started, paused, top, cpu
        self.timeouts = {}
        self.unpause_ok = True
        self.unpause_error = "Error response from daemon"   # what a failing unpause says
        self.unpause_fail_times = 0   # the next N unpauses fail
        self.unpause_fail = set()     # targets whose unpause always fails
        self.paused_ids = set()       # targets that inspect reports as paused (besides self.paused)

    def _run(self, *args, change=True, timeout=30):
        self.calls.append(args)
        self.timeouts[args[0]] = timeout
        if args[0] == "unpause":
            if self.unpause_fail_times > 0:
                self.unpause_fail_times -= 1
                return 1, "Error response from daemon: timeout"
            if not self.unpause_ok or args[1] in self.unpause_fail:
                return 1, self.unpause_error
        if args[0] == "ps":
            return 0, "\n".join(f"{n} {i}" for n, i in self._running.items())
        if args[0] == "inspect":
            if self.health == "ERR":
                return 1, "Error: No such object: " + args[-1]
            if self.health == "TIMEOUT":
                return 1, "TimeoutExpired"
            paused = self.paused or args[-1] in self.paused_ids
            state = {"Status": "paused" if paused else "running", "Paused": paused,
                     "StartedAt": self.started}
            if self.health is not None:
                state["Health"] = {"Status": self.health, "FailingStreak": 0}
            return 0, json.dumps(state)
        if args[0] == "top":
            return (1, "Error response from daemon") if self.top is None else (0, self.top)
        if args[0] == "stats":
            if self.cpu is None:
                return 1, "Error response from daemon"
            names = [a for a in args[4:]]
            return 0, "\n".join(f"{n} {self.cpu}" for n in names)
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
                          sampler=hot_sampler(95), clock=lambda: next(ticks), sleep=sleep)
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


class LoadAttributionTests(unittest.TestCase):
    """decide() with load_needs_busy (what watch uses): the load average alone no longer pauses."""

    def test_load_alone_is_not_hot_in_watch_mode(self):
        p, st = policy(sustain=1, load_needs_busy=True), gov.State()
        self.assertEqual(gov.decide(p, st, 9.0, 30, 0), "")       # Ollama's own threads make the load
        self.assertEqual(gov.decide(p, st, 9.0, 65, 1), "pause")  # load plus others above low_busy

    def test_busy_alone_still_hot(self):
        p, st = policy(sustain=1, load_needs_busy=True), gov.State()
        self.assertEqual(gov.decide(p, st, 0.5, 95, 0), "pause")

    def test_run_mode_keeps_load_alone(self):
        self.assertFalse(gov.Policy().load_needs_busy)
        self.assertEqual(gov.decide(policy(sustain=1), gov.State(), 9.0, 0, 0), "pause")

    def test_busy_excluding_is_normalised_to_the_cpu_ollama_leaves(self):
        self.assertEqual(gov.busy_excluding(100.0, 50.0, 50.0), 100.0)  # Ollama at a 2-of-4 cap, rest full
        self.assertEqual(gov.busy_excluding(70.0, 50.0, 50.0, 0), 40.0)  # Ollama at its cap, rest 40% busy
        self.assertEqual(gov.busy_excluding(60.0, 50.0, 50.0, 25), 10.0)  # under one CPU of others: unscaled
        self.assertEqual(gov.busy_excluding(95.0, 37.5, 37.5), 92.0)
        self.assertEqual(gov.busy_excluding(95.0, None, 50.0), 90.0)    # unknown: assume the full caps
        self.assertEqual(gov.busy_excluding(10.0, 30.0, 0), 0.0)
        self.assertEqual(gov.busy_excluding(95.0, 0.0, 37.5), 95.0)     # Ollama idle: plain busy share
        self.assertEqual(gov.busy_excluding(100.0, 100.0, 100.0), 0.0)  # no room left: nothing to normalise

    def test_floor_shrinks_when_the_cap_leaves_little_room(self):
        with mock.patch.object(gov, "NCPU", 2):           # 2-CPU host, default 1.5 cap = 75% of it
            self.assertEqual(gov.busy_excluding(100.0, 75.0, 75.0), 100.0)   # floor min(50, 12.5)
            self.assertEqual(gov.decide(policy(sustain=1, load_needs_busy=True), gov.State(), 0.5,
                                        gov.busy_excluding(100.0, 75.0, 75.0), 0), "pause")
            self.assertEqual(gov.busy_excluding(85.0, 75.0, 75.0), 10.0)     # under the floor: unscaled
        with mock.patch.object(gov, "NCPU", 4):
            self.assertEqual(gov.busy_excluding(100.0, 87.5, 87.5), 100.0)   # --limit 3.5: floor 6.25

    def test_uncapped_ollama_cannot_inflate_the_others(self):
        # docker update failed (or --limit ...=4@0-3): Ollama uses far more than its cap
        self.assertEqual(gov.busy_excluding(100.0, 95.0, 37.5, 0), 8.0)   # room stays 100 - 37.5
        self.assertEqual(gov.busy_excluding(100.0, 95.0, 100.0, 25), 5.0)  # cap 4 of 4: the one-CPU floor
        self.assertEqual(gov.busy_excluding(97.0, 40.0, 37.5), 91.2)      # a little over the cap: others real

    def test_cpu_share_parses_docker_stats(self):
        with mock.patch.object(gov, "NCPU", 4):
            d = FakeDocker({}, cpu="150.00%")
            self.assertEqual(d.cpu_share(["lca-core-ollama-1"]), 37.5)
            self.assertEqual(d.timeouts["stats"], gov.PROBE_TIMEOUT_S)
            self.assertEqual(d.cpu_share([]), 0.0)
            self.assertIsNone(FakeDocker({}, cpu=None).cpu_share(["lca-core-ollama-1"]))
            self.assertIsNone(FakeDocker({}, cpu="--").cpu_share(["lca-core-ollama-1"]))

    def test_probes_use_the_short_timeout(self):
        seen = []

        def runner(cmd, **kw):
            seen.append((cmd[1], kw["timeout"]))
            return subprocess.CompletedProcess(cmd, 0, "{}", "")

        d = gov.Docker(runner=runner)
        d.pause_state("x")
        d.processes("x")
        d.cpu_share(["x"])
        d.pause("lca-core-ollama-1")
        self.assertEqual(seen, [("inspect", 10.0), ("top", 10.0), ("stats", 10.0), ("pause", 30)])


class PauseGateTests(unittest.TestCase):
    NOW = 1_900_000_000.0

    def info(self, **kw):
        base = {"paused": False, "health": "healthy", "started": self.NOW - 3600}
        base.update(kw)
        return base

    def key(self, info, procs=TOP_IDLE, now=None):
        return gov.pause_blocker(info, procs, self.NOW if now is None else now, 300)[0]

    def test_safe_when_healthy_old_and_idle(self):
        self.assertEqual(gov.pause_blocker(self.info(), TOP_IDLE, self.NOW, 300), ("", ""))
        self.assertEqual(self.key(self.info(health="none")), "")   # no healthcheck at all

    def test_health_starting_unhealthy_or_unknown_blocks(self):
        self.assertEqual(gov.pause_blocker(self.info(health="starting"), TOP_IDLE, self.NOW, 300),
                         ("health starting", "health is starting"))
        self.assertEqual(gov.pause_blocker(self.info(health="unhealthy"), TOP_IDLE, self.NOW, 300),
                         ("health unhealthy", "health is unhealthy"))
        for h in ("unknown", None, "weird"):
            self.assertEqual(self.key(self.info(health=h)), "health unknown", h)
        self.assertEqual(self.key(None), "state unknown")

    def test_start_grace(self):
        key, msg = gov.pause_blocker(self.info(started=self.NOW - 299), TOP_IDLE, self.NOW, 300)
        self.assertEqual((key, msg), ("starting (grace 300s)", "starting (grace 300s): started 299s ago"))
        self.assertEqual(self.key(self.info(started=self.NOW - 10)), key)   # the key does not move with age
        self.assertEqual(self.key(self.info(started=self.NOW - 300)), "")
        self.assertEqual(self.key(self.info(started=None)), "start time unknown")
        self.assertEqual(self.key(self.info(started=self.NOW + 50)), key)   # clock skew: still in grace

    def test_reprobe_after(self):
        self.assertEqual(gov.reprobe_after(self.info(started=self.NOW - 290), self.NOW, 300), 10)
        self.assertEqual(gov.reprobe_after(self.info(started=self.NOW - 10), self.NOW, 300), 30)
        self.assertEqual(gov.reprobe_after(None, self.NOW, 300), 30)
        self.assertEqual(gov.reprobe_after(self.info(), self.NOW, 300), 30)

    def test_pull_or_create_in_progress_blocks(self):
        for cmd in ("ollama pull qwen2.5-coder:1.5b", "/usr/bin/ollama create mymodel -f Modelfile"):
            top = TOP_IDLE + "\nroot 202 0 3 08:01 pts/0 00:00:01 " + cmd
            self.assertEqual(self.key(self.info(), top), "pulling")
        self.assertEqual(self.key(self.info(), None), "process list unknown")  # docker top failed
        self.assertFalse(gov.pulling(TOP_IDLE + "\nroot 9 0 0 08:00 ? 00:00:00 ollama list"))

    def test_foreign_pause_blocks(self):
        self.assertEqual(self.key(self.info(paused=True)), "paused by someone else")

    def test_parse_docker_time(self):
        self.assertAlmostEqual(gov.parse_docker_time("2026-12-10T08:00:00.5Z"), 1796889600.5)
        self.assertAlmostEqual(gov.parse_docker_time("2026-12-10T15:00:00+07:00"), 1796889600.0)
        self.assertAlmostEqual(gov.parse_docker_time("2026-12-10T08:00:00.123456789Z"), 1796889600.123456789)
        for bad in ("", "0001-01-01T00:00:00Z", "yesterday", None):
            self.assertIsNone(gov.parse_docker_time(bad), bad)

    def test_pause_state_reads_inspect(self):
        st = FakeDocker({}).pause_state("lca-core-ollama-1")
        self.assertEqual((st["paused"], st["health"]), (False, "healthy"))
        self.assertAlmostEqual(st["started"], gov.parse_docker_time(OLD_START))
        self.assertEqual(FakeDocker({}, health=None).pause_state("x")["health"], "none")
        self.assertIsNone(FakeDocker({}, health="ERR").pause_state("x"))

        class Garbled(FakeDocker):
            def _run(self, *args, change=True, timeout=30):
                if args[0] == "inspect":
                    return 0, "not json"
                return super()._run(*args, change=change, timeout=timeout)
        self.assertIsNone(Garbled({}).pause_state("x"))


class WatchHarness:
    """watch() with a fake docker, a fixed load, a busy sampler and a ticking clock."""

    RUNNING = {"lca-core-ollama-1": "a1", "lca-core-core-1": "b1", "lca-core-tunnel-1": "c1"}

    def run_watch(self, d, busy=95, load=9.0, rounds=4, wall=None, step=1, limits=None, paused_file=None,
                  on_round=None, sustain=1):
        n = {"i": 0}

        def sleep(_):
            n["i"] += 1
            if on_round:
                on_round(n["i"], d)
            if n["i"] >= rounds:
                raise KeyboardInterrupt

        out = io.StringIO()
        ticks = iter(range(0, 100000, step))
        sampler = hot_sampler(busy) if not isinstance(busy, list) else seq_sampler(busy)
        with (
            mock.patch.object(gov, "NCPU", 4),
            mock.patch.object(gov, "load1", return_value=load),
            mock.patch("sys.stdout", out),
            self.assertRaises(KeyboardInterrupt),
        ):
            gov.watch(policy(sustain=sustain), d, limits or gov.DEFAULT_LIMITS, gov.PAUSABLE, 0,
                      sampler=sampler, clock=lambda: next(ticks), sleep=sleep,
                      wall=wall or time.time, paused_file=paused_file)
        return [c for c in d.calls if c[0] == "pause"], out.getvalue()


class WatchGateTests(WatchHarness, unittest.TestCase):
    """watch() end to end with a fake docker: when it pauses Ollama and when it must not."""

    def test_hot_host_from_other_processes_still_pauses(self):
        d = FakeDocker(self.RUNNING, cpu="0.00%")       # Ollama idle, the heat comes from elsewhere
        pauses, _ = self.run_watch(d, busy=95, load=6.0)
        self.assertEqual(pauses, [("pause", "lca-core-ollama-1")])
        self.assertEqual([c for c in d.calls if c[0] == "unpause"], [("unpause", "lca-core-ollama-1")])

    def test_ollama_own_cpu_does_not_trigger_a_pause(self):
        # 70% busy, load 9, but Ollama uses 150% of one CPU = 37.5% of the host -> others 52%: not hot
        d = FakeDocker(self.RUNNING, cpu="150.00%")
        pauses, _ = self.run_watch(d, busy=70, load=9.0)
        self.assertEqual(pauses, [])

    def test_ollama_at_a_two_cpu_cap_others_full_still_pauses(self):
        limits = dict(gov.DEFAULT_LIMITS, **{"lca-core-ollama-1": (2.0, "2-3")})
        d = FakeDocker(self.RUNNING, cpu="200.00%")     # Ollama at its 2.0 cap = 50% of the host
        self.assertEqual(self.run_watch(d, busy=100, load=9.0, limits=limits)[0], [("pause", "lca-core-ollama-1")])
        d = FakeDocker(self.RUNNING, cpu="200.00%")     # others only 10% of the host = 20% of their room
        self.assertEqual(self.run_watch(d, busy=60, load=9.0, limits=limits)[0], [])

    def test_uncapped_ollama_does_not_pause_itself(self):
        d = FakeDocker(self.RUNNING, cpu="380.00%")    # 95% of 4 CPUs: its cap was never applied
        self.assertEqual(self.run_watch(d, busy=100, load=9.0)[0], [])
        d = FakeDocker(self.RUNNING, cpu="160.00%")    # 40%, others (97 - 40) / 62.5 = 91%: hot
        self.assertEqual(self.run_watch(d, busy=97, load=9.0)[0], [("pause", "lca-core-ollama-1")])

    def test_unknown_stats_assume_full_caps(self):
        d = FakeDocker(self.RUNNING, cpu=None)           # (70 - 37.5) / 62.5 = 52%: not hot
        self.assertEqual(self.run_watch(d, busy=70)[0], [])
        d = FakeDocker(self.RUNNING, cpu=None)           # (80 - 37.5) / 62.5 = 68% > 60 with load 9: hot
        self.assertEqual(self.run_watch(d, busy=80)[0], [("pause", "lca-core-ollama-1")])

    def test_no_pause_during_startup_grace_logged_once_as_wall_clock_advances(self):
        started = "2026-12-10T08:00:00Z"
        t0 = gov.parse_docker_time(started)
        wall = iter(range(int(t0) + 60, int(t0) + 100000, 7))
        d = FakeDocker(self.RUNNING, started=started)
        # 20 samples 1 s apart while the wall clock moves 7 s per probe; grace 300 s never runs out here
        pauses, out = self.run_watch(d, rounds=20, wall=lambda: next(wall))
        self.assertEqual(pauses, [])
        self.assertEqual(out.count("not pausing lca-core-ollama-1: starting (grace 300s)"), 1)
        # re-probed only after min(30 s, grace left), not every sample
        self.assertLessEqual(len([c for c in d.calls if c[0] == "inspect"]), 2)
        self.assertEqual(len([c for c in d.calls if c[0] == "stats"]), len([c for c in d.calls if c[0] == "inspect"]))
        d = FakeDocker(self.RUNNING, started=started)
        self.assertEqual(self.run_watch(d, wall=lambda: t0 + 301)[0], [("pause", "lca-core-ollama-1")])

    def test_blocked_first_then_healthy_pauses_on_the_next_probe(self):
        d = FakeDocker(self.RUNNING, health="starting")

        def on_round(i, docker):
            docker.health = "healthy"                   # healthy before the next probe is due

        pauses, out = self.run_watch(d, rounds=3, step=31, on_round=on_round)
        self.assertIn("not pausing lca-core-ollama-1: health is starting", out)
        self.assertEqual(pauses, [("pause", "lca-core-ollama-1")])

    def test_skipped_cool_samples_reset_the_hot_run(self):
        # sustain 3: three hot samples, pause blocked (starting), re-probe due 30 s later; meanwhile
        # cool samples (skipped probes) must break the run, so one hot sample alone cannot pause.
        busy = [0, 95, 95, 95, 10, 10, 95, 95, 95]     # the first sample only primes the sampler
        def make():
            d = FakeDocker(self.RUNNING, health="starting")
            return d

        def heal(i, docker):
            if i == 3:
                docker.health = "healthy"

        d = make()
        self.assertEqual(self.run_watch(d, busy=busy, rounds=7, step=10, sustain=3, on_round=heal)[0], [])
        d = make()
        self.assertEqual(self.run_watch(d, busy=busy, rounds=9, step=10, sustain=3, on_round=heal)[0],
                         [("pause", "lca-core-ollama-1")])

    def test_no_pause_while_starting_unhealthy_or_unknown(self):
        for health in ("starting", "unhealthy", "ERR", "weird"):
            pauses, out = self.run_watch(FakeDocker(self.RUNNING, health=health))
            self.assertEqual(pauses, [], health)
            self.assertIn("not pausing lca-core-ollama-1", out)

    def test_no_pause_while_pulling(self):
        top = TOP_IDLE + "\nroot 300 0 5 08:02 pts/0 00:00:03 ollama pull qwen2.5-coder:0.5b"
        d = FakeDocker(self.RUNNING, top=top)
        pauses, out = self.run_watch(d)
        self.assertEqual(pauses, [])
        self.assertIn("ollama pull/create is running", out)
        self.assertIn(("top", "lca-core-ollama-1"), d.calls)
        self.assertFalse(any(c[0] == "exec" for c in d.calls))   # works while paused: no exec
        pauses, _ = self.run_watch(FakeDocker(self.RUNNING, top=None))   # docker top failed: do not pause
        self.assertEqual(pauses, [])

    def test_foreign_pause_left_alone_and_logged_once(self):
        d = FakeDocker(self.RUNNING, paused=True)
        pauses, out = self.run_watch(d, rounds=40, step=1)
        self.assertEqual(pauses, [])
        self.assertEqual([c for c in d.calls if c[0] == "unpause"], [])   # not ours: never unpaused
        self.assertEqual(out.count("paused by someone else"), 1)

    def test_main_start_grace_flag(self):
        with mock.patch.object(gov, "watch", return_value=0) as w:
            self.assertEqual(gov.main(["watch", "--once", "--dry-run", "--start-grace", "60"]), 0)
        self.assertEqual(w.call_args[0][0].start_grace_s, 60)
        self.assertIsNone(w.call_args[1]["paused_file"])                  # a dry run records nothing
        self.assertEqual(gov.main(["watch", "--once", "--dry-run", "--start-grace", "-1"]), 2)


class PausedRecordTests(WatchHarness, unittest.TestCase):
    """What a watch paused is recorded next to the lock, so a killed watch's pause is undone."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "lca" / "core-governor.paused")

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_path_is_next_to_the_lock(self):
        lock = os.path.join("x", "lca", "core-governor.lock")
        self.assertEqual(gov.paused_record_path(lock), os.path.join("x", "lca", "core-governor.paused"))

    def test_write_read_and_clear(self):
        gov.write_paused(self.path, {"lca-core-ollama-1": "a1"})
        self.assertEqual(gov.read_paused(self.path), {"lca-core-ollama-1": "a1"})
        gov.write_paused(self.path, {})
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(gov.read_paused(self.path), {})
        self.assertEqual(gov.read_paused(None), {})

    def test_pause_is_recorded_while_held_and_cleared_on_resume_and_exit(self):
        seen = []
        d = FakeDocker(self.RUNNING)
        self.run_watch(d, rounds=3, paused_file=self.path,
                                 on_round=lambda i, _: seen.append(gov.read_paused(self.path)))
        self.assertEqual(seen[0], {"lca-core-ollama-1": "a1"})
        self.assertFalse(os.path.exists(self.path))      # unpaused on exit: record removed

    def test_startup_unpauses_what_a_killed_watch_left_paused(self):
        gov.write_paused(self.path, {"lca-core-ollama-1": "a1"})
        d = FakeDocker(self.RUNNING, paused=True)
        _, out = self.run_watch(d, rounds=1, busy=0, paused_file=self.path)
        self.assertIn(("unpause", "a1"), d.calls)
        self.assertIn("paused by an earlier watch", out)
        self.assertFalse(os.path.exists(self.path))

    def test_failed_unpause_on_exit_keeps_the_record(self):
        d = FakeDocker(self.RUNNING)
        d.unpause_ok = False
        _, out = self.run_watch(d, rounds=2, paused_file=self.path)
        self.assertEqual(gov.read_paused(self.path), {"lca-core-ollama-1": "a1"})
        self.assertNotIn("unpaused lca-core-ollama-1 on exit", out)
        self.assertIn("could not unpause lca-core-ollama-1 on exit", out)

    def test_failed_unpause_on_resume_is_retried_the_next_sample(self):
        d = FakeDocker(self.RUNNING)
        d.unpause_fail_times = 1               # the resume's unpause fails once, the retry works
        seen = []
        busy = [0, 95, 10, 10]                 # pause, then cool: resume
        _, out = self.run_watch(d, busy=busy, load=1.0, rounds=3, paused_file=self.path,
                                on_round=lambda i, _: seen.append(gov.read_paused(self.path)))
        unpauses = [c for c in d.calls if c[0] == "unpause"]
        self.assertEqual(unpauses, [("unpause", "lca-core-ollama-1")] * 2)   # resume, then the retry
        self.assertEqual(seen[1], {"lca-core-ollama-1": "a1"})              # kept while it failed
        self.assertEqual(seen[2], {})                                        # one interval later: done
        self.assertEqual(out.count("could not unpause lca-core-ollama-1; retrying"), 1)
        self.assertIn("unpaused lca-core-ollama-1 after a failed try", out)
        self.assertNotIn("on exit", out)
        self.assertNotIn("paused by someone else", out)

    def test_own_stuck_pause_is_not_called_someone_elses(self):
        d = FakeDocker(self.RUNNING)
        d.unpause_ok = False                   # unpause keeps failing while the host turns hot again
        busy = [0, 95, 10, 95, 95, 95]
        _, out = self.run_watch(d, busy=busy, load=1.0, rounds=5, step=100, paused_file=self.path)
        self.assertNotIn("paused by someone else", out)
        self.assertEqual(out.count("could not unpause lca-core-ollama-1; retrying"), 1)   # logged once
        self.assertEqual(len([c for c in d.calls if c[0] == "pause"]), 1)

    def test_startup_keeps_what_it_could_not_check_or_unpause(self):
        gov.write_paused(self.path, {"lca-core-ollama-1": "a1"})
        d = FakeDocker(self.RUNNING, health="TIMEOUT")    # docker inspect times out: keep it
        d.unpause_ok = False
        self.run_watch(d, rounds=1, busy=0, paused_file=self.path)
        self.assertEqual(gov.read_paused(self.path), {"lca-core-ollama-1": "a1"})
        d = FakeDocker(self.RUNNING, paused=True)
        d.unpause_ok = False
        _, out = self.run_watch(d, rounds=2, busy=0, paused_file=self.path)
        self.assertEqual(gov.read_paused(self.path), {"lca-core-ollama-1": "a1"})
        self.assertEqual(out.count("could not unpause lca-core-ollama-1; retrying"), 1)
        self.assertTrue(all(c == ("unpause", "a1") for c in d.calls if c[0] == "unpause"))   # by id

    def test_startup_record_is_retried_until_the_unpause_works(self):
        gov.write_paused(self.path, {"lca-core-ollama-1": "a1"})
        d = FakeDocker(self.RUNNING, paused=True)
        d.unpause_fail_times = 2               # the recovery and the first retry fail
        _, out = self.run_watch(d, rounds=3, busy=0, paused_file=self.path)
        self.assertEqual([c for c in d.calls if c[0] == "unpause"], [("unpause", "a1")] * 3)
        self.assertIn("unpaused lca-core-ollama-1 after a failed try", out)
        self.assertFalse(os.path.exists(self.path))

    def test_startup_drops_a_container_that_is_gone(self):
        gov.write_paused(self.path, {"lca-core-ollama-1": "gone1"})
        d = FakeDocker(self.RUNNING, health="ERR")       # "No such object": removed or recreated
        _, out = self.run_watch(d, rounds=1, busy=0, paused_file=self.path)
        self.assertIn("the container is gone", out)
        self.assertFalse(any(c[0] == "unpause" for c in d.calls))
        self.assertFalse(os.path.exists(self.path))

    def test_pause_line_lists_only_this_rounds_pauses(self):
        gov.write_paused(self.path, {"old-ollama": "z9"})
        d = FakeDocker(self.RUNNING, health="starting")  # Ollama itself is not safe to pause
        d.paused_ids, d.unpause_fail = {"z9"}, {"z9"}    # an old record whose unpause keeps failing
        _, out = self.run_watch(d, rounds=2, busy=95, paused_file=self.path)
        self.assertNotIn("PAUSE", out)
        self.assertIn("not pausing lca-core-ollama-1: health is starting", out)
        self.assertEqual(gov.read_paused(self.path), {"old-ollama": "z9"})

    def test_unpause_of_a_gone_container_drops_it_and_pauses_again_later(self):
        d = FakeDocker(self.RUNNING)
        d.unpause_ok = False
        d.unpause_error = "Error response from daemon: No such container: abc"
        seen = []
        busy = [0, 95, 10, 95, 95]             # pause, cool (resume: the container is gone), hot again
        _, out = self.run_watch(d, busy=busy, load=1.0, rounds=4, step=100, paused_file=self.path,
                                on_round=lambda i, _: seen.append(gov.read_paused(self.path)))
        self.assertEqual(seen[1], {})                                       # dropped from the record
        self.assertNotIn("could not unpause", out)
        self.assertEqual(len([c for c in d.calls if c[0] == "pause"]), 2)   # the next hot period pauses
        self.assertEqual(out.count("PAUSE lca-core-ollama-1"), 2)

    def test_unpause_of_a_container_that_is_not_paused_counts_as_done(self):
        d = gov.Docker(runner=lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 1, "", "Error response from daemon: Container a1 is not paused"))
        self.assertTrue(d.unpause("a1"))
        for gone in ("Error response from daemon: No such container: abc", "Error: No such object: abc"):
            d = gov.Docker(runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", gone))
            self.assertTrue(d.unpause("abc"), gone)
        d = gov.Docker(runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "timeout"))
        self.assertFalse(d.unpause("a1"))

    def test_startup_leaves_a_container_that_is_no_longer_paused(self):
        gov.write_paused(self.path, {"lca-core-ollama-1": "a1"})
        d = FakeDocker(self.RUNNING, paused=False)
        self.run_watch(d, rounds=1, busy=0, paused_file=self.path)
        self.assertFalse(any(c[0] == "unpause" for c in d.calls))
        self.assertFalse(os.path.exists(self.path))


class FlakyDocker(FakeDocker):
    """`docker ps` fails (daemon not up yet, as at boot) for the first `down` calls."""

    def __init__(self, running, down):
        super().__init__(running)
        self.down = down

    def _run(self, *args, change=True, timeout=30):
        if args[0] == "ps" and self.down > 0:
            self.down -= 1
            self.calls.append(args)
            return 1, "Cannot connect to the Docker daemon"
        return super()._run(*args, change=change, timeout=timeout)


class DockerAbsentTests(unittest.TestCase):
    def test_backoff_doubles_and_is_capped(self):
        self.assertEqual([gov.backoff(5, n) for n in (1, 2, 3, 4, 5, 50)], [5, 10, 20, 40, 60, 60])
        self.assertEqual(gov.backoff(0, 1), 1.0)  # never a busy loop, even with --interval 0

    def test_missing_docker_binary_is_not_a_crash(self):
        def runner(*a, **k):
            raise FileNotFoundError("docker")
        d = gov.Docker(runner=runner)
        self.assertEqual(d.running(), {})
        self.assertFalse(d.ok)

    def test_waits_with_backoff_then_caps_when_containers_appear(self):
        running = {"lca-core-ollama-1": "a1", "lca-core-core-1": "b1", "lca-core-tunnel-1": "c1"}
        d = FlakyDocker(running, down=4)
        slept = []

        def sleep(s):
            slept.append(s)
            if len([c for c in d.calls if c[0] == "ps"]) > 4:  # docker came up and one round ran
                raise KeyboardInterrupt

        with mock.patch.object(gov, "load1", return_value=9.0), self.assertRaises(KeyboardInterrupt):
            gov.watch(policy(sustain=1), d, gov.DEFAULT_LIMITS, gov.PAUSABLE, 5,
                      sampler=hot_sampler(95), clock=lambda: 0, sleep=sleep)
        # 5 + 10 + 20 + 40 s in 1 s slices while docker was down, then the normal interval
        self.assertEqual(sum(slept[:-1]), 75)
        self.assertTrue(all(s <= 1.0 for s in slept[:-1]))
        self.assertEqual(slept[-1], 5)
        caps = [c[-1] for c in d.calls if c[0] == "update"]
        self.assertEqual(sorted(caps), sorted(running))
        # no pause decided from samples taken while docker was down; one pause once it was up
        self.assertEqual([c for c in d.calls if c[0] == "pause"], [("pause", "lca-core-ollama-1")])

    def test_recaps_after_docker_comes_back(self):
        running = {"lca-core-ollama-1": "a1"}
        d = FlakyDocker(running, down=0)
        rounds = {"n": 0}

        def sleep(_):
            rounds["n"] += 1
            if rounds["n"] == 1:
                d.down = 1          # the daemon restarts once, same container id
            if rounds["n"] >= 4:
                raise KeyboardInterrupt

        with mock.patch.object(gov, "load1", return_value=0.1), self.assertRaises(KeyboardInterrupt):
            gov.watch(policy(), d, {"lca-core-ollama-1": (1.5, "2-3")}, gov.PAUSABLE, 1,
                      sampler=gov.BusySampler(reader=lambda: (0, 0)), sleep=sleep)
        self.assertEqual(len([c for c in d.calls if c[0] == "update"]), 2)

    def test_stop_signal_is_not_held_by_a_long_backoff(self):
        d = FlakyDocker({}, down=100)
        handlers = {}
        slept = []

        def sleep(s):
            slept.append(s)
            if len(slept) == 2:
                handlers[gov.signal.SIGTERM](gov.signal.SIGTERM, None)

        with mock.patch.object(gov.signal, "signal", side_effect=lambda sig, h: handlers.__setitem__(sig, h)):
            self.assertEqual(gov.watch(policy(), d, gov.DEFAULT_LIMITS, gov.PAUSABLE, 60,
                                       sampler=gov.BusySampler(reader=lambda: (0, 0)), sleep=sleep), 0)
        self.assertEqual(len(slept), 2)


class LogTests(unittest.TestCase):
    def test_rotation_keeps_one_old_file_and_bounds_size(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "gov.log"
            sink = gov.RotatingLog(str(path), max_bytes=300)
            for i in range(200):
                sink.write(f"line {i:04d} " + "x" * 20)
            self.assertLessEqual(path.stat().st_size, 300)
            self.assertLessEqual(Path(str(path) + ".1").stat().st_size, 300)
            self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["gov.log", "gov.log.1"])
            self.assertIn("line 0199", path.read_text())

    def test_main_log_option_writes_to_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(gov, "watch", side_effect=lambda *a, **k: gov.log("hello") or 0):
            log = Path(tmp) / "g.log"
            self.assertEqual(gov.main(["watch", "--once", "--log", str(log),
                                       "--lock-file", str(Path(tmp) / "g.lock")]), 0)
            self.assertIn("governor: hello", log.read_text())
            self.assertIsNone(gov._SINK)


@unittest.skipUnless(sys.platform.startswith("linux"), "flock is Linux-only here")
class LockTests(unittest.TestCase):
    HOLD = ("import importlib.util,sys,time;"
            "s=importlib.util.spec_from_file_location('g',sys.argv[1]);g=importlib.util.module_from_spec(s);"
            "sys.modules['g']=g;s.loader.exec_module(g);fd=g.acquire_lock(sys.argv[2]);print(fd is not None,flush=True);time.sleep(60)")

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.lock = str(Path(self.tmp.name) / "state" / "lca" / "core-governor.lock")
        self.holder = subprocess.Popen([sys.executable, "-c", self.HOLD, str(ROOT / "scripts" / "core_governor.py"),
                                        self.lock], stdout=subprocess.PIPE, text=True)
        self.assertEqual(self.holder.stdout.readline().strip(), "True")

    def tearDown(self):
        if self.holder.poll() is None:
            self.holder.kill()
        self.holder.wait()
        self.holder.stdout.close()
        self.tmp.cleanup()

    def test_second_watch_exits_zero_without_touching_docker(self):
        self.assertIsNone(gov.acquire_lock(self.lock))
        self.assertEqual(gov.lock_holder(self.lock), str(self.holder.pid))
        out = io.StringIO()
        with mock.patch.object(gov, "watch") as w, mock.patch("sys.stdout", out):
            self.assertEqual(gov.main(["watch", "--lock-file", self.lock]), 0)
        w.assert_not_called()
        self.assertIn(f"another watch is already running (pid {self.holder.pid}", out.getvalue())

    def test_stale_lock_after_kill_is_reclaimed(self):
        self.holder.kill()
        self.holder.wait()
        self.assertTrue(Path(self.lock).exists())     # the file stays behind ...
        fd = gov.acquire_lock(self.lock)               # ... but its lock died with the process
        self.assertIsNotNone(fd)
        try:
            self.assertEqual(gov.lock_holder(self.lock), str(os.getpid()))
        finally:
            os.close(fd)

    def test_default_lock_path_uses_xdg_state_home(self):
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": "/x/state"}):
            self.assertEqual(gov.default_lock_path(), "/x/state/lca/core-governor.lock")
        env = {k: v for k, v in os.environ.items() if k != "XDG_STATE_HOME"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(gov.default_lock_path(),
                             os.path.join(os.path.expanduser("~"), ".local", "state", "lca", "core-governor.lock"))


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
