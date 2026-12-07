"""F5b PR 2: prepaid credit — wallets, the append-only ledger, and the credit hold/debit inside the
F3 quota flow (reserve → settle | release). Store-level; the gateway is tested in test_wallet_gateway.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import org_store  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_backend_hardening import HI, Base  # noqa: E402

PRICE = 10          # satang per 1,000 tokens
NOW = 1_800_000_000_000
USAGE = {"prompt_tokens": 300, "completion_tokens": 200}   # 500 tokens -> 5 satang


class WalletStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        org_store.init_storage(self.root)
        self.ann = org_store.create_or_update_google_user(self.root, "ann@example.com", "Ann")["username"]
        self.key = org_store.create_account_key(self.root, self.ann, "laptop", "terminal")["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def topup(self, satang=1_000, ref="r1"):
        return org_store.wallet_topup(self.root, self.ann, satang, ref, now_ms=NOW)

    def reserve(self, estimate=1_000, price=PRICE):
        return org_store.quota_reserve(self.root, self.key, estimate, now_ms=NOW, credit_satang_per_1k=price)

    def settle(self, reservation, price=PRICE, usage=USAGE):
        return org_store.quota_settle(self.root, reservation, self.ann, "free", "m", usage,
                                      now_ms=NOW + 1, credit_satang_per_1k=price)

    def test_cost_rounds_up(self):
        self.assertEqual(org_store.credit_cost(0, PRICE), 0)
        self.assertEqual(org_store.credit_cost(1, PRICE), 1)
        self.assertEqual(org_store.credit_cost(1_000, PRICE), 10)
        self.assertEqual(org_store.credit_cost(1_001, PRICE), 11)
        self.assertEqual(org_store.credit_cost(5_000, 0), 0)

    def test_topup_is_idempotent_and_validated(self):
        self.assertEqual(self.topup(), {"applied": True, "balance_satang": 1_000})
        self.assertEqual(self.topup(), {"applied": False, "balance_satang": 1_000})
        self.assertEqual(self.topup(ref="r2")["balance_satang"], 2_000)
        for bad in ((0, "x"), (-5, "x"), (5, ""), (True, "x")):
            with self.assertRaises(ValueError):
                org_store.wallet_topup(self.root, self.ann, *bad)
        with self.assertRaises(ValueError):
            org_store.wallet_topup(self.root, "nobody@example.com", 5, "x")
        adj = org_store.wallet_topup(self.root, self.ann, -500, "fix-1", reason="adjust", now_ms=NOW)
        self.assertEqual(adj["balance_satang"], 1_500)

    def test_billing_off_charges_nothing(self):
        held = self.reserve(price=0)
        self.assertTrue(held["ok"])
        self.assertIsNone(held["credit"])
        self.settle(held["reservation"], price=0)
        self.assertEqual(org_store.account_wallet(self.root, self.ann)["history"], [])

    def test_no_wallet_or_too_little_credit_is_refused(self):
        held = self.reserve()
        self.assertEqual((held["ok"], held["blocked_by"], held["credit"]), (False, "credit", None))
        self.topup(5)   # estimate 1,000 tokens needs 10 satang
        held = self.reserve()
        self.assertEqual((held["ok"], held["blocked_by"]), (False, "credit"))
        self.assertEqual(held["credit"]["available_satang"], 5)

    def test_settle_debits_real_tokens_once(self):
        self.topup()
        held = self.reserve()
        self.assertTrue(held["ok"])
        self.assertEqual(held["credit"]["held_satang"], 10)
        self.assertEqual(held["credit"]["available_satang"], 990)
        done = self.settle(held["reservation"])
        self.assertEqual(done["credit"], {"balance_satang": 995, "held_satang": 0, "available_satang": 995})
        with self.assertRaises(ValueError):     # the reservation is gone: no second debit
            self.settle(held["reservation"])
        w = org_store.account_wallet(self.root, self.ann)
        self.assertEqual([(h["reason"], h["delta_satang"], h["tokens"]) for h in w["history"]],
                         [("chat", -5, 500), ("topup", 1_000, None)])
        self.assertEqual(w["history"][0]["key_label"], "laptop")

    def test_release_frees_the_hold_without_a_charge(self):
        self.topup(10)
        held = self.reserve()
        self.assertTrue(held["ok"])
        self.assertFalse(self.reserve()["ok"])      # all 10 satang are held
        self.assertTrue(org_store.quota_release(self.root, held["reservation"], now_ms=NOW))
        self.assertEqual(org_store.account_wallet(self.root, self.ann, now_ms=NOW)["available_satang"], 10)
        self.assertTrue(self.reserve()["ok"])

    def test_undelivered_answer_is_refunded_once(self):
        self.topup()
        done = self.settle(self.reserve()["reservation"])
        self.assertTrue(org_store.refund_chat_credit(self.root, done["event_id"]))
        self.assertFalse(org_store.refund_chat_credit(self.root, done["event_id"]))
        self.assertEqual(org_store.account_wallet(self.root, self.ann)["balance_satang"], 1_000)
        self.assertFalse(org_store.refund_chat_credit(self.root, 999_999))

    def test_admin_issued_keys_are_never_charged(self):
        admin_key = org_store.create_api_key(self.root, self.ann, "free", "CEO")["key_id"]
        held = org_store.quota_reserve(self.root, admin_key, 1_000, now_ms=NOW, credit_satang_per_1k=PRICE)
        self.assertTrue(held["ok"])
        self.assertIsNone(held["credit"])

    def test_key_usage_is_per_key_and_owner_only(self):
        self.topup()
        self.settle(self.reserve()["reservation"])
        u = org_store.account_key_usage(self.root, self.ann, self.key)
        self.assertEqual(u["totals"], {"requests": 1, "tokens": 500, "satang": 5})
        self.assertEqual(u["events"][0]["satang"], 5)
        self.assertEqual(u["key"]["label"], "laptop")
        bob = org_store.create_or_update_google_user(self.root, "bob@example.com", "Bob")["username"]
        self.assertIsNone(org_store.account_key_usage(self.root, bob, self.key))

    def test_ledger_is_append_only_in_schema(self):
        with org_store.db.read_txn(self.root) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(ledger)")}
            idx = [r[1] for r in conn.execute("PRAGMA index_list(ledger)") if r[2]]
        self.assertIn("idempotency_key", cols)
        self.assertTrue(idx, "idempotency_key must be UNIQUE")


class WalletCliTests(unittest.TestCase):
    def test_topup_cli_is_repeatable_and_shows_the_balance(self):
        import contextlib
        import io
        import json
        sys.path.insert(0, str(ROOT / "scripts"))
        import wallet_topup
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            org_store.init_storage(root)
            org_store.create_or_update_google_user(root, "ann@example.com", "Ann")

            def run(*args):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = wallet_topup.main([*args, "--data-dir", str(root)])
                return code, json.loads(out.getvalue())

            self.assertEqual(run("Ann@Example.com", "2500", "--ref", "R1")[1]["balance_satang"], 2500)
            code, again = run("ann@example.com", "2500", "--ref", "R1")
            self.assertEqual((code, again["applied"], again["balance_satang"]), (0, False, 2500))
            self.assertEqual(run("ann@example.com", "-100", "--ref", "R2")[0], 1)
            self.assertEqual(run("ann@example.com", "-100", "--ref", "R2", "--adjust")[1]["balance_satang"], 2400)
            self.assertEqual(len(run("ann@example.com", "--show")[1]["history"]), 2)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(wallet_topup.main(["ann@example.com", "5", "--ref", "x",
                                                    "--data-dir", str(root / "missing")]), 1)


class WalletGatewayTests(Base):
    env = {"LCA_CREDIT_SATANG_PER_1K": str(PRICE)}
    HUB = "https://lcacode.com"

    def setUp(self):
        super().setUp()
        self.ann = org_store.create_or_update_google_user(self.project, "ann@example.com", "Ann")["username"]
        made = org_store.create_account_key(self.project, self.ann, "laptop", "terminal")
        self.acct_key, self.acct_key_id = made["key"], made["id"]
        self.token = org_store.create_account_session(self.project, self.ann)["token"]

    def account_chat(self):
        status, _, data = self.chat(HI, {"Authorization": f"Bearer {self.acct_key}"})
        return status, json.loads(data or b"{}")

    def account(self, method, route, body=None):
        status, _, data = self.req(method, "/api/account/" + route,
                                   json.dumps(body) if body is not None else None,
                                   {"Origin": self.HUB, "Content-Type": "application/json",
                                    "Authorization": f"Bearer {self.token}"})
        try:
            return status, json.loads(data or b"{}")
        except ValueError:
            return status, {}

    def test_no_credit_is_402_and_the_model_is_not_called(self):
        status, body = self.account_chat()
        self.assertEqual((status, body["error"], body["price_satang_per_1k"]), (402, "insufficient_credit", PRICE))
        self.assertEqual(self.calls, [])

    def test_chat_debits_the_wallet_and_reports_the_balance(self):
        org_store.wallet_topup(self.project, self.ann, 10_000, "r1")
        status, body = self.account_chat()
        self.assertEqual(status, 200, body)
        self.assertLess(body["credit"]["balance_satang"], 10_000)
        self.assertEqual(body["credit"]["held_satang"], 0)
        status, w = self.account("GET", "wallet")
        self.assertEqual((status, w["billing"], w["price_satang_per_1k"]), (200, True, PRICE))
        self.assertEqual([h["reason"] for h in w["wallet"]["history"]], ["chat", "topup"])
        status, u = self.account("POST", "usage", {"key": self.acct_key_id})
        self.assertEqual((status, u["usage"]["totals"]["requests"]), (200, 1))
        self.assertGreater(u["usage"]["totals"]["satang"], 0)

    def test_failed_model_gives_the_hold_back(self):
        org_store.wallet_topup(self.project, self.ann, 10_000, "r1")

        def down(*_a, **_k):
            raise RuntimeError("ollama down")
        self.gw.generate = down
        self.assertEqual(self.account_chat()[0], 502)
        wallet = self.account("GET", "wallet")[1]["wallet"]
        self.assertEqual((wallet["balance_satang"], wallet["held_satang"], wallet["available_satang"]),
                         (10_000, 0, 10_000))
        self.assertEqual([h["reason"] for h in wallet["history"]], ["topup"])

    def test_admin_key_still_free_and_usage_is_owner_only(self):
        self.assertEqual(self.chat(HI)[0], 200)                       # the admin-issued key
        self.assertEqual(self.account("POST", "usage", {"key": self.key_id})[0], 404)
        self.assertEqual(self.account("POST", "usage", {})[0], 400)
        self.assertEqual(self.account("POST", "wallet", {})[0], 405)

    def test_wallet_needs_a_session(self):
        self.token = "lca_s_nope"
        self.assertEqual(self.account("GET", "wallet")[0], 401)


class CreditOffGatewayTests(Base):
    def test_default_price_is_zero_so_account_keys_are_not_charged(self):
        ann = org_store.create_or_update_google_user(self.project, "ann@example.com", "Ann")["username"]
        key = org_store.create_account_key(self.project, ann, "x", "web")["key"]
        status, _, data = self.chat(HI, {"Authorization": f"Bearer {key}"})
        self.assertEqual(status, 200)
        self.assertNotIn("credit", json.loads(data))
        self.assertEqual(self.gw.credit_price, 0)


if __name__ == "__main__":
    unittest.main()
