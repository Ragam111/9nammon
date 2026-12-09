"""deploy/gateway/app_server.example.py: Access Key barrier on a real loopback server."""

from __future__ import annotations

import http.client
import importlib.util
import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import org_store  # noqa: E402

_spec = importlib.util.spec_from_file_location("app_server_example", ROOT / "deploy" / "gateway" / "app_server.example.py")
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.project, web = t / "project", t / "web"
        self.project.mkdir()
        (web / "js").mkdir(parents=True)
        (web / "index.html").write_text("<h1>dash</h1>")
        (web / "js" / "main.js").write_text("export {}")
        (t / "secret.txt").write_text("outside web root")
        org_store.create_user(self.project, "boss", "pw-123456789", "CEO")
        org_store.create_user(self.project, "dev", "pw-123456789", "USER", created_by_role="CEO")
        issued = org_store.create_api_key(self.project, "dev", "free", actor_role="CEO")
        self.key, self.key_id = issued["key"], issued["key_id"]
        self.profiles = []

        def fake_exchange(code, redirect_uri, secret):
            self.profiles.append((code, redirect_uri, secret))
            return {"name": "Dev", "email": "dev@example.com"}

        self.gw = app.Gateway(self.project, web, t / "audit.log", exchange=fake_exchange,
                              env={"GOOGLE_CLIENT_SECRET": "s"})
        self.server = app.build_server(self.gw, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.gw.audit.close()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": f"localhost:{self.port}", **(headers or {})}
        if body is not None:
            h.setdefault("Content-Type", "application/x-www-form-urlencoded")
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), data

    def test_over_limit_body_gets_413_not_a_reset(self):
        """An over-limit body under DRAIN_MAX is read first, so the client sees the 413."""
        body = b"x" * (app.MAX_CHAT_BODY + 10_000)
        status, headers, _ = self.req("POST", "/api/chat", body, {"Content-Type": "application/json"})
        self.assertEqual(status, 413)
        self.assertEqual(headers.get("Connection"), "close")

    def test_trickled_over_limit_body_is_cut_off_at_the_deadline(self):
        import socket
        import time
        old = app.DRAIN_DEADLINE_S
        app.DRAIN_DEADLINE_S = 1.0
        self.addCleanup(setattr, app, "DRAIN_DEADLINE_S", old)
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.addCleanup(s.close)
        s.sendall(f"POST /api/chat HTTP/1.1\r\nHost: localhost:{self.port}\r\n"
                  f"Content-Type: application/json\r\nContent-Length: {app.MAX_CHAT_BODY + 10_000}\r\n\r\n".encode())
        start, reply = time.monotonic(), b""
        while time.monotonic() - start < 6 and b"\r\n" not in reply:
            try:
                s.sendall(b"x")
            except OSError:
                break
            s.settimeout(0.3)
            try:
                reply += s.recv(64)
            except socket.timeout:
                pass
        self.assertTrue(reply.startswith(b"HTTP/1.1 413"), reply[:40])
        self.assertLess(time.monotonic() - start, 4)

    def login(self, key=None):
        status, headers, _ = self.req("POST", "/access", urllib.parse.urlencode({"key": key or self.key}))
        cookie = headers.get("Set-Cookie", "").split(";")[0]
        return status, cookie

    def test_no_key_redirects_pages_and_refuses_api(self):
        status, headers, _ = self.req("GET", "/")
        self.assertEqual((status, headers["Location"]), (302, "/access"))
        self.assertEqual(self.req("GET", "/api/cluster/status")[0], 401)
        self.assertEqual(self.req("GET", "/access")[0], 200)

    def test_bad_bearer_does_not_unlock_static_files(self):
        status, headers, _ = self.req("GET", "/", headers={"Authorization": "Bearer lca_f_" + "A" * 43})
        self.assertEqual((status, headers.get("Location")), (302, "/access"))

    def test_bearer_key_works_for_scripts(self):
        h = {"Authorization": f"Bearer {self.key}"}
        self.assertEqual(self.req("GET", "/api/cluster/status", headers=h)[0], 200)
        self.assertEqual(self.req("GET", "/", headers=h)[0], 200)

    def test_browser_flow_and_revocation(self):
        status, cookie = self.login()
        self.assertEqual(status, 302)
        self.assertIn("lca_sid=", cookie)
        self.assertNotIn(self.key, cookie)  # the key never goes to the browser
        h = {"Cookie": cookie}
        self.assertEqual(self.req("GET", "/", headers=h)[2], b"<h1>dash</h1>")
        self.assertEqual(self.req("GET", "/js/main.js", headers=h)[1]["Content-Type"], "text/javascript; charset=utf-8")
        self.assertEqual(self.req("GET", "/api/cluster/status", headers=h)[0], 200)
        org_store.revoke_api_key(self.project, self.key_id, actor_role="CEO")
        self.assertEqual(self.req("GET", "/api/cluster/status", headers=h)[0], 403)
        self.assertEqual(self.req("GET", "/", headers=h)[0], 302)

    def test_wrong_key_and_rate_limit(self):
        self.assertEqual(self.login("lca_f_" + "B" * 43)[0], 403)
        self.assertEqual(self.login("not-a-key")[0], 400)
        for _ in range(8):
            self.login("nope")
        self.assertEqual(self.login()[0], 429)  # 11th attempt in the window

    def test_pasted_key_with_whitespace_and_quotes_is_accepted(self):
        messy = f'  "{self.key[:20]}\n {self.key[20:]}"\r\n'
        status, cookie = self.login(messy)
        self.assertEqual(status, 302)
        self.assertIn("lca_sid=", cookie)

    def test_access_page_explains_key_shape(self):
        _, _, page = self.req("GET", "/access")
        self.assertNotIn(b"pattern=", page)  # browser must not block a paste with stray spaces
        self.assertIn(b"lca_f_", page)
        status, _, body = self.req("POST", "/access", urllib.parse.urlencode({"key": "sk-abc"}))
        self.assertEqual(status, 400)
        self.assertIn(b"doesn&#x27;t look like an Access Key", body)

    def test_cross_origin_post_refused(self):
        status, _, _ = self.req("POST", "/access", urllib.parse.urlencode({"key": self.key}),
                                {"Origin": "https://evil.example"})
        self.assertEqual(status, 403)

    def test_path_traversal_blocked(self):
        _, cookie = self.login()
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/js/../../secret.txt"):
            self.assertEqual(self.req("GET", path, headers={"Cookie": cookie})[0], 404, path)

    def test_logout_ends_session(self):
        _, cookie = self.login()
        self.assertEqual(self.req("POST", "/access/logout", b"", {"Cookie": cookie})[0], 302)
        self.assertEqual(self.req("GET", "/", headers={"Cookie": cookie})[0], 302)

    def test_google_sign_in_is_per_browser(self):
        _, cookie = self.login()
        h = {"Cookie": cookie}
        redirect = f"http://localhost:{self.port}/auth/google"
        # this port isn't on the allow-list, so point both checks at the test origin
        import lca_core.routes as routes
        orig, orig_uris = routes.redirect_allowed, app.AUTH_REDIRECT_URIS
        routes.redirect_allowed = lambda uri: uri == redirect
        app.AUTH_REDIRECT_URIS = (redirect,)
        try:
            status, _, body = self.req("GET", "/auth/google?mode=start&redirect_uri=" + urllib.parse.quote(redirect), headers=h)
            self.assertEqual(status, 200)
            state = urllib.parse.parse_qs(urllib.parse.urlsplit(json.loads(body)["url"]).query)["state"][0]
            status, headers, _ = self.req("GET", f"/auth/google?code=c1&state={state}", headers=h)
            self.assertEqual((status, headers["Location"]), (302, "/#/account"))
            self.assertEqual(self.profiles, [("c1", redirect, "s")])
            # signing in issues a new session id (no session fixation); the key comes along
            new = {"Cookie": headers["Set-Cookie"].split(";")[0]}
            self.assertNotEqual(new, h)
            self.assertEqual(self.req("GET", "/api/cluster/status", headers=h)[0], 401)
            self.assertEqual(self.req("GET", "/api/cluster/status", headers=new)[0], 200)
            h = new
            mine = json.loads(self.req("GET", "/auth/google?mode=status", headers=h)[2])
            self.assertEqual(mine["email"], "dev@example.com")
            # another browser with no session is not signed in
            other = json.loads(self.req("GET", "/auth/google?mode=status")[2])
            self.assertEqual(other, {"authenticated": False})
            # replaying the callback fails: the state is single-use
            self.assertEqual(self.req("GET", f"/auth/google?code=c2&state={state}", headers=h)[0], 400)
        finally:
            routes.redirect_allowed, app.AUTH_REDIRECT_URIS = orig, orig_uris

    def test_keep_alive_survives_refused_posts(self):
        """An early answer must not leave the request body on a keep-alive connection."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": f"localhost:{self.port}", "Content-Type": "application/x-www-form-urlencoded"}
        c.request("POST", "/access", body="key=x" * 10, headers={**h, "Origin": "https://evil.example"})
        self.assertEqual(c.getresponse().read() and 403, 403)
        c.request("GET", "/access", headers=h)  # same connection
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        r.read()
        c.request("POST", "/access", body="x" * (app.MAX_FORM + 1), headers=h)
        self.assertEqual(c.getresponse().status, 413)
        c.close()

    def test_signed_key_issuance(self):
        import time
        from app.key_issuance import sign
        body = json.dumps({"email": "new@example.com", "tier": "free", "ts": int(time.time()),
                           "nonce": "n" * 20}).encode()
        h = {"Content-Type": "application/json"}
        # off until the secret is set
        self.assertEqual(self.req("POST", "/api/keys/issue", body, h)[0], 503)
        secret = "x" * 40
        self.gw.env = {"LCA_ISSUANCE_SECRET": secret}
        self.assertEqual(self.req("POST", "/api/keys/issue", body, {**h, "X-LCA-Signature": "sha256=00"})[0], 401)
        status, _, data = self.req("POST", "/api/keys/issue", body, {**h, "X-LCA-Signature": sign(secret, body)})
        self.assertEqual(status, 201)
        key = json.loads(data)["key"]
        self.assertEqual(self.req("GET", "/api/cluster/status", headers={"Authorization": f"Bearer {key}"})[0], 200)
        # the issued key is never written to the audit log
        self.assertNotIn(key, (Path(self.tmp.name) / "audit.log").read_text())
        self.assertEqual(self.req("GET", "/api/keys/issue")[0], 405)

    def test_refuses_non_loopback_bind(self):
        with self.assertRaises(ValueError):
            app.build_server(self.gw, "0.0.0.0", 0)


class WorkspaceApiTests(unittest.TestCase):
    """/api/whoami, /api/chat and CORS for the public hub workspace."""

    HUB = "https://lcacode.com"
    tearDown = GatewayTests.tearDown
    req = GatewayTests.req
    login = GatewayTests.login

    def setUp(self):
        GatewayTests.setUp(self)
        self.gen_calls = []

        def fake_generate(project_root, model, messages, num_ctx, options):
            self.gen_calls.append({"model": model, "messages": messages, "num_ctx": num_ctx, "options": options})
            return "hello from the node"
        self.gw.generate = fake_generate
        self.bearer = {"Authorization": f"Bearer {self.key}"}

    def chat(self, payload, headers=None):
        body = json.dumps(payload)
        return self.req("POST", "/api/chat", body, {"Content-Type": "application/json",
                                                    **self.bearer, **(headers or {})})

    def test_whoami_and_chat_with_bearer(self):
        status, _, data = self.req("GET", "/api/whoami", headers=self.bearer)
        self.assertEqual(status, 200)
        me = json.loads(data)
        self.assertEqual((me["username"], me["tier"]), ("dev", "free"))
        self.assertEqual(self.req("GET", "/api/whoami")[0], 401)
        self.assertEqual(self.req("GET", "/api/whoami",
                                  headers={"Authorization": "Bearer lca_f_" + "B" * 43})[0], 403)

        status, _, data = self.chat({"messages": [{"role": "user", "content": "hi"}], "model": "qwen2.5-coder:1.5b"})
        self.assertEqual(status, 200, data)
        out = json.loads(data)
        self.assertEqual(out["reply"], "hello from the node")
        self.assertEqual(out["remaining"], org_store.TIER_DAILY_LIMIT["free"] - 1)
        sent = self.gen_calls[-1]
        self.assertEqual(sent["messages"][0]["role"], "system")
        self.assertEqual(sent["options"]["num_predict"], app.CHAT_MAX_TOKENS)  # fits Cloudflare's 100 s
        self.assertEqual(sent["num_ctx"], 8192)

    def test_chat_validation_and_tier_limits(self):
        bad = [
            ({}, 400), ({"messages": []}, 400),
            ({"messages": [{"role": "system", "content": "x"}]}, 400),
            ({"messages": [{"role": "assistant", "content": "x"}]}, 400),
            ({"messages": [{"role": "user", "content": "x"}], "params": {"max_tokens": 4096}}, 400),
            ({"messages": [{"role": "user", "content": "x"}], "params": {"evil": 1}}, 400),
            ({"messages": [{"role": "user", "content": "x"}], "model": "m" * 200}, 400),
        ]
        for payload, code in bad:
            self.assertEqual(self.chat(payload)[0], code, payload)
        self.assertEqual(self.req("GET", "/api/chat", headers=self.bearer)[0], 405)
        self.assertEqual(self.gen_calls, [])
        big = json.dumps({"messages": [{"role": "user", "content": "x" * 70_000}]})
        self.assertEqual(self.req("POST", "/api/chat", big, {"Content-Type": "application/json",
                                                             **self.bearer})[0], 413)

    def test_quota_and_backend_errors(self):
        rec_limit = org_store.TIER_DAILY_LIMIT["free"]
        for _ in range(rec_limit):
            org_store.consume_quota(self.project, self.key_id)
        self.assertEqual(self.chat({"messages": [{"role": "user", "content": "hi"}]})[0], 429)

    def test_backend_down_is_502_and_costs_no_quota(self):
        def down(*a, **kw):
            raise app.model_backend.BackendError("down")
        self.gw.generate = down
        status, _, data = self.chat({"messages": [{"role": "user", "content": "hi"}], "model": "qwen2.5-coder:1.5b"})
        self.assertEqual((status, json.loads(data)["error"]), (502, "model_unavailable"))
        self.assertTrue(org_store.has_quota(self.project, self.key_id))
        self.assertEqual(org_store.verify_api_key(self.project, self.key)["key_id"], self.key_id)

    def test_cors_allowlist_and_preflight(self):
        status, headers, _ = self.req("OPTIONS", "/api/chat", headers={
            "Origin": self.HUB, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, content-type"})
        self.assertEqual(status, 204)
        self.assertEqual(headers["Access-Control-Allow-Origin"], self.HUB)
        self.assertIn("Authorization", headers["Access-Control-Allow-Headers"])
        self.assertNotIn("Access-Control-Allow-Credentials", headers)

        status, headers, _ = self.chat({"messages": [{"role": "user", "content": "hi"}], "model": "qwen2.5-coder:1.5b"},
                                       {"Origin": self.HUB})
        self.assertEqual((status, headers["Access-Control-Allow-Origin"]), (200, self.HUB))

        evil = {"Origin": "https://evil.example"}
        self.assertEqual(self.req("OPTIONS", "/api/chat", headers=evil)[0], 403)
        # chat.lcacode.com is retired: not in the default allowlist any more
        retired = {"Origin": "https://chat.lcacode.com", "Access-Control-Request-Method": "POST"}
        self.assertEqual(self.req("OPTIONS", "/api/chat", headers=retired)[0], 403)
        status, headers, _ = self.chat({"messages": [{"role": "user", "content": "hi"}]}, evil)
        self.assertEqual(status, 403)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_cross_origin_never_rides_the_session_cookie(self):
        _, cookie = self.login()
        self.bearer = {}
        same = self.req("GET", "/api/whoami", headers={"Cookie": cookie})
        self.assertEqual(same[0], 200)
        cross = self.req("GET", "/api/whoami", headers={"Cookie": cookie, "Origin": self.HUB})
        self.assertEqual(cross[0], 401)
        status, _, _ = self.req("GET", "/api/cluster/status", headers={"Cookie": cookie, "Origin": self.HUB})
        self.assertEqual(status, 401)

    def test_custom_origins_from_env(self):
        gw = app.Gateway(self.project, self.gw.web_root, Path(self.tmp.name) / "a2.log",
                         env={"LCA_CORS_ORIGINS": "https://staging.example/ , https://x.example"})
        self.assertEqual(gw.cors_origins, frozenset({"https://staging.example", "https://x.example"}))
        gw.audit.close()


if __name__ == "__main__":
    unittest.main()
