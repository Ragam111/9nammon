import assert from "node:assert/strict";
import { test } from "node:test";
import { checkKey, coreApiBase, looksLikeAccessKey, sendChat } from "../src/lib/coreApi.ts";

const KEY = `lca_f_${"A".repeat(40)}`;
const BASE = "https://core.lcacode.com";

const fakeFetch = (status: number, body: unknown, seen: Request[] = []) =>
  (async (input: RequestInfo | URL, init?: RequestInit) => {
    seen.push(input instanceof Request ? input : new Request(input, init));
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  }) as typeof fetch;

const down = (async () => {
  throw new TypeError("Failed to fetch");
}) as typeof fetch;

test("base: https origin only, no paths, localhost allowed for testing", () => {
  assert.equal(coreApiBase(undefined), null);
  assert.equal(coreApiBase("http://core.lcacode.com"), null);
  assert.equal(coreApiBase("https://core.lcacode.com/"), BASE);
  assert.equal(coreApiBase("https://core.lcacode.com/api"), null);
  assert.equal(coreApiBase("junk"), null);
  assert.equal(coreApiBase("http://localhost:9999"), "http://localhost:9999");
});

test("key shape", () => {
  assert.ok(looksLikeAccessKey(KEY));
  assert.ok(looksLikeAccessKey(` ${KEY} `));
  assert.ok(!looksLikeAccessKey("lca_x_short"));
});

test("checkKey sends the key as a bearer header, never cookies", async () => {
  const seen: Request[] = [];
  const r = await checkKey(BASE, KEY, fakeFetch(200, { username: "dev", tier: "free", default_model: "m" }, seen));
  assert.deepEqual(r, { kind: "connected", me: { username: "dev", tier: "free", defaultModel: "m" } });
  assert.equal(seen[0].url, `${BASE}/api/whoami`);
  assert.equal(seen[0].headers.get("Authorization"), `Bearer ${KEY}`);
  assert.equal(seen[0].credentials, "omit");
});

test("checkKey maps statuses to inline states", async () => {
  assert.deepEqual(await checkKey(null, KEY), { kind: "unconfigured" });
  const none: Request[] = [];
  assert.deepEqual(await checkKey(BASE, "nope", fakeFetch(200, {}, none)), { kind: "invalid" });
  assert.equal(none.length, 0);
  assert.deepEqual(await checkKey(BASE, KEY, fakeFetch(403, {})), { kind: "invalid" });
  assert.deepEqual(await checkKey(BASE, KEY, fakeFetch(401, {})), { kind: "invalid" });
  assert.deepEqual(await checkKey(BASE, KEY, fakeFetch(530, {})), { kind: "offline" });
  assert.deepEqual(await checkKey(BASE, KEY, down), { kind: "offline" });
  assert.deepEqual(await checkKey(BASE, KEY, fakeFetch(500, {})), { kind: "error", status: 500 });
});

test("sendChat posts messages and maps errors", async () => {
  const seen: Request[] = [];
  const msgs = [{ role: "user" as const, content: "hi" }];
  const ok = await sendChat(BASE, KEY, msgs, fakeFetch(200, { reply: "yo", model: "m", remaining: 4 }, seen));
  assert.deepEqual(ok, { kind: "ok", reply: "yo", model: "m", remaining: 4 });
  assert.equal(seen[0].method, "POST");
  assert.deepEqual(await seen[0].json(), { messages: msgs });
  assert.deepEqual(await sendChat(BASE, KEY, msgs, fakeFetch(429, {})), { kind: "quota" });
  assert.deepEqual(await sendChat(BASE, KEY, msgs, fakeFetch(503, { error: "busy" })), { kind: "busy" });
  assert.deepEqual(await sendChat(BASE, KEY, msgs, fakeFetch(502, { error: "model_unavailable", model: "q" })), {
    kind: "model",
    model: "q",
  });
  assert.deepEqual(await sendChat(BASE, KEY, msgs, fakeFetch(400, { error: "bad" })), { kind: "rejected", message: "bad" });
  assert.deepEqual(await sendChat(BASE, KEY, msgs, fakeFetch(403, {})), { kind: "invalid" });
  assert.deepEqual(await sendChat(BASE, KEY, msgs, down), { kind: "offline" });
});

// Resolves only when the request is aborted, like a stalled tunnel.
const hang = (async (input: RequestInfo | URL) => {
  const signal = input instanceof Request ? input.signal : undefined;
  return new Promise<Response>((_, reject) => {
    signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
  });
}) as typeof fetch;

test("a stalled gateway reads as offline instead of hanging", async () => {
  assert.deepEqual(await checkKey(BASE, KEY, hang, 20), { kind: "offline" });
  assert.deepEqual(await sendChat(BASE, KEY, [{ role: "user", content: "hi" }], hang, 20), { kind: "offline" });
});
