"""F5b PR 1: Google accounts on the hub — store (sessions, the account's own keys) and the
gateway routes /auth/google/start, /auth/google/callback and /api/account/*.
Google itself is replaced by a fake exchange; nothing leaves the machine.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import org_store  # noqa: E402
from test_backend_hardening import Base, app  # noqa: E402

HUB = "https://lcacode.com"
CALLBACK = "https://core.lcacode.com/auth/google/callback"
GOOGLE_ENV = {"GOOGLE_CLIENT_ID": "client-123.apps.googleusercontent.com",
              "GOOGLE_CLIENT_SECRET": "test-secret", "GOOGLE_REDIRECT_URI": CALLBACK}


class AccountStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        org_store.init_storage(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def user(self, email="ann@example.com"):
        return org_store.create_or_update_google_user(self.root, email, "Ann")["username"]

    def test_google_user_is_lowercased_and_returns_active(self):
        u = org_store.create_or_update_google_user(self.root, "Ann@Example.COM", "Ann")
        self.assertEqual((u["username"], u["role"], u["active"]), ("ann@example.com", "USER", True))

    def test_sign_in_never_reopens_a_closed_account(self):
        org_store.create_user(self.root, "boss", "pw-123456789", "CEO")
        name = self.user()
        org_store.set_user_active(self.root, name, False, "CEO")
        again = org_store.create_or_update_google_user(self.root, name, "Ann")
        self.assertFalse(again["active"])
        self.assertIsNone(org_store.account_user(self.root, name))

    def test_session_token_is_hashed_expires_and_ends(self):
        name = self.user()
        s = org_store.create_account_session(self.root, name, now_ms=1_000)
        self.assertTrue(s["token"].startswith("lca_s_"))
        self.assertEqual(org_store.account_session(self.root, s["token"], now_ms=2_000)["email"], name)
        self.assertIsNone(org_store.account_session(self.root, s["token"], now_ms=s["expires_ms"]))
        self.assertIsNone(org_store.account_session(self.root, "lca_s_wrong", now_ms=2_000))
        self.assertIsNone(org_store.account_session(self.root, "lca_f_" + "x" * 40))
        with org_store.db.read_txn(self.root) as conn:
            stored = [r[0] for r in conn.execute("SELECT token_hash FROM account_sessions")]
        self.assertNotIn(s["token"], stored)
        org_store.end_account_session(self.root, s["token"])
        self.assertIsNone(org_store.account_session(self.root, s["token"], now_ms=2_000))

    def test_account_keys_work_with_the_gate_and_only_the_owner_can_revoke(self):
        ann, bob = self.user(), self.user("bob@example.com")
        k = org_store.create_account_key(self.root, ann, "  my   laptop ", "terminal")
        self.assertRegex(k["key"], r"^lca_f_[A-Za-z0-9_-]{32,64}$")
        self.assertEqual((k["label"], k["purpose"], k["tier"]), ("my laptop", "terminal", "free"))
        self.assertEqual(org_store.verify_api_key(self.root, k["key"])["owner"], ann)
        listed = org_store.list_account_keys(self.root, ann)
        self.assertEqual([x["id"] for x in listed], [k["id"]])
        self.assertNotIn("key", listed[0])
        self.assertEqual(org_store.list_account_keys(self.root, bob), [])
        self.assertFalse(org_store.revoke_account_key(self.root, bob, k["id"]))
        self.assertTrue(org_store.revoke_account_key(self.root, ann, k["id"]))
        self.assertFalse(org_store.revoke_account_key(self.root, ann, k["id"]))
        self.assertIsNone(org_store.verify_api_key(self.root, k["key"]))
        self.assertEqual(org_store.list_account_keys(self.root, ann), [])

    def test_key_purpose_and_count_are_checked(self):
        ann = self.user()
        with self.assertRaises(ValueError):
            org_store.create_account_key(self.root, ann, "x", "admin")
        for i in range(org_store.ACCOUNT_MAX_KEYS):
            org_store.create_account_key(self.root, ann, f"k{i}", "agent")
        with self.assertRaises(ValueError):
            org_store.create_account_key(self.root, ann, "one more", "web")


class AccountGatewayTests(Base):
    env = GOOGLE_ENV
    JSON = {"Origin": HUB, "Content-Type": "application/json"}

    def setUp(self):
        super().setUp()
        self.google = {"email": "ann@example.com", "name": "Ann"}
        self.exchanged = []

        def fake(code, redirect_uri, client_id, secret, verifier):
            self.exchanged.append((code, redirect_uri, client_id, secret, verifier))
            if isinstance(self.google, Exception):
                raise self.google
            return self.google
        self.gw.account_exchange = fake

    # ---- helpers ----
    def location(self, path, jar=True):
        """GET -> the Location. Acts as one browser: keeps the OAuth binding cookie that
        /auth/google/start sets and sends it back (jar=False: a browser without it)."""
        bind = getattr(self, "bind", None)
        sent = {"Cookie": f"{app.OAUTH_COOKIE}={bind}"} if jar and bind else None
        status, headers, _ = self.req("GET", path, headers=sent)
        self.assertEqual(status, 302, path)
        set_cookie = headers.get("Set-Cookie", "")
        if jar and set_cookie.startswith(app.OAUTH_COOKIE + "="):
            self.bind = set_cookie.split(";", 1)[0].split("=", 1)[1] or None
        self.last_set_cookie = set_cookie
        return headers["Location"]

    def fragment(self, location):
        self.assertTrue(location.startswith(HUB + "/#/signin?"), location)
        return dict(urllib.parse.parse_qsl(location.split("#/signin?", 1)[1]))

    def start(self, ret="console"):
        loc = self.location(f"/auth/google/start?return={ret}")
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(loc).query))
        self.assertTrue(loc.startswith(app.GOOGLE_AUTH_URL), loc)
        return q

    def sign_in(self, ret="console"):
        q = self.start(ret)
        frag = self.fragment(self.location(f"/auth/google/callback?code=g-code&state={q['state']}"))
        status, body = self.call("POST", "session", {"code": frag["code"]})
        self.assertEqual(status, 200, body)
        return body

    def call(self, method, route, body=None, token=None, origin=HUB):
        headers = {"Origin": origin, "Content-Type": "application/json"} if origin else {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        status, _, data = self.req(method, "/api/account/" + route,
                                   json.dumps(body) if body is not None else None, headers)
        return status, json.loads(data or b"{}")

    # ---- tests ----
    def test_config_reports_google_ready(self):
        self.assertEqual(self.call("GET", "config"), (200, {"google": True}))

    def test_start_sends_state_pkce_and_select_account(self):
        q = self.start("workspace")
        self.assertEqual(q["client_id"], GOOGLE_ENV["GOOGLE_CLIENT_ID"])
        self.assertEqual(q["redirect_uri"], CALLBACK)
        self.assertEqual((q["code_challenge_method"], q["prompt"], q["scope"]), ("S256", "select_account", "openid email profile"))
        self.assertNotIn("test-secret", json.dumps(q))

    def test_full_sign_in_then_keys_and_logout(self):
        q = self.start("workspace")
        frag = self.fragment(self.location(f"/auth/google/callback?code=g-code&state={q['state']}"))
        self.assertEqual(frag["return"], "workspace")
        code, uri, client, secret, verifier = self.exchanged[0]
        self.assertEqual((code, uri, client, secret), ("g-code", CALLBACK, GOOGLE_ENV["GOOGLE_CLIENT_ID"], "test-secret"))
        self.assertEqual(app._pkce_challenge(verifier), q["code_challenge"])

        status, sess = self.call("POST", "session", {"code": frag["code"]})
        self.assertEqual(status, 200, sess)
        self.assertEqual(sess["account"]["email"], "ann@example.com")
        token = sess["token"]
        # the hand-off code works once
        self.assertEqual(self.call("POST", "session", {"code": frag["code"]})[0], 401)

        status, made = self.call("POST", "keys", {"label": "Web Chat", "purpose": "web"}, token)
        self.assertEqual(status, 201, made)
        raw = made["key"]["key"]
        # the new key opens the existing chat routes
        status, _, who = self.req("GET", "/api/whoami", headers={"Origin": HUB, "Authorization": f"Bearer {raw}"})
        self.assertEqual((status, json.loads(who)["username"]), (200, "ann@example.com"))

        status, me = self.call("GET", "me", token=token)
        self.assertEqual(status, 200)
        self.assertEqual([k["label"] for k in me["keys"]], ["Web Chat"])
        self.assertNotIn(raw, json.dumps(me))

        self.assertEqual(self.call("POST", "keys/revoke", {"id": made["key"]["id"]}, token)[0], 200)
        status, _, _ = self.req("GET", "/api/whoami", headers={"Origin": HUB, "Authorization": f"Bearer {raw}"})
        self.assertIn(status, (401, 403))

        self.assertEqual(self.call("POST", "logout", {}, token)[0], 200)
        self.assertEqual(self.call("GET", "me", token=token)[0], 401)

    def test_two_accounts_cannot_touch_each_others_keys(self):
        ann = self.sign_in()["token"]
        self.google = {"email": "bob@example.com", "name": "Bob"}
        bob = self.sign_in()["token"]
        _, made = self.call("POST", "keys", {"label": "ci", "purpose": "agent"}, ann)
        self.assertEqual(self.call("POST", "keys/revoke", {"id": made["key"]["id"]}, bob)[0], 404)
        self.assertEqual(self.call("GET", "me", token=bob)[1]["keys"], [])
        self.assertEqual(len(self.call("GET", "me", token=ann)[1]["keys"]), 1)

    def test_bad_or_reused_state_and_cancel_go_back_to_the_hub(self):
        self.assertEqual(self.fragment(self.location("/auth/google/callback?code=x&state=nope"))["error"], "expired")
        q = self.start()
        frag = self.fragment(self.location(f"/auth/google/callback?error=access_denied&state={q['state']}"))
        self.assertEqual(frag["error"], "cancelled")
        # the state was spent by the cancel
        self.assertEqual(self.fragment(self.location(f"/auth/google/callback?code=x&state={q['state']}"))["error"], "expired")
        self.assertEqual(self.exchanged, [])

    def test_failed_exchange_and_closed_account_are_refused(self):
        self.google = ValueError("email not verified")
        q = self.start()
        self.assertEqual(self.fragment(self.location(f"/auth/google/callback?code=c&state={q['state']}"))["error"], "failed")
        self.google = {"email": "dev", "name": "x"}  # not an email
        q = self.start()
        self.assertEqual(self.fragment(self.location(f"/auth/google/callback?code=c&state={q['state']}"))["error"], "failed")
        self.google = {"email": "carol@example.com", "name": "Carol"}
        token = self.sign_in()["token"]
        org_store.set_user_active(self.project, "carol@example.com", False, "CEO")
        self.assertEqual(self.call("GET", "me", token=token)[0], 401)
        q = self.start()
        self.assertEqual(self.fragment(self.location(f"/auth/google/callback?code=c&state={q['state']}"))["error"], "disabled")

    def test_start_sets_a_browser_binding_cookie(self):
        self.start()
        c = self.last_set_cookie
        self.assertTrue(c.startswith(app.OAUTH_COOKIE + "="), c)
        for attr in ("HttpOnly", "SameSite=Lax", f"Path={app.GOOGLE_CALLBACK_PATH}", "Max-Age=600"):
            self.assertIn(attr, c)
        self.assertGreaterEqual(len(self.bind), 32)

    def test_login_csrf_callback_from_another_browser_is_refused(self):
        # the attacker starts sign-in in their own browser and sends the callback link (their
        # state + their code) to the victim, whose browser has no binding cookie
        q = self.start()
        frag = self.fragment(self.location(f"/auth/google/callback?code=g-code&state={q['state']}", jar=False))
        self.assertEqual(frag["error"], "expired")
        self.assertNotIn("code", frag)
        self.assertEqual(self.exchanged, [])          # the attacker's code was never redeemed
        # a wrong cookie is refused too, and the state is spent either way
        q = self.start()
        self.bind = "x" * 43
        frag = self.fragment(self.location(f"/auth/google/callback?code=g-code&state={q['state']}"))
        self.assertEqual(frag["error"], "expired")
        self.assertEqual(self.exchanged, [])

    def test_callback_clears_the_binding_cookie(self):
        q = self.start()
        self.fragment(self.location(f"/auth/google/callback?code=g-code&state={q['state']}"))
        self.assertIn("Max-Age=0", self.last_set_cookie)
        self.assertIsNone(self.bind)

    def test_account_routes_need_a_session_not_an_access_key(self):
        self.assertEqual(self.call("GET", "me")[0], 401)
        self.assertEqual(self.call("GET", "me", token=self.key)[0], 401)
        self.assertEqual(self.call("POST", "keys", {"label": "x", "purpose": "web"}, token=self.key)[0], 401)

    def test_bad_input_and_other_origins(self):
        token = self.sign_in()["token"]
        self.assertEqual(self.call("POST", "keys", {"label": "x", "purpose": "root"}, token)[0], 409)
        self.assertEqual(self.call("POST", "keys", {"label": 5, "purpose": "web"}, token)[0], 400)
        self.assertEqual(self.call("POST", "keys/revoke", {}, token)[0], 400)
        self.assertEqual(self.call("POST", "nope", {}, token)[0], 404)
        self.assertEqual(self.call("POST", "session", {"code": 1})[0], 401)
        status, _, _ = self.req("GET", "/api/account/config", headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        status, headers, _ = self.req("OPTIONS", "/api/account/keys", headers={
            "Origin": HUB, "Access-Control-Request-Method": "POST"})
        self.assertEqual((status, headers.get("Access-Control-Allow-Origin")), (204, HUB))
        self.assertEqual(self.req("POST", "/auth/google/start")[0], 405)


class AccountGatewayNotConfiguredTests(Base):
    env = {"GOOGLE_REDIRECT_URI": "http://core.lcacode.com/auth/google/callback"}  # no id, not https

    def test_off_until_configured(self):
        status, _, data = self.req("GET", "/api/account/config", headers={"Origin": HUB})
        self.assertEqual((status, json.loads(data)), (200, {"google": False}))
        status, headers, _ = self.req("GET", "/auth/google/start?return=workspace")
        frag = dict(urllib.parse.parse_qsl(headers["Location"].split("#/signin?", 1)[1]))
        self.assertEqual(frag, {"error": "not_configured", "return": "workspace"})


if __name__ == "__main__":
    unittest.main()
