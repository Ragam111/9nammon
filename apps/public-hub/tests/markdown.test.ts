import assert from "node:assert/strict";
import { test } from "node:test";
import { parseBlocks, splitInline } from "../src/lib/markdown.ts";

test("fences become code blocks with their language", () => {
  assert.deepEqual(parseBlocks("ดูนี่\n```py\nprint(1)\n```\nจบ"), [
    { kind: "text", text: "ดูนี่" },
    { kind: "code", lang: "py", code: "print(1)" },
    { kind: "text", text: "จบ" },
  ]);
  assert.deepEqual(parseBlocks("```\nx\n```"), [{ kind: "code", lang: "", code: "x" }]);
});

test("an unclosed fence still shows as code; html stays text", () => {
  assert.equal(parseBlocks("a\n```js\nlet x")[1].kind, "code");
  assert.deepEqual(parseBlocks("<b>hi</b>"), [{ kind: "text", text: "<b>hi</b>" }]);
});

test("inline code splits on single backticks", () => {
  assert.deepEqual(splitInline("ใช้ `npm test` ก่อน"), ["ใช้ ", "npm test", " ก่อน"]);
});
