"""scripts/doctor.py with every command, HTTP call and file read faked (no docker, no network)."""

import importlib.util
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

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


MEM = "MemTotal:       5000000 kB\nMemFree:  100 kB\nMemAvailable:   3000000 kB\n"
PS_LINES = "\n".join(json.dumps(r) for r in [
    {"Service": "core", "State": "running", "Health": "healthy"},
    {"Service": "tunnel", "State": "running", "Health": ""},
    {"Service": "ollama", "State": "running", "Health": "healthy"},
])
OLLAMA = ("NAME                 ID      SIZE    MODIFIED\n"
          "qwen2.5-coder:1.5b   abc     986 MB  2 days ago\n"
          "lca-ai:latest        def     990 MB  1 day ago\n")
GW_OK = '200\n{"status": "ok"}\n'
ENV_EXAMPLE = (ROOT / "deploy" / "core" / ".env.example").read_text(encoding="utf-8")
ENV_FULL = "".join(f"{n}=v\n" for n in doc.env_names(ENV_EXAMPLE)).replace(
    "TUNNEL_TOKEN=v", f"TUNNEL_TOKEN={SECRET}")
CRON = ("5 15 * * 3 cd ~/9nammon-git && python3 scripts/quota_rollover.py\n"
        "0 15 * * 3 cd ~/9nammon-git && python3 scripts/model_refresh.py weekly --apply\n")
GOV_CRON = "@reboot cd ~/9nammon-git && python3 scripts/core_governor.py watch --log ~/lca-governor.log\n"
GOV_ALIVE = {"lca/core-governor.lock": "4242\n",
             "/proc/4242/cmdline": "python3\0scripts/core_governor.py\0watch\0--log\0/home/u/lca-governor.log\0"}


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
        self.assertEqual(doc.check_gateway(fake_run({"exec -T core": (0, GW_OK)}))["status"], "ok")

    def test_probe_runs_inside_core(self):
        calls = []
        doc.check_gateway(lambda argv: calls.append(argv) or (0, GW_OK))
        self.assertEqual(len(calls), 1)
        argv = calls[0]
        self.assertEqual(argv[:4], ["docker", "compose", "-f", doc.COMPOSE])
        self.assertEqual(argv[4:9], ["exec", "-T", "core", "python", "-c"])
        self.assertIn(doc.HEALTH_URL, argv[9])
        compile(argv[9], "<probe>", "exec")  # the in-container probe is valid python

    def test_probe_script_maps_answers(self):
        import urllib.error
        import urllib.request

        def run_probe(urlopen):
            out = io.StringIO()
            with mock.patch.object(urllib.request, "urlopen", urlopen), mock.patch("sys.stdout", out):
                try:
                    exec(compile(doc.HEALTH_PROBE, "<probe>", "exec"), {})  # noqa: S102 - our own probe
                except SystemExit as e:
                    return e.code, out.getvalue()
            return 0, out.getvalue()

        resp = mock.MagicMock(status=200)
        resp.read.return_value = b'{"status": "ok"}'
        self.assertEqual(run_probe(lambda url, timeout: resp), (0, '200\n{"status": "ok"}\n'))
        err = urllib.error.HTTPError(doc.HEALTH_URL, 503, "x", {}, io.BytesIO(b'{"status": "fail"}'))
        self.assertEqual(run_probe(mock.Mock(side_effect=err))[1], '503\n{"status": "fail"}\n')
        self.assertEqual(run_probe(mock.Mock(side_effect=ConnectionRefusedError()))[0], 3)

    def test_503_fails(self):
        r = doc.check_gateway(fake_run({"exec -T core": (0, '503\n{"status": "fail"}\n')}))
        self.assertEqual(r["status"], "fail")
        self.assertIn("503", r["detail"])

    def test_nothing_on_port_fails(self):
        r = doc.check_gateway(fake_run({"exec -T core": (3, "")}))
        self.assertEqual(r["status"], "fail")
        self.assertIn("logs --tail 50 core", r["fix"])

    def test_core_not_running_fails(self):
        r = doc.check_gateway(fake_run({"exec -T core": (1, "")}))
        self.assertEqual(r["status"], "fail")
        self.assertIn("core", r["detail"])

    def test_no_docker_skips(self):
        self.assertEqual(doc.check_gateway(fake_run({}))["status"], "skip")
        self.assertEqual(doc.check_gateway(fake_run({}), docker_ok=False)["status"], "skip")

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


def fake_get(table):
    """url -> (status, body); (None, "") (nothing answers) for any url not in the table."""
    def get(url):
        assert url.startswith("http://127.0.0.1:"), url
        return table.get(url, (None, ""))
    return get


TAGS = json.dumps({"models": [{"name": "qwen2.5-coder:1.5b"}, {"name": "lca-ai:latest"}]})
SC_RUNNING = ("SERVICE_NAME: cloudflared\r\n        TYPE               : 10  WIN32_OWN_PROCESS\r\n"
              "        STATE              : 4  RUNNING\r\n")
SC_STOPPED = SC_RUNNING.replace("4  RUNNING", "1  STOPPED")
NATIVE_OK = {doc.HEALTH_URL: (200, '{"status": "ok"}'), doc.OLLAMA_TAGS_URL: (200, TAGS),
             doc.TUNNEL_READY_URL: (200, '{"status": 200, "readyConnections": 4}')}


class NativeGatewayTests(unittest.TestCase):
    def test_ok(self):
        r = doc.check_native_gateway(fake_get(NATIVE_OK))
        self.assertEqual(r["status"], "ok")
        self.assertIn("status=ok", r["detail"])

    def test_nothing_answers_fails_with_task_and_log(self):
        r = doc.check_native_gateway(fake_get({}))
        self.assertEqual(r["status"], "fail")
        self.assertIn('Start-ScheduledTask -TaskName "LCA Core"', r["fix"])
        self.assertIn(r"%USERPROFILE%\lca\core.log", r["fix"])

    def test_draining_warns(self):
        r = doc.check_native_gateway(fake_get({doc.HEALTH_URL: (503, '{"status": "draining", "in_flight": 1}')}))
        self.assertEqual(r["status"], "warn")
        self.assertIn("draining", r["detail"])

    def test_503_fails(self):
        r = doc.check_native_gateway(fake_get({doc.HEALTH_URL: (503, '{"status": "fail"}')}))
        self.assertEqual(r["status"], "fail")
        self.assertIn("503", r["detail"])
        self.assertIn("LCA Core", r["fix"])

    def test_200_without_ok_fails(self):
        self.assertEqual(doc.check_native_gateway(fake_get({doc.HEALTH_URL: (200, "hi")}))["status"], "fail")

    def test_real_get_is_loopback_only(self):
        with self.assertRaises(ValueError):
            doc.real_get("http://example.com/")
        for url in (doc.HEALTH_URL, doc.OLLAMA_TAGS_URL, doc.TUNNEL_READY_URL):
            self.assertTrue(url.startswith("http://127.0.0.1:"), url)


class NativeModelTests(unittest.TestCase):
    def test_ok_with_lca(self):
        r = doc.check_native_models(fake_get(NATIVE_OK))
        self.assertEqual(r["status"], "ok")
        self.assertIn("lca-ai:latest", r["detail"])

    def test_ollama_down_fails(self):
        self.assertEqual(doc.check_native_models(fake_get({}))["status"], "fail")

    def test_bad_answer_fails(self):
        for answer in ((500, "oops"), (200, "not json"), (200, '{"x": 1}')):
            r = doc.check_native_models(fake_get({doc.OLLAMA_TAGS_URL: answer}))
            self.assertEqual(r["status"], "fail", answer)

    def test_missing_default_model_fails(self):
        tags = json.dumps({"models": [{"name": "qwen2.5-coder:0.5b"}]})
        r = doc.check_native_models(fake_get({doc.OLLAMA_TAGS_URL: (200, tags)}))
        self.assertEqual(r["status"], "fail")
        self.assertEqual(r["fix"], "ollama pull qwen2.5-coder:1.5b")

    def test_big_model_fails(self):
        for big in ("qwen2.5-coder:7b", "llama3:70b-instruct"):
            tags = json.dumps({"models": [{"name": "qwen2.5-coder:1.5b"}, {"name": big}]})
            r = doc.check_native_models(fake_get({doc.OLLAMA_TAGS_URL: (200, tags)}))
            self.assertEqual(r["status"], "fail")
            self.assertEqual(r["fix"], f"ollama rm {big}")

    def test_dated_fine_tune_is_not_big(self):
        tags = json.dumps({"models": [{"name": "qwen2.5-coder:1.5b"}, {"name": "lca-tech:20261210-0000007b"}]})
        self.assertEqual(doc.check_native_models(fake_get({doc.OLLAMA_TAGS_URL: (200, tags)}))["status"], "ok")


class NativeTunnelTests(unittest.TestCase):
    def test_skip_off_windows(self):
        r = doc.check_native_tunnel(fake_run({"sc query": (0, SC_RUNNING)}), fake_get(NATIVE_OK), "linux")
        self.assertEqual(r["status"], "skip")

    def test_running_and_ready_ok(self):
        calls = []
        base = fake_run({"sc query": (0, SC_RUNNING)})
        r = doc.check_native_tunnel(lambda argv: calls.append(argv) or base(argv), fake_get(NATIVE_OK), "win32")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(calls, [["sc", "query", "cloudflared"]])

    def test_stopped_or_missing_fails(self):
        r = doc.check_native_tunnel(fake_run({"sc query": (0, SC_STOPPED)}), fake_get(NATIVE_OK), "win32")
        self.assertEqual(r["status"], "fail")
        self.assertIn("STOPPED", r["detail"])
        self.assertIn("Start-Service cloudflared", r["fix"])
        r = doc.check_native_tunnel(fake_run({"sc query": (1060, "FAILED 1060")}), fake_get(NATIVE_OK), "win32")
        self.assertEqual(r["status"], "fail")

    def test_ready_not_200_fails_and_no_metrics_warns(self):
        run = fake_run({"sc query": (0, SC_RUNNING)})
        r = doc.check_native_tunnel(run, fake_get({doc.TUNNEL_READY_URL: (503, "{}")}), "win32")
        self.assertEqual(r["status"], "fail")
        self.assertEqual(doc.check_native_tunnel(run, fake_get({}), "win32")["status"], "warn")

    def test_no_sc_skips(self):
        self.assertEqual(doc.check_native_tunnel(fake_run({}), fake_get(NATIVE_OK), "win32")["status"], "skip")


class TrainedModelTests(unittest.TestCase):
    def test_absent_valid_invalid(self):
        self.assertEqual(doc.check_trained_model(fake_read({}), Path("d"))["status"], "ok")
        good = json.dumps({"v": 1, "tag": "lca-ai:latest", "base": "qwen2.5-coder:1.5b", "sha256": SHA})
        r = doc.check_trained_model(fake_read({"data/models.json": good}), Path("d"))
        self.assertEqual(r["status"], "ok")
        self.assertIn("lca-ai:latest", r["detail"])
        bad = good.replace("qwen2.5-coder:1.5b", "qwen2.5-coder:7b")
        self.assertEqual(doc.check_trained_model(fake_read({"data/models.json": bad}), Path("d"))["status"], "warn")

    def test_suite_only_file_and_dated_suite_tags(self):
        suite = json.dumps({"v": 1, "suite": {"lca-exec": {"tag": "lca-exec:latest", "base": "qwen2.5-coder:0.5b",
                                                           "sha256": SHA}}})
        r = doc.check_trained_model(fake_read({"data/models.json": suite}), Path("d"))
        self.assertEqual((r["status"], r["detail"]), ("ok", "lca-exec:latest on qwen2.5-coder:0.5b"))
        # a dated tag whose sha8 ends in "7b" is a released fine-tune, not a 7B model
        listing = "NAME ID SIZE MODIFIED\nqwen2.5-coder:1.5b x 1GB now\nlca-tech:20261210-0000007b x 1GB now\n"
        r = doc.check_models(lambda cmd: (0, listing))
        self.assertEqual(r["status"], "ok", r["detail"])
        self.assertIn("lca-tech:20261210-0000007b", r["detail"])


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


class GovernorTests(unittest.TestCase):
    def test_scheduled_and_running_ok(self):
        r = doc.check_governor(fake_run({"crontab": (0, CRON + GOV_CRON)}), fake_read(GOV_ALIVE))
        self.assertEqual(r["status"], "ok")
        self.assertIn("4242", r["detail"])

    def test_neither_scheduled_nor_running_warns_with_crontab_line(self):
        for code, out in ((0, CRON), (1, "")):
            r = doc.check_governor(fake_run({"crontab": (code, out)}), fake_read({}))
            self.assertEqual(r["status"], "warn")
            self.assertIn("crontab -e   and add: " + GOV_CRON.strip(), r["fix"])

    def test_running_without_cron_is_ok(self):  # e.g. started by the Windows scheduled task
        r = doc.check_governor(fake_run({"crontab": (0, CRON)}), fake_read(GOV_ALIVE))
        self.assertEqual(r["status"], "ok")

    def test_scheduled_but_not_running_warns(self):
        r = doc.check_governor(fake_run({"crontab": (0, CRON + GOV_CRON)}), fake_read({}))
        self.assertEqual(r["status"], "warn")
        self.assertIn("service cron start", r["fix"])

    def test_commented_line_and_stale_pid_count_as_missing(self):
        stale = {"lca/core-governor.lock": "4242\n", "/proc/4242/cmdline": "bash\0-l\0"}
        r = doc.check_governor(fake_run({"crontab": (0, "#" + GOV_CRON)}), fake_read(stale))
        self.assertEqual(r["status"], "warn")
        self.assertIn("not scheduled", r["detail"])
        self.assertIsNone(doc.governor_pid(fake_read({"lca/core-governor.lock": "junk"})))

    def test_skip_without_crontab(self):
        self.assertEqual(doc.check_governor(fake_run({}), fake_read({}))["status"], "skip")
        self.assertEqual(doc.check_governor(fake_run({}), fake_read(GOV_ALIVE))["status"], "ok")

    def test_lock_path_matches_the_governor(self):
        spec = importlib.util.spec_from_file_location("core_governor_for_doctor", ROOT / "scripts" / "core_governor.py")
        gov = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = gov
        spec.loader.exec_module(gov)
        for env in ({"XDG_STATE_HOME": "/x/state"}, {}):
            base = {k: v for k, v in os.environ.items() if k != "XDG_STATE_HOME"}
            with mock.patch.dict(os.environ, {**base, **env}, clear=True):
                self.assertEqual(doc.governor_lock_path(), gov.default_lock_path())
        self.assertEqual(doc.governor_lock_path({"XDG_STATE_HOME": "/s"}),
                         os.path.join("/s", "lca", "core-governor.lock"))  # \ separators on Windows

    def test_doctor_reads_only(self):
        # the check is given only run (crontab -l) and read: it never takes the lock or writes
        calls = []
        base = fake_run({"crontab": (0, CRON)})
        doc.check_governor(lambda argv: calls.append(argv) or base(argv), fake_read({}))
        self.assertEqual(calls, [["crontab", "-l"]])


class MainTests(unittest.TestCase):
    TABLE = {"rev-parse": (0, "main\n"), "rev-list": (0, "0\n"), "docker info": (0, "27"),
             " ps ": (0, PS_LINES), "ollama list": (0, OLLAMA), "crontab": (0, CRON + GOV_CRON),
             "exec -T core": (0, GW_OK)}

    def files(self, **extra):
        return fake_read({"/proc/meminfo": MEM, ".env.example": ENV_EXAMPLE, "core/.env": ENV_FULL,
                          **GOV_ALIVE, **extra})

    def test_all_ok_json(self):
        out = io.StringIO()
        code = doc.main(["--json"], run=fake_run(self.TABLE), read=self.files(),
                        out=out, platform="linux")
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["checks"]), 10)
        self.assertEqual({c["status"] for c in data["checks"]}, {"ok"})
        self.assertNotIn(SECRET, out.getvalue())

    def test_failure_exit_1_and_text(self):
        out = io.StringIO()
        code = doc.main([], run=fake_run({**self.TABLE, "docker info": (1, "")}),
                        read=self.files(), out=out, platform="linux")
        self.assertEqual(code, 1)
        text = out.getvalue()
        self.assertIn("[FAIL] docker", text)
        self.assertIn("fix: start Docker Desktop", text)
        self.assertIn("[SKIP] pod containers", text)

    def test_nothing_installed_only_skips(self):
        # no Docker: the native checks run; here the native core answers
        out = io.StringIO()
        code = doc.main(["--json"], run=fake_run({}), read=self.files(),
                        out=out, platform="linux", get=fake_get(NATIVE_OK))
        data = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(data["counts"]["fail"], 0)

    def test_no_docker_runs_native_checks(self):
        out = io.StringIO()
        code = doc.main(["--json"], run=fake_run({"sc query": (0, SC_RUNNING)}), read=self.files(),
                        out=out, platform="win32", get=fake_get(NATIVE_OK))
        data = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        rows = {c["check"]: c["status"] for c in data["checks"]}
        self.assertEqual(len(data["checks"]), 10)
        self.assertEqual(rows["docker"], "skip")
        self.assertEqual(rows["tunnel (cloudflared)"], "ok")
        self.assertEqual(rows["gateway /healthz"], "ok")
        self.assertEqual(rows["ollama models"], "ok")
        self.assertNotIn("pod containers", rows)

    def test_no_docker_and_nothing_answers_fails(self):
        out = io.StringIO()
        code = doc.main([], run=fake_run({}), read=self.files(), out=out, platform="linux",
                        get=fake_get({}))
        self.assertEqual(code, 1)
        self.assertIn('fix: Start-ScheduledTask -TaskName "LCA Core"', out.getvalue())

    def test_docker_present_never_calls_get(self):
        def get(url):
            raise AssertionError("native probe with Docker present")
        out = io.StringIO()
        code = doc.main(["--json"], run=fake_run(self.TABLE), read=self.files(),
                        out=out, platform="win32", get=get)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
