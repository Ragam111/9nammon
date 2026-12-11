"""deploy/windows/setup-native.ps1: the native Windows setup keeps the pod's safety rules."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PS1 = ROOT / "deploy" / "windows" / "setup-native.ps1"


class SetupNativeTests(unittest.TestCase):
    def setUp(self):
        self.raw = PS1.read_bytes()
        self.text = self.raw.decode("ascii")  # Windows PowerShell 5.1 reads a BOM-less file as ANSI

    def test_gateway_loopback_only_no_firewall(self):
        self.assertNotIn("0.0.0.0", self.text)
        self.assertIn("--host 127.0.0.1 --port 8421", self.text)
        self.assertNotRegex(self.text, r"(?i)New-NetFirewallRule|netsh\s+advfirewall")
        self.assertIn('"127.0.0.1:11434"', self.text)

    def test_secrets_never_printed(self):
        # .env values are shown only as lengths; the token goes to cloudflared with output discarded.
        self.assertRegex(self.text, r'len=\{1\}" -f \$_, \$vals\[\$_\]\.Length')
        self.assertIn('cloudflared service install $vals["TUNNEL_TOKEN"] *> $null', self.text)
        for line in self.text.splitlines():
            if re.search(r"Write-Host|Mark ", line):
                self.assertNotRegex(line, r"\$vals\[|TUNNEL_TOKEN\"\]|LCA_BACKUP_PASSPHRASE\b(?!.*Remove)",
                                    line)
        self.assertIn("Remove-Item Env:LCA_BACKUP_PASSPHRASE", self.text)
        self.assertIn("-ne 'TUNNEL_TOKEN'", self.text)  # the gateway process never gets the tunnel token

    def test_missing_secret_stops_with_exit_3(self):
        self.assertIn('@("TUNNEL_TOKEN", "GOOGLE_CLIENT_SECRET", "LCA_ISSUANCE_SECRET")', self.text)
        self.assertIn("exit 3", self.text)

    def test_only_small_models_pulled(self):
        pulls = re.findall(r"ollama pull ([\w.:-]+)", self.text)
        self.assertEqual(pulls, ["qwen2.5-coder:1.5b"])

    def test_wsl_pod_down_keeps_volumes(self):
        self.assertIn("docker compose --profile ollama down", self.text)
        self.assertNotRegex(self.text, r"down\s+(-v|--volumes)")
        self.assertNotIn("--unregister", self.text)


if __name__ == "__main__":
    unittest.main()
