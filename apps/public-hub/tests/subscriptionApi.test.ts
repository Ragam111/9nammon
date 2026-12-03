import assert from "node:assert/strict";
import { test } from "node:test";
import { isValidEmail, requestAccessKey, subscriptionApiBase } from "../src/lib/subscriptionApi.ts";

const fakeFetch = (status: number, body: unknown, seen: Request[] = []) =>
  (async (input: RequestInfo | URL, init?: RequestInit) => {
    seen.push(new Request(input, init));
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  }) as typeof fetch;

test("base url: empty, http and junk are refused, https is trimmed", () => {
  assert.equal(subscriptionApiBase(undefined), null);
  assert.equal(subscriptionApiBase("  "), null);
  assert.equal(subscriptionApiBase("http://billing.example.com"), null);
  assert.equal(subscriptionApiBase("not a url"), null);
  assert.equal(subscriptionApiBase("https://billing.example.com/"), "https://billing.example.com");
  assert.equal(subscriptionApiBase("http://localhost:9000"), "http://localhost:9000");
});

test("email check", () => {
  assert.ok(isValidEmail("a@b.co"));
  assert.ok(!isValidEmail("a@b"));
  assert.ok(!isValidEmail("a b@c.co"));
});

test("no base means unconfigured and no request is sent", async () => {
  const seen: Request[] = [];
  assert.deepEqual(await requestAccessKey(null, "a@b.co", "free", fakeFetch(200, {}, seen)), { kind: "unconfigured" });
  assert.equal(seen.length, 0);
});

test("posts JSON without cookies to the external service only", async () => {
  const seen: Request[] = [];
  const r = await requestAccessKey("https://billing.example.com", " a@b.co ", "paid", fakeFetch(202, {}, seen));
  assert.equal(r.kind, "accepted");
  assert.equal(seen[0].url, "https://billing.example.com/v1/access-keys/requests");
  assert.equal(seen[0].method, "POST");
  assert.equal(seen[0].credentials, "omit");
  assert.deepEqual(await seen[0].json(), { email: "a@b.co", tier: "paid" });
});

test("4xx is rejected with the service message, 5xx and network errors are failed", async () => {
  const base = "https://billing.example.com";
  assert.deepEqual(await requestAccessKey(base, "a@b.co", "free", fakeFetch(409, { message: "Already sent." })), {
    kind: "rejected",
    message: "Already sent.",
  });
  assert.equal((await requestAccessKey(base, "a@b.co", "free", fakeFetch(503, {}))).kind, "failed");
  const boom = (async () => {
    throw new TypeError("offline");
  }) as typeof fetch;
  assert.equal((await requestAccessKey(base, "a@b.co", "free", boom)).kind, "failed");
});
