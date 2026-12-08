import assert from "node:assert/strict";
import { test } from "node:test";
import { append, MAX_CONVERSATIONS, MAX_MESSAGES, newConversation, parse, titleFrom, upsert } from "../src/lib/history.ts";
import { clearKey, loadKey, saveKey } from "../src/lib/keyStore.ts";
import { href, isHomeRoute, isPlatformRoute, parseRoute } from "../src/lib/router.ts";

class Mem {
  d = new Map<string, string>();
  getItem(k: string) {
    return this.d.get(k) ?? null;
  }
  setItem(k: string, v: string) {
    this.d.set(k, v);
  }
  removeItem(k: string) {
    this.d.delete(k);
  }
}

test("routes: only #/ paths are pages; section anchors stay on the overview", () => {
  assert.equal(parseRoute(""), "home");
  assert.equal(parseRoute("#pricing"), "home");
  assert.equal(parseRoute("#/new"), "new");
  assert.equal(parseRoute("#/new/"), "new");
  assert.equal(parseRoute("#/access?x=1"), "access");
  assert.equal(parseRoute("#/download"), "download");
  assert.equal(parseRoute("#/how"), "home");
  assert.equal(href("new"), "#/new");
  assert.equal(href("home"), "#/");
});

test("phase 5B routes: docs, status, pricing and the developer console", () => {
  assert.equal(parseRoute("#/docs"), "docs");
  assert.equal(parseRoute("#/status/"), "status");
  assert.equal(parseRoute("#/pricing"), "pricing");
  assert.equal(parseRoute("#/platform"), "platform");
  assert.equal(parseRoute("#/platform/keys"), "platform/keys");
  assert.equal(parseRoute("#/platform//keys/"), "platform/keys");
  assert.equal(parseRoute("#/Platform/Keys?tab=1"), "platform/keys");
  assert.equal(parseRoute("#/platform/usage"), "platform/usage");
  assert.equal(parseRoute("#/platform/other"), "home");
  assert.equal(parseRoute("#/constructor"), "home", "no prototype keys");
  assert.equal(parseRoute("#/__proto__"), "home");
  for (const r of ["docs", "status", "pricing", "platform", "platform/keys"] as const) {
    assert.equal(parseRoute(href(r)), r, `href(${r}) round-trips`);
  }
  assert.ok(isHomeRoute("pricing") && isHomeRoute("home") && !isHomeRoute("docs"));
  assert.ok(isPlatformRoute("platform/keys") && !isPlatformRoute("new"));
});

test("key store: tab-only by default, remembered on request, one copy at a time", () => {
  const stores = { session: new Mem(), local: new Mem() };
  assert.equal(loadKey(stores), null);
  saveKey(" k1 ", false, stores);
  assert.deepEqual(loadKey(stores), { key: "k1", remembered: false });
  saveKey("k2", true, stores);
  assert.deepEqual(loadKey(stores), { key: "k2", remembered: true });
  assert.equal(stores.session.getItem("lca.accessKey"), null);
  clearKey(stores);
  assert.equal(loadKey(stores), null);
  const blocked = {
    session: {
      getItem() {
        throw new Error("blocked");
      },
      setItem() {
        throw new Error("blocked");
      },
      removeItem() {
        throw new Error("blocked");
      },
    },
    local: null,
  };
  saveKey("k3", false, blocked);
  assert.equal(loadKey(blocked), null);
});

test("history: titles, caps and bad stored data", () => {
  assert.equal(titleFrom("  fix   the\nbug "), "fix the");
  assert.equal(titleFrom(""), "New chat");
  assert.ok(titleFrom("x".repeat(100)).endsWith("…"));
  let c = newConversation(1, "a");
  c = append(c, { role: "user", content: "hello there" }, 2);
  assert.equal(c.title, "hello there");
  c = append(c, { role: "assistant", content: "hi" }, 3);
  assert.equal(c.title, "hello there");
  for (let i = 0; i < MAX_MESSAGES + 5; i++) c = append(c, { role: "user", content: `m${i}` }, 4);
  assert.equal(c.messages.length, MAX_MESSAGES);
  let list: ReturnType<typeof parse> = [];
  for (let i = 0; i < MAX_CONVERSATIONS + 3; i++) list = upsert(list, { ...newConversation(i, `c${i}`), updated: i });
  assert.equal(list.length, MAX_CONVERSATIONS);
  assert.equal(list[0].id, `c${MAX_CONVERSATIONS + 2}`);
  assert.deepEqual(parse("not json"), []);
  assert.deepEqual(parse(JSON.stringify([{ id: 1 }, { id: "x", title: "t", updated: 1, messages: [{ role: "system", content: "x" }] }])), []);
});

test("monthly packages and the ecosystem menu are routes", () => {
  assert.equal(parseRoute("#/packages"), "packages");
  assert.equal(parseRoute("#/platform/ecosystem"), "platform/ecosystem");
  assert.ok(isPlatformRoute("platform/ecosystem") && !isPlatformRoute("packages"));
});
