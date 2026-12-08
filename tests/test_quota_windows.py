"""F3 Hybrid Dual-Window Quota: 5-hour burst window + monthly window (the 1st, 00:00 Bangkok)
+ free daily request cap, reserve/settle/release, telemetry, rollover, and the gateway wiring.

Times are passed in explicitly (now_ms) so window edges are exact and independent of the
host's timezone.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import org_store  # noqa: E402
from app import model_backend  # noqa: E402
from test_backend_hardening import HI, Base  # noqa: E402

H = 3600 * 1000
FREE = org_store.TIER_TOKEN_LIMITS["free"]
PAID = org_store.TIER_TOKEN_LIMITS["paid"]


def bkk(text: str) -> int:
    """'2026-12-09 15:00:00' in Asia/Bangkok -> epoch ms."""
    return int(datetime.fromisoformat(text + "+07:00").timestamp() * 1000)


class TimeTests(unittest.TestCase):
    def test_week_starts_wednesday_15_bangkok(self):
        self.assertEqual(org_store.week_start_ms(bkk("2026-12-09 14:59:59")), bkk("2026-12-02 15:00:00"))
        self.assertEqual(org_store.week_start_ms(bkk("2026-12-09 15:00:00")), bkk("2026-12-09 15:00:00"))
        self.assertEqual(org_store.week_start_ms(bkk("2026-12-15 23:59:59")), bkk("2026-12-09 15:00:00"))
        # = Wednesday 08:00 UTC
        self.assertEqual(org_store.week_start_ms(bkk("2026-12-10 01:00:00")),
                         int(datetime.fromisoformat("2026-12-09T08:00:00+00:00").timestamp() * 1000))

    def test_month_starts_on_the_first_bangkok(self):
        self.assertEqual(org_store.month_start_ms(bkk("2026-12-01 00:00:00")), bkk("2026-12-01 00:00:00"))
        self.assertEqual(org_store.month_start_ms(bkk("2026-11-30 23:59:59")), bkk("2026-11-01 00:00:00"))
        self.assertEqual(org_store.next_month_start_ms(bkk("2026-12-31 23:59:59")), bkk("2027-01-01 00:00:00"))
        # = 30 Nov 17:00 UTC
        self.assertEqual(org_store.month_start_ms(bkk("2026-12-01 01:00:00")),
                         int(datetime.fromisoformat("2026-11-30T17:00:00+00:00").timestamp() * 1000))

    def test_host_timezone_does_not_matter(self):
        if not hasattr(time, "tzset"):
            self.skipTest("no tzset on this platform")
        old = os.environ.get("TZ")
        try:
            for tz in ("UTC", "America/Los_Angeles", "Asia/Tokyo"):
                os.environ["TZ"] = tz
                time.tzset()
                self.assertEqual(org_store.week_start_ms(bkk("2026-12-09 15:00:00")), bkk("2026-12-09 15:00:00"))
                self.assertEqual(org_store.next_midnight_ms(bkk("2026-12-06 23:59:59")), bkk("2026-12-07 00:00:00"))
        finally:
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()

    def test_daily_counter_uses_the_bangkok_date(self):
        fake = datetime.fromisoformat("2026-12-06T17:30:00+00:00")  # 00:30 on the 7th in Bangkok
        with mock.patch.object(org_store, "datetime", wraps=datetime) as dt:
            dt.now.side_effect = lambda tz=None: fake.astimezone(tz)
            self.assertEqual(org_store._today_str(), "2026-12-07")


class StoreBase(unittest.TestCase):
    tier = "free"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        org_store.create_user(self.root, "boss", "pw-123456789", "CEO")
        self.key = org_store.create_api_key(self.root, "boss", self.tier, actor_role="CEO")["key_id"]
        # windows count usage from the switch day on; start these tests well before their clocks
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE org_meta SET value='0' WHERE name='quota_since_ms'"))

    def tearDown(self):
        self.tmp.cleanup()

    def event(self, at_ms: int, tokens: int, key: str | None = None):
        org_store._write(self.root, lambda c: c.execute(
            "INSERT INTO usage_events(at_ms, key_id, owner, tier, total_tokens, charged_tokens)"
            " VALUES (?,?,?,?,?,?)", (at_ms, key or self.key, "boss", self.tier, tokens, tokens)))

    def reserve(self, at_ms: int, estimate: int = 1000) -> dict:
        return org_store.quota_reserve(self.root, self.key, estimate, now_ms=at_ms)

    def settle(self, res: dict, at_ms: int, prompt=None, completion=None) -> dict:
        usage = {} if prompt is None else {"prompt_tokens": prompt, "completion_tokens": completion}
        return org_store.quota_settle(self.root, res["reservation"], "boss", self.tier, "m", usage, now_ms=at_ms)


class BurstWindowTests(StoreBase):
    T0 = bkk("2026-12-06 10:00:00")

    def test_no_window_until_the_first_request(self):
        q = org_store.quota_status(self.root, self.key, now_ms=self.T0)
        self.assertEqual(q["burst"], {"used": 0, "limit": FREE["burst"], "percent": 0, "resets_at": None})

    def test_first_request_opens_a_five_hour_window(self):
        r = self.reserve(self.T0, 1000)
        self.assertTrue(r["ok"])
        self.assertEqual(r["quota"]["burst"]["resets_at"], "2026-12-06T15:00:00+07:00")
        self.assertEqual(r["quota"]["burst"]["used"], 1000)  # the reservation counts at once

    def test_window_closes_exactly_at_five_hours(self):
        self.settle(self.reserve(self.T0, 1000), self.T0 + 1000, 300, 200)
        inside = org_store.quota_status(self.root, self.key, now_ms=self.T0 + 5 * H - 1)
        self.assertEqual(inside["burst"]["used"], 500)
        after = org_store.quota_status(self.root, self.key, now_ms=self.T0 + 5 * H)
        self.assertEqual((after["burst"]["used"], after["burst"]["resets_at"]), (0, None))
        r = self.reserve(self.T0 + 5 * H + 60_000, 100)
        self.assertEqual(r["quota"]["burst"]["resets_at"], "2026-12-06T20:01:00+07:00")
        self.assertEqual(r["quota"]["burst"]["used"], 100)  # the old window's 500 no longer count

    def test_full_burst_is_refused_with_its_reset_time(self):
        self.settle(self.reserve(self.T0, 1000), self.T0 + 1, FREE["burst"] - 500, 0)
        r = self.reserve(self.T0 + H, 1000)
        self.assertFalse(r["ok"])
        self.assertEqual(r["blocked_by"], "burst")
        self.assertEqual(r["quota"]["blocked_by"], "burst")
        self.assertEqual(r["quota"]["burst"]["resets_at"], "2026-12-06T15:00:00+07:00")
        self.assertTrue(self.reserve(self.T0 + 5 * H, 1000)["ok"])  # next window

    def test_refusal_takes_nothing(self):
        self.settle(self.reserve(self.T0, 10), self.T0 + 1, FREE["burst"], 0)
        before = org_store.quota_status(self.root, self.key, now_ms=self.T0 + 2)
        self.assertFalse(self.reserve(self.T0 + 2, 10)["ok"])
        after = org_store.quota_status(self.root, self.key, now_ms=self.T0 + 2)
        self.assertEqual(before, after)

    def test_percent_caps_at_100_when_a_reply_runs_over(self):
        self.settle(self.reserve(self.T0, 1000), self.T0 + 1, FREE["burst"], 900)
        q = org_store.quota_status(self.root, self.key, now_ms=self.T0 + 2)
        self.assertEqual((q["burst"]["used"], q["burst"]["percent"]), (FREE["burst"] + 900, 100))


class MonthlyWindowTests(StoreBase):
    def test_month_full_is_refused_until_the_first(self):
        # several burst windows during the month add up to the monthly limit
        start = bkk("2026-12-03 09:00:00")
        per = FREE["monthly"] // 5
        for i in range(5):
            self.event(start + i * 6 * H, per)
        now = bkk("2026-12-20 12:00:00")
        r = self.reserve(now, 500)
        self.assertEqual((r["ok"], r["blocked_by"]), (False, "monthly"))
        self.assertEqual(r["quota"]["monthly"]["resets_at"], "2027-01-01T00:00:00+07:00")
        self.assertFalse(self.reserve(bkk("2026-12-31 23:59:59"), 500)["ok"])
        ok = self.reserve(bkk("2027-01-01 00:00:00"), 500)
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["quota"]["monthly"]["used"], 500)

    def test_both_windows_full_reports_burst_first(self):
        now = bkk("2026-12-05 12:00:00")
        self.event(bkk("2026-12-03 09:00:00"), FREE["monthly"] - FREE["burst"])
        self.settle(self.reserve(now - H, 100), now - H + 1, FREE["burst"], 0)
        r = self.reserve(now, 100)
        self.assertEqual(r["blocked_by"], "burst")

    def test_pc_off_across_the_reset_needs_no_cron(self):
        self.event(bkk("2026-11-29 20:00:00"), FREE["monthly"])  # full in November
        q = org_store.quota_status(self.root, self.key, now_ms=bkk("2026-12-02 08:00:00"))
        self.assertEqual(q["monthly"]["used"], 0)
        self.assertEqual(q["monthly"]["resets_at"], "2027-01-01T00:00:00+07:00")

    def test_usage_before_the_switch_day_does_not_count(self):
        self.event(bkk("2026-12-06 09:00:00"), 40_000)
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE org_meta SET value=? WHERE name='quota_since_ms'", (str(bkk("2026-12-06 10:00:00")),)))
        q = org_store.quota_status(self.root, self.key, now_ms=bkk("2026-12-06 11:00:00"))
        self.assertEqual(q["monthly"]["used"], 0)


class SettleReleaseTests(StoreBase):
    T0 = bkk("2026-12-06 10:00:00")

    def test_settle_charges_the_real_count_below_or_above_the_estimate(self):
        low = self.settle(self.reserve(self.T0, 1000), self.T0 + 1, 100, 50)
        self.assertEqual(low["charged_tokens"], 150)
        self.assertEqual(low["quota"]["burst"]["used"], 150)  # the unused 850 went back
        high = self.settle(self.reserve(self.T0 + 2, 100), self.T0 + 3, 400, 300)
        self.assertEqual(high["charged_tokens"], 700)
        self.assertEqual(high["quota"]["monthly"]["used"], 850)

    def test_unknown_counts_are_charged_the_estimate(self):
        out = self.settle(self.reserve(self.T0, 640), self.T0 + 1)
        self.assertEqual(out["charged_tokens"], 640)
        row = org_store._read(self.root, "SELECT total_tokens, charged_tokens FROM usage_events", one=True)
        self.assertEqual((row["total_tokens"], row["charged_tokens"]), (None, 640))

    def test_settle_and_event_are_one_transaction(self):
        res = self.reserve(self.T0, 500)
        with mock.patch.object(org_store, "_quota_view", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.settle(res, self.T0 + 1, 10, 10)
        # rolled back: the reservation is still there and no event was written
        self.assertEqual(org_store._read(self.root, "SELECT count(*) FROM usage_events", one=True)[0], 0)
        self.assertEqual(org_store._read(self.root, "SELECT count(*) FROM quota_reservations", one=True)[0], 1)

    def test_release_gives_everything_back(self):
        res = self.reserve(self.T0, 900)
        self.assertEqual(res["quota"]["daily_requests"]["used"], 1)
        self.assertTrue(org_store.quota_release(self.root, res["reservation"], now_ms=self.T0 + 1))
        q = org_store.quota_status(self.root, self.key, now_ms=self.T0 + 2)
        self.assertEqual((q["burst"]["used"], q["monthly"]["used"]), (0, 0))
        self.assertEqual(q["daily_requests"]["used"], 0)
        self.assertIsNone(q["burst"]["resets_at"])  # a failed first request does not start the 5 hours
        self.assertFalse(org_store.quota_release(self.root, res["reservation"]))  # only once

    def test_release_keeps_a_window_that_already_has_usage(self):
        self.settle(self.reserve(self.T0, 100), self.T0 + 1, 50, 50)
        res = self.reserve(self.T0 + 2, 100)
        org_store.quota_release(self.root, res["reservation"], now_ms=self.T0 + 3)
        q = org_store.quota_status(self.root, self.key, now_ms=self.T0 + 4)
        self.assertEqual(q["burst"]["resets_at"], "2026-12-06T15:00:00+07:00")

    def test_a_crashed_reservation_stops_counting_after_the_ttl(self):
        self.reserve(self.T0, 5000)
        q = org_store.quota_status(self.root, self.key, now_ms=self.T0 + org_store.RESERVATION_TTL_MS + 1)
        self.assertEqual(q["monthly"]["used"], 0)

    def test_concurrent_reservations_cannot_overspend(self):
        estimate = FREE["burst"] // 40  # 40 fit: below the free daily request cap
        fits = FREE["burst"] // estimate
        results = []
        lock = threading.Lock()

        def go():
            r = org_store.quota_reserve(self.root, self.key, estimate, now_ms=self.T0)
            with lock:
                results.append(r["ok"])
        threads = [threading.Thread(target=go) for _ in range(fits + 5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(True), fits)
        q = org_store.quota_status(self.root, self.key, now_ms=self.T0)
        self.assertLessEqual(q["burst"]["used"], FREE["burst"])


class DailyCapTests(StoreBase):
    T0 = bkk("2026-12-06 10:00:00")

    def test_free_has_a_daily_request_cap(self):
        limit = org_store.TIER_DAILY_LIMIT["free"]
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE org_api_keys SET used_today=?, usage_date=? WHERE key_id=?",
            (limit, org_store._today_str(), self.key)))
        r = self.reserve(self.T0, 10)
        self.assertEqual((r["ok"], r["blocked_by"]), (False, "daily_requests"))
        self.assertTrue(r["quota"]["daily_requests"]["resets_at"].endswith("T00:00:00+07:00"))

    def test_yesterdays_count_does_not_carry_over(self):
        org_store._write(self.root, lambda c: c.execute(
            "UPDATE org_api_keys SET used_today=100, usage_date='2000-01-01' WHERE key_id=?", (self.key,)))
        self.assertTrue(self.reserve(self.T0, 10)["ok"])


class PaidTests(StoreBase):
    tier = "paid"

    def test_paid_has_bigger_windows_and_no_daily_cap(self):
        r = self.reserve(bkk("2026-12-06 10:00:00"), 50_000)
        self.assertTrue(r["ok"])
        self.assertIsNone(r["quota"]["daily_requests"])
        self.assertEqual((r["quota"]["burst"]["limit"], r["quota"]["monthly"]["limit"]),
                         (PAID["burst"], PAID["monthly"]))


class RolloverTests(StoreBase):
    def test_closes_finished_weeks_once_and_catches_up_missed_runs(self):
        self.event(bkk("2026-11-26 16:00:00"), 300)   # week of 25 Nov
        self.event(bkk("2026-12-01 09:00:00"), 200)   # same week (before Wed 2 Dec 15:00)
        self.event(bkk("2026-12-03 09:00:00"), 700)   # week of 2 Dec
        self.event(bkk("2026-12-10 09:00:00"), 50)    # current week: not closed
        now = bkk("2026-12-10 12:00:00")              # the 2 Dec run was missed
        out = org_store.quota_rollover(self.root, now_ms=now)
        self.assertEqual(out["weeks_closed"], 2)
        self.assertEqual(out["week_start"], "2026-12-09T15:00:00+07:00")
        rows = org_store._read(self.root, "SELECT week_start_ms, tokens, requests FROM quota_weeks ORDER BY 1")
        self.assertEqual([(r[0], r[1], r[2]) for r in rows],
                         [(bkk("2026-11-25 15:00:00"), 500, 2), (bkk("2026-12-02 15:00:00"), 700, 1)])
        self.assertEqual(org_store.quota_rollover(self.root, now_ms=now)["weeks_closed"], 0)  # idempotent

    def test_cleans_up_stale_reservations_and_ended_windows_and_prunes(self):
        t0 = bkk("2026-12-06 10:00:00")
        self.reserve(t0, 100)
        org_store._write(self.root, lambda c: c.execute(
            "INSERT INTO quota_weeks VALUES (?,?,?,?,?)", (self.key, bkk("2026-01-07 15:00:00"), 1, 1, 0)))
        out = org_store.quota_rollover(self.root, now_ms=t0 + 6 * H)
        self.assertEqual((out["stale_reservations"], out["expired_bursts"], out["pruned_weeks"]), (1, 1, 1))

    def test_script_prints_one_json_line(self):
        out = subprocess.run([sys.executable, str(ROOT / "scripts" / "quota_rollover.py"),
                              "--data-dir", str(self.root)], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertTrue(data["ok"])
        self.assertNotIn("lca_", out.stdout)
        missing = subprocess.run([sys.executable, str(ROOT / "scripts" / "quota_rollover.py"),
                                  "--data-dir", str(self.root / "nope")], capture_output=True, text=True, timeout=60)
        self.assertEqual(missing.returncode, 1)


class GatewayQuotaTests(Base):
    def test_chat_reply_carries_quota_with_real_tokens(self):
        self.gw.generate = lambda *a, **k: model_backend.Reply("hi", {"prompt_tokens": 120, "completion_tokens": 30})
        status, _, body = self.chat(HI)
        self.assertEqual(status, 200)
        q = json.loads(body)["quota"]
        self.assertEqual((q["burst"]["used"], q["monthly"]["used"]), (150, 150))
        self.assertEqual(q["daily_requests"]["used"], 1)
        self.assertIsNone(q["blocked_by"])
        self.assertEqual(json.loads(body)["remaining"], org_store.TIER_DAILY_LIMIT["free"] - 1)

    def test_whoami_and_quota_route(self):
        auth = {"Authorization": f"Bearer {self.key}"}
        status, _, body = self.req("GET", "/api/whoami", headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["quota"]["burst"]["limit"], FREE["burst"])
        status, _, body = self.req("GET", "/api/quota", headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["quota"]["monthly"]["limit"], FREE["monthly"])
        self.assertEqual(self.req("GET", "/api/quota")[0], 401)
        self.assertEqual(self.req("POST", "/api/quota", headers=auth)[0], 405)

    def test_full_burst_is_a_429_with_the_reset_time(self):
        org_store._write(self.project, lambda c: c.execute(
            "INSERT INTO usage_events(at_ms, key_id, total_tokens, charged_tokens) VALUES (?,?,?,?)",
            (int(time.time() * 1000), self.key_id, FREE["burst"], FREE["burst"])))
        org_store._write(self.project, lambda c: c.execute(
            "INSERT OR REPLACE INTO quota_burst(key_id, start_ms) VALUES (?,?)",
            (self.key_id, int(time.time() * 1000) - 1000)))
        status, _, body = self.chat(HI)
        data = json.loads(body)
        self.assertEqual((status, data["error"]), (429, "quota_burst"))
        self.assertEqual(data["quota"]["blocked_by"], "burst")
        self.assertTrue(data["quota"]["burst"]["resets_at"])
        self.assertEqual(self.calls, [])  # refused before the model ran

    def test_failed_chat_releases_the_reservation(self):
        def down(*a, **k):
            raise model_backend.BackendError("down")
        self.gw.generate = down
        self.assertEqual(self.chat(HI)[0], 502)
        q = org_store.quota_status(self.project, self.key_id)
        self.assertEqual((q["burst"]["used"], q["monthly"]["used"], q["daily_requests"]["used"]), (0, 0, 0))

    def test_store_failure_fails_closed(self):
        with mock.patch.object(org_store, "quota_reserve",
                               return_value={"ok": False, "reservation": None, "blocked_by": "unavailable",
                                             "quota": None}):
            status, _, body = self.chat(HI)
        self.assertEqual((status, json.loads(body)["error"]), (503, "quota_unavailable"))
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
