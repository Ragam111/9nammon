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

test("node facts name only the allowed models and no machine details", async () => {
  const { NODE_FACTS } = await import("../src/lib/docs.ts");
  const text = NODE_FACTS.map((f) => `${f.term} ${f.detail}`).join(" ");
  assert.match(text, /qwen2\.5-coder:1\.5b/);
  assert.match(text, /qwen2\.5-coder:0\.5b/);
  assert.doesNotMatch(text, /7b|i3|i5|[A-Z]:\\|localhost|127\.0\.0\.1|lcacode/i);
  assert.ok(docSections(null).some((s) => s.id === "node"));
});
