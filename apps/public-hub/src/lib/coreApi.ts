// The one authorized bridge from Domain A to Domain B (see docs/DOMAIN_BOUNDARY.md, rule A4).
//
// It talks only to the gated gateway named in VITE_CORE_API_URL (core.lcacode.com, published
// by the Cloudflare Tunnel). The Access Key goes in the Authorization header, cookies are
// never sent (credentials: "omit"), and nothing here knows a host, port or path of the
// core beyond the workspace routes below (whoami, chat, quota), the status-only health route,
// the developer routes (F5) and the Google account routes (F5b).

import { parseQuota, type Quota } from "./quota.ts";

export interface Identity {
  username: string | null;
  tier: string | null;
  defaultModel: string | null;
  /** Models the node accepts (the first is its default). Empty for an older gateway. */
  models: string[];
  /** Display facts per model from `model_info`. Empty for an older gateway (labels fall back). */
  modelInfo: Record<string, ModelInfo>;
  /** This key's quota windows, or null from a gateway without quota telemetry. */
  quota: Quota | null;
}

/** How the picker names a model: "LCA AI" for the operator's trained model, with its release day. */
export interface ModelInfo {
  label: string;
  trained: boolean;
  /** YYYY-MM-DD, or null. */
  released: string | null;
  base: string | null;
}

/** What the public badge shows before (and without) a key. */
/** "restarting": the gateway is draining before a restart (503 `{"status": "draining"}`), back soon. */
export type NodeHealth = "online" | "degraded" | "restarting" | "offline" | "unknown";

export type KeyCheck =
  | { kind: "unconfigured" }
  | { kind: "connected"; me: Identity }
  | { kind: "invalid" }
  /** The gateway is draining before a restart (503 `draining`); check again after `retryAfter` s. */
  | { kind: "restarting"; retryAfter: number }
  | { kind: "offline" }
  | { kind: "error"; status: number };

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

/** Prepaid credit of a Google account, in satang (F5b PR 2). */
export interface Credit {
  balanceSatang: number;
  heldSatang: number;
  availableSatang: number;
}

/** What the gateway fitted into the model's context (PR-B), or null from an older gateway. */
export interface ChatContext {
  numCtx: number;
  promptTokens: number;
  droppedMessages: number;
  shortenedMessages: number;
}

function parseContext(raw: unknown): ChatContext | null {
  if (!raw || typeof raw !== "object") return null;
  const c = raw as Record<string, unknown>;
  const n = (v: unknown) => (typeof v === "number" && Number.isInteger(v) && v >= 0 ? v : null);
  const numCtx = n(c.num_ctx);
  const promptTokens = n(c.prompt_tokens);
  if (numCtx === null || promptTokens === null) return null;
  return {
    numCtx,
    promptTokens,
    droppedMessages: n(c.dropped_messages) ?? 0,
    shortenedMessages: n(c.shortened_messages) ?? 0,
  };
}

/** "ตัดข้อความเก่า 6 ข้อความออก…" when the gateway left something out, else null. */
export function contextNote(c: ChatContext | null): string | null {
  if (!c || (c.droppedMessages === 0 && c.shortenedMessages === 0)) return null;
  const parts: string[] = [];
  if (c.droppedMessages > 0) parts.push(`ไม่ได้ส่งข้อความเก่า ${c.droppedMessages} ข้อความ`);
  if (c.shortenedMessages > 0) parts.push(`ย่อข้อความยาว ${c.shortenedMessages} ข้อความ`);
  return `${parts.join(" และ")} เพื่อให้พอดีกับความจำของโมเดล (${c.numCtx.toLocaleString("en-US")} token) ถ้าคำตอบลืมเรื่องก่อนหน้า ให้เริ่มแชตใหม่พร้อมสรุปสั้นๆ`;
}

/** Why the node answered with another model than the one picked (the gateway's `model_fallback`). */
export type ModelFallback = "not_offered" | "low_ram" | "model_failed";

const FALLBACKS: readonly string[] = ["not_offered", "low_ram", "model_failed"];

/** "ตอบโดย … แทน …" when the node answered with another model, else null. `name` turns a model id into its label. */
export function fallbackNote(
  r: { model: string; requestedModel: string | null; modelFallback: ModelFallback | null },
  name: (model: string) => string = (m) => m,
): string | null {
  if (!r.modelFallback || !r.model) return null;
  const asked = r.requestedModel ? name(r.requestedModel) : "โมเดลที่เลือก";
  const why =
    r.modelFallback === "low_ram"
      ? "แรมว่างบนเครื่องไม่พอ"
      : r.modelFallback === "model_failed"
        ? "โมเดลนั้นไม่ตอบ"
        : "เครื่องนี้ไม่มีโมเดลนั้น";
  return `ตอบโดย ${name(r.model)} แทน ${asked} (${why})`;
}

export type ChatResult =
  | {
      kind: "ok";
      reply: string;
      /** The model that actually answered. */
      model: string;
      /** Set only when `model` is not the one asked for. */
      requestedModel: string | null;
      modelFallback: ModelFallback | null;
      remaining: number | null;
      quota: Quota | null;
      credit: Credit | null;
      context: ChatContext | null;
    }
  | { kind: "credit"; credit: Credit | null; priceSatangPer1k: number }
  | { kind: "unconfigured" }
  | { kind: "invalid" }
  | { kind: "quota"; quota: Quota | null }
  | { kind: "rateLimited"; retryAfter: number }
  | { kind: "busy" }
  /** The gateway is draining before a restart (503 `draining`); retry after `retryAfter` seconds. */
  | { kind: "restarting"; retryAfter: number }
  | { kind: "model"; model: string }
  | { kind: "modelNotAllowed"; models: string[] }
  | { kind: "rejected"; message: string }
  | { kind: "offline" }
  | { kind: "error"; status: number };

export type CoreRoute = "whoami" | "chat" | "quota" | "health";

/** Full URL of a core route, for docs and snippets. Only this file spells core paths (rule A4). */
export function coreUrl(base: string | null, route: CoreRoute): string {
  return `${base ?? DEFAULT_CORE_BASE}/api/${route}`;
}

/** Where the public docs point people when the build has no VITE_CORE_API_URL. */
export const DEFAULT_CORE_BASE = "https://core.lcacode.com";

const KEY_SHAPE = /^lca_[fp]_[A-Za-z0-9_-]{32,64}$/;

export function looksLikeAccessKey(value: string): boolean {
  return KEY_SHAPE.test(value.trim());
}

export function coreApiBase(raw: string | undefined): string | null {
  const value = (raw ?? "").trim().replace(/\/+$/, "");
  if (!value) return null;
  try {
    const url = new URL(value);
    // The key travels on every call, so plain HTTP is refused outside local testing.
    if (url.protocol !== "https:" && url.hostname !== "localhost") return null;
    if (url.pathname !== "/" && url.pathname !== "") return null;
    return url.origin;
  } catch {
    return null;
  }
}

function request(base: string, route: "whoami" | "chat", key: string, init: RequestInit): Request {
  return new Request(`${base}/api/${route}`, {
    ...init,
    credentials: "omit",
    mode: "cors",
    cache: "no-store",
    headers: { Authorization: `Bearer ${key.trim()}`, Accept: "application/json", ...(init.headers ?? {}) },
  });
}

async function json(res: Response): Promise<Record<string, unknown>> {
  const body = await res.json().catch(() => ({}));
  return body && typeof body === "object" ? (body as Record<string, unknown>) : {};
}

const str = (v: unknown): string | null => (typeof v === "string" && v ? v : null);

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** `model_info` of /api/whoami, only for models the node offers; anything malformed is dropped. */
export function parseModelInfo(raw: unknown, models: string[]): Record<string, ModelInfo> {
  const out: Record<string, ModelInfo> = {};
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return out;
  for (const m of models) {
    const v = Object.hasOwn(raw, m) ? (raw as Record<string, unknown>)[m] : null;
    if (!v || typeof v !== "object") continue;
    const r = v as Record<string, unknown>;
    const label = str(r.label);
    if (!label) continue;
    const released = str(r.released);
    out[m] = {
      label: label.slice(0, 40),
      trained: r.trained === true,
      released: released && DAY.test(released) ? released : null,
      base: str(r.base),
    };
  }
  return out;
}

// A gateway that is down usually refuses at once, but a stalled tunnel can hold a request
// open. Every call has a deadline so the page shows "offline" instead of spinning.
export const KEY_CHECK_TIMEOUT_MS = 10_000;
// The gateway queues a chat for up to 30 s and gives the model 95 s; Cloudflare itself gives
// up at 100 s. Past this, the answer is never coming (and the gateway refunds the quota).
export const CHAT_TIMEOUT_MS = 140_000;
export const HEALTH_TIMEOUT_MS = 6_000;

export async function fetchWithTimeout(
  fetchImpl: typeof fetch,
  req: Request,
  ms: number,
): Promise<Response> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  try {
    return await fetchImpl(new Request(req, { signal: ctrl.signal }));
  } finally {
    clearTimeout(timer);
  }
}

export async function checkKey(
  base: string | null,
  key: string,
  fetchImpl: typeof fetch = fetch,
  timeoutMs = KEY_CHECK_TIMEOUT_MS,
): Promise<KeyCheck> {
  if (!base) return { kind: "unconfigured" };
  if (!looksLikeAccessKey(key)) return { kind: "invalid" };
  let res: Response;
  try {
    res = await fetchWithTimeout(fetchImpl, request(base, "whoami", key, { method: "GET" }), timeoutMs);
  } catch {
    return { kind: "offline" };
  }
  if (res.status === 401 || res.status === 403) return { kind: "invalid" };
  if (res.status === 503) {
    const drain = await json(res);
    if (drain.error === "draining") return { kind: "restarting", retryAfter: retryAfterOf(res, drain, 10) };
  }
  if (res.status === 502 || res.status === 503 || res.status === 504 || res.status === 530) return { kind: "offline" };
  if (!res.ok) return { kind: "error", status: res.status };
  const body = await json(res);
  const models = Array.isArray(body.models) ? body.models.filter((m): m is string => typeof m === "string" && !!m) : [];
  return {
    kind: "connected",
    me: {
      username: str(body.username),
      tier: str(body.tier),
      defaultModel: str(body.default_model),
      models,
      modelInfo: parseModelInfo(body.model_info, models),
      quota: parseQuota(body.quota),
    },
  };
}

/** Public node status for the badge. No key is sent: this route answers only a status word. */
export async function checkHealth(
  base: string | null,
  fetchImpl: typeof fetch = fetch,
  timeoutMs = HEALTH_TIMEOUT_MS,
): Promise<NodeHealth> {
  if (!base) return "unknown";
  let res: Response;
  try {
    res = await fetchWithTimeout(
      fetchImpl,
      new Request(`${base}/api/health`, { method: "GET", credentials: "omit", mode: "cors", cache: "no-store" }),
      timeoutMs,
    );
  } catch {
    return "offline";
  }
  const body = await json(res);
  if (res.ok && body.status === "ok") return "online";
  if (res.ok && body.status === "degraded") return "degraded";
  if (res.status === 503 && body.status === "fail") return "degraded";
  if (res.status === 503 && body.status === "draining") return "restarting";
  if (res.status >= 500) return "offline";
  return "unknown"; // an older gateway without the route (redirect, 401, 404)
}

export async function sendChat(
  base: string | null,
  key: string,
  messages: ChatMessage[],
  fetchImpl: typeof fetch = fetch,
  timeoutMs = CHAT_TIMEOUT_MS,
  model?: string | null,
): Promise<ChatResult> {
  if (!base) return { kind: "unconfigured" };
  let res: Response;
  try {
    res = await fetchWithTimeout(
      fetchImpl,
      request(base, "chat", key, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(model ? { messages, model } : { messages }),
      }),
      timeoutMs,
    );
  } catch {
    return { kind: "offline" };
  }
  const body = await json(res);
  if (res.ok) return chatOk(body);
  return chatFailure(res, body);
}

function chatOk(body: Record<string, unknown>, streamed?: string): ChatResult {
  return {
    kind: "ok",
    reply: str(body.reply) ?? streamed ?? "",
    model: str(body.model) ?? "",
    requestedModel: str(body.requested_model),
    modelFallback:
      typeof body.model_fallback === "string" && FALLBACKS.includes(body.model_fallback)
        ? (body.model_fallback as ModelFallback)
        : null,
    remaining: typeof body.remaining === "number" ? body.remaining : null,
    quota: parseQuota(body.quota),
    credit: parseCredit(body.credit),
    context: parseContext(body.context),
  };
}

/**
 * Seconds to wait before retrying. The body's `retry_after` is authoritative: the gateway's CORS
 * response does not expose `Retry-After` (only Content-Type), so a cross-origin page usually
 * cannot read the header. The header is only a fallback for same-origin callers and tests.
 * Clamped to RETRY_AFTER_MAX_S so a bogus value cannot park the UI for hours.
 */
const RETRY_AFTER_MAX_S = 300;

function retryAfterOf(res: { headers?: Headers }, body: Record<string, unknown>, fallback: number): number {
  if (typeof body.retry_after === "number" && body.retry_after > 0)
    return Math.min(Math.ceil(body.retry_after), RETRY_AFTER_MAX_S);
  const h = Number(res.headers?.get("Retry-After"));
  return Number.isFinite(h) && h > 0 ? Math.min(Math.ceil(h), RETRY_AFTER_MAX_S) : fallback;
}

function chatFailure(res: { status: number; headers?: Headers }, body: Record<string, unknown>): ChatResult {
  if (res.status === 401 || res.status === 403) return { kind: "invalid" };
  if (res.status === 402 && body.error === "insufficient_credit")
    return { kind: "credit", credit: parseCredit(body.credit), priceSatangPer1k: int(body.price_satang_per_1k) ?? 0 };
  if (res.status === 429 && body.error === "rate_limited") {
    const after =
      typeof body.retry_after === "number" && body.retry_after > 0 ? Math.min(Math.ceil(body.retry_after), RETRY_AFTER_MAX_S) : 5;
    return { kind: "rateLimited", retryAfter: after };
  }
  if (res.status === 429) return { kind: "quota", quota: parseQuota(body.quota) };
  if (res.status === 503 && body.error === "busy") return { kind: "busy" };
  if (res.status === 503 && body.error === "draining") return { kind: "restarting", retryAfter: retryAfterOf(res, body, 10) };
  if (res.status === 502 && body.error === "model_unavailable") return { kind: "model", model: str(body.model) ?? "" };
  if (res.status === 400 && body.error === "model_not_allowed") {
    const models = Array.isArray(body.models) ? body.models.filter((m): m is string => typeof m === "string") : [];
    return { kind: "modelNotAllowed", models };
  }
  if (res.status === 400) return { kind: "rejected", message: str(body.error) ?? "The request wasn't accepted." };
  if (res.status >= 502) return { kind: "offline" };
  return { kind: "error", status: res.status };
}

// ---------- streamed chat ("stream": true, NDJSON) ----------
// A node that streams answers `application/x-ndjson`: `{"delta": "..."}` lines, then one final
// line with the usual reply fields plus `"done": true` (or `{"error", "done": true}`). An older
// node ignores the flag and answers plain JSON, which is read exactly like sendChat's reply.

export const NDJSON = "application/x-ndjson";

/** Complete lines of `buffer` and the unfinished tail to keep for the next chunk. */
export function splitLines(buffer: string): { lines: string[]; rest: string } {
  const parts = buffer.split("\n");
  const rest = parts.pop() ?? "";
  return { lines: parts.map((l) => l.trim()).filter(Boolean), rest };
}

export type StreamLine =
  | { kind: "delta"; text: string }
  | { kind: "done"; body: Record<string, unknown> }
  | { kind: "error"; model: string };

/** One NDJSON line of a streamed chat, or null for anything malformed (skipped). */
export function parseStreamLine(line: string): StreamLine | null {
  let v: unknown;
  try {
    v = JSON.parse(line);
  } catch {
    return null;
  }
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const o = v as Record<string, unknown>;
  if (o.done === true) return o.error ? { kind: "error", model: str(o.model) ?? "" } : { kind: "done", body: o };
  if (typeof o.delta === "string") return { kind: "delta", text: o.delta };
  return null;
}

/** Can this browser read a response body as it arrives? */
export function canStream(): boolean {
  return (
    typeof ReadableStream !== "undefined" &&
    typeof TextDecoder !== "undefined" &&
    typeof Response !== "undefined" &&
    "body" in Response.prototype
  );
}

/**
 * Like sendChat, but asks the node to stream and calls `onText` with the answer so far after
 * every piece. Falls back to sendChat when the browser cannot read a stream, and reads a plain
 * JSON reply (an older node, or any error status) the same way sendChat does.
 */
export async function sendChatStream(
  base: string | null,
  key: string,
  messages: ChatMessage[],
  onText: (textSoFar: string) => void,
  fetchImpl: typeof fetch = fetch,
  timeoutMs = CHAT_TIMEOUT_MS,
  model?: string | null,
  streamable: boolean = canStream(),
): Promise<ChatResult> {
  if (!streamable) return sendChat(base, key, messages, fetchImpl, timeoutMs, model);
  if (!base) return { kind: "unconfigured" };
  // One deadline for the whole answer, body included (fetchWithTimeout stops at the headers).
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const req = request(base, "chat", key, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: `${NDJSON}, application/json` },
      body: JSON.stringify(model ? { messages, model, stream: true } : { messages, stream: true }),
    });
    const res = await fetchImpl(new Request(req, { signal: ctrl.signal }));
    const ctype = (res.headers.get("Content-Type") ?? "").toLowerCase();
    if (!res.ok || !ctype.startsWith(NDJSON) || !res.body) {
      const body = await json(res);
      return res.ok ? chatOk(body) : chatFailure(res, body);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let text = "";
    for (;;) {
      const { value, done } = await reader.read();
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      const { lines, rest } = splitLines(done ? `${buffer}\n` : buffer);
      buffer = rest;
      for (const line of lines) {
        const ev = parseStreamLine(line);
        if (!ev) continue;
        if (ev.kind === "delta") {
          text += ev.text;
          onText(text);
          continue;
        }
        void reader.cancel().catch(() => {});
        return ev.kind === "done" ? chatOk(ev.body, text) : { kind: "model", model: ev.model };
      }
      if (done) return { kind: "offline" }; // the stream ended without its final line
    }
  } catch {
    return { kind: "offline" };
  } finally {
    clearTimeout(timer);
  }
}

// ---------- developer login (F5): hardware security keys / passkeys ----------
// The browser does the WebAuthn ceremony; these calls only carry its JSON to the gateway.
// The developer session token (lca_dev_...) goes in the Authorization header like an Access
// Key, never as a cookie, and this file does not store it (see devSession.ts).

export type DevRoute =
  | "me"
  | "logout"
  | "keys/remove"
  | "enroll/options"
  | "enroll/finish"
  | "login/options"
  | "login/finish";

export type DevResult =
  | { kind: "ok"; status: number; body: Record<string, unknown> }
  | { kind: "refused"; status: number; error: string }
  | { kind: "offline" }
  | { kind: "unconfigured" };

export const DEV_TIMEOUT_MS = 15_000;

export async function devCall(
  base: string | null,
  route: DevRoute,
  token: string | null,
  body?: Record<string, unknown>,
  fetchImpl: typeof fetch = fetch,
  timeoutMs = DEV_TIMEOUT_MS,
): Promise<DevResult> {
  if (!base) return { kind: "unconfigured" };
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetchWithTimeout(
      fetchImpl,
      new Request(`${base}/api/dev/${route}`, {
        method: route === "me" ? "GET" : "POST",
        credentials: "omit",
        mode: "cors",
        cache: "no-store",
        headers,
        body: route === "me" ? undefined : JSON.stringify(body ?? {}),
      }),
      timeoutMs,
    );
  } catch {
    return { kind: "offline" };
  }
  const data = await json(res);
  if (res.ok) return { kind: "ok", status: res.status, body: data };
  if (res.status === 502 || res.status === 504 || res.status === 530) return { kind: "offline" };
  return { kind: "refused", status: res.status, error: str(data.error) ?? `http_${res.status}` };
}


// ---- F5b: Google accounts on the hub ----
// The browser goes to the core's sign-in start route (a full-page navigation, not a fetch), and
// comes back to #/signin with a one-time code. Account calls carry a session token
// (lca_s_...) in the Authorization header, never a cookie.

export type KeyPurpose = "web" | "terminal" | "agent";
export type SignInReturn = "console" | "workspace" | "packages";

export interface Account {
  username: string;
  name: string;
  email: string;
}

export interface AccountKey {
  id: string;
  prefix: string;
  label: string;
  purpose: KeyPurpose | null;
  tier: string;
  createdAt: string | null;
}

export type AccountResult<T> =
  | { kind: "ok"; value: T }
  | { kind: "signedOut" }
  | { kind: "refused"; message: string; status: number }
  | { kind: "offline" }
  | { kind: "unconfigured" };

export const ACCOUNT_TIMEOUT_MS = 15_000;

/** Where the "เข้าสู่ระบบด้วย Google" button sends the browser. */
export function googleStartUrl(base: string | null, back: SignInReturn): string | null {
  return base ? `${base}/auth/google/start?return=${back}` : null;
}

async function accountCall(
  base: string | null,
  method: "GET" | "POST",
  route: string,
  token: string | null,
  body: Record<string, unknown> | undefined,
  fetchImpl: typeof fetch,
): Promise<AccountResult<Record<string, unknown>>> {
  if (!base) return { kind: "unconfigured" };
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (method === "POST") headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetchWithTimeout(
      fetchImpl,
      new Request(`${base}/api/account/${route}`, {
        method,
        credentials: "omit",
        mode: "cors",
        cache: "no-store",
        headers,
        body: method === "POST" ? JSON.stringify(body ?? {}) : undefined,
      }),
      ACCOUNT_TIMEOUT_MS,
    );
  } catch {
    return { kind: "offline" };
  }
  const data = await json(res);
  if (res.ok) return { kind: "ok", value: data };
  if (res.status === 401) return { kind: "signedOut" };
  if (res.status === 502 || res.status === 503 || res.status === 504 || res.status === 530) return { kind: "offline" };
  return { kind: "refused", status: res.status, message: str(data.detail) ?? str(data.error) ?? `http_${res.status}` };
}

const PURPOSES: readonly KeyPurpose[] = ["web", "terminal", "agent"];

function parseAccount(v: unknown): Account | null {
  const a = v as Record<string, unknown> | null;
  const username = str(a?.username);
  if (!username) return null;
  return { username, name: str(a?.name) ?? username, email: str(a?.email) ?? username };
}

export function parseAccountKey(v: unknown): AccountKey | null {
  const k = v as Record<string, unknown> | null;
  const id = str(k?.id);
  const prefix = str(k?.prefix);
  if (!id || !prefix) return null;
  const purpose = PURPOSES.find((p) => p === k?.purpose) ?? null;
  return { id, prefix, label: str(k?.label) ?? "", purpose, tier: str(k?.tier) ?? "free", createdAt: str(k?.created_at) };
}

function mapOk<T>(r: AccountResult<Record<string, unknown>>, f: (v: Record<string, unknown>) => T | null): AccountResult<T> {
  if (r.kind !== "ok") return r;
  const value = f(r.value);
  return value === null ? { kind: "refused", status: 200, message: "bad_reply" } : { kind: "ok", value };
}

/** Is Google sign-in switched on at the node? Public, no token. */
export async function accountConfig(base: string | null, fetchImpl: typeof fetch = fetch): Promise<AccountResult<{ google: boolean }>> {
  return mapOk(await accountCall(base, "GET", "config", null, undefined, fetchImpl), (v) => ({ google: v.google === true }));
}

/** Trade the one-time code from #/signin for a session token. */
export async function accountSignIn(base: string | null, code: string, fetchImpl: typeof fetch = fetch) {
  return mapOk(await accountCall(base, "POST", "session", null, { code }, fetchImpl), (v) => {
    const account = parseAccount(v.account);
    const token = str(v.token);
    return account && token?.startsWith("lca_s_")
      ? { token, expiresMs: typeof v.expires_ms === "number" ? v.expires_ms : 0, account }
      : null;
  });
}

export async function accountMe(base: string | null, token: string, fetchImpl: typeof fetch = fetch) {
  return mapOk(await accountCall(base, "GET", "me", token, undefined, fetchImpl), (v) => {
    const account = parseAccount(v.account);
    if (!account) return null;
    const keys = (Array.isArray(v.keys) ? v.keys : []).map(parseAccountKey).filter((k): k is AccountKey => k !== null);
    return { account, keys, maxKeys: typeof v.max_keys === "number" ? v.max_keys : 10 };
  });
}

/** A new key for this account. The full key is in the reply this once. */
export async function createAccountKey(
  base: string | null,
  token: string,
  label: string,
  purpose: KeyPurpose,
  fetchImpl: typeof fetch = fetch,
) {
  return mapOk(await accountCall(base, "POST", "keys", token, { label, purpose }, fetchImpl), (v) => {
    const raw = v.key as Record<string, unknown> | null;
    const key = parseAccountKey(raw);
    const secret = str(raw?.key);
    return key && secret && looksLikeAccessKey(secret) ? { ...key, secret } : null;
  });
}

export async function revokeAccountKey(base: string | null, token: string, id: string, fetchImpl: typeof fetch = fetch) {
  return mapOk(await accountCall(base, "POST", "keys/revoke", token, { id }, fetchImpl), () => true);
}

export async function accountLogout(base: string | null, token: string, fetchImpl: typeof fetch = fetch) {
  return mapOk(await accountCall(base, "POST", "logout", token, {}, fetchImpl), () => true);
}

// ---------- prepaid credit (F5b PR 2) ----------

const int = (v: unknown): number | null => (typeof v === "number" && Number.isInteger(v) ? v : null);

export function parseCredit(v: unknown): Credit | null {
  const c = v as Record<string, unknown> | null;
  const balance = int(c?.balance_satang);
  if (balance === null) return null;
  return { balanceSatang: balance, heldSatang: int(c?.held_satang) ?? 0, availableSatang: int(c?.available_satang) ?? balance };
}

export type LedgerReason = "topup" | "chat" | "refund" | "adjust";

export interface LedgerRow {
  id: number;
  atMs: number;
  deltaSatang: number;
  reason: LedgerReason;
  keyPrefix: string | null;
  keyLabel: string;
  tokens: number | null;
}

export interface Wallet extends Credit {
  history: LedgerRow[];
  /** Credit is charged on account keys only when the node sets a price above 0. */
  billing: boolean;
  priceSatangPer1k: number;
}

const REASONS: readonly LedgerReason[] = ["topup", "chat", "refund", "adjust"];

function parseLedgerRow(v: unknown): LedgerRow | null {
  const r = v as Record<string, unknown> | null;
  const id = int(r?.id);
  const atMs = int(r?.at_ms);
  const delta = int(r?.delta_satang);
  const reason = REASONS.find((x) => x === r?.reason);
  if (id === null || atMs === null || delta === null || !reason) return null;
  return { id, atMs, deltaSatang: delta, reason, keyPrefix: str(r?.key_prefix), keyLabel: str(r?.key_label) ?? "", tokens: int(r?.tokens) };
}

/** Balance and the latest ledger rows of the signed-in account. */
export async function accountWallet(base: string | null, token: string, fetchImpl: typeof fetch = fetch) {
  return mapOk(await accountCall(base, "GET", "wallet", token, undefined, fetchImpl), (v): Wallet | null => {
    const w = v.wallet as Record<string, unknown> | null;
    const credit = parseCredit(w);
    if (!credit) return null;
    const history = Array.isArray(w?.history) ? w.history.map(parseLedgerRow).filter((x): x is LedgerRow => x !== null) : [];
    const price = int(v.price_satang_per_1k) ?? 0;
    return { ...credit, history, billing: v.billing === true && price > 0, priceSatangPer1k: price };
  });
}

export interface KeyUsageEvent {
  id: number;
  atMs: number;
  model: string;
  promptTokens: number | null;
  completionTokens: number | null;
  chargedTokens: number;
  satang: number;
}

export interface KeyUsage {
  totals: { requests: number; tokens: number; satang: number };
  events: KeyUsageEvent[];
}

/** One of the account's own keys: request history and totals. */
export async function accountKeyUsage(base: string | null, token: string, keyId: string, fetchImpl: typeof fetch = fetch) {
  return mapOk(await accountCall(base, "POST", "usage", token, { key: keyId }, fetchImpl), (v): KeyUsage | null => {
    const u = v.usage as Record<string, unknown> | null;
    const t = u?.totals as Record<string, unknown> | null;
    if (!u || !t) return null;
    const events = Array.isArray(u.events)
      ? u.events.flatMap((e) => {
          const r = e as Record<string, unknown>;
          const id = int(r.id);
          const atMs = int(r.at_ms);
          return atMs === null || id === null
            ? []
            : [
                {
                  id,
                  atMs,
                  model: str(r.model) ?? "-",
                  promptTokens: int(r.prompt_tokens),
                  completionTokens: int(r.completion_tokens),
                  chargedTokens: int(r.charged_tokens) ?? 0,
                  satang: int(r.satang) ?? 0,
                },
              ];
        })
      : [];
    return { totals: { requests: int(t.requests) ?? 0, tokens: int(t.tokens) ?? 0, satang: int(t.satang) ?? 0 }, events };
  });
}
