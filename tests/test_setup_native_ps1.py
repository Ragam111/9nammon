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

    def test_wsl_pkill_cannot_kill_its_own_shell(self):
        # bash -lc "pkill -f 'core_governor.py watch'" would match (and kill) that very bash.
        self.assertIn("pkill -f '[c]ore_governor.py watch' || true", self.text)
        self.assertNotRegex(self.text, r"pkill -f '(?!\[)[^']*'")
        self.assertIn("docker compose --profile ollama ps -q", self.text)

    def test_tasks_survive_battery_and_crash(self):
        self.assertIn("-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries", self.text)
        self.assertEqual(self.text.count("-Settings $settings"), 2)  # core task and quota task
        self.assertIn("while (`$true)", self.text)                  # start-core.ps1 restarts the gateway
        self.assertIn('Start-ScheduledTask -TaskName "LCA Core"', self.text)

    def test_bundle_name_matches_builder(self):
        self.assertIn('(git rev-parse HEAD).Substring(0, 7)', self.text)
        self.assertIn("build_backend_bundle.py --out $zip", self.text)

    def test_old_data_kept_outside_the_repo(self):
        # robocopy /MOVE, because Move-Item cannot move a folder from E: to the profile on C:.
        self.assertIn('robocopy $DataDir (Join-Path $LcaHome ("data.old-"', self.text)
        self.assertIn("/E /MOVE", self.text)
        self.assertNotRegex(self.text, r"(Rename|Move)-Item \$DataDir")

    def test_admin_console_only(self):
        self.assertTrue(self.text.startswith("#Requires -RunAsAdministrator"))
        self.assertIn('$Host.Name -ne "ConsoleHost"', self.text)

    def test_core_task_restart_waits_for_stop_and_checks_start(self):
        stop = self.text.index('Stop-ScheduledTask -TaskName "LCA Core"')
        wait_stop = self.text.index('.State -ne "Running") { break }; Start-Sleep 1 }')
        # The checkout may be CRLF on Windows, so match the line end either way.
        start = re.search(r'Start-ScheduledTask -TaskName "LCA Core"\r?\n', self.text).start()
        not_stopped = self.text.index('throw "the LCA Core task did not stop within 15 s')
        check = self.text.index('throw ("the LCA Core task did not start')
        self.assertLess(stop, wait_stop)
        self.assertLess(wait_stop, not_stopped)
        self.assertLess(not_stopped, start)
        self.assertIn("LastTaskResult, $log)", self.text)
        self.assertLess(start, check)

    def test_port_8421_must_be_free_before_the_task_starts(self):
        # A leftover listener would keep 8421; the setup names it and stops, it never kills it.
        kill = self.text.index("ForEach-Object { Stop-Process -Id $_.ProcessId")
        held = self.text.index("Get-NetTCPConnection -LocalPort 8421 -State Listen")
        refuse = self.text.index('throw "port 8421 is still in use after stopping LCA Core')
        start = re.search(r'Start-ScheduledTask -TaskName "LCA Core"\r?\n', self.text).start()
        self.assertLess(kill, held)
        self.assertLess(held, refuse)
        self.assertLess(refuse, start)
        self.assertNotRegex(self.text, r"Stop-Process[^\n]*OwningProcess")
        # An exclusive bind is refused while 8421 has TIME_WAIT connections: wait them out first.
        time_wait = self.text.index("Get-NetTCPConnection -LocalPort 8421 -State TimeWait")
        self.assertLess(refuse, time_wait)
        self.assertLess(time_wait, start)

    def test_gateway_wait_allows_a_slow_cold_start(self):
        # Seen on the HP: /healthz stalled ~33 s, then answered in 0.1 s.
        self.assertIn("function Get-HealthCode($url, $timeout = 15)", self.text)
        self.assertIn("-UseBasicParsing -TimeoutSec $timeout).StatusCode", self.text)
        self.assertIn("$deadline = (Get-Date).AddMinutes(10)", self.text)
        self.assertIn('$code = Get-HealthCode "http://127.0.0.1:8421/healthz" 60', self.text)
        self.assertIn("Invoke-RestMethod http://127.0.0.1:8421/healthz -TimeoutSec 60", self.text)

    def test_lca_home_that_is_a_file_is_renamed_not_deleted(self):
        guard = self.text.index("-not (Test-Path $LcaHome -PathType Container)")
        mk = self.text.index("New-Item -ItemType Directory -Force $LcaHome")
        self.assertLess(guard, mk)
        self.assertIn("Move-Item $LcaHome $aside", self.text)
        self.assertNotRegex(self.text, r"Remove-Item[^\n]*\$LcaHome")
        self.assertLess(mk, self.text.index("Copy-Item $EnvFile $bak -Force"))

    def test_broken_wsl_stops_with_a_fix_not_a_stack_trace(self):
        # Wsl/CO_E_SERVER_EXEC_FAILURE: probe before the first WSL step, print the restart steps.
        probe = self.text.index("wsl.exe -d $WslDistro -- true")
        self.assertLess(probe, self.text.index('Wsl-Run "pkill'))
        self.assertIn('Write-Host "     Restart-Service WslService -Force"', self.text)
        self.assertIn("# older Windows: Restart-Service LxssManager -Force", self.text)  # each line pastes as-is
        self.assertIn("2 WSL does not start", self.text)  # header lists the exit code
        self.assertIn("exit 2", self.text)
        self.assertNotRegex(self.text, r"wsl(\.exe)?\s+--unregister")

if __name__ == "__main__":
    unittest.main()
