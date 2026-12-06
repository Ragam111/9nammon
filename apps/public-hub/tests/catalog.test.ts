import assert from "node:assert/strict";
import { test } from "node:test";
import { PILLARS, STEPS, TIERS } from "../src/lib/catalog.ts";

const thai = /[฀-๿]/;

test("home copy is Thai, three cards each", () => {
  assert.equal(PILLARS.length, 3);
  assert.equal(STEPS.length, 3);
  for (const c of [...PILLARS, ...STEPS]) {
    assert.match(c.title, thai);
    assert.match(c.body, thai);
  }
});

test("steps quote the real free limit, not a copy", () => {
  const free = TIERS.find((t) => t.id === "free");
  assert.ok(free);
  assert.ok(STEPS[1].body.includes(String(free.dailyLimit)));
});
