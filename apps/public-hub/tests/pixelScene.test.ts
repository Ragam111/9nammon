import assert from "node:assert/strict";
import { test } from "node:test";
import {
  buildScene,
  DAY,
  drawFrame,
  INTRO_MS,
  introProgress,
  loadFxMode,
  MAX_H,
  MAX_W,
  NIGHT,
  Pacer,
  rng,
  saveFxMode,
  sceneSize,
  takeIntro,
} from "../src/lib/pixelScene.ts";

function memory() {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) };
}

function recorder() {
  const calls: [string, number, number, number, number][] = [];
  const ctx = {
    fillStyle: "" as string,
    fillRect(x: number, y: number, w: number, h: number) {
      calls.push([ctx.fillStyle, x, y, w, h]);
    },
    clearRect() {},
  };
  return { ctx, calls };
}

test("off by default; only known modes are remembered", () => {
  assert.equal(loadFxMode(null), "off");
  const local = memory();
  assert.equal(loadFxMode(local), "off");
  saveFxMode("live", local);
  assert.equal(loadFxMode(local), "live");
  local.setItem("lca.scenery", "<script>");
  assert.equal(loadFxMode(local), "off");
  const throwing = {
    getItem: () => {
      throw new Error("blocked");
    },
    setItem: () => {},
  };
  assert.equal(loadFxMode(throwing), "off");
});

test("the intro plays once per tab", () => {
  const session = memory();
  assert.equal(takeIntro(session), true);
  assert.equal(takeIntro(session), false);
});

test("scene size is capped, so a 4K screen costs the same as a laptop", () => {
  assert.deepEqual(sceneSize(1280, 640), { w: 320, h: 160 });
  const big = sceneSize(3840, 2160);
  assert.ok(big.w <= MAX_W && big.h <= MAX_H && big.h === MAX_H, JSON.stringify(big));
  assert.deepEqual(sceneSize(0, 0), { w: 1, h: 1 });
  // a tall phone hero keeps square pixels: both axes use the same scale
  const phone = sceneSize(375, 1100);
  assert.ok(Math.abs(375 / phone.w - 1100 / phone.h) < 0.1, JSON.stringify(phone));
});

test("same seed, same landscape", () => {
  const a = buildScene(320, 160, 7);
  const b = buildScene(320, 160, 7);
  assert.deepEqual([...a.far], [...b.far]);
  assert.deepEqual(a.blades, b.blades);
  assert.notDeepEqual([...buildScene(320, 160, 8).far], [...a.far]);
  const r = rng(1);
  for (let i = 0; i < 1000; i++) {
    const v = r();
    assert.ok(v >= 0 && v < 1);
  }
});

test("a frame stays inside the canvas and within a small draw budget", () => {
  const scene = buildScene(MAX_W, MAX_H);
  for (const [pal, intro, t] of [
    [DAY, 0, 0],
    [DAY, 1, 12.3],
    [NIGHT, 0.5, 99],
  ] as const) {
    const { ctx, calls } = recorder();
    drawFrame(ctx, scene, pal, intro, t);
    assert.ok(calls.length > 0);
    assert.ok(calls.length < 3000, `${calls.length} fillRect calls`);
    for (const [, x, , w, h] of calls) {
      assert.ok(Number.isFinite(x) && Number.isFinite(w) && Number.isFinite(h));
      assert.ok(w >= 0 && h >= 0);
    }
  }
});

test("the intro raises the hills and settles", () => {
  assert.equal(introProgress(0), 0);
  assert.equal(introProgress(INTRO_MS), 1);
  assert.equal(introProgress(INTRO_MS * 5), 1);
  assert.ok(introProgress(INTRO_MS / 2) > 0.5); // eases out
  const scene = buildScene(200, 100);
  const nearTop = (intro: number) => {
    const { ctx, calls } = recorder();
    drawFrame(ctx, scene, DAY, intro, 0);
    return Math.min(...calls.filter(([c]) => c === DAY.near).map(([, , y]) => y));
  };
  assert.ok(nearTop(0) > nearTop(1), "hills start lower and rise");
});

test("night palette draws stars, day does not", () => {
  const scene = buildScene(200, 100);
  const stars = (pal: typeof DAY) => {
    const { ctx, calls } = recorder();
    drawFrame(ctx, scene, pal, 1, 0);
    return calls.filter(([c]) => c === NIGHT.star).length;
  };
  assert.equal(stars(DAY), 0);
  assert.ok(stars(NIGHT) > 0);
});

test("pacer drops to half rate when frames are slow", () => {
  const fast = new Pacer(10, 22);
  const drawn = Array.from({ length: 40 }, () => fast.tick(16.7)).filter(Boolean).length;
  assert.equal(drawn, 40);
  assert.equal(fast.halfRate, false);
  const slow = new Pacer(10, 22);
  const slowDrawn = Array.from({ length: 40 }, () => slow.tick(33)).filter(Boolean).length;
  assert.ok(slow.halfRate);
  assert.ok(slowDrawn < 30);
});

test("stars stay out of the hero text column", () => {
  const scene = buildScene(320, 160);
  assert.ok(scene.stars.length > 0);
  assert.ok(scene.stars.every((s) => s.x >= 320 * 0.6 || s.y <= 160 * 0.06));
});
