import assert from "node:assert/strict";
import { test } from "node:test";
import { checkKey, sendChat } from "../src/lib/coreApi.ts";
import { parseQuota, quotaBars, quotaBlockedText, resetText } from "../src/lib/quota.ts";

const KEY = `lca_f_${"A".repeat(40)}`;
const BASE = "https://core.lcacode.com";
const thai = /[฀-๿]/;
// 2026-12-06 14:00 Bangkok (Sunday)
const NOW = new Date("2026-12-06T14:00:00+07:00");

const RAW = {
  burst: { used: 4200, limit: 15000, percent: 28, resets_at: "2026-12-06T19:12:00+07:00" },
  weekly: { used: 18500000, limit: 50000000, percent: 37, resets_at: "2026-12-09T15:00:00+07:00" },
  daily_requests: { used: 12, limit: 100, resets_at: "2026-12-07T00:00:00+07:00" },
  blocked_by: null,
};

const fakeFetch = (status: number, body: unknown) =>
  (async () =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })) as typeof fetch;

test("parses the core's quota object", () => {
  const q = parseQuota(RAW);
  assert.ok(q);
  assert.deepEqual(q.burst, { used: 4200, limit: 15000, percent: 28, resetsAt: "2026-12-06T19:12:00+07:00" });
  assert.equal(q.dailyRequests?.limit, 100);
  assert.equal(q.blockedBy, null);
});

test("missing or malformed quota is null, never a crash", () => {
  assert.equal(parseQuota(undefined), null);
  assert.equal(parseQuota("x"), null);
  assert.equal(parseQuota({ burst: RAW.burst }), null);
  assert.equal(parseQuota({ ...RAW, weekly: { used: -1, limit: 5 } }), null);
  // a gateway from before the weekly switch sends "monthly" only: no bars rather than wrong ones
  const { weekly: _w, ...old } = RAW;
  assert.equal(parseQuota({ ...old, monthly: RAW.weekly }), null);
  const paid = parseQuota({ ...RAW, daily_requests: null, blocked_by: "nonsense" });
  assert.equal(paid?.dailyRequests, null);
  assert.equal(paid?.blockedBy, null);
});

test("percent is clamped and an unstarted window has no reset time", () => {
  const q = parseQuota({ ...RAW, burst: { used: 16000, limit: 15000, percent: 107, resets_at: null } });
  assert.equal(q?.burst.percent, 100);
  assert.equal(q?.burst.resetsAt, null);
});

test("reset times read in Bangkok: time today, weekday and date later", () => {
  assert.equal(resetText("2026-12-06T19:12:00+07:00", NOW), "19:12 น.");
  const later = resetText("2026-12-09T15:00:00+07:00", NOW);
  assert.match(later, /15:00 น\.$/);
  assert.match(later, /9/);
  assert.match(later, thai);
});

test("bars: 5 hours, this week, then requests today on free only", () => {
  const q = parseQuota(RAW);
  assert.ok(q);
  const bars = quotaBars(q, NOW);
  assert.deepEqual(
    bars.map((b) => [b.percent, b.tone]),
    [
      [28, "ok"],
      [37, "ok"],
      [12, "ok"],
    ],
  );
  assert.ok(bars[0].detail.includes("4,200 / 15,000 token"));
  assert.ok(bars[0].detail.includes("19:12"));
  assert.equal(bars[1].label, "สัปดาห์นี้");
  const paid = parseQuota({ ...RAW, daily_requests: null });
  assert.ok(paid);
  assert.equal(quotaBars(paid, NOW).length, 2);
  const idle = parseQuota({ ...RAW, burst: { used: 0, limit: 15000, percent: 0, resets_at: null } });
  assert.ok(idle);
  assert.match(quotaBars(idle, NOW)[0].detail, /คำขอแรก/);
});

test("tone warns at 80% and is bad when full", () => {
  const warn = parseQuota({ ...RAW, weekly: { ...RAW.weekly, used: 41000000, percent: 82 } });
  const full = parseQuota({ ...RAW, weekly: { ...RAW.weekly, used: 50000000, percent: 100 } });
  assert.equal(warn && quotaBars(warn, NOW)[1].tone, "warn");
  assert.equal(full && quotaBars(full, NOW)[1].tone, "bad");
});

test("a 429 says which window is full and when it unlocks", () => {
  const burst = parseQuota({ ...RAW, blocked_by: "burst" });
  assert.equal(quotaBlockedText(burst, NOW), "ใช้ครบโควตา 5 ชั่วโมงแล้ว ปลดล็อก 19:12 น.");
  const weekly = parseQuota({ ...RAW, blocked_by: "weekly" });
  assert.match(quotaBlockedText(weekly, NOW), /วันพุธ 15:00/);
  const chat = parseQuota({ ...RAW, blocked_by: "weekly", plan: { tier: "free", scope: "account", bucket: "chat" } });
  assert.match(quotaBlockedText(chat, NOW), /Chat AI/);
  assert.match(quotaBlockedText(parseQuota({ ...RAW, blocked_by: "daily_requests" }), NOW), /คำขอของวันนี้/);
  assert.match(quotaBlockedText(null, NOW), thai);
});

test("coreApi carries quota from whoami, chat replies and 429s", async () => {
  const who = await checkKey(BASE, KEY, fakeFetch(200, { username: "u", tier: "free", quota: RAW }));
  assert.equal(who.kind === "connected" && who.me.quota?.weekly.used, 18500000);
  const msgs = [{ role: "user" as const, content: "hi" }];
  const ok = await sendChat(BASE, KEY, msgs, fakeFetch(200, { reply: "r", model: "m", remaining: 3, quota: RAW }));
  assert.equal(ok.kind === "ok" && ok.quota?.burst.used, 4200);
  const full = await sendChat(
    BASE,
    KEY,
    msgs,
    fakeFetch(429, { error: "quota_weekly", quota: { ...RAW, blocked_by: "weekly" } }),
  );
  assert.equal(full.kind === "quota" && full.quota?.blockedBy, "weekly");
});

test("account plan: tier, shared scope and the one-time bonus bar", () => {
  const q = parseQuota({
    ...RAW,
    plan: { tier: "paid", scope: "account", bucket: "api", bonus: { granted: 5000000, remaining: 3000000 } },
  });
  assert.deepEqual(q?.plan, {
    tier: "paid",
    scope: "account",
    bucket: "api",
    bonus: { granted: 5000000, remaining: 3000000 },
  });
  assert.ok(q);
  const bars = quotaBars(q, NOW);
  assert.equal(bars.length, 4);
  assert.equal(bars[2].percent, 40);
  assert.match(bars[2].detail, /3,000,000 \/ 5,000,000/);
  // the bars name the bucket they count, so Chat AI and API key are never mixed up
  assert.equal(bars[0].label, "API key · 5 ชั่วโมง");
  assert.equal(bars[1].label, "API key · สัปดาห์นี้");
  const chat = parseQuota({ ...RAW, plan: { tier: "free", scope: "account", bucket: "chat", bonus: null } });
  assert.equal(chat && quotaBars(chat, NOW)[1].label, "Chat AI · สัปดาห์นี้");
  assert.equal(parseQuota({ ...RAW, plan: { tier: "free", scope: "key", bucket: "x" } })?.plan?.bucket, null);
  assert.equal(parseQuota({ ...RAW, plan: { tier: "gold" } })?.plan, null);
  assert.equal(parseQuota(RAW)?.plan, null);
});
