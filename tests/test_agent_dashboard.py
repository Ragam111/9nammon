"""Agent Ops Dashboard (tools/agent-dashboard): loopback-only, same-origin, secret-free."""

from __future__ import annotations

import http.client
import importlib.util
import json
import socket
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DASH = ROOT / "tools" / "agent-dashboard"
_spec = importlib.util.spec_from_file_location("agent_dashboard_server", DASH / "server.py")
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class RedactTests(unittest.TestCase):
    def test_removes_credentials(self):
        cases = [
            "TUNNEL_TOKEN=eyJhIjoiYWJjZGVmIiwidCI6IjEyMyJ9abcdefabcdef",  # fake fixture  secret-scan: allow
            "key lca_f_Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MA",
            "Authorization: Bearer abc.def.ghi",
            "PLESK_FTP_PASSWORD: hunter2hunter2",
            "postgres://user:pw@db:5432/x",
            "token " + "A1b2C3d4" * 8,
        ]
        for text in cases:
            out = srv.redact(text)
            self.assertIn("redacted", out, text)
            for secret in ("hunter2", "Zm9vYmFy", "user:pw", "abc.def", "A1b2C3d4A1b2"):
                self.assertNotIn(secret, out, text)

    def test_keeps_hashes_and_normal_text(self):
        sha = "0123456789abcdef0123456789abcdef01234567"
        self.assertEqual(srv.redact(f"commit {sha}"), f"commit {sha}")
        self.assertEqual(srv.redact("ok    hub home page  200"), "ok    hub home page  200")


class ConfigTests(unittest.TestCase):
    def test_env_keys_never_returns_values(self):
        with tempfile.TemporaryDirectory() as d:
            env = Path(d) / ".env"
            env.write_text("TUNNEL_TOKEN=supersecretvalue123\nLCA_UID=1000\nLCA_ISSUANCE_SECRET=\n# x=y\n")
            info = srv.env_keys(env)
        self.assertNotIn("supersecretvalue123", json.dumps(info))
        self.assertEqual({k["name"]: k["set"] for k in info["keys"]},
                         {"TUNNEL_TOKEN": True, "LCA_UID": True, "LCA_ISSUANCE_SECRET": False})

    def test_refuses_non_loopback_bind(self):
        for host in ("0.0.0.0", "192.168.1.10", "::"):
            with self.assertRaises(SystemExit):
                srv.serve(host, free_port())

    def test_plan_is_valid_and_verify_ids_exist(self):
        plan = json.loads((DASH / "plan.json").read_text(encoding="utf-8"))
        self.assertTrue(plan["goal"])
        for item in plan["milestones"] + plan["today"]:
            v = item["verify"]
            if v.islower() and "_" in v:
                self.assertIn(v, srv.CHECKS, v)

    def test_only_fixed_commands(self):
        for spec in list(srv.CHECKS.values()) + list(srv.ACTIONS.values()):
            self.assertIsInstance(spec["cmd"], list)
            self.assertFalse(any(";" in part or "&&" in part for part in spec["cmd"]))
        self.assertEqual(srv.ACTIONS["deploy_core"]["risk"], "high")
        self.assertEqual(srv.ACTIONS["deploy_core"]["flag"], "allow_deploy_actions")

    def test_state_dir_is_git_ignored(self):
        self.assertIn("tools/agent-dashboard/state/", (ROOT / ".gitignore").read_text(encoding="utf-8"))

    def test_not_part_of_the_product(self):
        dockerfile = (ROOT / "deploy" / "core" / "Dockerfile").read_text(encoding="utf-8")
        self.assertNotIn("tools", dockerfile)


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.port = free_port()
        self.dash = srv.Dashboard(srv.Store(Path(self.tmp.name)), self.port)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), srv.make_handler(self.dash))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.origin = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, r.headers, data

    def auth(self):
        return {"Origin": self.origin, "X-Dash-Token": self.dash.token, "Content-Type": "application/json"}

    def test_page_and_state(self):
        status, headers, body = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Agent Ops", body)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        status, _, body = self.req("GET", "/api/state")
        state = json.loads(body)
        self.assertEqual(status, 200)
        self.assertIn("plan", state)
        self.assertIn("edge_hub", state["checks"])

    def test_wrong_host_is_refused(self):
        status, _, _ = self.req("GET", "/api/state", headers={"Host": "evil.example"})
        self.assertEqual(status, 421)

    def test_refused_post_reads_the_body_before_answering(self):
        """Windows resets a socket closed with unread bytes, so the 403 must come after the body
        is read: with the headers sent and the body held back, no answer may arrive yet."""
        body = b'{"name": "ci_polling", "value": false}'
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
            s.sendall(f"POST /api/flags HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                      f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n".encode())
            s.settimeout(0.5)
            with self.assertRaises(socket.timeout):
                s.recv(1)   # the old code answered here, before reading the body
            s.settimeout(5)
            s.sendall(body)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
        self.assertTrue(reply.startswith(b"HTTP/1.0 403"), reply[:40])

    def test_post_needs_origin_and_token(self):
        self.assertEqual(self.req("POST", "/api/flags", {"name": "ci_polling", "value": False})[0], 403)
        self.assertEqual(self.req("POST", "/api/flags", {"name": "ci_polling", "value": False},
                                  {"Origin": "https://evil.example", "X-Dash-Token": self.dash.token})[0], 403)
        self.assertEqual(self.req("POST", "/api/flags", {"name": "ci_polling", "value": False},
                                  {"Origin": self.origin, "X-Dash-Token": "wrong"})[0], 403)
        status, _, body = self.req("POST", "/api/flags", {"name": "ci_polling", "value": False}, self.auth())
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["ci_polling"]["value"])

    def test_unknown_check_and_flag(self):
        self.assertEqual(self.req("POST", "/api/checks/rm_rf", {}, self.auth())[0], 404)
        self.assertEqual(self.req("POST", "/api/flags", {"name": "root", "value": True}, self.auth())[0], 404)

    def test_run_a_check(self):
        self.assertEqual(self.req("POST", "/api/checks/boundary", {}, self.auth())[0], 202)
        for _ in range(100):
            last = self.dash.latest_checks()["boundary"]["last"]
            if last:
                break
            time.sleep(0.1)
        self.assertTrue(last and last["ok"], last)
        self.assertIn("domain boundary: OK", last["output"])

    def test_queue_needs_approval_and_flag(self):
        status, _, body = self.req("POST", "/api/queue", {"action": "deploy_core"}, self.auth())
        self.assertEqual(status, 409)
        self.assertIn("allow_deploy_actions", json.loads(body)["error"])
        status, _, body = self.req("POST", "/api/queue", {"action": "git_pull", "note": "TUNNEL_TOKEN=abcdef123"},
                                   self.auth())
        item = json.loads(body)
        self.assertEqual((status, item["state"]), (201, "pending"))
        self.assertNotIn("abcdef123", item["note"])
        status, _, body = self.req("POST", f"/api/queue/{item['id']}/reject", {}, self.auth())
        self.assertEqual(json.loads(body)["state"], "rejected")
        self.assertEqual(self.req("POST", f"/api/queue/{item['id']}/approve", {}, self.auth())[0], 409)
        self.assertEqual(self.req("POST", "/api/queue", {"action": "anything"}, self.auth())[0], 404)


if __name__ == "__main__":
    unittest.main()
