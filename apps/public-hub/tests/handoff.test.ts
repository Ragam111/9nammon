import assert from "node:assert/strict";
import { test } from "node:test";
import {
  clearHandoff,
  HANDOFF_KEY,
  HANDOFF_MAX,
  PROMPT_CHIPS,
  peekHandoff,
  saveHandoff,
  takeHandoff,
} from "../src/lib/handoff.ts";

function memory() {
  const m = new Map<string, string>();
  return {
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => void m.set(k, v),
    removeItem: (k: string) => void m.delete(k),
    m,
  };
}

test("handoff is read once, then gone", () => {
  const s = memory();
  assert.equal(saveHandoff("  แก้บั๊กให้หน่อย  ", s), true);
  assert.equal(takeHandoff(s), "แก้บั๊กให้หน่อย");
  assert.equal(takeHandoff(s), "");
  assert.equal(s.m.has(HANDOFF_KEY), false);
});

test("empty text is not handed over; long text is capped", () => {
  const s = memory();
  assert.equal(saveHandoff("   ", s), false);
  assert.equal(saveHandoff("x".repeat(HANDOFF_MAX + 500), s), true);
  assert.equal(takeHandoff(s).length, HANDOFF_MAX);
  s.setItem(HANDOFF_KEY, "y".repeat(HANDOFF_MAX * 2)); // written by something else
  assert.equal(takeHandoff(s).length, HANDOFF_MAX);
});

test("blocked storage never throws", () => {
  const broken = {
    getItem: () => {
      throw new Error("blocked");
    },
    setItem: () => {
      throw new Error("blocked");
    },
    removeItem: () => {
      throw new Error("blocked");
    },
  };
  assert.equal(saveHandoff("hi", broken), false);
  assert.equal(takeHandoff(broken), "");
  assert.equal(saveHandoff("hi", null), false);
  assert.equal(takeHandoff(null), "");
});

test("chips are the four planned starters", () => {
  assert.deepEqual(
    PROMPT_CHIPS.map((c) => c.label),
    ["แก้บั๊ก", "เขียนเทสต์", "อธิบายโค้ด", "SEARCH/REPLACE"],
  );
});

test("peek is repeatable, clear removes it", () => {
  const s = memory();
  saveHandoff("hello", s);
  assert.equal(peekHandoff(s), "hello");
  assert.equal(peekHandoff(s), "hello");
  clearHandoff(s);
  assert.equal(peekHandoff(s), "");
  assert.equal(peekHandoff(null), "");
});
