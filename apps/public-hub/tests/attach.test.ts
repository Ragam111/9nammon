import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ATTACH_MAX_BYTES,
  ATTACH_MAX_CHARS,
  ATTACH_MAX_FILES,
  type Attachment,
  langFor,
  refuseFile,
  refuseText,
  withAttachments,
} from "../src/lib/attach.ts";
import type { Conversation } from "../src/lib/history.ts";
import { filterConversations, modelLabel, modelName, modelNote, modelOption } from "../src/lib/workspaceView.ts";

test("langFor: code and text files have a fence language, others are refused", () => {
  assert.equal(langFor("main.py"), "python");
  assert.equal(langFor("App.TSX"), "tsx");
  assert.equal(langFor("Dockerfile"), "dockerfile");
  assert.equal(langFor("notes.txt"), "");
  assert.equal(langFor("photo.png"), null);
  assert.equal(langFor("noext"), null);
});

test("refuseFile: type, size and count limits", () => {
  assert.equal(refuseFile("a.py", 10, []), null);
  assert.match(refuseFile("a.png", 10, []) ?? "", /ไฟล์ข้อความ/);
  assert.match(refuseFile("a.py", ATTACH_MAX_BYTES + 1, []) ?? "", /ใหญ่เกิน/);
  const three: Attachment[] = Array.from({ length: ATTACH_MAX_FILES }, (_, i) => ({ name: `${i}.py`, lang: "python", text: "x" }));
  assert.match(refuseFile("b.py", 10, three) ?? "", /ไม่เกิน/);
});

test("refuseText: binary content and the total length", () => {
  assert.equal(refuseText("a.py", "print(1)", []), null);
  assert.match(refuseText("a.txt", "a\0b", []) ?? "", /ไบนารี/);
  const big: Attachment[] = [{ name: "x.txt", lang: "", text: "x".repeat(ATTACH_MAX_CHARS - 5) }];
  assert.match(refuseText("y.txt", "123456", big) ?? "", /ยาวเกิน/);
});

test("withAttachments: typed text first, then each file as a labelled fence", () => {
  const files: Attachment[] = [
    { name: "a.py", lang: "python", text: "print(1)\n" },
    { name: "b.md", lang: "markdown", text: "```js\nx\n```" },
  ];
  assert.equal(
    withAttachments("  fix this  ", files),
    "fix this\n\n```python a.py\nprint(1)\n```\n\n~~~~markdown b.md\n```js\nx\n```\n~~~~",
  );
  assert.equal(withAttachments("", []), "");
  assert.equal(withAttachments("", [files[0]]), "```python a.py\nprint(1)\n```");
});

test("filterConversations matches title or message text, case-insensitive", () => {
  const c = (id: string, title: string, text: string): Conversation => ({
    id,
    title,
    updated: 0,
    messages: [{ role: "user", content: text }],
  });
  const list = [c("1", "Fix login", "token bug"), c("2", "Write tests", "for Parser")];
  assert.deepEqual(
    filterConversations(list, "PARSER").map((x) => x.id),
    ["2"],
  );
  assert.deepEqual(
    filterConversations(list, "login").map((x) => x.id),
    ["1"],
  );
  assert.equal(filterConversations(list, "  ").length, 2);
});

test("model picker labels: LCA AI marked trained with its release day, stock names kept", () => {
  const info = {
    "qwen2.5-coder:1.5b": { label: "Qwen2.5 Coder 1.5B", trained: false, released: null, base: null },
    "lca-ai:latest": { label: "LCA AI", trained: true, released: "2026-12-09", base: "qwen2.5-coder:1.5b" },
  };
  assert.equal(modelOption("qwen2.5-coder:1.5b", info, true), "Qwen2.5 Coder 1.5B (ค่าเริ่มต้น)");
  assert.equal(modelOption("lca-ai:latest", info, false), "LCA AI (เทรนเอง · 2026-12-09)");
  assert.equal(modelNote("lca-ai:latest", { "lca-ai:latest": { ...info["lca-ai:latest"], released: null } }), "เทรนเอง");
  assert.equal(modelNote("qwen2.5-coder:1.5b", info), null);
  assert.equal(modelName("qwen2.5-coder:0.5b", info), "qwen2.5-coder 0.5b");
  assert.equal(modelOption("qwen2.5-coder:0.5b", undefined, false), "qwen2.5-coder 0.5b");
});

test("modelLabel reads like the model's name", () => {
  assert.equal(modelLabel("qwen2.5-coder:1.5b"), "qwen2.5-coder 1.5b");
});
