import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test as base } from "@playwright/test";

export const CORE = "https://core.e2e.test";
export const HUB = "http://127.0.0.1:5190"; // playwright.config.ts webServer
// Built at run time so the secret scan never sees a key-shaped literal.
export const GOOD_KEY = `lca_f_${"e".repeat(40)}`;
export const BAD_KEY = `lca_f_${"x".repeat(40)}`;

export interface FakeCore {
  /** "draining": the gateway is stopping for a restart and answers 503 `{"status": "draining"}`. */
  health: "ok" | "degraded" | "down" | "draining";
  /** How /api/chat answers: an echo reply, quota used up, or the node unreachable. */
  chat?: "ok" | "quota" | "down" | "draining";
  /** /api/whoami answers 503 `draining` (retry_after 2) this many more times, then as usual. */
  whoamiDraining?: number;
  /** How many /api/whoami requests the page made, for assertions. */
  whoamiCalls?: number;
  /** Every chat request body the page sent, for assertions. */
  sent?: unknown[];
  /** F5b: Google sign-in switched on at the node. */
  google?: boolean;
  /** The account the fake Google "chooser" signs in as next. */
  googleUser?: { username: string; name: string };
  /** Make /auth/google/start come back with this error instead of a code. */
  googleError?: string;
  /** F5b PR 2: satang per 1,000 tokens; above 0, account keys pay CHAT_COST per chat. */
  creditPrice?: number;
  /** PR-B: the gateway reports this many older messages left out of the model's context. */
  dropped?: number;
  /**
   * Answer `"stream": true` chats as NDJSON like a streaming node (deltas, then the final line),
   * paced in the page at this many ms per line. Unset: plain JSON, like an older node.
   */
  streamPaceMs?: number;
  /** Hold POST /api/account/session this long (ms), to see the "please wait" screen. */
  slowSession?: number;
  /** Server-side account state, kept across page loads within a test. */
  accounts?: FakeAccounts;
}

export interface FakeAccounts {
  codes: Map<string, string>;
  sessions: Map<string, string>;
  keys: Map<string, { id: string; prefix: string; label: string; purpose: string; secret: string }[]>;
  revoked: string[];
  next: number;
  /** F5b PR 2: satang per account; ledger rows newest last; per-key chat events. */
  wallets: Map<string, number>;
  ledger: { id: number; user: string; at_ms: number; delta_satang: number; reason: string; key_id?: string; tokens?: number }[];
}

export const newAccounts = (): FakeAccounts => ({
  codes: new Map(),
  sessions: new Map(),
  keys: new Map(),
  revoked: [],
  next: 1,
  wallets: new Map(),
  ledger: [],
});

/** Each fake chat on an account key costs this much when the fake core charges credit. */
export const CHAT_COST = 5;

const QUOTA = {
  burst: { used: 1200, limit: 2000000, percent: 1, resets_at: "2026-12-07T10:00:00+07:00" },
  weekly: { used: 4000000, limit: 50000000, percent: 8, resets_at: "2026-12-16T15:00:00+07:00" },
  daily_requests: { used: 3, limit: 1000, percent: 0, resets_at: "2026-12-08T00:00:00+07:00" },
  plan: { tier: "free", scope: "account", bucket: "chat", bonus: { granted: 5000000, remaining: 5000000 } },
};
/** The quota a streamed answer's final line carries: 5-hour window at 7%, so the bar visibly moves. */
const STREAMED_QUOTA = { ...QUOTA, burst: { ...QUOTA.burst, used: 14000, percent: 7 } };

/** Answer the fake core and GitHub from inside the test; block anything else off-site. */
export async function fakeNetwork(page: Page, core: FakeCore = { health: "ok" }) {
  const cors = { "access-control-allow-origin": "*", "content-type": "application/json" };
  if (core.streamPaceMs !== undefined) {
    // page.route answers a body in one piece; re-deliver NDJSON line by line, like a slow node.
    await page.addInitScript((pace: number) => {
      const original = window.fetch.bind(window);
      window.fetch = async (input, init) => {
        const res = await original(input, init);
        if (!(res.headers.get("content-type") ?? "").startsWith("application/x-ndjson")) return res;
        const lines = (await res.text()).split("\n").filter(Boolean);
        const enc = new TextEncoder();
        const body = new ReadableStream<Uint8Array>({
          async start(c) {
            for (const line of lines) {
              await new Promise((r) => setTimeout(r, pace));
              c.enqueue(enc.encode(`${line}\n`));
            }
            c.close();
          },
        });
        return new Response(body, { status: res.status, headers: res.headers });
      };
    }, core.streamPaceMs);
  }
  await page.route(`${CORE}/**`, async (route) => {
    const url = new URL(route.request().url());
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: { ...cors, "access-control-allow-headers": "*" } });
    if (url.pathname === "/api/health") {
      if (core.health === "down") return route.abort("connectionrefused");
      if (core.health === "draining")
        return route.fulfill({ status: 503, headers: cors, body: JSON.stringify({ status: "draining" }) });
      return route.fulfill({ status: 200, headers: cors, body: JSON.stringify({ status: core.health }) });
    }
    if (url.pathname === "/auth/google/start") {
      const asked = url.searchParams.get("return");
      const back = asked === "workspace" || asked === "packages" ? asked : "console";
      if (!core.google || core.googleError)
        return route.fulfill({
          status: 302,
          headers: { location: `${HUB}/#/signin?error=${core.googleError ?? "not_configured"}&return=${back}` },
        });
      const acc = (core.accounts ??= newAccounts());
      const code = `code${acc.next++}`;
      acc.codes.set(code, (core.googleUser ?? { username: "ann@example.com" }).username);
      return route.fulfill({ status: 302, headers: { location: `${HUB}/#/signin?code=${code}&return=${back}` } });
    }
    if (url.pathname.startsWith("/api/account/")) return fakeAccount(route, url, core, cors);
    if (url.pathname === "/api/whoami") {
      core.whoamiCalls = (core.whoamiCalls ?? 0) + 1;
      if (core.whoamiDraining && core.whoamiDraining > 0) {
        core.whoamiDraining -= 1;
        return route.fulfill({ status: 503, headers: cors, body: JSON.stringify({ error: "draining", retry_after: 2 }) });
      }
      const auth = route.request().headers().authorization ?? "";
      const accountKey = [...(core.accounts?.keys.values() ?? [])].flat().some((k) => auth === `Bearer ${k.secret}`);
      if (auth !== `Bearer ${GOOD_KEY}` && !accountKey) return route.fulfill({ status: 401, headers: cors, body: "{}" });
      return route.fulfill({
        status: 200,
        headers: cors,
        body: JSON.stringify({
          username: "e2e",
          tier: "free",
          default_model: "qwen2.5-coder:1.5b",
          models: ["qwen2.5-coder:1.5b", "qwen2.5-coder:0.5b", "lca-ai:latest"],
          model_info: {
            "qwen2.5-coder:1.5b": { label: "Qwen2.5 Coder 1.5B", trained: false, released: null, base: null },
            "qwen2.5-coder:0.5b": { label: "Qwen2.5 Coder 0.5B", trained: false, released: null, base: null },
            "lca-ai:latest": { label: "LCA AI", trained: true, released: "2026-12-09", base: "qwen2.5-coder:1.5b" },
          },
          quota: QUOTA,
        }),
      });
    }
    if (url.pathname === "/api/chat") {
      const body = route.request().postDataJSON();
      const auth = route.request().headers().authorization ?? "";
      const owner = [...(core.accounts?.keys.entries() ?? [])].find(([, ks]) => ks.some((k) => auth === `Bearer ${k.secret}`));
      if (owner && core.creditPrice && core.accounts) {
        const acc = core.accounts;
        const balance = acc.wallets.get(owner[0]);
        if (balance === undefined || balance < CHAT_COST)
          return route.fulfill({
            status: 402,
            headers: cors,
            body: JSON.stringify({
              error: "insufficient_credit",
              credit: balance === undefined ? null : { balance_satang: balance, held_satang: 0, available_satang: balance },
              price_satang_per_1k: core.creditPrice,
            }),
          });
        acc.wallets.set(owner[0], balance - CHAT_COST);
        const key = owner[1].find((k) => auth === `Bearer ${k.secret}`);
        acc.ledger.push({ id: acc.next++, user: owner[0], at_ms: Date.now(), delta_satang: -CHAT_COST, reason: "chat", key_id: key?.id, tokens: 500 });
      }
      core.sent?.push(body);
      if (core.chat === "down") return route.abort("connectionrefused");
      if (core.chat === "draining")
        return route.fulfill({
          status: 503,
          headers: { ...cors, "Retry-After": "10" },
          body: JSON.stringify({ error: "draining", retry_after: 10 }),
        });
      if (core.chat === "quota")
        return route.fulfill({
          status: 429,
          headers: cors,
          body: JSON.stringify({ error: "quota", quota: { ...QUOTA, blocked_by: "burst" } }),
        });
      const last = body.messages.at(-1).content as string;
      const answer = {
        reply: `ได้รับแล้ว: ${last.split("\n")[0]}\n\n\`\`\`python\nprint("hi")\n\`\`\``,
        model: body.model ?? "qwen2.5-coder:1.5b",
        quota: QUOTA,
        context: { num_ctx: 8192, prompt_tokens: 900, dropped_messages: core.dropped ?? 0, shortened_messages: 0 },
      };
      if (core.streamPaceMs !== undefined && body.stream === true) {
        const pieces = answer.reply.match(/[\s\S]{1,6}/g) ?? [];
        const lines = [
          ...pieces.map((delta) => JSON.stringify({ delta })),
          JSON.stringify({ ...answer, quota: STREAMED_QUOTA, usage: { prompt_tokens: 900, completion_tokens: 20 }, done: true }),
        ];
        return route.fulfill({
          status: 200,
          headers: { ...cors, "content-type": "application/x-ndjson; charset=utf-8" },
          body: `${lines.join("\n")}\n`,
        });
      }
      return route.fulfill({ status: 200, headers: cors, body: JSON.stringify(answer) });
    }
    return route.fulfill({ status: 404, headers: cors, body: "{}" });
  });
  await page.route("https://api.github.com/**", (route) => route.fulfill({ status: 404, body: "{}" }));
}

type Route = Parameters<Parameters<Page["route"]>[1]>[0];

async function fakeAccount(route: Route, url: URL, core: FakeCore, cors: Record<string, string>) {
  const acc = (core.accounts ??= newAccounts());
  const reply = (status: number, body: unknown) => route.fulfill({ status, headers: cors, body: JSON.stringify(body) });
  const name = (u: string) => (core.googleUser?.username === u ? core.googleUser.name : u.split("@")[0]);
  const path = url.pathname.replace("/api/account/", "");
  const body = route.request().method() === "POST" ? (route.request().postDataJSON() ?? {}) : {};
  if (path === "config") return reply(200, { google: !!core.google });
  if (path === "session") {
    if (core.slowSession) await new Promise((r) => setTimeout(r, core.slowSession));
    const user = acc.codes.get(body.code);
    if (!user) return reply(401, { error: "invalid_code" });
    acc.codes.delete(body.code);
    const token = `lca_s_${"t".repeat(20)}${acc.next++}`;
    acc.sessions.set(token, user);
    return reply(200, { token, expires_ms: Date.now() + 86_400_000, account: { username: user, name: name(user), email: user } });
  }
  const user = acc.sessions.get((route.request().headers().authorization ?? "").replace("Bearer ", ""));
  if (!user) return reply(401, { error: "account_session_required" });
  const mine = acc.keys.get(user) ?? [];
  acc.keys.set(user, mine);
  const pub = (k: (typeof mine)[number]) => ({ id: k.id, prefix: k.prefix, label: k.label, purpose: k.purpose, tier: "free", created_at: "2026-12-07T10:00:00+07:00" });
  if (path === "me") return reply(200, { account: { username: user, name: name(user), email: user }, keys: mine.map(pub), max_keys: 10 });
  if (path === "wallet") {
    const balance = acc.wallets.get(user) ?? 0;
    const history = acc.ledger
      .filter((l) => l.user === user)
      .reverse()
      .map((l) => {
        const k = mine.find((x) => x.id === l.key_id);
        return { ...l, key_prefix: k?.prefix ?? null, key_label: k?.label ?? "" };
      });
    return reply(200, {
      wallet: { balance_satang: balance, held_satang: 0, available_satang: balance, history },
      price_satang_per_1k: core.creditPrice ?? 0,
      billing: (core.creditPrice ?? 0) > 0,
    });
  }
  if (path === "usage") {
    if (!mine.some((k) => k.id === body.key)) return reply(404, { error: "not_found" });
    const rows = acc.ledger.filter((l) => l.key_id === body.key && l.reason === "chat").reverse();
    return reply(200, {
      usage: {
        totals: { requests: rows.length, tokens: rows.length * 500, satang: rows.length * CHAT_COST },
        events: rows.map((l) => ({ id: l.id, at_ms: l.at_ms, model: "qwen2.5-coder:1.5b", prompt_tokens: 300, completion_tokens: 200, charged_tokens: 500, satang: CHAT_COST })),
      },
      price_satang_per_1k: core.creditPrice ?? 0,
    });
  }
  if (path === "keys") {
    if (mine.length >= 10) return reply(409, { error: "refused", detail: "full" });
    const n = acc.next++;
    const secret = `lca_f_${String(n).padStart(4, "0")}${"k".repeat(40)}`;
    const k = { id: `k${n}`, prefix: secret.slice(0, 12), label: body.label, purpose: body.purpose, secret };
    mine.push(k);
    return reply(201, { key: { ...pub(k), key: secret } });
  }
  if (path === "keys/revoke") {
    const i = mine.findIndex((k) => k.id === body.id);
    if (i < 0) return reply(404, { error: "not_found" });
    acc.revoked.push(mine[i].id);
    mine.splice(i, 1);
    return reply(200, { ok: true });
  }
  if (path === "logout") {
    acc.sessions.delete((route.request().headers().authorization ?? "").replace("Bearer ", ""));
    return reply(200, { ok: true });
  }
  return reply(404, { error: "not_found" });
}

export const test = base.extend<{ core: FakeCore; net: void }>({
  core: async ({}, use) => {
    await use({ health: "ok", chat: "ok", sent: [] });
  },
  net: [
    async ({ page, core }, use) => {
      await fakeNetwork(page, core);
      await use();
    },
    { auto: true },
  ],
});

export { expect };

/** WCAG 2 A/AA violations on the page, as short strings (empty when clean). */
export async function axe(page: Page): Promise<string[]> {
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  return r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
}

/**
 * Be signed in with Google the way #/signin leaves the browser: an account in the account store
 * whose Web Chat key is GOOD_KEY, mirrored in the key store. The website has no other way in.
 * Pass `core` to also give the fake core the session, for pages that call /api/account/*.
 */
export async function signInWithGoogle(page: Page, core?: FakeCore, webKey: string = GOOD_KEY) {
  const user = "e2e@example.com";
  const token = `lca_s_${"e".repeat(20)}`;
  if (core) {
    const acc = (core.accounts ??= newAccounts());
    acc.sessions.set(token, user);
    acc.keys.set(user, [{ id: "w1", prefix: webKey.slice(0, 12), label: "Web Chat", purpose: "web", secret: webKey }]);
  }
  await page.goto("/#/");
  await page.evaluate(
    ({ account, key }) => {
      localStorage.setItem("lca.accounts.v1", JSON.stringify([account]));
      localStorage.setItem("lca.accounts.active", account.username);
      localStorage.setItem("lca.accessKey", key);
    },
    {
      account: { username: user, name: "E2E", email: user, token, expiresMs: 0, webKey, webKeyId: "w1" },
      key: webKey,
    },
  );
}

export async function noHorizontalScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow, "page scrolls sideways").toBeLessThanOrEqual(0);
}
