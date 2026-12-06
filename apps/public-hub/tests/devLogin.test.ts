import assert from "node:assert/strict";
import { test } from "node:test";
import { devCall } from "../src/lib/coreApi.ts";
import { clearDevSession, loadDevSession, parseDevSession, saveDevSession } from "../src/lib/devSession.ts";
import { ceremonyErrorText, devErrorText } from "../src/lib/devView.ts";
import { credentialJson, creationOptions, fromB64url, requestOptions, toB64url } from "../src/lib/webauthn.ts";

const BASE = "https://core.lcacode.com";
const TOKEN = `lca_dev_${"x".repeat(43)}`;

const fakeFetch = (status: number, body: unknown, seen: Request[] = []) =>
  (async (input: RequestInfo | URL, init?: RequestInit) => {
    seen.push(input instanceof Request ? input : new Request(input, init));
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  }) as typeof fetch;

test("base64url round trip, no padding, url-safe alphabet", () => {
  const bytes = new Uint8Array([0, 251, 255, 62, 63, 1, 2]);
  const text = toB64url(bytes);
  assert.match(text, /^[A-Za-z0-9_-]+$/);
  assert.deepEqual(new Uint8Array(fromB64url(text)), bytes);
  assert.equal(toB64url(new Uint8Array()), "");
  assert.throws(() => fromB64url("a+b/"));
});

test("gateway options become ArrayBuffers for the browser API", () => {
  const id = toB64url(new Uint8Array([9, 9, 9]));
  const create = creationOptions({
    challenge: toB64url(new Uint8Array([1, 2, 3])),
    rp: { id: "lcacode.com", name: "LCA" },
    user: { id: toB64url(new Uint8Array([7])), name: "dev", displayName: "dev" },
    pubKeyCredParams: [{ type: "public-key", alg: -7 }],
    excludeCredentials: [{ type: "public-key", id }],
  });
  assert.deepEqual(new Uint8Array(create.challenge as ArrayBuffer), new Uint8Array([1, 2, 3]));
  assert.deepEqual(new Uint8Array(create.user.id as ArrayBuffer), new Uint8Array([7]));
  assert.deepEqual(new Uint8Array(create.excludeCredentials?.[0].id as ArrayBuffer), new Uint8Array([9, 9, 9]));
  const get = requestOptions({ challenge: id, rpId: "lcacode.com", allowCredentials: [{ type: "public-key", id }] });
  assert.equal(get.rpId, "lcacode.com");
  assert.equal(get.allowCredentials?.length, 1);
});

test("credential answer goes back as base64url JSON, empty user handle dropped", () => {
  const buf = (n: number[]) => new Uint8Array(n).buffer;
  const out = credentialJson({
    id: "abc",
    rawId: buf([1]),
    type: "public-key",
    response: { clientDataJSON: buf([123]), authenticatorData: buf([5]), signature: buf([6]), userHandle: buf([]) },
  });
  assert.deepEqual(out, {
    id: "abc",
    rawId: "AQ",
    type: "public-key",
    response: { clientDataJSON: "ew", authenticatorData: "BQ", signature: "Bg" },
  });
});

test("devCall: bearer session token, never cookies, GET only for me", async () => {
  const seen: Request[] = [];
  const r = await devCall(BASE, "me", TOKEN, undefined, fakeFetch(200, { username: "dev", keys: [] }, seen));
  assert.equal(r.kind, "ok");
  assert.equal(seen[0].url, `${BASE}/api/dev/me`);
  assert.equal(seen[0].method, "GET");
  assert.equal(seen[0].credentials, "omit");
  assert.equal(seen[0].headers.get("Authorization"), `Bearer ${TOKEN}`);

  const posted: Request[] = [];
  await devCall(BASE, "login/options", null, { username: "dev" }, fakeFetch(200, {}, posted));
  assert.equal(posted[0].method, "POST");
  assert.equal(posted[0].headers.get("Authorization"), null);
  assert.deepEqual(await posted[0].json(), { username: "dev" });
});

test("devCall: refusals, offline and unconfigured", async () => {
  assert.deepEqual(await devCall(BASE, "login/finish", null, {}, fakeFetch(401, { error: "login_refused" })), {
    kind: "refused",
    status: 401,
    error: "login_refused",
  });
  assert.deepEqual(await devCall(BASE, "me", TOKEN, undefined, fakeFetch(530, {})), { kind: "offline" });
  const down = (async () => {
    throw new TypeError("Failed to fetch");
  }) as typeof fetch;
  assert.deepEqual(await devCall(BASE, "me", TOKEN, undefined, down), { kind: "offline" });
  assert.deepEqual(await devCall(null, "me", TOKEN), { kind: "unconfigured" });
});

test("every gateway dev error has a Thai sentence", () => {
  for (const error of [
    "enroll_refused",
    "key_not_accepted",
    "login_refused",
    "challenge_expired",
    "too_many_attempts",
    "webauthn_not_configured",
    "dev_session_required",
    "dev_store_unavailable",
    "refused",
  ]) {
    assert.doesNotMatch(devErrorText({ kind: "refused", status: 400, error }), /\(400\)/, error);
  }
  assert.match(devErrorText({ kind: "refused", status: 418, error: "teapot" }), /418/);
  assert.match(ceremonyErrorText({ name: "NotAllowedError" }), /ยกเลิก/);
  assert.ok(ceremonyErrorText(new Error("x")));
});

test("dev session: shape-checked, expires, blocked storage is harmless", () => {
  const now = 1_000_000;
  assert.equal(parseDevSession(null), null);
  assert.equal(parseDevSession("{bad"), null);
  assert.equal(parseDevSession(JSON.stringify({ token: "lca_f_nope", username: "d", expiresMs: now + 1 }), now), null);
  assert.equal(parseDevSession(JSON.stringify({ token: TOKEN, username: "d", expiresMs: now }), now), null);
  assert.deepEqual(parseDevSession(JSON.stringify({ token: TOKEN, username: "d", expiresMs: now + 1 }), now), {
    token: TOKEN,
    username: "d",
    expiresMs: now + 1,
  });

  const mem = new Map<string, string>();
  const store = {
    getItem: (k: string) => mem.get(k) ?? null,
    setItem: (k: string, v: string) => void mem.set(k, v),
    removeItem: (k: string) => void mem.delete(k),
  };
  const s = { token: TOKEN, username: "dev", expiresMs: Date.now() + 60_000 };
  saveDevSession(s, store);
  assert.deepEqual(loadDevSession(store), s);
  clearDevSession(store);
  assert.equal(loadDevSession(store), null);

  const blocked = {
    getItem: () => {
      throw new Error("blocked");
    },
    setItem: () => {
      throw new Error("blocked");
    },
    removeItem: () => {
      throw new Error("blocked");
    },
  };
  assert.equal(loadDevSession(blocked), null);
  saveDevSession(s, blocked);
  clearDevSession(blocked);
});
