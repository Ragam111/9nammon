// The one authorized bridge from Domain A to Domain B (see docs/DOMAIN_BOUNDARY.md, rule A4).
//
// It talks only to the gated gateway named in VITE_CORE_API_URL (core.lcacode.com, published
// by the Cloudflare Tunnel). The Access Key goes in the Authorization header, cookies are
// never sent (credentials: "omit"), and nothing here knows a host, port or path of the
// core beyond the two workspace routes below.

export interface Identity {
  username: string | null;
  tier: string | null;
  defaultModel: string | null;
}

export type KeyCheck =
  | { kind: "unconfigured" }
  | { kind: "connected"; me: Identity }
  | { kind: "invalid" }
  | { kind: "offline" }
  | { kind: "error"; status: number };

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

export type ChatResult =
  | { kind: "ok"; reply: string; model: string; remaining: number | null }
  | { kind: "unconfigured" }
  | { kind: "invalid" }
  | { kind: "quota" }
  | { kind: "busy" }
  | { kind: "model"; model: string }
  | { kind: "rejected"; message: string }
  | { kind: "offline" }
  | { kind: "error"; status: number };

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

export async function checkKey(base: string | null, key: string, fetchImpl: typeof fetch = fetch): Promise<KeyCheck> {
  if (!base) return { kind: "unconfigured" };
  if (!looksLikeAccessKey(key)) return { kind: "invalid" };
  let res: Response;
  try {
    res = await fetchImpl(request(base, "whoami", key, { method: "GET" }));
  } catch {
    return { kind: "offline" };
  }
  if (res.status === 401 || res.status === 403) return { kind: "invalid" };
  if (res.status === 502 || res.status === 503 || res.status === 504 || res.status === 530) return { kind: "offline" };
  if (!res.ok) return { kind: "error", status: res.status };
  const body = await json(res);
  return {
    kind: "connected",
    me: { username: str(body.username), tier: str(body.tier), defaultModel: str(body.default_model) },
  };
}

export async function sendChat(
  base: string | null,
  key: string,
  messages: ChatMessage[],
  fetchImpl: typeof fetch = fetch,
): Promise<ChatResult> {
  if (!base) return { kind: "unconfigured" };
  let res: Response;
  try {
    res = await fetchImpl(
      request(base, "chat", key, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages }),
      }),
    );
  } catch {
    return { kind: "offline" };
  }
  const body = await json(res);
  if (res.ok) {
    return {
      kind: "ok",
      reply: str(body.reply) ?? "",
      model: str(body.model) ?? "",
      remaining: typeof body.remaining === "number" ? body.remaining : null,
    };
  }
  if (res.status === 401 || res.status === 403) return { kind: "invalid" };
  if (res.status === 429) return { kind: "quota" };
  if (res.status === 503 && body.error === "busy") return { kind: "busy" };
  if (res.status === 502 && body.error === "model_unavailable") return { kind: "model", model: str(body.model) ?? "" };
  if (res.status === 400) return { kind: "rejected", message: str(body.error) ?? "The request wasn't accepted." };
  if (res.status >= 502) return { kind: "offline" };
  return { kind: "error", status: res.status };
}
