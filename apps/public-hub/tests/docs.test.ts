import assert from "node:assert/strict";
import { test } from "node:test";
import { coreUrl } from "../src/lib/coreApi.ts";
import { chatSnippets, docSections, KEY_PLACEHOLDER, REPO_URL } from "../src/lib/docs.ts";

test("snippets post to the chat route with the documented body", () => {
  const s = chatSnippets(null);
  assert.deepEqual(
    s.map((x) => x.label),
    ["cURL", "Python", "JavaScript"],
  );
  for (const x of s) {
    assert.ok(x.code.includes(coreUrl(null, "chat")), x.label);
    assert.ok(x.code.includes(`Bearer ${KEY_PLACEHOLDER}`), x.label);
    assert.ok(x.code.includes("messages"), x.label);
  }
  assert.ok(chatSnippets("https://example.test")[0].code.includes(coreUrl("https://example.test", "chat")));
});

test("placeholder is not shaped like a real key", () => {
  assert.doesNotMatch(KEY_PLACEHOLDER, /^lca_[fp]_[A-Za-z0-9_-]{32,64}$/);
});

test("doc sections have unique ids and links stay on the repo", () => {
  const sections = docSections(null);
  const ids = sections.map((s) => s.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const s of sections) if (s.more) assert.ok(s.more.url.startsWith(`${REPO_URL}/`), s.more.url);
});
