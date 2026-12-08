import assert from "node:assert/strict";
import { test } from "node:test";
import {
  activeAccount,
  finishSignIn,
  loadAccounts,
  MAX_ACCOUNTS,
  parseSignInHash,
  removeAccount,
  returnRoute,
  saveAccount,
  setActiveAccount,
  signInErrorText,
  signOutAccount,
  type StoredAccount,
} from "../src/lib/accounts.ts";
import { parseRoute } from "../src/lib/router.ts";
import {
  accountMe,
  accountSignIn,
  createAccountKey,
  googleStartUrl,
  parseAccountKey,
} from "../src/lib/coreApi.ts";

function memory() {
  const m = new Map<string, string>();
  return {
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => void m.set(k, v),
    removeItem: (k: string) => void m.delete(k),
  };
}

const acct = (name: string, expiresMs = 10_000): StoredAccount => ({
  username: `${name}@example.com`,
  name,
  email: `${name}@example.com`,
  token: `lca_s_${name}`,
  expiresMs,
  webKey: null,
});

test("accounts: add, switch, remove; the newest is active", () => {
  const s = memory();
  saveAccount(acct("ann"), s);
  saveAccount(acct("bob"), s);
  assert.equal(activeAccount(s, 0)?.name, "bob");
  assert.equal(setActiveAccount("ann@example.com", s)?.name, "ann");
  assert.equal(activeAccount(s, 0)?.name, "ann");
  assert.equal(setActiveAccount("nobody", s), null);
  assert.equal(removeAccount("ann@example.com", s)?.name, "bob");
  assert.deepEqual(loadAccounts(s, 0).map((a) => a.name), ["bob"]);
  assert.equal(removeAccount("bob@example.com", s), null);
  assert.equal(activeAccount(s, 0), null);
});

test("accounts: expired sessions drop out and the list is capped", () => {
  const s = memory();
  saveAccount(acct("old", 5), s);
  for (let i = 0; i < MAX_ACCOUNTS; i++) saveAccount(acct(`u${i}`), s);
  const names = loadAccounts(s, 0).map((a) => a.name);
  assert.equal(names.length, MAX_ACCOUNTS);
  assert.ok(!names.includes("old"));
  saveAccount(acct("late", 5), s);
  assert.ok(!loadAccounts(s, 100).some((a) => a.name === "late"));
});

test("accounts: broken or blocked storage reads as signed out", () => {
  const s = memory();
  s.setItem("lca.accounts.v1", "{not json");
  assert.deepEqual(loadAccounts(s), []);
  const blocked = {
    getItem: () => {
      throw new Error("blocked");
    },
    setItem: () => {
      throw new Error("blocked");
    },
    removeItem: () => {},
  };
  saveAccount(acct("ann"), blocked);
  assert.equal(activeAccount(blocked), null);
  assert.equal(activeAccount(null), null);
});

test("sign-in fragment: code or error, and where to go next", () => {
  assert.deepEqual(parseSignInHash("#/signin?code=abc&return=workspace"), { code: "abc", error: null, back: "workspace" });
  assert.deepEqual(parseSignInHash("#/signin?error=cancelled"), { code: null, error: "cancelled", back: "console" });
  assert.deepEqual(parseSignInHash("#/signin"), { code: null, error: null, back: "console" });
  assert.equal(parseRoute("#/signin?code=abc&return=workspace"), "signin");
  assert.equal(returnRoute("workspace"), "new");
  assert.equal(returnRoute("console"), "platform/keys");
  assert.equal(returnRoute("packages"), "packages");
  assert.equal(parseSignInHash("#/signin?code=x&return=packages").back, "packages");
  assert.equal(parseSignInHash("#/signin?code=x&return=evil").back, "console");
  assert.match(signInErrorText("disabled"), /ถูกปิด/);
  assert.ok(signInErrorText("whatever").length > 0);
});

test("google start URL needs a configured core", () => {
  assert.equal(googleStartUrl(null, "console"), null);
  assert.equal(googleStartUrl("https://core.example.test", "workspace"), "https://core.example.test/auth/google/start?return=workspace");
});

const reply = (status: number, body: unknown) => async () =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

test("account calls parse replies and map failures", async () => {
  const base = "https://core.example.test";
  const ok = await accountSignIn(base, "c", reply(200, { token: "lca_s_x", expires_ms: 5, account: { username: "a@b.c", name: "A" } }));
  assert.equal(ok.kind, "ok");
  assert.equal(ok.kind === "ok" && ok.value.account.email, "a@b.c");
  assert.equal((await accountSignIn(base, "c", reply(200, { token: "lca_f_x", account: { username: "a" } }))).kind, "refused");
  assert.equal((await accountSignIn(base, "c", reply(401, { error: "invalid_code" }))).kind, "signedOut");
  assert.equal((await accountMe(base, "t", reply(503, {}))).kind, "offline");
  assert.equal(
    (await accountMe(base, "t", async () => {
      throw new TypeError("network");
    })).kind,
    "offline",
  );
  assert.equal((await accountMe(null, "t")).kind, "unconfigured");
  const me = await accountMe(base, "t", reply(200, { account: { username: "a" }, keys: [{ id: "1", prefix: "lca_f_abc" }, { id: "" }], max_keys: 10 }));
  assert.equal(me.kind === "ok" && me.value.keys.length, 1);
  const refused = await createAccountKey(base, "t", "x", "web", reply(409, { error: "refused", detail: "ครบแล้ว" }));
  assert.deepEqual(refused, { kind: "refused", status: 409, message: "ครบแล้ว" });
  const made = await createAccountKey(base, "t", "x", "web", reply(201, { key: { id: "9", prefix: "lca_f_abc", purpose: "web", key: `lca_f_${"z".repeat(43)}` } }));
  assert.equal(made.kind === "ok" && made.value.purpose, "web");
});

test("account keys ignore unknown purposes", () => {
  assert.equal(parseAccountKey({ id: "1", prefix: "p", purpose: "root" })?.purpose, null);
  assert.equal(parseAccountKey({ id: "1" }), null);
});

/** A fake core for the sign-in flow: records each /api/account/* call. */
function fakeCore(opts: { keys?: { id: string; prefix: string }[]; full?: boolean; badCode?: boolean } = {}) {
  const calls: string[] = [];
  const secret = `lca_f_${"w".repeat(43)}`;
  const impl = (async (input: Request) => {
    const route = new URL(input.url).pathname.replace("/api/account/", "");
    calls.push(route);
    const json = (status: number, body: unknown) =>
      new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
    if (route === "session")
      return opts.badCode
        ? json(401, { error: "invalid_code" })
        : json(200, { token: "lca_s_t", expires_ms: 9e15, account: { username: "ann@example.com", name: "Ann" } });
    if (route === "me") return json(200, { account: { username: "ann@example.com" }, keys: opts.keys ?? [], max_keys: 10 });
    if (route === "keys")
      return opts.full
        ? json(409, { error: "refused", detail: "full" })
        : json(201, { key: { id: "k1", prefix: secret.slice(0, 12), purpose: "web", key: secret } });
    return json(200, { ok: true });
  }) as unknown as typeof fetch;
  return { calls, impl, secret };
}

test("finishSignIn: session, then a new Web Chat key, saved as the active account", async () => {
  const s = memory();
  const core = fakeCore();
  const r = await finishSignIn("https://core.example.test", "code", s, core.impl);
  assert.equal(r.kind, "ok");
  assert.deepEqual(core.calls, ["session", "me", "keys"]);
  const a = activeAccount(s, 0);
  assert.equal(a?.webKey, core.secret);
  assert.equal(a?.webKeyId, "k1");
  assert.equal(a?.token, "lca_s_t");
});

test("finishSignIn: reuses the stored Web Chat key while the core still lists it", async () => {
  const s = memory();
  const secret = `lca_f_${"w".repeat(43)}`;
  saveAccount({ ...acct("ann"), username: "ann@example.com", webKey: secret, webKeyId: "k0" }, s);
  const core = fakeCore({ keys: [{ id: "k0", prefix: secret.slice(0, 12) }] });
  await finishSignIn("https://core.example.test", "code", s, core.impl);
  assert.deepEqual(core.calls, ["session", "me"]);
  assert.equal(activeAccount(s, 0)?.webKeyId, "k0");
  // revoked elsewhere: a new one is made
  const again = fakeCore({ keys: [] });
  await finishSignIn("https://core.example.test", "code", s, again.impl);
  assert.deepEqual(again.calls, ["session", "me", "keys"]);
});

test("finishSignIn: a full key list still signs in; a bad code does not", async () => {
  const s = memory();
  const full = await finishSignIn("https://core.example.test", "code", s, fakeCore({ full: true }).impl);
  assert.equal(full.kind === "ok" && full.account.webKey, null);
  const bad = await finishSignIn("https://core.example.test", "code", memory(), fakeCore({ badCode: true }).impl);
  assert.deepEqual(bad, { kind: "error", error: "invalid_code" });
  assert.deepEqual(await finishSignIn(null, "code", memory()), { kind: "error", error: "not_configured" });
});

test("signOutAccount revokes the Web Chat key, ends the session and forgets the account", async () => {
  const s = memory();
  const ann = { ...acct("ann"), webKeyId: "k1" };
  saveAccount(acct("bob"), s);
  saveAccount(ann, s);
  const core = fakeCore();
  const next = await signOutAccount("https://core.example.test", ann, s, core.impl);
  assert.deepEqual(core.calls, ["keys/revoke", "logout"]);
  assert.equal(next?.name, "bob");
});
