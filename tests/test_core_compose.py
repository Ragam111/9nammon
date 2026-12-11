"""Guard the Layer 2 pod (deploy/core) against changes that would expose it.

The gateway must only ever listen on the pod's own 127.0.0.1; the Cloudflare tunnel is
the only way in. These checks read the files as text so they need no Docker or PyYAML.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

CORE = Path(__file__).resolve().parent.parent / "deploy" / "core"


def services(text: str) -> dict[str, str]:
    """Split compose.yml's `services:` block into {name: body}."""
    block = text.split("\nservices:\n", 1)[1].split("\nvolumes:\n", 1)[0]
    parts = re.split(r"^  ([a-z][\w-]*):\n", block, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


class CoreComposeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compose = (CORE / "compose.yml").read_text(encoding="utf-8")
        cls.dockerfile = (CORE / "Dockerfile").read_text(encoding="utf-8")
        cls.services = services(cls.compose)

    def test_expected_services(self):
        self.assertEqual(set(self.services), {"core", "tunnel", "ollama"})

    def test_nothing_is_published(self):
        code = "\n".join(line.split("#", 1)[0] for line in self.compose.splitlines())
        self.assertNotRegex(code, r"^\s*(ports|expose):", "the pod must publish no port")
        self.assertNotIn("0.0.0.0", code)
        self.assertNotRegex(code, r"network_mode:\s*[\"']?host")

    def test_sidecars_share_the_core_namespace(self):
        for name in ("tunnel", "ollama"):
            self.assertRegex(self.services[name], r"network_mode:\s*service:core", name)

    def test_gateway_binds_loopback(self):
        cmd = re.search(r"^CMD (.+)$", self.dockerfile, re.M).group(1)
        self.assertIn('"--host", "127.0.0.1"', cmd)
        self.assertNotIn("0.0.0.0", self.dockerfile)
        self.assertRegex(self.services["ollama"], r"OLLAMA_HOST:\s*127\.0\.0\.1:11434")
        self.assertIn('"--metrics", "127.0.0.1:', self.services["tunnel"])

    def test_hardening(self):
        self.assertIn("no-new-privileges:true", self.compose)
        self.assertRegex(self.compose, r"cap_drop:\s*\[ALL\]")
        for name in ("core", "tunnel"):
            self.assertIn("read_only: true", self.services[name], name)
            self.assertIn("<<: *hardening", self.services[name], name)
        self.assertRegex(self.dockerfile, r"(?m)^USER (?!root)\w+", "gateway must not run as root")
        user = re.search(r'user:\s*"([^"]+)"', self.services["core"]).group(1)
        self.assertNotRegex(user, r"^(0|root)\b|:-0\}", "compose must not run the gateway as root")

    def test_memory_fits_an_8gb_host(self):
        def gib(v):
            n, unit = float(v[:-1]), v[-1].lower()
            return n / 1024 if unit == "m" else n
        limits = [re.search(r"mem_limit:\s*(?:\$\{OLLAMA_MEM_LIMIT:-)?(\d+[mg])", self.services[s]).group(1)
                  for s in ("core", "tunnel", "ollama")]
        self.assertLessEqual(sum(gib(v) for v in limits), 4.0, f"pod defaults {limits} exceed the 8 GB budget")
        wsl = (CORE / "wslconfig.example").read_text(encoding="utf-8")
        self.assertIn("memory=5GB", wsl)

    def test_self_healing_hooks(self):
        self.assertIn("/healthz", self.services["core"], "the healthcheck must test more than /access")
        self.assertNotIn("8421/access", self.compose)
        self.assertRegex(self.compose, r"max-size:\s*\"?\d+m")
        self.assertIn("LCA_TUNNEL_METRICS: 127.0.0.1:20241", self.services["core"])
        watchdog = (CORE.parent.parent / "scripts" / "watchdog_core.sh").read_text(encoding="utf-8")
        self.assertIn("--force-recreate", watchdog)
        self.assertNotRegex(watchdog, r"\b(pull|build|down|rm -rf|volume)\b", "the watchdog only restarts")

    def test_graceful_stop_and_keep_alive_passthrough(self):
        core = self.services["core"]
        grace = re.search(r"^    stop_grace_period:\s*(\d+)s\s*$", core, re.M)
        self.assertIsNotNone(grace, "core needs stop_grace_period so SIGTERM can drain chats")
        # the gateway's drain (default and clamp) must end before Docker's SIGKILL
        gw = (CORE.parent / "gateway" / "app_server.example.py").read_text(encoding="utf-8")
        drain_max = float(re.search(r"^DRAIN_ON_STOP_MAX_S = ([\d.]+)", gw, re.M).group(1))
        drain = float(re.search(r"^DRAIN_ON_STOP_S = ([\d.]+)", gw, re.M).group(1))
        self.assertLess(drain, drain_max + 0.001)
        self.assertLess(drain_max, int(grace.group(1)))
        self.assertRegex(core, r"(?m)^      LCA_OLLAMA_KEEP_ALIVE: \$\{LCA_OLLAMA_KEEP_ALIVE:-\}$")
        self.assertNotIn("stop_grace_period", self.services["ollama"])
        # compose stops the tunnel first: cloudflared drains remote streams before Docker's SIGKILL
        tunnel = self.services["tunnel"]
        self.assertRegex(tunnel, r"(?m)^    stop_grace_period:\s*40s\s*$")
        cmd = re.search(r"^    command:\s*(\[.*\])\s*$", tunnel, re.M).group(1)
        self.assertIn('"--grace-period", "30s"', cmd)
        self.assertLess(cmd.index('"--grace-period"'), cmd.index('"run"'), "a tunnel-level flag")
        stop_s = int(re.search(r"(?m)^    stop_grace_period:\s*(\d+)s\s*$", tunnel).group(1))
        grace_s = int(re.search(r'"--grace-period", "(\d+)s"', cmd).group(1))
        self.assertLess(grace_s, stop_s, "cloudflared must finish draining before Docker's SIGKILL")
        self.assertRegex(self.dockerfile, r'(?m)^CMD \["python", "app_server.py"',
                         "exec-form CMD: python is PID 1 and gets SIGTERM")
        example = (CORE / ".env.example").read_text(encoding="utf-8")
        self.assertIn("# LCA_OLLAMA_KEEP_ALIVE=2h", example)

    def test_images_are_pinned(self):
        for image in re.findall(r"image:\s*(\S+)", self.compose):
            if image == "lca-core:local":
                continue
            self.assertRegex(image, r":\d[\w.]*$", f"pin {image} to a version")

    def test_no_secrets_committed(self):
        self.assertRegex(self.compose, r"TUNNEL_TOKEN:\s*\$\{TUNNEL_TOKEN:\?")
        example = (CORE / ".env.example").read_text(encoding="utf-8")
        for line in example.splitlines():
            if line.startswith(("TUNNEL_TOKEN=", "LCA_ISSUANCE_SECRET=")):
                self.assertEqual(line.split("=", 1)[1], "", line)

    def test_build_context_excludes_data_and_secrets(self):
        ignore = (CORE / "Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()
        self.assertEqual(ignore[1], "*", "the ignore file must start by excluding everything")
        for pattern in ("**/.env", "**/org.json"):
            self.assertIn(pattern, ignore)


if __name__ == "__main__":
    unittest.main()
