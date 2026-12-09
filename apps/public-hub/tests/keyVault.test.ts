import assert from "node:assert/strict";
import { test } from "node:test";
import { forgetVault, maskKey } from "../src/lib/keyVault.ts";

function memory() {
  const m = new Map<string, string>();
  return {
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => void m.set(k, v),
    removeItem: (k: string) => void m.delete(k),
    m,
  };
}
const stores = () => ({ session: memory(), local: memory() });
const key = (n: number) => `lca_f_${String(n).padStart(4, "0")}${"x".repeat(32)}`;

test("mask shows prefix and last four only", () => {
  assert.equal(maskKey(`lca_p_${"a".repeat(36)}9876`), "lca_p_••••9876");
  assert.ok(!maskKey(key(1)).includes("0001")); // the middle never shows
});

test("forgetVault removes the old pasted-key list from both storages, blocked storage is safe", () => {
  const s = stores();
  s.session.setItem("lca.keyVault", JSON.stringify([{ id: "a", name: "x", key: key(1), added: 1 }]));
  s.local.setItem("lca.keyVault", "{not json");
  s.local.setItem("lca.accessKey", "kept");
  forgetVault(s);
  assert.equal(s.session.getItem("lca.keyVault"), null);
  assert.equal(s.local.getItem("lca.keyVault"), null);
  assert.equal(s.local.getItem("lca.accessKey"), "kept"); // only the old list goes
  const blocked = {
    getItem: () => null,
    setItem: () => {
      throw new Error("blocked");
    },
    removeItem: () => {
      throw new Error("blocked");
    },
  };
  forgetVault({ session: blocked, local: null });
});
