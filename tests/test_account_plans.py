"""Monthly packages (free 20M / paid 50M / max 1000M) shared by every key of one Google
account, and the one-time 5M sign-up bonus that is used only after the monthly cap."""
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


T0 = bkk("2026-12-10 10:00:00")


class AccountPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        org_store.init_storage(self.root)
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE org_meta SET value='0' WHERE name='quota_since_ms'"))
        self.user = org_store.create_or_update_google_user(self.root, "ann@example.com", "Ann")["username"]
        self.k1 = org_store.create_account_key(self.root, self.user, "web", "web")["id"]
        self.k2 = org_store.create_account_key(self.root, self.user, "cli", "terminal")["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def event(self, key: str, tokens: int, at_ms: int = T0 - 3600_000 * 24):
        org_store._write(self.root, lambda c: c.execute(
            "INSERT INTO usage_events(at_ms, key_id, owner, tier, total_tokens, charged_tokens)"
            " VALUES (?,?,?,?,?,?)", (at_ms, key, self.user, "free", tokens, tokens)))

    def status(self, key: str) -> dict:
        return org_store.quota_status(self.root, key, now_ms=T0)

    def test_new_account_is_free_20m_with_a_5m_bonus(self):
        q = self.status(self.k1)
        self.assertEqual(q["monthly"]["limit"], 20_000_000)
        self.assertEqual(q["plan"]["tier"], "free")
        self.assertEqual(q["plan"]["bonus"], {"granted": BONUS, "remaining": BONUS})

    def test_signing_in_again_never_grants_a_second_bonus(self):
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE account_plans SET bonus_used=? WHERE username=?", (BONUS, self.user)))
        org_store.create_or_update_google_user(self.root, "ann@example.com", "Ann")
        self.assertEqual(self.status(self.k1)["plan"]["bonus"]["remaining"], 0)

    def test_all_keys_of_one_account_share_the_quota(self):
        self.event(self.k1, 1_000_000)
        self.event(self.k2, 2_000_000)
        self.assertEqual(self.status(self.k1)["monthly"]["used"], 3_000_000)
        self.assertEqual(self.status(self.k2)["monthly"]["used"], 3_000_000)

    def test_revoking_or_adding_keys_never_resets_usage(self):
        self.event(self.k1, 5_000_000)
        self.assertTrue(org_store.revoke_account_key(self.root, self.user, self.k1))
        k3 = org_store.create_account_key(self.root, self.user, "new", "agent")["id"]
        self.assertEqual(self.status(k3)["monthly"]["used"], 5_000_000)

    def test_one_burst_window_for_the_account(self):
        r = org_store.quota_reserve(self.root, self.k1, 1000, now_ms=T0)
        self.assertTrue(r["ok"])
        q2 = self.status(self.k2)
        self.assertEqual(q2["burst"]["resets_at"], r["quota"]["burst"]["resets_at"])
        self.assertEqual(q2["burst"]["used"], 1000)
        self.assertEqual(q2["daily_requests"]["used"], 1)

    def test_other_accounts_are_not_affected(self):
        other = org_store.create_or_update_google_user(self.root, "bob@example.com", "Bob")["username"]
        kb = org_store.create_account_key(self.root, other, "web", "web")["id"]
        self.event(self.k1, 3_000_000)
        self.assertEqual(self.status(kb)["monthly"]["used"], 0)

    def test_bonus_is_used_only_after_the_monthly_cap(self):
        self.event(self.k1, FREE["monthly"] - 1000)
        r = org_store.quota_reserve(self.root, self.k2, 3000, now_ms=T0)
        self.assertTrue(r["ok"], r)  # past the cap, but the bonus covers it
        out = org_store.quota_settle(self.root, r["reservation"], self.user, "free", "m",
                                     {"prompt_tokens": 2000, "completion_tokens": 1000}, now_ms=T0 + 1)
        self.assertEqual(out["charged_tokens"], 3000)
        self.assertEqual(out["quota"]["plan"]["bonus"]["remaining"], BONUS - 2000)
        row = org_store._read(self.root, "SELECT bonus_tokens FROM usage_events WHERE charged_tokens=3000", one=True)
        self.assertEqual(row[0], 2000)

    def test_cap_plus_bonus_is_the_hard_stop(self):
        self.event(self.k1, FREE["monthly"])
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE account_plans SET bonus_used=? WHERE username=?", (BONUS, self.user)))
        r = org_store.quota_reserve(self.root, self.k2, 100, now_ms=T0)
        self.assertEqual((r["ok"], r["blocked_by"]), (False, "monthly"))

    def test_operator_moves_an_account_to_a_package(self):
        out = org_store.set_account_plan(self.root, self.user, "max")
        self.assertEqual((out["tier"], out["monthly_tokens"]), ("max", 1_000_000_000))
        q = self.status(self.k1)
        self.assertEqual((q["monthly"]["limit"], q["daily_requests"]), (1_000_000_000, None))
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
