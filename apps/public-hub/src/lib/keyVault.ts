// keyVault: masking keys for display, and forgetting the old "keys in this browser" table.
//
// The website no longer keeps keys people pasted: everyone signs in with Google and the
// account's keys are listed and revoked in the Console (AccountKeys, through coreApi).
// forgetVault() removes the list an older version stored, so no pasted key stays behind.

import type { KeyStores } from "./keyStore.ts";

const VAULT = "lca.keyVault";

/** "lca_f_••••1234": enough to tell keys apart, never enough to use one. */
export function maskKey(key: string): string {
  const k = key.trim();
  const prefix = /^lca_[fp]_/.exec(k)?.[0] ?? "";
  return `${prefix}••••${k.slice(-4)}`;
}

/** Drop the pasted-key list an older version of the Console kept (both storages). Never throws. */
export function forgetVault(stores: KeyStores): void {
  for (const store of [stores.session, stores.local]) {
    try {
      store?.removeItem(VAULT);
    } catch {
      /* blocked storage: nothing was kept there either */
    }
  }
}
