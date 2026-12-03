"""app/key_issuance.issue_signed: HMAC-signed key issuance for the subscription service."""

from __future__ import annotations

import json
import secrets
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import org_store  # noqa: E402
from app import key_issuance as ki  # noqa: E402

SECRET = "s" * 40
NOW = 1_800_000_000.0


class IssuanceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        org_store.create_user(self.root, "boss", "pw-123456789", "CEO")
        ki._seen.clear()

    def tearDown(self):
        self._tmp.cleanup()

    def req(self, email="new@example.com", tier="free", ts=NOW, nonce=None, secret=SECRET,
            env=None, sig=None, body=None):
        if body is None:
            body = json.dumps({"email": email, "tier": tier, "ts": ts,
                               "nonce": nonce or secrets.token_urlsafe(16)}).encode()
        headers = {"X-LCA-Signature": sig if sig is not None else ki.sign(secret, body)}
        return ki.issue_signed(self.root, body, headers,
                               env={ki.SECRET_ENV: SECRET} if env is None else env,
                               clock=lambda: NOW)

    def test_issues_key_for_new_user(self):
        r = self.req(tier="paid")
        self.assertEqual(r["status"], 201)
        key = r["body"]["key"]
        rec = org_store.verify_api_key(self.root, key)
        self.assertEqual((rec["owner"], rec["role"], rec["tier"]), ("new@example.com", "USER", "paid"))
        self.assertEqual(r["headers"]["Cache-Control"], "no-store")

    def test_existing_user_gets_another_key(self):
        self.assertEqual(self.req()["status"], 201)
        self.assertEqual(self.req()["status"], 201)
        self.assertEqual(len(org_store.list_api_keys(self.root)), 2)

    def test_secret_missing_or_short_disables(self):
        self.assertEqual(self.req(env={})["status"], 503)
        self.assertEqual(self.req(env={ki.SECRET_ENV: "short"})["status"], 503)

    def test_bad_signature(self):
        self.assertEqual(self.req(secret="x" * 40)["status"], 401)
        self.assertEqual(self.req(sig="")["status"], 401)
        self.assertEqual(org_store.list_api_keys(self.root), [])

    def test_stale_and_future_timestamps(self):
        self.assertEqual(self.req(ts=NOW - 301)["body"]["error"], "stale_request")
        self.assertEqual(self.req(ts=NOW + 301)["body"]["error"], "stale_request")
        self.assertEqual(self.req(ts="now")["body"]["error"], "stale_request")

    def test_replayed_nonce(self):
        nonce = secrets.token_urlsafe(16)
        self.assertEqual(self.req(nonce=nonce)["status"], 201)
        self.assertEqual(self.req(nonce=nonce)["body"]["error"], "replayed_request")

    def test_bad_inputs(self):
        self.assertEqual(self.req(email="nope")["body"]["error"], "bad_email")
        self.assertEqual(self.req(tier="gold")["body"]["error"], "bad_tier")
        self.assertEqual(self.req(nonce="short")["body"]["error"], "bad_nonce")
        self.assertEqual(self.req(body=b"[1]")["body"]["error"], "bad_json")
        self.assertEqual(self.req(body=b"x" * 5000)["status"], 413)

    def test_never_issues_for_admin_or_ceo(self):
        self.assertEqual(self.req(email="boss")["body"]["error"], "bad_email")
        org_store.create_user(self.root, "ops@example.com", "pw-123456789", "ADMIN",
                              created_by_role="CEO")
        self.assertEqual(self.req(email="ops@example.com")["body"]["error"], "account_not_eligible")

    def test_disabled_user_refused(self):
        self.req(email="gone@example.com")
        org_store.set_user_active(self.root, "gone@example.com", False, actor_role="CEO")
        self.assertEqual(self.req(email="gone@example.com")["body"]["error"], "account_disabled")

    def test_refuses_to_bootstrap(self):
        with tempfile.TemporaryDirectory() as empty:
            body = json.dumps({"email": "a@b.co", "tier": "free", "ts": NOW,
                               "nonce": secrets.token_urlsafe(16)}).encode()
            r = ki.issue_signed(Path(empty), body, {"X-LCA-Signature": ki.sign(SECRET, body)},
                                env={ki.SECRET_ENV: SECRET}, clock=lambda: NOW)
            self.assertEqual(r["body"]["error"], "core_not_bootstrapped")
            self.assertTrue(org_store.bootstrap_needed(Path(empty)))


if __name__ == "__main__":
    unittest.main()
