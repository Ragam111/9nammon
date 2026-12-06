// The developer session token (lca_dev_...) after a hardware-key sign-in. This tab only
// (sessionStorage): closing the tab signs out of this browser, and the gateway ends the
// session after 12 hours anyway. Storage can be blocked; then the page just asks again.

const KEY = "lca.devSession";

export interface DevSession {
  token: string;
  username: string;
  expiresMs: number;
}

type StoreLike = Pick<Storage, "getItem" | "setItem" | "removeItem">;

function store(): StoreLike | null {
  try {
    return globalThis.sessionStorage ?? null;
  } catch {
    return null;
  }
}

const TOKEN_SHAPE = /^lca_dev_[A-Za-z0-9_-]{20,80}$/;

export function parseDevSession(raw: string | null, now = Date.now()): DevSession | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as Partial<DevSession>;
    if (typeof v.token !== "string" || !TOKEN_SHAPE.test(v.token)) return null;
    if (typeof v.username !== "string" || !v.username) return null;
    if (typeof v.expiresMs !== "number" || v.expiresMs <= now) return null;
    return { token: v.token, username: v.username, expiresMs: v.expiresMs };
  } catch {
    return null;
  }
}

export function loadDevSession(s: StoreLike | null = store()): DevSession | null {
  try {
    return parseDevSession(s?.getItem(KEY) ?? null);
  } catch {
    return null;
  }
}

export function saveDevSession(session: DevSession, s: StoreLike | null = store()): void {
  try {
    s?.setItem(KEY, JSON.stringify(session));
  } catch {
    /* blocked storage: the session lasts until the page reloads */
  }
}

export function clearDevSession(s: StoreLike | null = store()): void {
  try {
    s?.removeItem(KEY);
  } catch {
    /* nothing to clear */
  }
}
