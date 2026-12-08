import assert from "node:assert/strict";
import { test } from "node:test";
import { healthLine, keyLine } from "../src/lib/statusView.ts";

const thai = /[฀-๿]/;

test("every health state has a Thai label and a tone", () => {
  assert.equal(healthLine("online", true).tone, "ok");
  assert.equal(healthLine("degraded", true).tone, "warn");
  assert.equal(healthLine("offline", true).tone, "bad");
  assert.equal(healthLine("unknown", true).tone, "warn");
  assert.equal(healthLine("online", false).tone, "muted"); // no base configured wins
  for (const h of ["checking", "online", "degraded", "offline", "unknown"] as const)
    assert.match(healthLine(h, true).label, thai);
});

test("key states", () => {
  const me = { username: "nam", tier: "free", defaultModel: null, models: [], modelInfo: {}, quota: null };
  assert.equal(keyLine({ kind: "connected", me }).tone, "ok");
  assert.ok(keyLine({ kind: "connected", me }).detail.includes("nam"));
  assert.equal(keyLine({ kind: "invalid" }).tone, "bad");
  assert.equal(keyLine({ kind: "offline" }).tone, "bad");
  assert.ok(keyLine({ kind: "error", status: 500 }).detail.includes("500"));
  assert.equal(keyLine("none").tone, "muted");
});

test("access errors tell Access blocking apart from a dead node", async () => {
  const { accessError } = await import("../src/lib/statusView.ts");
  assert.match(accessError({ kind: "offline" }, "online"), /Cloudflare Access/);
  assert.doesNotMatch(accessError({ kind: "offline" }, "offline"), /Cloudflare Access/);
  assert.match(accessError({ kind: "error", status: 429 }, "online"), /ถี่เกินไป/);
  assert.match(accessError({ kind: "error", status: 500 }, "online"), /500/);
  assert.match(accessError({ kind: "invalid" }, "online"), thai);
});

test("chat errors are Thai and say when quota was not used", async () => {
  const { chatErrorText } = await import("../src/lib/statusView.ts");
  assert.equal(chatErrorText({ kind: "ok", reply: "", model: "", remaining: 1 }), null);
  assert.equal(chatErrorText({ kind: "invalid" }), null);
  assert.match(chatErrorText({ kind: "busy" }) ?? "", /ไม่นับโควตา/);
  assert.match(chatErrorText({ kind: "rateLimited", retryAfter: 4 }) ?? "", /รอ 4 วินาที/);
  assert.match(chatErrorText({ kind: "quota", quota: null }) ?? "", thai);
  assert.match(chatErrorText({ kind: "modelNotAllowed", models: ["a"] }) ?? "", /\(a\)/);
  assert.match(chatErrorText({ kind: "error", status: 418 }) ?? "", /418/);
});
