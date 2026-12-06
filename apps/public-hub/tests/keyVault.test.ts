import assert from "node:assert/strict";
import { test } from "node:test";
import { addToVault, loadVault, markUsed, maskKey, removeFromVault, VAULT_MAX } from "../src/lib/keyVault.ts";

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

test("remember picks the storage; session is the default", () => {
  const s = stores();
  assert.ok(addToVault(s, { name: "laptop", key: key(1), tier: "free", remember: false }, 1).ok);
  assert.ok(addToVault(s, { name: "ci", key: key(2), tier: "free", remember: true }, 2).ok);
  assert.equal(s.session.m.size, 1);
  assert.equal(s.local.m.size, 1);
  const all = loadVault(s);
  assert.deepEqual(
    all.map((k) => [k.name, k.remembered]),
    [
      ["ci", true],
      ["laptop", false],
    ],
  );
});

test("duplicates and overflow are refused; empty name falls back to the mask", () => {
  const s = stores();
  addToVault(s, { name: "", key: key(1), tier: null, remember: false });
  assert.equal(loadVault(s)[0].name, maskKey(key(1)));
  assert.deepEqual(addToVault(s, { name: "again", key: ` ${key(1)} `, tier: null, remember: true }), {
    ok: false,
    reason: "duplicate",
  });
  for (let i = 2; i <= VAULT_MAX; i++) addToVault(s, { name: `k${i}`, key: key(i), tier: null, remember: false });
  assert.deepEqual(addToVault(s, { name: "one more", key: key(999), tier: null, remember: false }), {
    ok: false,
    reason: "full",
  });
});

test("remove forgets locally; markUsed stamps; junk and blocked storage are safe", () => {
  const s = stores();
  const r = addToVault(s, { name: "a", key: key(1), tier: null, remember: true });
  assert.ok(r.ok);
  if (!r.ok) return;
  markUsed(s, r.entry.id, 42);
  assert.equal(loadVault(s)[0].lastUsed, 42);
  removeFromVault(s, r.entry.id);
  assert.equal(loadVault(s).length, 0);
  assert.equal(s.local.m.size, 0);

  s.session.setItem("lca.keyVault", "{not json");
  assert.deepEqual(loadVault(s), []);
  const blocked = {
    getItem: () => {
      throw new Error("x");
    },
    setItem: () => {
      throw new Error("x");
    },
    removeItem: () => {},
  };
  assert.deepEqual(addToVault({ session: blocked, local: null }, { name: "a", key: key(1), tier: null, remember: false }), {
    ok: false,
    reason: "storage",
  });
});
