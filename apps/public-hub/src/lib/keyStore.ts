// Where the browser keeps the Access Key. Default: this tab only (sessionStorage), so the
// key is gone when the tab closes. "Remember on this device" uses localStorage instead.
// Storage can be blocked (private mode, site data off): every access is guarded and the
// workspace simply asks for the key again.

const KEY = "lca.accessKey";

type StoreLike = Pick<Storage, "getItem" | "setItem" | "removeItem">;

function safe(get: () => StoreLike | undefined): StoreLike | null {
  try {
    return get() ?? null;
  } catch {
    return null;
  }
}

export interface KeyStores {
  session: StoreLike | null;
  local: StoreLike | null;
}

export function browserStores(): KeyStores {
  return {
    session: safe(() => globalThis.sessionStorage),
    local: safe(() => globalThis.localStorage),
  };
}

export function loadKey(stores: KeyStores = browserStores()): { key: string; remembered: boolean } | null {
  for (const [store, remembered] of [
    [stores.session, false],
    [stores.local, true],
  ] as const) {
    try {
      const value = store?.getItem(KEY);
      if (value) return { key: value, remembered };
    } catch {
      /* blocked storage: treat as empty */
    }
  }
  return null;
}

export function saveKey(key: string, remember: boolean, stores: KeyStores = browserStores()): void {
  clearKey(stores);
  try {
    (remember ? stores.local : stores.session)?.setItem(KEY, key.trim());
  } catch {
    /* blocked storage: the key lives in memory for this page view only */
  }
}

export function clearKey(stores: KeyStores = browserStores()): void {
  for (const store of [stores.session, stores.local]) {
    try {
      store?.removeItem(KEY);
    } catch {
      /* ignore */
    }
  }
}
