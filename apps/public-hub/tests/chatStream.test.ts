import assert from "node:assert/strict";
import { test } from "node:test";
import { parseStreamLine, sendChatStream, splitLines } from "../src/lib/coreApi.ts";

const KEY = `lca_f_${"A".repeat(40)}`;
const BASE = "https://core.lcacode.com";
const MSGS = [{ role: "user" as const, content: "hi" }];

const QUOTA = {
  tier: "free",
  burst: { used: 10, limit: 100, percent: 10, resets_at: null },
  monthly: { used: 10, limit: 1000, percent: 1, resets_at: null },
};

/** A fetch that answers NDJSON in the given byte chunks (split anywhere, even mid-line). */
const ndjsonFetch = (chunks: string[], seen: Request[] = []) =>
  (async (input: RequestInfo | URL, init?: RequestInit) => {
    seen.push(input instanceof Request ? input : new Request(input, init));
    const enc = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        for (const ch of chunks) c.enqueue(enc.encode(ch));
        c.close();
      },
    });
    return new Response(body, { status: 200, headers: { "Content-Type": "application/x-ndjson; charset=utf-8" } });
  }) as typeof fetch;

const jsonFetch = (status: number, body: unknown, seen: Request[] = []) =>
  (async (input: RequestInfo | URL, init?: RequestInit) => {
    seen.push(input instanceof Request ? input : new Request(input, init));
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  }) as typeof fetch;

test("splitLines keeps the unfinished tail", () => {
  assert.deepEqual(splitLines('{"a":1}\n{"b"'), { lines: ['{"a":1}'], rest: '{"b"' });
  assert.deepEqual(splitLines("\n\n"), { lines: [], rest: "" });
  assert.deepEqual(splitLines('x\r\ny\n'), { lines: ["x", "y"], rest: "" });
});

test("parseStreamLine: delta, final, error, junk", () => {
  assert.deepEqual(parseStreamLine('{"delta":"he"}'), { kind: "delta", text: "he" });
  assert.deepEqual(parseStreamLine('{"reply":"x","done":true}'), { kind: "done", body: { reply: "x", done: true } });
  assert.deepEqual(parseStreamLine('{"error":"model_unavailable","model":"m","done":true}'), { kind: "error", model: "m" });
  assert.equal(parseStreamLine("not json"), null);
  assert.equal(parseStreamLine("[1]"), null);
  assert.equal(parseStreamLine('{"other":1}'), null);
});

test("sendChatStream: pieces arrive in order, final line fills quota and context", async () => {
  const seen: Request[] = [];
  const final = JSON.stringify({
    reply: "Hello",
    model: "m",
    remaining: 9,
    quota: QUOTA,
    context: { num_ctx: 8192, prompt_tokens: 30, dropped_messages: 2, shortened_messages: 0 },
    usage: { prompt_tokens: 30, completion_tokens: 2 },
    done: true,
  });
  // split mid-line and mid-character (Thai is multi-byte) to exercise the buffering
  const raw = `{"delta":"Hel"}\n{"delta":"lo"}\n${final}\n`;
  const fetchImpl = ndjsonFetch([raw.slice(0, 7), raw.slice(7, 20), raw.slice(20)], seen);
  const texts: string[] = [];
  const r = await sendChatStream(BASE, KEY, MSGS, (t) => texts.push(t), fetchImpl, 5000, null, true);
  assert.deepEqual(texts, ["Hel", "Hello"]);
  assert.equal(r.kind, "ok");
  if (r.kind !== "ok") return;
  assert.equal(r.reply, "Hello");
  assert.equal(r.remaining, 9);
  assert.equal(r.context?.droppedMessages, 2);
  assert.ok(r.quota);
  const sent = JSON.parse(await seen[0].text());
  assert.equal(sent.stream, true);
  assert.equal(seen[0].credentials, "omit");
  assert.equal(seen[0].headers.get("Authorization"), `Bearer ${KEY}`);
});

test("sendChatStream: multi-byte text split across chunks decodes cleanly", async () => {
  const enc = new TextEncoder();
  const bytes = enc.encode(`{"delta":"สวัสดี"}\n{"reply":"สวัสดี","done":true}\n`);
  const fetchImpl = (async () =>
    new Response(
      new ReadableStream<Uint8Array>({
        start(c) {
          c.enqueue(bytes.slice(0, 13)); // cuts a Thai character in half
          c.enqueue(bytes.slice(13));
          c.close();
        },
      }),
      { status: 200, headers: { "Content-Type": "application/x-ndjson" } },
    )) as typeof fetch;
  const texts: string[] = [];
  const r = await sendChatStream(BASE, KEY, MSGS, (t) => texts.push(t), fetchImpl, 5000, null, true);
  assert.deepEqual(texts, ["สวัสดี"]);
  assert.equal(r.kind === "ok" && r.reply, "สวัสดี");
});

test("sendChatStream: an error line is a model error", async () => {
  const r = await sendChatStream(
    BASE,
    KEY,
    MSGS,
    () => {},
    ndjsonFetch(['{"delta":"pa"}\n{"error":"model_unavailable","model":"m","done":true}\n']),
    5000,
    null,
    true,
  );
  assert.deepEqual(r, { kind: "model", model: "m" });
});

test("sendChatStream: a stream cut before its final line is offline", async () => {
  const r = await sendChatStream(BASE, KEY, MSGS, () => {}, ndjsonFetch(['{"delta":"pa"}\n']), 5000, null, true);
  assert.deepEqual(r, { kind: "offline" });
});

test("sendChatStream: an older node's JSON reply is read like sendChat", async () => {
  const texts: string[] = [];
  const r = await sendChatStream(
    BASE,
    KEY,
    MSGS,
    (t) => texts.push(t),
    jsonFetch(200, { reply: "whole", model: "m", remaining: 3 }),
    5000,
    null,
    true,
  );
  assert.equal(r.kind === "ok" && r.reply, "whole");
  assert.deepEqual(texts, []);
});

test("sendChatStream: 429 before the stream stays a quota result", async () => {
  const r = await sendChatStream(BASE, KEY, MSGS, () => {}, jsonFetch(429, { error: "five_hour_quota_used", quota: QUOTA }), 5000, null, true);
  assert.equal(r.kind, "quota");
});

test("sendChatStream: without ReadableStream it falls back to the plain call", async () => {
  const seen: Request[] = [];
  const r = await sendChatStream(BASE, KEY, MSGS, () => {}, jsonFetch(200, { reply: "ok", model: "m" }, seen), 5000, null, false);
  assert.equal(r.kind === "ok" && r.reply, "ok");
  assert.equal(JSON.parse(await seen[0].text()).stream, undefined);
});

test("sendChatStream: unreachable node is offline", async () => {
  const down = (async () => {
    throw new TypeError("Failed to fetch");
  }) as typeof fetch;
  assert.deepEqual(await sendChatStream(BASE, KEY, MSGS, () => {}, down, 5000, null, true), { kind: "offline" });
});
