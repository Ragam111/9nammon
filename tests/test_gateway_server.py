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
        self.assertEqual(self.login("not-a-key")[0], 403)
        for _ in range(8):
            self.login("nope")
        self.assertEqual(self.login()[0], 429)  # 11th attempt in the window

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


if __name__ == "__main__":
    unittest.main()
