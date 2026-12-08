// Google accounts signed in on this browser (F5b). Several can be signed in at once; one is
// active. Each entry keeps its session token and the "Web Chat" key this browser made for it,
// so switching account also switches the key the Workspace uses. localStorage, guarded like
// keyStore.ts: blocked storage means nobody stays signed in, never a crash.

import {
  type Account,
  accountMe,
  accountSignIn,
  createAccountKey,
  revokeAccountKey,
  accountLogout,
  type SignInReturn,
} from "./coreApi.ts";
import type { Route } from "./router.ts";

export type AccountStore = Pick<Storage, "getItem" | "setItem" | "removeItem">;

export interface StoredAccount extends Account {
  /** lca_s_ session token for the account calls in coreApi. */
  token: string;
  expiresMs: number;
  /** The Web Chat key this browser created for the account, or null. */
  webKey: string | null;
  /** Its id at the core, so signing out can revoke it. */
  webKeyId?: string | null;
}

const LIST = "lca.accounts.v1";
const ACTIVE = "lca.accounts.active";
export const MAX_ACCOUNTS = 5;

export function browserAccountStore(): AccountStore | null {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

function read(store: AccountStore | null): StoredAccount[] {
  try {
    const raw = JSON.parse(store?.getItem(LIST) ?? "[]");
    if (!Array.isArray(raw)) return [];
    return raw.filter(
      (a): a is StoredAccount =>
        a && typeof a.username === "string" && typeof a.token === "string" && typeof a.expiresMs === "number",
    );
  } catch {
    return [];
  }
}

function write(store: AccountStore | null, list: StoredAccount[], active: string | null): void {
  try {
    store?.setItem(LIST, JSON.stringify(list));
    if (active) store?.setItem(ACTIVE, active);
    else store?.removeItem(ACTIVE);
  } catch {
    /* blocked storage */
  }
}

/** Signed-in accounts whose session has not expired, in sign-in order. */
export function loadAccounts(store: AccountStore | null = browserAccountStore(), now = Date.now()): StoredAccount[] {
  return read(store).filter((a) => a.expiresMs === 0 || a.expiresMs > now);
}

export function activeAccount(store: AccountStore | null = browserAccountStore(), now = Date.now()): StoredAccount | null {
  const list = loadAccounts(store, now);
  let name: string | null = null;
  try {
    name = store?.getItem(ACTIVE) ?? null;
  } catch {
    /* blocked */
  }
  return list.find((a) => a.username === name) ?? list[0] ?? null;
}

/** Add or refresh an account and make it the active one. Oldest drops out past MAX_ACCOUNTS. */
export function saveAccount(account: StoredAccount, store: AccountStore | null = browserAccountStore()): void {
  const others = read(store).filter((a) => a.username !== account.username);
  write(store, [...others, account].slice(-MAX_ACCOUNTS), account.username);
}

export function setActiveAccount(username: string, store: AccountStore | null = browserAccountStore()): StoredAccount | null {
  const found = read(store).find((a) => a.username === username) ?? null;
  if (found) write(store, read(store), username);
  return found;
}

/** Forget an account. Returns the account that is active afterwards, if any. */
export function removeAccount(username: string, store: AccountStore | null = browserAccountStore()): StoredAccount | null {
  const left = read(store).filter((a) => a.username !== username);
  const current = activeAccount(store);
  const next = current && current.username !== username ? current : (left[left.length - 1] ?? null);
  write(store, left, next?.username ?? null);
  return next;
}

/** The #/signin fragment: ?code=... on success, ?error=... otherwise, plus where to go next. */
export function parseSignInHash(hash: string): { code: string | null; error: string | null; back: SignInReturn } {
  const query = hash.includes("?") ? hash.slice(hash.indexOf("?") + 1) : "";
  const p = new URLSearchParams(query);
  const r = p.get("return");
  const back: SignInReturn = r === "workspace" || r === "packages" ? r : "console";
  return { code: p.get("code"), error: p.get("error"), back };
}

export const returnRoute = (back: SignInReturn): Route =>
  back === "workspace" ? "new" : back === "packages" ? "packages" : "platform/keys";

/** Thai text for the errors the core sends back to #/signin. */
export function signInErrorText(error: string): string {
  switch (error) {
    case "not_configured":
      return "ผู้ดูแลยังไม่เปิดการเข้าสู่ระบบด้วย Google ใช้ Access Key ไปก่อนได้";
    case "cancelled":
      return "ยกเลิกการเข้าสู่ระบบที่หน้า Google แล้ว";
    case "expired":
      return "ลิงก์เข้าสู่ระบบหมดอายุ (เกิน 10 นาที) ลองใหม่อีกครั้ง";
    case "disabled":
      return "บัญชีนี้ถูกปิดโดยผู้ดูแล ติดต่อผู้ดูแลเพื่อเปิดใหม่";
    case "too_many":
      return "เริ่มเข้าสู่ระบบบ่อยเกินไป รอสักครู่แล้วลองใหม่";
    case "invalid_code":
      return "รหัสเข้าสู่ระบบใช้ไม่ได้หรือถูกใช้ไปแล้ว ลองใหม่อีกครั้ง";
    case "offline":
      return "ติดต่อเครื่อง LCA ไม่ได้ในตอนนี้ ลองใหม่อีกครั้ง";
    default:
      return "เข้าสู่ระบบด้วย Google ไม่สำเร็จ ลองใหม่อีกครั้ง";
  }
}

export const PURPOSE_LABEL = { web: "Web Chat", terminal: "Terminal", agent: "Agent" } as const;

export type SignInOutcome = { kind: "ok"; account: StoredAccount } | { kind: "error"; error: string };

/**
 * #/signin after Google: trade the one-time code for a session, then make sure this browser has
 * a working "Web Chat" key for the Workspace (reuse the one made last time if the core still
 * lists it, else create one). Saves the account as the active one.
 */
export async function finishSignIn(
  base: string | null,
  code: string,
  store: AccountStore | null = browserAccountStore(),
  fetchImpl: typeof fetch = fetch,
): Promise<SignInOutcome> {
  const signed = await accountSignIn(base, code, fetchImpl);
  if (signed.kind !== "ok") return { kind: "error", error: failure(signed.kind) };
  const { token, expiresMs, account } = signed.value;
  const before = read(store).find((a) => a.username === account.username);
  let webKey: string | null = null;
  let webKeyId: string | null = null;
  const me = await accountMe(base, token, fetchImpl);
  if (me.kind === "ok" && before?.webKey && before.webKeyId) {
    const still = me.value.keys.find((k) => k.id === before.webKeyId && before.webKey?.startsWith(k.prefix));
    if (still) {
      webKey = before.webKey;
      webKeyId = still.id;
    }
  }
  if (!webKey) {
    const made = await createAccountKey(base, token, "Web Chat", "web", fetchImpl);
    // A full key list (10) is not fatal: the account works, the Workspace just needs a key picked.
    if (made.kind === "ok") {
      webKey = made.value.secret;
      webKeyId = made.value.id;
    }
  }
  const saved: StoredAccount = { ...account, token, expiresMs, webKey, webKeyId };
  saveAccount(saved, store);
  return { kind: "ok", account: saved };
}

function failure(kind: string): string {
  if (kind === "signedOut") return "invalid_code";
  if (kind === "offline" || kind === "unconfigured") return kind === "offline" ? "offline" : "not_configured";
  return "failed";
}

/** Sign one account out: revoke its Web Chat key, end the session, forget it here. */
export async function signOutAccount(
  base: string | null,
  account: StoredAccount,
  store: AccountStore | null = browserAccountStore(),
  fetchImpl: typeof fetch = fetch,
): Promise<StoredAccount | null> {
  try {
    if (account.webKeyId) await revokeAccountKey(base, account.token, account.webKeyId, fetchImpl);
    await accountLogout(base, account.token, fetchImpl);
  } catch {
    /* best effort: the session expires on its own */
  }
  return removeAccount(account.username, store);
}
