import assert from "node:assert/strict";
import { test } from "node:test";
import { contextNote, sendChat } from "../src/lib/coreApi.ts";

const KEY = `lca_f_${"A".repeat(40)}`;
const BASE = "https://core.lcacode.com";
const reply = (body: unknown) =>
  (async () => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } })) as typeof fetch;
const msgs = [{ role: "user" as const, content: "hi" }];

test("chat reply carries what the gateway fitted into the context", async () => {
  const r = await sendChat(
    BASE,
    KEY,
    msgs,
    reply({ reply: "ok", model: "m", context: { num_ctx: 8192, prompt_tokens: 7100, dropped_messages: 6, shortened_messages: 1 } }),
  );
  assert.equal(r.kind, "ok");
  assert.deepEqual(r.kind === "ok" && r.context, { numCtx: 8192, promptTokens: 7100, droppedMessages: 6, shortenedMessages: 1 });
  const note = contextNote(r.kind === "ok" ? r.context : null);
  assert.match(note ?? "", /ข้อความเก่า 6 ข้อความ/);
  assert.match(note ?? "", /8,192/);
});

test("nothing left out, or an older gateway: no note", async () => {
  const r = await sendChat(BASE, KEY, msgs, reply({ reply: "ok", model: "m" }));
  assert.equal(r.kind === "ok" && r.context, null);
  assert.equal(contextNote(null), null);
  assert.equal(contextNote({ numCtx: 8192, promptTokens: 10, droppedMessages: 0, shortenedMessages: 0 }), null);
  const bad = await sendChat(BASE, KEY, msgs, reply({ reply: "ok", model: "m", context: { num_ctx: -1 } }));
  assert.equal(bad.kind === "ok" && bad.context, null);
});
