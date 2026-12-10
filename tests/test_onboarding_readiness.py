"""Paying-customer readiness: defects found in the 2026-12 onboarding audit.

- a "max" tier key (VALID_TIERS has it, the signed issuance accepts it) must pass the Access Key
  shape check, the tier parameter check and get a paid-size rate bucket;
- the Google internal token must pass the Access Key shape check;
- the signed issuance must refuse a NaN/Infinity ts and a nonce replayed after a restart;
- dropping an undelivered answer's usage event must give the sign-up bonus back.
"""
from __future__ import annotations

import json
import secrets
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import org_store  # noqa: E402
from app import key_issuance as ki  # noqa: E402
from app.tier_params import validate_params  # noqa: E402
from lca_core.access_gate import AccessGate, looks_like_access_key  # noqa: E402
from lca_core.middleware import RATE_LIMITS, TokenBuckets  # noqa: E402

SECRET = "s" * 40
NOW = 1_800_000_000.0


class _Store(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        org_store.create_user(self.root, "boss", "pw-123456789", "CEO")
        ki._seen.clear()

    def tearDown(self):
        self._tmp.cleanup()


class MaxTierKeyTests(_Store):
    def gate(self):
        return AccessGate(lambda raw: org_store.verify_api_key(self.root, raw))

    def test_admin_issued_max_key_passes_the_gate(self):
        key = org_store.create_api_key(self.root, "boss", "max", "CEO")["key"]
        self.assertTrue(looks_like_access_key(key), key[:6])
        d = self.gate().check({"Authorization": f"Bearer {key}"}, "/api/chat")
        self.assertTrue(d.allowed, d.reason)
        self.assertEqual(d.identity["tier"], "max")

    def test_paid_and_free_prefixes_unchanged(self):
        self.assertTrue(org_store.create_api_key(self.root, "boss", "free", "CEO")["key"].startswith("lca_f_"))
        self.assertTrue(org_store.create_api_key(self.root, "boss", "paid", "CEO")["key"].startswith("lca_p_"))
        self.assertTrue(org_store.create_api_key(self.root, "boss", "max", "CEO")["key"].startswith("lca_p_"))

    def test_max_tier_params_are_accepted(self):
        ok, params = validate_params("max", None)
        self.assertTrue(ok, params)
        self.assertEqual(params["max_tokens"], validate_params("paid", None)[1]["max_tokens"])

    def test_max_tier_rate_bucket_is_not_the_free_one(self):
        self.assertEqual(RATE_LIMITS["max"], RATE_LIMITS["paid"])
        self.assertEqual(TokenBuckets()._limit("max"), RATE_LIMITS["paid"])

    def test_every_valid_tier_has_params(self):
        for tier in org_store.VALID_TIERS:
            self.assertTrue(validate_params(tier, None)[0], tier)


class GoogleInternalTokenTests(_Store):
    def test_token_passes_shape_and_verifies(self):
        token = org_store.issue_google_internal_token(self.root, "boss")
        self.assertTrue(looks_like_access_key(token))
        self.assertEqual(org_store.verify_api_key(self.root, token)["tier"], "free")


class IssuanceHardeningTests(_Store):
    def req(self, body: bytes):
        return ki.issue_signed(self.root, body, {"X-LCA-Signature": ki.sign(SECRET, body)},
                               env={ki.SECRET_ENV: SECRET}, clock=lambda: NOW)

    def body(self, nonce=None, tier="paid", email="pay@example.com") -> bytes:
        return json.dumps({"email": email, "tier": tier, "ts": NOW,
                           "nonce": nonce or secrets.token_urlsafe(16)}).encode()

    def test_nan_or_infinite_ts_is_refused(self):
        for const in (b"NaN", b"Infinity", b"-Infinity"):
            body = (b'{"email":"a@example.com","tier":"paid","ts":' + const
                    + b',"nonce":"' + secrets.token_urlsafe(16).encode() + b'"}')
            r = self.req(body)
            self.assertNotEqual(r["status"], 201, const)
        self.assertEqual(org_store.list_api_keys(self.root), [])

    def test_replay_after_restart_is_refused(self):
        body = self.body()
        self.assertEqual(self.req(body)["status"], 201)
        ki._seen.clear()   # the in-memory set is gone after a restart
        r = self.req(body)
        self.assertEqual((r["status"], r["body"]["error"]), (409, "replayed_request"))
        self.assertEqual(len(org_store.list_api_keys(self.root)), 1)   # one payment, one key

    def test_max_tier_issued_key_works(self):
        r = self.req(self.body(tier="max"))
        self.assertEqual(r["status"], 201)
        self.assertTrue(looks_like_access_key(r["body"]["key"]))

    def test_store_failure_fails_closed(self):
        orig = org_store.claim_once

        def broken(*a, **k):
            raise OSError("disk")
        org_store.claim_once = broken
        try:
            r = self.req(self.body())
        finally:
            org_store.claim_once = orig
        self.assertEqual((r["status"], r["body"]["error"]), (503, "store_unavailable"))
        self.assertEqual(org_store.list_api_keys(self.root), [])


class ClaimOnceTests(_Store):
    def test_claim_once_and_expiry(self):
        self.assertTrue(org_store.claim_once(self.root, "x", 1000, 600))
        self.assertFalse(org_store.claim_once(self.root, "x", 1500, 600))
        self.assertTrue(org_store.claim_once(self.root, "x", 1601, 600))   # pruned after keep_ms
        self.assertTrue(org_store.claim_once(self.root, "y", 1601, 600))

    def test_other_org_meta_rows_survive_pruning(self):
        org_store.claim_once(self.root, "x", 10**13, 0)
        self.assertTrue(org_store.store_health(self.root) is not None)
        row = org_store._read(self.root, "SELECT COUNT(*) FROM org_meta WHERE name NOT LIKE 'once:%'", one=True)
        self.assertGreater(row[0], 0)


def bkk(text: str) -> int:
    return int(datetime.fromisoformat(text + "+07:00").timestamp() * 1000)


T0 = bkk("2026-12-10 10:00:00")


class BonusRefundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        org_store.init_storage(self.root)
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE org_meta SET value='0' WHERE name='quota_since_ms'"))
        self.user = org_store.create_or_update_google_user(self.root, "ann@example.com", "Ann")["username"]
        self.key = org_store.create_account_key(self.root, self.user, "cli", "terminal")["id"]
        weekly = org_store.TIER_TOKEN_LIMITS["free"]["weekly"]
        org_store._write(self.root, lambda c: c.execute(
            "INSERT INTO usage_events(at_ms, key_id, owner, tier, total_tokens, charged_tokens)"
            " VALUES (?,?,?,?,?,?)", (T0 - 3600_000, self.key, self.user, "free", weekly, weekly)))

    def tearDown(self):
        self.tmp.cleanup()

    def bonus_left(self) -> int:
        return org_store.quota_status(self.root, self.key, now_ms=T0 + 10)["plan"]["bonus"]["remaining"]

    def test_dropped_event_gives_the_bonus_back(self):
        before = self.bonus_left()
        r = org_store.quota_reserve(self.root, self.key, 3000, now_ms=T0)
        self.assertTrue(r["ok"], r)
        out = org_store.quota_settle(self.root, r["reservation"], self.user, "free", "m",
                                     {"prompt_tokens": 2000, "completion_tokens": 1000}, now_ms=T0 + 1)
        self.assertEqual(self.bonus_left(), before - 3000)
        self.assertTrue(org_store.drop_usage_event(self.root, out["event_id"]))
        self.assertEqual(self.bonus_left(), before)
        self.assertFalse(org_store.drop_usage_event(self.root, out["event_id"]))   # once only
        self.assertEqual(self.bonus_left(), before)


if __name__ == "__main__":
    unittest.main()
