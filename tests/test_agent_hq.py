"""Agent HQ (tools/agent-dashboard): department workers, supervisor, LAN sender, receiver template."""

from __future__ import annotations

import hashlib
import hmac
import http.client
import importlib.util
import json
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
DASH = ROOT / "tools" / "agent-dashboard"
if str(DASH) not in sys.path:
    sys.path.append(str(DASH))


def _load(name, alias=None):
    spec = importlib.util.spec_from_file_location(alias or name, DASH / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias or name] = mod
    spec.loader.exec_module(mod)
    return mod


roster = _load("hq_roster")
worker = _load("hq_worker")
hq = _load("hq")
lan = _load("lan_send")
srv = _load("server", "agent_hq_dashboard_server")

THREE_SHA256 = "3e690ac7d180b0aadf0891bea39eec643e29e2d3e75c99b18689518665f69ba6"  # three@0.160.0 build


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class RosterTests(unittest.TestCase):
    def test_fourteen_agents_in_four_departments(self):
        self.assertEqual(len(roster.AGENTS), 14)
        self.assertEqual(len({a["id"] for a in roster.AGENTS}), 14)
        sizes = {d: len(roster.agents_of(d)) for d in roster.DEPARTMENTS}
        self.assertEqual(sizes, {"infra": 3, "dev": 3, "ops": 3, "dcu": 5})
        dcu_roles = sorted(a["role"] for a in roster.agents_of("dcu"))
        self.assertEqual(dcu_roles.count("Architect Engineer"), 2)
        self.assertEqual(dcu_roles.count("Senior Software Engineer"), 3)

    def test_only_small_models(self):
        self.assertEqual(set(roster.ALLOWED_MODELS), {"qwen2.5-coder:1.5b", "qwen2.5-coder:0.5b"})


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.hq = hq.HQ(self.base)
        patcher = mock.patch.object(worker, "WORK_S", 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_worker(self, dept, ticks=6):
        w = worker.Worker(dept, self.base)
        with mock.patch.object(worker.time, "sleep"):
            w.run(max_ticks=ticks)
        return json.loads((self.base / dept / "status.json").read_text())

    def test_each_department_has_its_own_database(self):
        for dept in roster.DEPARTMENTS:
            self.hq.dispatch(dept, "env_template")
            self.run_worker(dept)
        dbs = sorted(p.relative_to(self.base).as_posix() for p in self.base.rglob("*.db"))
        self.assertEqual(dbs, [f"{d}/{d}.db" for d in sorted(roster.DEPARTMENTS)])

    def test_env_template_has_names_only(self):
        self.hq.dispatch("infra", "env_template")
        status = self.run_worker("infra")
        self.assertEqual(status["counts"]["done"], 1)
        text = (self.base / "templates" / "infra" / "infra.env.template").read_text(encoding="utf-8")
        assignments = [line for line in text.splitlines() if line and not line.startswith("#")]
        self.assertTrue(assignments)
        for line in assignments:
            self.assertRegex(line, r"^[A-Z][A-Z0-9_]*=$")
        self.assertIn("LCA_LAN_HMAC_KEY=", assignments)

    def test_json_config_and_receiver_and_report(self):
        self.hq.dispatch("dcu", "json_config")
        self.hq.dispatch("dcu", "receiver_ps1")
        self.hq.dispatch("dcu", "status_report")
        status = self.run_worker("dcu", ticks=8)
        self.assertEqual(status["counts"]["done"], 3)
        cfg = json.loads((self.base / "templates" / "dcu" / "dcu.config.json").read_text())
        self.assertEqual(cfg["lan"]["hmac_key_env"], "LCA_LAN_HMAC_KEY")
        self.assertEqual(len(cfg["agents"]), 5)
        self.assertEqual((self.base / "templates" / "dcu" / "receiver.ps1").read_text(encoding="utf-8"),
                         (ROOT / "deploy" / "lan" / "receiver.ps1").read_text(encoding="utf-8"))
        self.assertTrue(list((self.base / "templates" / "dcu").glob("status-*.md")))
        # work is shared between the agents
        agents = {r["agent"] for r in status["recent"]}
        self.assertEqual(len(agents), 3)

    def test_lan_payload_is_status_data(self):
        self.hq.dispatch("dcu", "lan_payload")
        self.run_worker("dcu")
        payload = self.hq.outbox()
        self.assertEqual((payload["v"], payload["kind"]), (1, "status"))
        self.assertEqual(set(payload["departments"]), set(roster.DEPARTMENTS))
        self.assertIn("system", payload)

    def test_bad_inbox_files_are_dropped_not_run(self):
        inbox = self.base / "dev" / "inbox"
        inbox.mkdir(parents=True)
        (inbox / "a.json").write_text("not json")
        (inbox / "b.json").write_text(json.dumps({"id": "x1", "kind": "rm -rf /"}))
        (inbox / "c.json").write_text(json.dumps({"id": "x2", "kind": "lan_payload"}))  # dcu only
        status = self.run_worker("dev")
        self.assertEqual(sum(status["counts"].values()), 0)
        self.assertEqual(list(inbox.iterdir()), [])

    def test_pause_holds_tasks(self):
        self.assertTrue(self.hq.toggle("ops"))
        self.hq.dispatch("ops", "status_report")
        status = self.run_worker("ops")
        self.assertTrue(status["paused"])
        self.assertEqual(status["counts"]["queued"], 1)
        self.assertEqual({a["state"] for a in status["agents"]}, {"paused"})
        self.assertFalse(self.hq.toggle("ops"))
        self.assertEqual(self.run_worker("ops")["counts"]["done"], 1)

    def test_dispatch_rules(self):
        with self.assertRaises(KeyError):
            self.hq.dispatch("hr", "env_template")
        with self.assertRaises(KeyError):
            self.hq.dispatch("dev", "shell")
        with self.assertRaises(PermissionError):
            self.hq.dispatch("dev", "lan_payload")

    def test_template_names_cannot_escape(self):
        (self.base / "templates" / "dev").mkdir(parents=True)
        for name in ("../dev/dev.db", "..", "/etc/passwd", ".hidden", ""):
            with self.assertRaises(KeyError):
                self.hq.template("dev", name)

    def test_model_note_is_loopback_and_small_models_only(self):
        with mock.patch.dict("os.environ", {"HQ_OLLAMA_URL": "http://192.168.1.5:11434"}):
            self.assertIn("loopback", worker.llm_note(self.base, "x"))
        with mock.patch.dict("os.environ", {"HQ_MODEL": "qwen2.5-coder:7b"}):
            self.assertIn("not allowed", worker.llm_note(self.base, "x"))


class SupervisorTests(unittest.TestCase):
    def test_start_and_stop_real_processes(self):
        with tempfile.TemporaryDirectory() as d:
            h = hq.HQ(Path(d))
            self.assertTrue(h.start("infra"))
            self.assertFalse(h.start("infra"))
            for _ in range(100):
                if h.snapshot()["departments"]["infra"]["alive"]:
                    break
                time.sleep(0.1)
            snap = h.snapshot()
            self.assertTrue(snap["departments"]["infra"]["alive"])
            self.assertEqual(snap["departments"]["dev"]["process"], "stopped")
            self.assertEqual(len(snap["agents"]), 14)
            self.assertTrue(h.stop("infra"))
            self.assertFalse(h.running("infra"))
            self.assertFalse(h.stop("infra"))


class LanSendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        out = self.state / "hq" / "dcu" / "outbox"
        out.mkdir(parents=True)
        (out / "latest.json").write_text(json.dumps({"v": 1, "kind": "status", "ts": int(time.time()),
                                                     "system": {}, "departments": {}}))

    def test_receiver_url_must_be_private_lan(self):
        for url in ("http://0.0.0.0:8445/lca/", "http://8.8.8.8:8445/lca/", "http://desktop.lan:8445/lca/",
                    "https://192.168.1.20:8445/lca/", "http://192.168.1.20/lca/", "http://192.168.1.20:8445/x/",
                    "http://169.254.1.1:8445/lca/", "http://127.0.0.1:8445/lca/"):
            with self.assertRaises(ValueError, msg=url):
                lan.check_url(url)
        self.assertEqual(lan.check_url("http://192.168.1.20:8445/lca/"), "http://192.168.1.20:8445/lca/v1/payload")
        self.assertEqual(lan.check_url("http://10.0.0.5:9000/lca/"), "http://10.0.0.5:9000/lca/v1/payload")

    def test_dry_run_never_shows_the_key(self):
        key = "k" * 40
        env = {"LCA_LAN_RECEIVER_URL": "http://192.168.1.20:8445/lca/", "LCA_LAN_HMAC_KEY": key}
        out = lan.send(self.state, dry_run=True, environ=env)
        self.assertTrue(out["ok"])
        self.assertEqual(out["key"], "set")
        self.assertNotIn(key, json.dumps(out))

    def test_refuses_stale_or_missing_payload_and_short_key(self):
        env = {"LCA_LAN_RECEIVER_URL": "http://192.168.1.20:8445/lca/", "LCA_LAN_HMAC_KEY": "short"}
        with self.assertRaisesRegex(ValueError, "LCA_LAN_HMAC_KEY"):
            lan.send(self.state, environ=env)
        (self.state / "hq" / "dcu" / "outbox" / "latest.json").write_text(json.dumps({"v": 1, "kind": "status", "ts": 1}))
        with self.assertRaisesRegex(ValueError, "older"):
            lan.send(self.state, dry_run=True, environ={})
        (self.state / "hq" / "dcu" / "outbox" / "latest.json").unlink()
        with self.assertRaisesRegex(ValueError, "no payload"):
            lan.send(self.state, dry_run=True, environ={})

    def test_signed_post_matches_the_receiver_rule(self):
        key = "0123456789abcdef" * 4
        seen = {}

        class Recv(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                seen.update(path=self.path, headers={k.lower(): v for k, v in self.headers.items()}, body=body)
                self.send_response(204)
                self.end_headers()

        port = free_port()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Recv)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            env = {"LCA_LAN_RECEIVER_URL": f"http://127.0.0.1:{port}/lca/", "LCA_LAN_HMAC_KEY": key,
                   "LCA_LAN_NODE_ID": "hp-laptop"}
            out = lan.send(self.state, allow_loopback=True, environ=env)
        finally:
            httpd.shutdown()
            httpd.server_close()
        self.assertEqual((out["ok"], out["status"]), (True, 204))
        self.assertNotIn(key, json.dumps(out))
        h = seen["headers"]
        self.assertEqual(seen["path"], "/lca/v1/payload")
        self.assertRegex(h["x-lca-nonce"], r"^[0-9a-f]{32}$")
        expected = hmac.new(key.encode(), f"{h['x-lca-timestamp']}\n{h['x-lca-nonce']}\n".encode() + seen["body"],
                            hashlib.sha256).hexdigest()
        self.assertEqual(h["x-lca-signature"], "v1=" + expected)
        self.assertEqual(json.loads(seen["body"])["node"], "hp-laptop")

    def test_settings_file_is_in_the_ignored_state_dir(self):
        (self.state / "lan.env").write_text("LCA_LAN_NODE_ID=desk-a\n")
        self.assertEqual(lan.load_settings(self.state, {})["node"], "desk-a")
        self.assertIn("tools/agent-dashboard/state/", (ROOT / ".gitignore").read_text(encoding="utf-8"))


class ReceiverTemplateTests(unittest.TestCase):
    text = (ROOT / "deploy" / "lan" / "receiver.ps1").read_text(encoding="utf-8")

    def test_data_only(self):
        lowered = self.text.lower()
        for bad in ("invoke-expression", "iex ", "start-process", "invoke-command", "scriptblock", "add-type",
                    "invoke-webrequest", "invoke-restmethod"):
            self.assertNotIn(bad, lowered, bad)
        self.assertIn("WriteAllBytes", self.text)

    def test_binds_lan_ip_only_and_checks_hmac(self):
        self.assertIn('$listener.Prefixes.Add("http://${LanIp}:${Port}/lca/")', self.text)
        self.assertEqual(len(re.findall(r"Prefixes\.Add", self.text)), 1)
        self.assertIn("Test-PrivateIPv4 $LanIp", self.text)
        self.assertIn("HMACSHA256", self.text)
        self.assertIn('"$Ts`n$Nonce`n"', self.text)
        self.assertIn("AllowedSender", self.text)
        self.assertIn("$MaxSkew = 300", self.text)
        self.assertNotIn("http://+", self.text)
        self.assertNotIn("http://*", self.text)

    def test_readme_firewall_is_scoped(self):
        readme = (ROOT / "deploy" / "lan" / "README.md").read_text(encoding="utf-8")
        self.assertIn("-RemoteAddress", readme)
        self.assertIn("-LocalAddress", readme)
        self.assertIn("RandomNumberGenerator", readme)


class DashboardHqTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.port = free_port()
        self.dash = srv.Dashboard(srv.Store(Path(self.tmp.name)), self.port)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), srv.make_handler(self.dash))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.origin = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.dash.hq.stop_all()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def req(self, method, path, body=None, auth=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}"}
        if auth:
            h.update({"Origin": self.origin, "X-Dash-Token": self.dash.token, "Content-Type": "application/json"})
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_pages_and_vendored_three(self):
        for path in ("/hq", "/hq.js", "/hq3d.js", "/hq.css"):
            self.assertEqual(self.req("GET", path)[0], 200, path)
        status, body = self.req("GET", "/vendor/three.module.min.js")
        self.assertEqual(status, 200)
        self.assertEqual(hashlib.sha256(body).hexdigest(), THREE_SHA256)
        self.assertTrue((DASH / "vendor" / "three.LICENSE").is_file())
        js = (DASH / "hq.js").read_text(encoding="utf-8") + (DASH / "hq3d.js").read_text(encoding="utf-8")
        self.assertNotIn(".innerHTML", js)
        self.assertNotRegex(js, r"https?://(?!127\.0\.0\.1)")  # no CDN or remote calls

    def test_controls_need_the_token(self):
        self.assertEqual(self.req("POST", "/api/hq/infra/start", {}, auth=False)[0], 403)
        self.assertEqual(self.req("POST", "/api/hq/lan-sync", {}, auth=False)[0], 403)

    def test_dispatch_and_snapshot(self):
        status, body = self.req("POST", "/api/hq/dev/dispatch", {"kind": "json_config", "note": "API_KEY=abc123xyz"})
        self.assertEqual(status, 201)
        self.assertNotIn("abc123xyz", body.decode())
        self.assertEqual(self.req("POST", "/api/hq/dev/dispatch", {"kind": "lan_payload"})[0], 409)
        self.assertEqual(self.req("POST", "/api/hq/hr/dispatch", {"kind": "json_config"})[0], 404)
        self.assertEqual(self.req("POST", "/api/hq/dev/explode", {})[0], 404)
        snap = json.loads(self.req("GET", "/api/hq")[1])
        self.assertEqual(len(snap["agents"]), 14)
        self.assertEqual(snap["departments"]["dev"]["process"], "stopped")
        self.assertEqual(self.req("GET", "/api/hq/template?dept=dev&name=../dev/dev.db")[0], 404)

    def test_start_toggle_stop(self):
        status, body = self.req("POST", "/api/hq/ops/start", {})
        self.assertEqual((status, json.loads(body)), (200, {"ops": True}))
        self.assertEqual(json.loads(self.req("POST", "/api/hq/ops/toggle", {})[1]), {"ops": True})
        self.assertEqual(json.loads(self.req("POST", "/api/hq/all/stop", {})[1]),
                         {"infra": False, "dev": False, "ops": True, "dcu": False})

    def test_lan_sync_is_queued_behind_a_flag(self):
        status, body = self.req("POST", "/api/hq/lan-sync", {})
        self.assertEqual(status, 409)
        self.assertIn("allow_lan_sync", json.loads(body)["error"])
        self.dash.set_flag("allow_lan_sync", True)
        status, body = self.req("POST", "/api/hq/lan-sync", {})
        item = json.loads(body)
        self.assertEqual((status, item["action"], item["state"]), (201, "lan_sync", "pending"))
        self.assertEqual(srv.ACTIONS["lan_sync"]["cmd"][1:], ["tools/agent-dashboard/lan_send.py"])

    def test_lan_preview_is_secret_free(self):
        data = json.loads(self.req("GET", "/api/hq/lan-preview")[1])
        self.assertFalse(data["ok"])
        self.assertIn("no payload", data["error"])


class NoWildcardBindTests(unittest.TestCase):
    def test_no_python_binds_all_interfaces(self):
        for name in ("server.py", "hq.py", "hq_worker.py", "lan_send.py"):
            self.assertNotIn('"0.0.0.0"', (DASH / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
