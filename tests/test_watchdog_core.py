"""scripts/watchdog_core.sh with a fake `docker`: which repairs it makes, and when."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "watchdog_core.sh"

FAKE_DOCKER = """#!/usr/bin/env bash
echo "$*" >> "$CALLS"
case "$*" in
  "compose ps -q core") [ "$STATE" = missing ] || echo abc123 ;;
  "compose config --services") printf 'core\\ntunnel\\nollama\\n' ;;
  inspect*) echo "$STATE" ;;
  "compose exec -T core"*) [ -n "$HEALTHZ" ] && echo "$HEALTHZ" || exit 1 ;;
  exec*) [ "$TUNNEL" = ready ] ;;
esac
"""


@unittest.skipIf(os.name == "nt", "watchdog_core.sh is a Linux/WSL cron script (bash, flock, POSIX PATH)")
@unittest.skipUnless(shutil.which("bash") and shutil.which("flock"), "needs bash and flock")
class WatchdogTests(unittest.TestCase):
    def run_once(self, state, tunnel="ready", *args, healthz=""):
        with tempfile.TemporaryDirectory() as d:
            bin_dir = Path(d) / "bin"
            bin_dir.mkdir()
            fake = bin_dir / "docker"
            fake.write_text(FAKE_DOCKER)
            fake.chmod(0o755)
            calls = Path(d) / "calls"
            calls.touch()
            env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "CALLS": str(calls),
                   "STATE": state, "TUNNEL": tunnel, "XDG_RUNTIME_DIR": d,
                   "HEALTHZ": healthz}
            out = subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True,
                                 timeout=30)
            return out, calls.read_text().splitlines()

    def repairs(self, calls):
        return [c for c in calls if c.startswith(("compose restart", "compose up"))]

    def test_healthy_pod_is_left_alone(self):
        out, calls = self.run_once("running healthy")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.repairs(calls), [])

    def test_unhealthy_core_restarts_and_rejoins_sidecars(self):
        out, calls = self.run_once("running unhealthy")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.repairs(calls), [
            "compose restart core",
            "compose up -d --no-deps --force-recreate tunnel ollama",
        ])

    def test_draining_core_is_not_restarted(self):
        out, calls = self.run_once("running unhealthy", healthz='{"status": "draining"}')
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.repairs(calls), [])
        self.assertIn("draining", out.stdout)
        self.assertTrue(any(c.startswith("compose exec -T core python -c") for c in calls))

    def test_unhealthy_core_with_a_failing_body_still_restarts(self):
        _, calls = self.run_once("running unhealthy", healthz='{"status": "fail"}')
        self.assertEqual(self.repairs(calls)[0], "compose restart core")

    def test_disconnected_tunnel_is_recreated(self):
        _, calls = self.run_once("running healthy", "down")
        self.assertEqual(self.repairs(calls), ["compose up -d --no-deps --force-recreate tunnel"])

    def test_dry_run_changes_nothing(self):
        out, calls = self.run_once("exited ", "ready", "--dry-run")
        self.assertEqual(self.repairs(calls), [])
        self.assertIn("dry-run: docker compose restart core", out.stdout)

    def test_missing_pod_is_reported_not_created(self):
        out, calls = self.run_once("missing")
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.repairs(calls), [])


if __name__ == "__main__":
    unittest.main()
