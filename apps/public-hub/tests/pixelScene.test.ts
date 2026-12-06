import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ASCII_CELL,
  asciiLevel,
  buildScene,
  DAY,
  drawFrame,
  drawStyle,
  FX_STYLES,
  INTRO_MS,
  introProgress,
  loadFxMode,
  loadFxStyle,
  MAX_H,
  MAX_W,
  NIGHT,
  Pacer,
  rng,
  saveFxMode,
  saveFxStyle,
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

test("every style stays inside the canvas and within the draw budget", () => {
  const scene = buildScene(MAX_W, MAX_H);
  for (const style of FX_STYLES) {
    for (const dark of [false, true]) {
      for (const [intro, t] of [
        [0, 0],
        [0.5, 3.3],
        [1, 77.7],
      ] as const) {
        const { ctx, calls } = recorder();
        drawStyle(ctx, scene, style, dark, intro, t);
        assert.ok(calls.length > 0, style);
        assert.ok(calls.length < 6000, `${style}: ${calls.length} fillRect calls`);
        for (const [, x, y, w, h] of calls) {
          assert.ok([x, y, w, h].every(Number.isFinite), style);
          // nature clouds wrap in from off-screen and hills rise from below; the canvas clips them
          if (style !== "nature") assert.ok(x > -2 && x < MAX_W + 2 && y >= 0 && y < MAX_H, `${style} at ${x},${y}`);
        }
      }
    }
  }
});

test("styles are off-by-default friendly: nature unless chosen, unknown values ignored", () => {
  const local = memory();
  assert.equal(loadFxStyle(local), "nature");
  saveFxStyle("ascii", local);
  assert.equal(loadFxStyle(local), "ascii");
  local.setItem("lca.scenery.style", "webgl");
  assert.equal(loadFxStyle(local), "nature");
  assert.equal(loadFxStyle(null), "nature");
});

test("ascii field is calm behind the hero text and rises during the intro", () => {
  const cols = Math.floor(MAX_W / ASCII_CELL.w);
  const rows = Math.floor(MAX_H / ASCII_CELL.h);
  let left = 0;
  let right = 0;
  for (let t = 0; t < 20; t += 1.7)
    for (let r = 0; r < rows; r++)
      for (let c = 0; c < cols; c++) {
        const lvl = asciiLevel(c, r, cols, rows, 1, t);
        if (c < cols * 0.6) left += lvl;
        else right += lvl;
      }
  assert.ok(left / (cols * 0.6) < right / (cols * 0.4), "left column is sparser");
  for (let c = 0; c < cols; c++) assert.equal(asciiLevel(c, 0, cols, rows, 0.1, 5), 0, "top row empty early in the intro");
});

test("cosmic stars appear during the intro", () => {
  const scene = buildScene(320, 160);
  const count = (intro: number) => {
    const { ctx, calls } = recorder();
    drawStyle(ctx, scene, "cosmic", true, intro, 0);
    return calls.length;
  };
  assert.ok(count(0) < count(1));
});
