// keyVault: the "API Keys" table of the developer console (#/platform/keys).
//
// Backend reality: the gateway has no browser endpoint to create, list or revoke keys
// (POST /keys/issue is HMAC-signed for the subscription service only). So this adapter keeps
// the keys *you* added in this browser: sessionStorage by default, localStorage only when
// "remember" is ticked. Removing one only forgets it here; real revocation is done by the
// administrator. A future create/list endpoint can sit behind the same functions.
// No network code here: callers verify a key with coreApi.checkKey before adding it.

import type { KeyStores } from "./keyStore.ts";

const VAULT = "lca.keyVault";
export const VAULT_MAX = 20;

export interface VaultKey {
  id: string;
  name: string;
  key: string;
  tier: string | null;
  added: number;
  lastUsed: number | null;
  remembered: boolean;
}

type Stored = Omit<VaultKey, "remembered">;

function read(store: KeyStores["session"]): Stored[] {
  try {
    const raw = store?.getItem(VAULT);
    const list: unknown = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(list)) return [];
    return list.filter(
      (k): k is Stored =>
        !!k &&
        typeof k === "object" &&
        typeof k.id === "string" &&
        typeof k.name === "string" &&
        typeof k.key === "string" &&
        typeof k.added === "number",
    );
  } catch {
    return []; // blocked storage or junk: start empty
  }
}

function write(store: KeyStores["session"], list: Stored[]): boolean {
  try {
    if (!store) return false;
    if (list.length) store.setItem(VAULT, JSON.stringify(list));
    else store.removeItem(VAULT);
    return true;
  } catch {
    return false;
  }
}

export function loadVault(stores: KeyStores): VaultKey[] {
  const session = read(stores.session).map((k) => ({ ...k, remembered: false }));
  const local = read(stores.local).map((k) => ({ ...k, remembered: true }));
  return [...session, ...local].sort((a, b) => b.added - a.added);
}

/** "lca_f_••••1234": enough to tell keys apart, never enough to use one. */
export function maskKey(key: string): string {
  const k = key.trim();
  const prefix = /^lca_[fp]_/.exec(k)?.[0] ?? "";
  return `${prefix}••••${k.slice(-4)}`;
}

export type AddResult = { ok: true; entry: VaultKey } | { ok: false; reason: "duplicate" | "full" | "storage" };

export function addToVault(
  stores: KeyStores,
  input: { name: string; key: string; tier: string | null; remember: boolean },
  now = Date.now(),
): AddResult {
  const key = input.key.trim();
  const all = loadVault(stores);
  if (all.some((k) => k.key === key)) return { ok: false, reason: "duplicate" };
  if (all.length >= VAULT_MAX) return { ok: false, reason: "full" };
  const entry: Stored = {
    id: `k${now.toString(36)}${Math.random().toString(36).slice(2, 6)}`,
    name: input.name.trim().slice(0, 60) || maskKey(key),
    key,
    tier: input.tier,
    added: now,
    lastUsed: null,
  };
  const store = input.remember ? stores.local : stores.session;
  if (!write(store, [entry, ...read(store)])) return { ok: false, reason: "storage" };
  return { ok: true, entry: { ...entry, remembered: input.remember } };
}

export function removeFromVault(stores: KeyStores, id: string): void {
  for (const store of [stores.session, stores.local]) {
    const list = read(store);
    if (list.some((k) => k.id === id)) write(store, list.filter((k) => k.id !== id));
  }
}

export function markUsed(stores: KeyStores, id: string, now = Date.now()): void {
  for (const store of [stores.session, stores.local]) {
    const list = read(store);
    if (list.some((k) => k.id === id)) write(store, list.map((k) => (k.id === id ? { ...k, lastUsed: now } : k)));
  }
}
