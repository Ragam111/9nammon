import assert from "node:assert/strict";
import { test } from "node:test";
import { CREDIT_STATUS, KEY_ENV, keyHealthBadge, terminalSnippets } from "../src/lib/console.ts";
import { coreUrl } from "../src/lib/coreApi.ts";

test("terminal snippets read the key from the environment, never inline", () => {
  const s = terminalSnippets("https://core.example.test");
  assert.equal(s.length, 3);
  for (const x of s) assert.doesNotMatch(x.code, /lca_[fp]_[A-Za-z0-9]/);
  assert.ok(s[1].code.includes(coreUrl("https://core.example.test", "quota")));
  assert.ok(s[2].code.includes(coreUrl("https://core.example.test", "chat")));
  assert.ok(s.slice(1).every((x) => x.code.includes(`$${KEY_ENV}`)));
  assert.match(s[0].code, /read -rs/);
});

test("credits say they are not live rather than showing a balance", () => {
  assert.equal(CREDIT_STATUS.available, false);
  assert.doesNotMatch(CREDIT_STATUS.label + CREDIT_STATUS.detail, /฿|\d+\.\d\d/);
});

test("every key state has a label", () => {
  for (const s of ["unchecked", "checking", "ok", "invalid", "offline", "error"] as const)
    assert.ok(keyHealthBadge(s).label.length > 0, s);
  assert.equal(keyHealthBadge("ok").tone, "ok");
  assert.equal(keyHealthBadge("invalid").tone, "bad");
});
