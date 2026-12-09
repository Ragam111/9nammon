"""Daily request limit on the legacy server.py chat path (has_quota / consume_quota / refund_quota).

A Google-account key (purpose set) made before #303 stores daily_limit 100. The gateway's
quota_reserve already counts it per account bucket against TIER_DAILY_LIMIT[plan tier] (1000
for free); server.py must do the same. An admin-issued key (purpose NULL) keeps its own stored
daily_limit.
"""
from __future__ import annotations

import http.client
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from localserver import LocalHTTPServer  # noqa: E402

import server  # noqa: E402
from app import db, model_backend, org_store  # noqa: E402

MASTER = "master-secret-token"
FREE = org_store.TIER_DAILY_LIMIT["free"]


class _Store(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        org_store.init_storage(self.root)
        self.ann = org_store.create_or_update_google_user(self.root, "ann@example.com", "Ann")["username"]

    def tearDown(self):
        self._tmp.cleanup()

    def sql(self, query, params=()):
        conn = sqlite3.connect(db.db_path(self.root))
        try:
            conn.execute(query, params)
            conn.commit()
        finally:
            conn.close()

    def pre303_key(self, purpose="terminal", used=0):
        """An account key as #303 found it: stored daily_limit 100."""
        key = org_store.create_account_key(self.root, self.ann, "old", purpose)
        key["key_id"] = key["id"]
        self.sql("UPDATE org_api_keys SET daily_limit=100, used_today=?, usage_date=? WHERE key_id=?",
                 (used, org_store._today_str(), key["key_id"]))
        return key

    def admin_key(self, used=0):
        """A key an admin issued (purpose NULL), free tier, stored daily_limit 100."""
        org_store.create_user(self.root, "dev", "pw-123456789", "USER", created_by_role="CEO")
        issued = org_store.create_api_key(self.root, "dev", "free", "CEO")
        self.sql("UPDATE org_api_keys SET daily_limit=100, used_today=?, usage_date=? WHERE key_id=?",
                 (used, org_store._today_str(), issued["key_id"]))
        return issued


class AccountDailyStoreTests(_Store):
    def test_pre303_key_is_not_stopped_at_its_stored_100(self):
        key = self.pre303_key(used=100)
        self.assertTrue(org_store.has_quota(self.root, key["key_id"]))
        self.assertEqual(org_store.consume_quota(self.root, key["key_id"]), (True, FREE - 101))

    def test_pre303_key_stops_at_the_bucket_limit(self):
        key = self.pre303_key(used=FREE - 1)
        self.assertEqual(org_store.consume_quota(self.root, key["key_id"]), (True, 0))
        self.assertFalse(org_store.has_quota(self.root, key["key_id"]))
        self.assertEqual(org_store.consume_quota(self.root, key["key_id"]), (False, 0))

    def test_keys_in_one_bucket_share_the_count(self):
        old = self.pre303_key("terminal", used=FREE - 1)
        new = org_store.create_account_key(self.root, self.ann, "new", "agent")
        new["key_id"] = new["id"]
        self.assertTrue(org_store.has_quota(self.root, new["key_id"]))
        self.assertEqual(org_store.consume_quota(self.root, new["key_id"]), (True, 0))
        self.assertFalse(org_store.has_quota(self.root, old["key_id"]))
        self.assertFalse(org_store.has_quota(self.root, new["key_id"]))

    def test_chat_bucket_is_separate_from_api_bucket(self):
        self.pre303_key("terminal", used=FREE)
        web = self.pre303_key("web")
        self.assertTrue(org_store.has_quota(self.root, web["key_id"]))
        self.assertTrue(org_store.consume_quota(self.root, web["key_id"])[0])

    def test_same_view_as_gateway_quota_status(self):
        key = self.pre303_key(used=150)
        daily = org_store.quota_status(self.root, key["key_id"])["daily_requests"]
        self.assertEqual((daily["used"], daily["limit"]), (150, FREE))
        org_store.consume_quota(self.root, key["key_id"])
        self.assertEqual(org_store.quota_status(self.root, key["key_id"])["daily_requests"]["used"], 151)

    def test_paid_plan_is_unlimited_whatever_the_key_stored(self):
        key = self.pre303_key(used=100)
        org_store.set_account_plan(self.root, self.ann, "paid")
        self.assertTrue(org_store.has_quota(self.root, key["key_id"]))
        self.assertEqual(org_store.consume_quota(self.root, key["key_id"]), (True, -1))
        self.assertIs(org_store.refund_quota(self.root, key["key_id"]), org_store.RefundResult.NOTHING)

    def test_refund_returns_one_to_the_bucket(self):
        key = self.pre303_key(used=FREE - 1)
        org_store.consume_quota(self.root, key["key_id"])
        self.assertFalse(org_store.has_quota(self.root, key["key_id"]))
        self.assertIs(org_store.refund_quota(self.root, key["key_id"]), org_store.RefundResult.REFUNDED)
        self.assertTrue(org_store.has_quota(self.root, key["key_id"]))

    def test_revoked_key_has_no_quota(self):
        key = self.pre303_key()
        org_store.revoke_account_key(self.root, self.ann, key["key_id"])
        self.assertFalse(org_store.has_quota(self.root, key["key_id"]))
        self.assertEqual(org_store.consume_quota(self.root, key["key_id"]), (False, 0))

    def test_admin_key_keeps_its_stored_daily_limit(self):
        issued = self.admin_key(used=99)
        self.assertEqual(org_store.consume_quota(self.root, issued["key_id"]), (True, 0))
        self.assertFalse(org_store.has_quota(self.root, issued["key_id"]))
        self.assertEqual(org_store.consume_quota(self.root, issued["key_id"]), (False, 0))


class ServerChatAccountKeyTests(_Store):
    """The pre-#303 free account key through the real server.py /api/chat handler."""

    @classmethod
    def setUpClass(cls):
        cls._generate = model_backend.generate
        model_backend.generate = (
            lambda project_root, model, messages, num_ctx=8192, options=None: "mocked-reply")

    @classmethod
    def tearDownClass(cls):
        model_backend.generate = cls._generate

    def setUp(self):
        super().setUp()
        self.httpd = LocalHTTPServer(("127.0.0.1", 0), server.make_handler(self.root, MASTER))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        super().tearDown()

    def chat(self, raw_key):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/chat", body=json.dumps({"messages": [{"role": "user", "content": "hi"}]}),
                     headers={"X-API-Key": raw_key, "Content-Type": "application/json"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        return resp.status

    def used(self, key_id):
        return org_store.quota_status(self.root, key_id)["daily_requests"]["used"]

    def test_request_101_is_served_and_counted(self):
        key = self.pre303_key(used=100)
        self.assertEqual(self.chat(key["key"]), 200)
        self.assertEqual(self.used(key["key_id"]), 101)

    def test_admin_key_still_stops_at_its_stored_100(self):
        issued = self.admin_key(used=99)
        self.assertEqual(self.chat(issued["key"]), 200)
        self.assertEqual(self.chat(issued["key"]), 429)

    def test_429_once_the_bucket_reaches_the_tier_limit(self):
        key = self.pre303_key(used=FREE - 1)
        self.assertEqual(self.chat(key["key"]), 200)
        self.assertEqual(self.chat(key["key"]), 429)
        self.assertEqual(self.used(key["key_id"]), FREE)


if __name__ == "__main__":
    unittest.main()
