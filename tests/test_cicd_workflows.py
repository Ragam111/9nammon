"""Guard the Layer 3 workflows: deploys stay gated, scoped to httpdocs, and secret-safe."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows"


class DeployHubWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (WF / "deploy-hub.yml").read_text(encoding="utf-8")
        cls.deploy = cls.text.split("\n  deploy:\n", 1)[1]

    def test_deploy_is_opt_in_and_needs_approval(self):
        self.assertIn("vars.HUB_DEPLOY == 'ftps'", self.deploy)
        self.assertIn("github.ref == 'refs/heads/main'", self.deploy)
        self.assertRegex(self.deploy, r"environment:\s*\n\s+name: production")
        self.assertRegex(self.text, r"permissions:\s*\n\s+contents: read")

    def test_delete_is_limited_to_httpdocs_and_keeps_well_known(self):
        self.assertIn("httpdocs|*/httpdocs)", self.deploy)
        self.assertIn("--exclude-glob .well-known/", self.deploy)

    def test_ftp_is_encrypted_and_password_not_on_command_line(self):
        self.assertIn("set ftp:ssl-force true", self.deploy)
        self.assertIn("set ssl:verify-certificate true", self.deploy)
        self.assertIn("--env-password", self.deploy)
        self.assertNotRegex(self.deploy, r"-u \"\$FTP_USER\",")
        self.assertNotRegex(self.deploy, r"echo [^\n]*(\$LFTP_PASSWORD|\$\{\{ *secrets\.)")

    def test_build_uses_the_checked_build_script_and_live_check(self):
        self.assertRegex(self.text, r"run: bash scripts/build_\w+\.sh")
        self.assertIn("scripts/check_edge.py --only hub", self.deploy)


class CoreImageJobTests(unittest.TestCase):
    def test_ci_builds_and_smoke_tests_the_core_image(self):
        ci = (WF / "ci.yml").read_text(encoding="utf-8")
        job = ci.split("\n  core-image:\n", 1)[1]
        self.assertIn("docker build -f deploy/core/Dockerfile", job)
        self.assertIn("bash scripts/smoke_core_image.sh", job)
        self.assertNotIn("docker push", job)

    def test_deploy_core_asks_and_smoke_tests_before_touching_the_pod(self):
        script = (ROOT / "scripts" / "deploy_core.sh").read_text(encoding="utf-8")
        self.assertIn("read -r -p", script)
        self.assertIn("--ff-only", script)
        restart = script.index("docker compose up -d ||")  # a failed `up` must not skip the rollback
        self.assertLess(script.index("smoke_core_image.sh"), restart)
        self.assertLess(restart, script.index("rolling back to the previous image"))
        self.assertIn("lca-core:previous", script)


if __name__ == "__main__":
    unittest.main()
