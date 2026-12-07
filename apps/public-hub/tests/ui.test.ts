import assert from "node:assert/strict";
import { test } from "node:test";
import { parseRoute } from "../src/lib/router.ts";
import { cx, growHeight, nextIndex, TOAST_LIMIT, type Toast, toastReducer, toastStays } from "../src/ui/logic.ts";

test("cx joins truthy class names", () => {
  assert.equal(cx("a", false, null, undefined, "", "b"), "a b");
});

test("nextIndex: arrows wrap, Home/End jump, other keys are ignored", () => {
  assert.equal(nextIndex("ArrowRight", 0, 3), 1);
  assert.equal(nextIndex("ArrowRight", 2, 3), 0);
  assert.equal(nextIndex("ArrowLeft", 0, 3), 2);
  assert.equal(nextIndex("Home", 2, 3), 0);
  assert.equal(nextIndex("End", 0, 3), 2);
  assert.equal(nextIndex("Enter", 0, 3), null);
  assert.equal(nextIndex("ArrowRight", 0, 0), null);
});

test("growHeight stays between the minimum and maximum", () => {
  assert.equal(growHeight(10, 40, 200), 40);
  assert.equal(growHeight(120, 40, 200), 120);
  assert.equal(growHeight(900, 40, 200), 200);
});

test("toasts: newest kept, at most TOAST_LIMIT, removed by id; errors stay until closed", () => {
  let list: Toast[] = [];
  for (let id = 1; id <= TOAST_LIMIT + 2; id++) list = toastReducer(list, { type: "add", toast: { id, tone: "ok", text: `${id}` } });
  assert.deepEqual(
    list.map((t) => t.id),
    [3, 4, 5],
  );
  list = toastReducer(list, { type: "remove", id: 4 });
  assert.deepEqual(
    list.map((t) => t.id),
    [3, 5],
  );
  assert.equal(toastStays("bad"), true);
  assert.equal(toastStays("ok"), false);
});

test("#/ui opens the component showcase", () => {
  assert.equal(parseRoute("#/ui"), "ui");
});

test("sign-in methods: Access Key is ready; Google is listed but not offered until F5b", async () => {
  const { SIGN_IN_METHODS, readyMethods } = await import("../src/lib/signIn.ts");
  assert.deepEqual(
    readyMethods().map((m) => m.id),
    ["access-key"],
  );
  assert.ok(SIGN_IN_METHODS.some((m) => m.id === "google" && !m.ready));
  assert.deepEqual(
    readyMethods([{ id: "google", label: "g", note: "", ready: true }]).map((m) => m.id),
    ["google"],
  );
});

test("buttonClass: a button hidden at some sizes does not also get inline-flex", async () => {
  const { buttonClass } = await import("../src/ui/buttonClass.ts");
  const shown = buttonClass("ghost", "sm").split(" ");
  assert.ok(shown.includes("inline-flex"));
  const hidden = buttonClass("ghost", "sm", "hidden md:inline-flex").split(" ");
  assert.ok(hidden.includes("hidden") && hidden.includes("md:inline-flex"));
  assert.ok(!hidden.includes("inline-flex"));
});
