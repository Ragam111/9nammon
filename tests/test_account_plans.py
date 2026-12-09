"""Weekly packages per Google account, split in two buckets: "chat" (web keys, the hub's
Chat AI) and "api" (terminal and agent keys), free 50M + 50M a week, resetting Wednesday 15:00
Asia/Bangkok. Each bucket is shared by its keys and never counts against the other. The one-time
5M sign-up bonus is the account's, shared by both buckets, used only past a bucket's weekly cap."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import org_store  # noqa: E402

FREE = org_store.TIER_TOKEN_LIMITS["free"]
BONUS = org_store.ACCOUNT_BONUS_TOKENS


def bkk(text: str) -> int:
    return int(datetime.fromisoformat(text + "+07:00").timestamp() * 1000)


T0 = bkk("2026-12-10 10:00:00")  # Thursday; this quota week began Wed 2026-12-09 15:00


class AccountPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        org_store.init_storage(self.root)
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE org_meta SET value='0' WHERE name='quota_since_ms'"))
        self.user = org_store.create_or_update_google_user(self.root, "ann@example.com", "Ann")["username"]
        self.k1 = org_store.create_account_key(self.root, self.user, "web", "web")["id"]          # chat
        self.k2 = org_store.create_account_key(self.root, self.user, "cli", "terminal")["id"]    # api

    def tearDown(self):
        self.tmp.cleanup()

    def event(self, key: str, tokens: int, at_ms: int = T0 - 3600_000):
        org_store._write(self.root, lambda c: c.execute(
            "INSERT INTO usage_events(at_ms, key_id, owner, tier, total_tokens, charged_tokens)"
            " VALUES (?,?,?,?,?,?)", (at_ms, key, self.user, "free", tokens, tokens)))

    def status(self, key: str) -> dict:
        return org_store.quota_status(self.root, key, now_ms=T0)

    def test_new_account_is_free_50m_chat_plus_50m_api_with_a_5m_bonus(self):
        chat, api = self.status(self.k1), self.status(self.k2)
        self.assertEqual((chat["weekly"]["limit"], api["weekly"]["limit"]), (50_000_000, 50_000_000))
        self.assertEqual((chat["plan"]["bucket"], api["plan"]["bucket"]), ("chat", "api"))
        self.assertEqual(chat["plan"]["tier"], "free")
        self.assertEqual(chat["plan"]["bonus"], {"granted": BONUS, "remaining": BONUS})
        self.assertEqual(chat["weekly"]["resets_at"], "2026-12-16T15:00:00+07:00")
        self.assertEqual((chat["burst"]["limit"], api["burst"]["limit"]), (2_000_000, 2_000_000))
        self.assertEqual((chat["daily_requests"]["limit"], api["daily_requests"]["limit"]), (1000, 1000))

    def test_the_advertised_50m_a_week_is_reachable_per_bucket(self):
        # the 5-hour burst, the daily request cap and the weekly cap together must allow 50M
        burst, daily = FREE["burst"], org_store.TIER_DAILY_LIMIT["free"]
        windows_a_week = 7 * 24 // 5   # whole 5-hour windows in a week
        self.assertGreaterEqual(burst * windows_a_week, FREE["weekly"])
        per_request = -(-FREE["weekly"] // (daily * 7))  # tokens per request needed at the daily cap
        self.assertLessEqual(per_request, burst)

    def test_signing_in_again_never_grants_a_second_bonus(self):
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE account_plans SET bonus_used=? WHERE username=?", (BONUS, self.user)))
        org_store.create_or_update_google_user(self.root, "ann@example.com", "Ann")
        self.assertEqual(self.status(self.k1)["plan"]["bonus"]["remaining"], 0)

    def test_keys_of_one_bucket_share_the_quota(self):
        k3 = org_store.create_account_key(self.root, self.user, "bot", "agent")["id"]  # api too
        self.event(self.k2, 1_000_000)
        self.event(k3, 2_000_000)
        self.assertEqual(self.status(self.k2)["weekly"]["used"], 3_000_000)
        self.assertEqual(self.status(k3)["weekly"]["used"], 3_000_000)
        w2 = org_store.create_account_key(self.root, self.user, "web 2", "web")["id"]  # chat too
        self.event(self.k1, 400)
        self.event(w2, 600)
        self.assertEqual(self.status(w2)["weekly"]["used"], 1000)

    def test_chat_use_never_reduces_the_api_bucket(self):
        self.event(self.k1, 7_000_000)
        self.assertEqual(self.status(self.k1)["weekly"]["used"], 7_000_000)
        self.assertEqual(self.status(self.k2)["weekly"]["used"], 0)
        r = org_store.quota_reserve(self.root, self.k1, 1000, now_ms=T0)
        self.assertTrue(r["ok"], r)
        api = self.status(self.k2)
        self.assertEqual((api["weekly"]["used"], api["burst"]["used"], api["daily_requests"]["used"]), (0, 0, 0))

    def test_api_use_never_reduces_the_chat_bucket(self):
        self.event(self.k2, 9_000_000)
        self.assertEqual(self.status(self.k1)["weekly"]["used"], 0)
        r = org_store.quota_reserve(self.root, self.k2, 1000, now_ms=T0)
        self.assertTrue(r["ok"], r)
        chat = self.status(self.k1)
        self.assertEqual((chat["weekly"]["used"], chat["burst"]["used"], chat["daily_requests"]["used"]), (0, 0, 0))

    def test_a_full_bucket_does_not_block_the_other(self):
        self.event(self.k2, FREE["weekly"])
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE account_plans SET bonus_used=? WHERE username=?", (BONUS, self.user)))
        blocked = org_store.quota_reserve(self.root, self.k2, 100, now_ms=T0)
        self.assertEqual((blocked["ok"], blocked["blocked_by"]), (False, "weekly"))
        self.assertTrue(org_store.quota_reserve(self.root, self.k1, 100, now_ms=T0)["ok"])

    def test_revoking_or_adding_keys_never_resets_usage(self):
        self.event(self.k1, 5_000_000)
        self.event(self.k2, 4_000_000)
        self.assertTrue(org_store.revoke_account_key(self.root, self.user, self.k1))
        self.assertTrue(org_store.revoke_account_key(self.root, self.user, self.k2))
        w = org_store.create_account_key(self.root, self.user, "web again", "web")["id"]
        a = org_store.create_account_key(self.root, self.user, "new", "agent")["id"]
        self.assertEqual(self.status(w)["weekly"]["used"], 5_000_000)
        self.assertEqual(self.status(a)["weekly"]["used"], 4_000_000)
        self.assertEqual(self.status(w)["weekly"]["limit"], FREE["weekly"])  # still one bucket's cap

    def test_one_burst_window_per_bucket(self):
        r = org_store.quota_reserve(self.root, self.k2, 1000, now_ms=T0)
        self.assertTrue(r["ok"])
        k3 = org_store.create_account_key(self.root, self.user, "bot", "agent")["id"]
        q3 = self.status(k3)
        self.assertEqual(q3["burst"]["resets_at"], r["quota"]["burst"]["resets_at"])
        self.assertEqual(q3["burst"]["used"], 1000)
        self.assertEqual(q3["daily_requests"]["used"], 1)
        chat = self.status(self.k1)
        self.assertEqual((chat["burst"]["resets_at"], chat["burst"]["used"]), (None, 0))

    def test_other_accounts_are_not_affected(self):
        other = org_store.create_or_update_google_user(self.root, "bob@example.com", "Bob")["username"]
        kb = org_store.create_account_key(self.root, other, "web", "web")["id"]
        self.event(self.k1, 3_000_000)
        self.assertEqual(self.status(kb)["weekly"]["used"], 0)

    def test_bonus_is_used_only_after_the_weekly_cap(self):
        self.event(self.k2, FREE["weekly"] - 1000)
        r = org_store.quota_reserve(self.root, self.k2, 3000, now_ms=T0)
        self.assertTrue(r["ok"], r)  # past the cap, but the bonus covers it
        out = org_store.quota_settle(self.root, r["reservation"], self.user, "free", "m",
                                     {"prompt_tokens": 2000, "completion_tokens": 1000}, now_ms=T0 + 1)
        self.assertEqual(out["charged_tokens"], 3000)
        self.assertEqual(out["quota"]["plan"]["bonus"]["remaining"], BONUS - 2000)
        row = org_store._read(self.root, "SELECT bonus_tokens FROM usage_events WHERE charged_tokens=3000", one=True)
        self.assertEqual(row[0], 2000)
        # the bonus is the account's: the chat bucket sees what is left, its own week is untouched
        chat = self.status(self.k1)
        self.assertEqual((chat["plan"]["bonus"]["remaining"], chat["weekly"]["used"]), (BONUS - 2000, 0))

    def test_both_buckets_cannot_reserve_the_same_bonus(self):
        # both buckets at their weekly cap, 100k bonus left: only one 100k reservation fits
        self.event(self.k1, FREE["weekly"])
        self.event(self.k2, FREE["weekly"])
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE account_plans SET bonus_used=? WHERE username=?", (BONUS - 100_000, self.user)))
        chat = org_store.quota_reserve(self.root, self.k1, 100_000, now_ms=T0)
        self.assertTrue(chat["ok"], chat)
        api = org_store.quota_reserve(self.root, self.k2, 100_000, now_ms=T0)
        self.assertEqual((api["ok"], api["blocked_by"]), (False, "weekly"))
        self.assertEqual(api["quota"]["plan"]["bonus"]["remaining"], 0)
        # a smaller one still fails (nothing left); releasing the chat hold frees the bonus again
        self.assertFalse(org_store.quota_reserve(self.root, self.k2, 1, now_ms=T0)["ok"])
        org_store.quota_release(self.root, chat["reservation"])
        self.assertTrue(org_store.quota_reserve(self.root, self.k2, 100_000, now_ms=T0)["ok"])

    def test_a_hold_under_the_cap_does_not_use_the_bonus(self):
        self.event(self.k2, FREE["weekly"])
        self.assertTrue(org_store.quota_reserve(self.root, self.k1, 100_000, now_ms=T0)["ok"])
        self.assertEqual(self.status(self.k2)["plan"]["bonus"]["remaining"], BONUS)

    def test_cap_plus_bonus_is_the_hard_stop(self):
        self.event(self.k1, FREE["weekly"])
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE account_plans SET bonus_used=? WHERE username=?", (BONUS, self.user)))
        r = org_store.quota_reserve(self.root, self.k1, 100, now_ms=T0)
        self.assertEqual((r["ok"], r["blocked_by"]), (False, "weekly"))
        self.assertEqual(r["quota"]["weekly"]["resets_at"], "2026-12-16T15:00:00+07:00")

    def test_the_week_resets_wednesday_15_00_bangkok(self):
        before, at = bkk("2026-12-16 14:59:59"), bkk("2026-12-16 15:00:00")
        self.event(self.k1, FREE["weekly"])
        self.event(self.k2, FREE["weekly"])
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE account_plans SET bonus_used=? WHERE username=?", (BONUS, self.user)))
        for key in (self.k1, self.k2):
            r = org_store.quota_reserve(self.root, key, 100, now_ms=before)
            self.assertEqual((r["ok"], r["blocked_by"]), (False, "weekly"))
            q = org_store.quota_status(self.root, key, now_ms=at)
            self.assertEqual((q["weekly"]["used"], q["weekly"]["resets_at"]),
                             (0, "2026-12-23T15:00:00+07:00"))
            self.assertTrue(org_store.quota_reserve(self.root, key, 100, now_ms=at)["ok"])

    def test_operator_moves_an_account_to_a_package(self):
        out = org_store.set_account_plan(self.root, self.user, "max")
        self.assertEqual((out["tier"], out["weekly_tokens_per_bucket"]), ("max", 1_000_000_000))
        for key in (self.k1, self.k2):
            q = self.status(key)
            self.assertEqual((q["weekly"]["limit"], q["daily_requests"]), (1_000_000_000, None))
        self.assertEqual(out["bonus"]["remaining"], BONUS)  # kept
        with self.assertRaises(ValueError):
            org_store.set_account_plan(self.root, self.user, "gold")
        with self.assertRaises(ValueError):
            org_store.set_account_plan(self.root, "nobody@example.com", "paid")

    def test_cli_sets_and_shows_a_plan_without_secrets(self):
        script = ROOT / "scripts" / "account_plan.py"
        out = subprocess.run([sys.executable, str(script), "--data-dir", str(self.root),
                              "set", self.user, "paid"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('"tier": "paid"', out.stdout)
        self.assertNotIn("lca_", out.stdout)
        bad = subprocess.run([sys.executable, str(script), "--data-dir", str(self.root),
                              "set", self.user, "gold"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()
