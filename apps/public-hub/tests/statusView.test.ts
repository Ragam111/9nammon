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
  const me = { username: "nam", tier: "free", defaultModel: null, models: [] };
  assert.equal(keyLine({ kind: "connected", me }).tone, "ok");
  assert.ok(keyLine({ kind: "connected", me }).detail.includes("nam"));
  assert.equal(keyLine({ kind: "invalid" }).tone, "bad");
  assert.equal(keyLine({ kind: "offline" }).tone, "bad");
  assert.ok(keyLine({ kind: "error", status: 500 }).detail.includes("500"));
  assert.equal(keyLine("none").tone, "muted");
});
