"""scripts/doctor.py with every command, HTTP call and file read faked (no docker, no network)."""

import importlib.util
import io
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("doctor", ROOT / "scripts" / "doctor.py")
doc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(doc)

SHA = "a" * 64
SECRET = "s3cr3t-" + "x" * 30


def fake_run(table):
    """argv -> (code, out) by the first table key that is a substring of the joined argv."""
    def run(argv):
        joined = " ".join(str(a) for a in argv)
        for key, val in table.items():
            if key in joined:
                return val
        return 127, ""
    return run


def fake_read(files):
    def read(path):
        p = str(path).replace("\\", "/")
        for key, val in files.items():
            if p.endswith(key):
                return val
        return None
    return read


def http_ok(url):
    assert url.startswith("http://127.0.0.1:"), url
    return 200, '{"status": "ok"}'


def http_down(url):
    raise OSError("connection refused")


MEM = "MemTotal:       5000000 kB\nMemFree:  100 kB\nMemAvailable:   3000000 kB\n"
PS_LINES = "\n".join(json.dumps(r) for r in [
    {"Service": "core", "State": "running", "Health": "healthy"},
    {"Service": "tunnel", "State": "running", "Health": ""},
    {"Service": "ollama", "State": "running", "Health": "healthy"},
])
OLLAMA = ("NAME                 ID      SIZE    MODIFIED\n"
          "qwen2.5-coder:1.5b   abc     986 MB  2 days ago\n"
          "lca-ai:latest        def     990 MB  1 day ago\n")
ENV_EXAMPLE = (ROOT / "deploy" / "core" / ".env.example").read_text(encoding="utf-8")
ENV_FULL = "".join(f"{n}=v\n" for n in doc.env_names(ENV_EXAMPLE)).replace(
    "TUNNEL_TOKEN=v", f"TUNNEL_TOKEN={SECRET}")
CRON = ("5 15 * * 3 cd ~/9nammon-git && python3 scripts/quota_rollover.py\n"
        "0 15 * * 3 cd ~/9nammon-git && python3 scripts/model_refresh.py weekly --apply\n")


class GitTests(unittest.TestCase):
    def test_up_to_date(self):
        r = doc.check_git(fake_run({"rev-parse": (0, "main\n"), "rev-list": (0, "0\n")}))
        self.assertEqual(r["status"], "ok")

    def test_behind_suggests_update(self):
        r = doc.check_git(fake_run({"rev-parse": (0, "main\n"), "rev-list": (0, "3\n")}))
        self.assertEqual(r["status"], "warn")
        self.assertIn("3 commit", r["detail"])
        self.assertEqual(r["fix"], "python scripts/update_checkout.py --apply")

    def test_no_fetch_without_flag(self):
        calls = []
        base = fake_run({"rev-parse": (0, "main\n"), "rev-list": (0, "0\n"), "fetch": (0, "")})

        def run(argv):
            calls.append(argv)
            return base(argv)
        doc.check_git(run)
        self.assertFalse(any("fetch" in a for a in calls))
        doc.check_git(run, fetch=True)
        self.assertTrue(any("fetch" in a for a in calls))

    def test_not_a_checkout_skips(self):
        self.assertEqual(doc.check_git(fake_run({"rev-parse": (128, "")}))["status"], "skip")
        self.assertEqual(doc.check_git(fake_run({}))["status"], "skip")

    def test_unknown_origin_warns(self):
        r = doc.check_git(fake_run({"rev-parse": (0, "main\n"), "rev-list": (128, "")}))
        self.assertEqual(r["status"], "warn")


class MemoryTests(unittest.TestCase):
    def test_ok(self):
        r = doc.check_memory(fake_run({}), fake_read({"/proc/meminfo": MEM, "/proc/version": "Linux"}), "linux")
        self.assertEqual(r["status"], "ok")

    def test_low_free_warns(self):
        mem = "MemTotal: 5000000 kB\nMemAvailable: 500000 kB\n"
        r = doc.check_memory(fake_run({}), fake_read({"/proc/meminfo": mem}), "linux")
        self.assertEqual(r["status"], "warn")

    def test_wsl_over_cap_warns(self):
        mem = "MemTotal: 8000000 kB\nMemAvailable: 6000000 kB\n"
        read = fake_read({"/proc/meminfo": mem, "/proc/version": "Linux 5.15 microsoft-standard-WSL2"})
        r = doc.check_memory(fake_run({}), read, "linux")
        self.assertEqual(r["status"], "warn")
        self.assertIn(".wslconfig", r["fix"])

    def test_windows_wmic(self):
        out = "\r\nFreePhysicalMemory=2000000\r\nTotalVisibleMemorySize=8000000\r\n"
        r = doc.check_memory(fake_run({"wmic": (0, out)}), fake_read({}), "win32")
        self.assertEqual(r["status"], "ok")
        self.assertIn("Windows", r["detail"])

    def test_windows_without_wmic_skips(self):
        self.assertEqual(doc.check_memory(fake_run({}), fake_read({}), "win32")["status"], "skip")


class DockerPodTests(unittest.TestCase):
    def test_docker_states(self):
        self.assertEqual(doc.check_docker(fake_run({"docker info": (0, "27\n")}))["status"], "ok")
        self.assertEqual(doc.check_docker(fake_run({"docker info": (1, "")}))["status"], "fail")
        self.assertEqual(doc.check_docker(fake_run({}))["status"], "skip")

    def test_pod_json_lines_ok(self):
        self.assertEqual(doc.check_pod(fake_run({" ps ": (0, PS_LINES)}))["status"], "ok")

    def test_pod_json_array_ok(self):
        arr = json.dumps([json.loads(x) for x in PS_LINES.splitlines()])
        self.assertEqual(doc.check_pod(fake_run({" ps ": (0, arr)}))["status"], "ok")

    def test_pod_unhealthy_fails(self):
        out = PS_LINES.replace('"healthy"', '"unhealthy"', 1)
        r = doc.check_pod(fake_run({" ps ": (0, out)}))
        self.assertEqual(r["status"], "fail")
        self.assertIn("deploy_core.sh", r["fix"])

    def test_pod_down_fails(self):
        self.assertEqual(doc.check_pod(fake_run({" ps ": (0, "")}))["status"], "fail")
        self.assertEqual(doc.check_pod(fake_run({" ps ": (1, "")}))["status"], "fail")

    def test_pod_starting_or_no_ollama_warns(self):
        starting = PS_LINES.replace('"healthy"', '"starting"', 1)
        self.assertEqual(doc.check_pod(fake_run({" ps ": (0, starting)}))["status"], "warn")
        no_ollama = "\n".join(PS_LINES.splitlines()[:2])
        self.assertEqual(doc.check_pod(fake_run({" ps ": (0, no_ollama)}))["status"], "warn")

    def test_pod_skips_without_docker(self):
        self.assertEqual(doc.check_pod(fake_run({}), docker_ok=False)["status"], "skip")


class GatewayTests(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(doc.check_gateway(http_ok)["status"], "ok")

    def test_503_fails(self):
        r = doc.check_gateway(lambda url: (503, '{"status": "fail"}'))
        self.assertEqual(r["status"], "fail")
        self.assertIn("503", r["detail"])

    def test_down(self):
        self.assertEqual(doc.check_gateway(http_down)["status"], "fail")
        self.assertEqual(doc.check_gateway(http_down, docker_ok=False)["status"], "skip")

    def test_loopback_only(self):
        self.assertTrue(doc.HEALTH_URL.startswith("http://127.0.0.1:8421/"))
        self.assertNotIn("0.0.0.0", (ROOT / "scripts" / "doctor.py").read_text(encoding="utf-8"))


class ModelTests(unittest.TestCase):
    def test_ok_with_lca(self):
        r = doc.check_models(fake_run({"ollama list": (0, OLLAMA)}))
        self.assertEqual(r["status"], "ok")
        self.assertIn("lca-ai:latest", r["detail"])

    def test_big_model_warns(self):
        r = doc.check_models(fake_run({"ollama list": (0, OLLAMA + "qwen2.5-coder:7b  x  4.7 GB  now\n")}))
        self.assertEqual(r["status"], "warn")
        self.assertIn("ollama rm qwen2.5-coder:7b", r["fix"])
        r = doc.check_models(fake_run({"ollama list": (0, OLLAMA + "llama3:70b-instruct  x  40 GB  now\n")}))
        self.assertEqual(r["status"], "warn")

    def test_no_stock_warns(self):
        r = doc.check_models(fake_run({"ollama list": (0, "NAME ID SIZE MODIFIED\n")}))
        self.assertEqual(r["status"], "warn")
        self.assertIn("qwen2.5-coder:1.5b", r["fix"])

    def test_skip(self):
        self.assertEqual(doc.check_models(fake_run({"ollama list": (1, "")}))["status"], "skip")
        self.assertEqual(doc.check_models(fake_run({}), docker_ok=False)["status"], "skip")


class TrainedModelTests(unittest.TestCase):
    def test_absent_valid_invalid(self):
        self.assertEqual(doc.check_trained_model(fake_read({}), Path("d"))["status"], "ok")
        good = json.dumps({"v": 1, "tag": "lca-ai:latest", "base": "qwen2.5-coder:1.5b", "sha256": SHA})
        r = doc.check_trained_model(fake_read({"data/models.json": good}), Path("d"))
        self.assertEqual(r["status"], "ok")
        self.assertIn("lca-ai:latest", r["detail"])
        bad = good.replace("qwen2.5-coder:1.5b", "qwen2.5-coder:7b")
        self.assertEqual(doc.check_trained_model(fake_read({"data/models.json": bad}), Path("d"))["status"], "warn")


class EnvTests(unittest.TestCase):
    def read(self, env):
        files = {".env.example": ENV_EXAMPLE}
        if env is not None:
            files["core/.env"] = env
        return fake_read(files)

    def test_full_ok_and_no_value_printed(self):
        r = doc.check_env(self.read(ENV_FULL))
        self.assertEqual(r["status"], "ok")
        self.assertNotIn(SECRET, json.dumps(r))

    def test_missing_file_fails(self):
        self.assertEqual(doc.check_env(self.read(None))["status"], "fail")

    def test_empty_token_fails(self):
        r = doc.check_env(self.read(ENV_FULL.replace(f"TUNNEL_TOKEN={SECRET}", "TUNNEL_TOKEN=")))
        self.assertEqual(r["status"], "fail")
        self.assertIn("TUNNEL_TOKEN", r["detail"])

    def test_missing_names_warn_names_only(self):
        r = doc.check_env(self.read(f"TUNNEL_TOKEN={SECRET}\r\nGOOGLE_CLIENT_ID=abc\r\n"))
        self.assertEqual(r["status"], "warn")
        self.assertIn("LCA_UID", r["detail"])
        self.assertNotIn(SECRET, json.dumps(r))
        self.assertNotIn("abc", r["detail"])


class CronTests(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(doc.check_cron(fake_run({"crontab": (0, CRON)}), fake_read({}))["status"], "ok")

    def test_missing_gives_line_from_docstring(self):
        read = doc.real_read
        r = doc.check_cron(fake_run({"crontab": (1, "")}), read)
        self.assertEqual(r["status"], "warn")
        self.assertIn("scripts/quota_rollover.py >> ~/lca-quota.log", r["fix"])
        self.assertIn("scripts/model_refresh.py weekly", r["fix"])

    def test_commented_line_counts_as_missing(self):
        r = doc.check_cron(fake_run({"crontab": (0, "#" + CRON.splitlines()[0] + "\n" + CRON.splitlines()[1])}),
                           fake_read({}))
        self.assertEqual(r["status"], "warn")
        self.assertIn("quota_rollover.py", r["detail"])
        self.assertNotIn("model_refresh.py", r["detail"])

    def test_skip(self):
        self.assertEqual(doc.check_cron(fake_run({}), fake_read({}))["status"], "skip")


class MainTests(unittest.TestCase):
    TABLE = {"rev-parse": (0, "main\n"), "rev-list": (0, "0\n"), "docker info": (0, "27"),
             " ps ": (0, PS_LINES), "ollama list": (0, OLLAMA), "crontab": (0, CRON)}

    def files(self, **extra):
        return fake_read({"/proc/meminfo": MEM, ".env.example": ENV_EXAMPLE, "core/.env": ENV_FULL, **extra})

    def test_all_ok_json(self):
        out = io.StringIO()
        code = doc.main(["--json"], run=fake_run(self.TABLE), http_get=http_ok, read=self.files(),
                        out=out, platform="linux")
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["checks"]), 9)
        self.assertEqual({c["status"] for c in data["checks"]}, {"ok"})
        self.assertNotIn(SECRET, out.getvalue())

    def test_failure_exit_1_and_text(self):
        out = io.StringIO()
        code = doc.main([], run=fake_run({**self.TABLE, "docker info": (1, "")}), http_get=http_down,
                        read=self.files(), out=out, platform="linux")
        self.assertEqual(code, 1)
        text = out.getvalue()
        self.assertIn("[FAIL] docker", text)
        self.assertIn("fix: start Docker Desktop", text)
        self.assertIn("[SKIP] pod containers", text)

    def test_nothing_installed_only_skips(self):
        out = io.StringIO()
        code = doc.main(["--json"], run=fake_run({}), http_get=http_down, read=self.files(),
                        out=out, platform="linux")
        data = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(data["counts"]["fail"], 0)


if __name__ == "__main__":
    unittest.main()
