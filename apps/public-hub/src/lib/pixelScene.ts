// Procedural pixel-nature scene for the home page backdrop. Pure: no DOM, no timers.
//
// The scene is drawn on a tiny canvas (one scene pixel = PIXEL css pixels) and the browser
// scales it up with `image-rendering: pixelated`. A frame is about a thousand fillRect calls
// on a canvas of at most MAX_W x MAX_H, which an Intel HD 520 draws in well under a
// millisecond, so 60 FPS costs almost nothing. Everything comes from a seeded RNG: the same
// seed and size always give the same landscape, and nothing is fetched.

export const PIXEL = 4; // css px per scene pixel
export const MAX_W = 360;
export const MAX_H = 200;
export const INTRO_MS = 2600;

export type FxMode = "off" | "intro" | "live";

export interface Palette {
  sky: string[]; // top to bottom bands
  sun: string;
  glow: string;
  far: string;
  near: string;
  grass: string;
  cloud: string;
  star: string | null;
}

export const DAY: Palette = {
  sky: ["#dbeef6", "#e3f1f6", "#eaf3f5", "#f0f5f6", "#f5f7f8", "#f7f8fa"],
  sun: "#f6c86a",
  glow: "#fbe7b8",
  far: "#b7d6cf",
  near: "#7fb59a",
  grass: "#4f9472",
  cloud: "#ffffff",
  star: null,
};

export const NIGHT: Palette = {
  sky: ["#0b1220", "#0c1421", "#0d1520", "#0e1620", "#0f161d", "#0f1419"],
  sun: "#e8eef7", // the moon
  glow: "#22324a",
  far: "#1b2a33",
  near: "#173229",
  grass: "#21473a",
  cloud: "#1d2a3a",
  star: "#4d6382", // dim: stars must never compete with the hero text
};

export interface Scene {
  w: number;
  h: number;
  horizon: number;
  far: Int16Array; // ridge height per column (scene px above the bottom)
  near: Int16Array;
  blades: { x: number; len: number; phase: number }[];
  clouds: { x: number; y: number; w: number; speed: number }[];
  stars: { x: number; y: number; twinkle: number }[];
}

/** mulberry32: small, fast, good enough for scenery. */
export function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Scene size for a css box, capped so a 4K screen costs the same as a laptop. One scale for
 * both axes keeps pixels square (a tall phone hero must not stretch the sun into an oval).
 */
export function sceneSize(cssW: number, cssH: number): { w: number; h: number } {
  const scale = Math.max(PIXEL, cssW / MAX_W, cssH / MAX_H);
  const w = Math.max(1, Math.min(MAX_W, Math.ceil(cssW / scale)));
  const h = Math.max(1, Math.min(MAX_H, Math.ceil(cssH / scale)));
  return { w, h };
}

function ridge(w: number, base: number, amp: number, rand: () => number): Int16Array {
  // Sum of a few sines with random phases: smooth, seamless, cheap.
  const waves = [0, 1, 2].map((i) => ({ f: (i + 1) * (0.6 + rand()) * 0.02, p: rand() * Math.PI * 2, a: amp / (i + 1) }));
  const out = new Int16Array(w);
  for (let x = 0; x < w; x++) {
    let y = base;
    for (const v of waves) y += Math.sin(x * v.f + v.p) * v.a;
    out[x] = Math.max(1, Math.round(y));
  }
  return out;
}

export function buildScene(w: number, h: number, seed = 528): Scene {
  const rand = rng(seed);
  const horizon = Math.round(h * 0.62);
  const far = ridge(w, h * 0.3, h * 0.07, rand);
  const near = ridge(w, h * 0.17, h * 0.05, rand);
  const blades = [];
  for (let x = 0; x < w; x += 2 + Math.floor(rand() * 3)) {
    blades.push({ x, len: 1 + Math.floor(rand() * 3), phase: rand() * Math.PI * 2 });
  }
  const clouds = [];
  for (let i = 0; i < Math.max(2, Math.round(w / 90)); i++) {
    // the shorter side bounds the height, so on a phone clouds stay above the heading
    clouds.push({ x: rand() * w, y: 4 + rand() * Math.min(w, h) * 0.25, w: 10 + Math.floor(rand() * 18), speed: 0.4 + rand() * 0.8 });
  }
  const stars = [];
  for (let i = 0; i < Math.round((w * h) / 600); i++) {
    // keep the left column (where the hero text sits) clear, apart from the very top
    const x = Math.floor(rand() * w);
    const y = Math.floor(rand() * horizon * 0.8);
    if (x < w * 0.6 && y > h * 0.06) continue;
    stars.push({ x, y, twinkle: rand() * Math.PI * 2 });
  }
  return { w, h, horizon, far, near, blades, clouds, stars };
}

const ease = (p: number) => 1 - (1 - p) ** 3;
const clamp01 = (p: number) => Math.min(1, Math.max(0, p));

/** Progress of the intro at `ms` since start: 0 -> 1, then stays 1. */
export function introProgress(ms: number): number {
  return ease(clamp01(ms / INTRO_MS));
}

export interface Ctx2D {
  fillStyle: string | CanvasGradient | CanvasPattern;
  fillRect(x: number, y: number, w: number, h: number): void;
  clearRect(x: number, y: number, w: number, h: number): void;
}

/**
 * Draw one frame. `intro` is 0..1 (1 = settled scene); `seconds` drives the ambient motion
 * (clouds, grass, stars). A static frame is drawFrame(ctx, scene, pal, 1, 0).
 */
export function drawFrame(ctx: Ctx2D, s: Scene, pal: Palette, intro: number, seconds: number): void {
  const { w, h } = s;
  // sky in flat bands (pixel art, no gradients)
  const band = Math.ceil(h / pal.sky.length);
  pal.sky.forEach((c, i) => {
    ctx.fillStyle = c;
    ctx.fillRect(0, i * band, w, band);
  });

  if (pal.star) {
    ctx.fillStyle = pal.star;
    for (const st of s.stars) {
      if (Math.sin(seconds * 1.3 + st.twinkle) > -0.2 * intro) ctx.fillRect(st.x, st.y, 1, 1);
    }
  }

  // sun / moon rises during the intro
  // On a portrait screen the text fills the middle, so the sun settles in the top corner.
  const r = Math.max(2, Math.round(Math.min(w, h) * 0.06));
  const sx = Math.round(w * 0.78);
  const rest = w < h ? r + 3 : s.horizon * 0.45;
  const from = s.horizon + r * 2;
  const sy = Math.round(from + (rest - from) * intro);
  ctx.fillStyle = pal.glow;
  disc(ctx, sx, sy, r + 2);
  ctx.fillStyle = pal.sun;
  disc(ctx, sx, sy, r);

  // clouds drift
  ctx.fillStyle = pal.cloud;
  for (const c of s.clouds) {
    const x = Math.round((((c.x + seconds * c.speed) % (w + c.w)) + w + c.w) % (w + c.w)) - c.w;
    ctx.fillRect(x, Math.round(c.y), c.w, 2);
    ctx.fillRect(x + 2, Math.round(c.y) - 1, c.w - 5, 1);
    ctx.fillRect(x + 3, Math.round(c.y) + 2, c.w - 4, 1);
  }

  // hills slide up from below during the intro
  const lift = Math.round((1 - intro) * h * 0.4);
  ctx.fillStyle = pal.far;
  for (let x = 0; x < w; x++) ctx.fillRect(x, h - s.far[x] + lift, 1, s.far[x]);
  const nearLift = Math.round((1 - intro) * h * 0.55);
  ctx.fillStyle = pal.near;
  for (let x = 0; x < w; x++) ctx.fillRect(x, h - s.near[x] + nearLift, 1, s.near[x]);

  // grass sways on the near ridge
  ctx.fillStyle = pal.grass;
  for (const b of s.blades) {
    const top = h - s.near[b.x] + nearLift;
    const lean = Math.round(Math.sin(seconds * 1.6 + b.phase) * 0.8);
    ctx.fillRect(b.x + (lean > 0 ? 1 : 0), top - b.len, 1, b.len);
  }
}

function disc(ctx: Ctx2D, cx: number, cy: number, r: number): void {
  for (let dy = -r; dy <= r; dy++) {
    const half = Math.round(Math.sqrt(r * r - dy * dy));
    ctx.fillRect(cx - half, cy + dy, half * 2 + 1, 1);
  }
}

/**
 * Frame pacing for slow GPUs: aim for 60 FPS; when the average frame interval over the last
 * `window` frames is too long (the machine is struggling), draw every other frame (30 FPS).
 */
export class Pacer {
  private samples: number[] = [];
  private skip = false;
  private odd = false;
  private readonly window: number;
  private readonly slowMs: number;
  constructor(window = 30, slowMs = 22) {
    this.window = window;
    this.slowMs = slowMs;
  }

  /** Feed the time since the previous rAF; true if this frame should be drawn. */
  tick(dtMs: number): boolean {
    this.samples.push(dtMs);
    if (this.samples.length > this.window) this.samples.shift();
    if (this.samples.length === this.window) {
      const avg = this.samples.reduce((a, b) => a + b, 0) / this.window;
      this.skip = avg > this.slowMs;
    }
    this.odd = !this.odd;
    return !this.skip || this.odd;
  }

  get halfRate(): boolean {
    return this.skip;
  }
}

// ---- preference ------------------------------------------------------------------------

const FX_KEY = "lca.scenery";
const INTRO_SEEN = "lca.scenery.introSeen";

type StoreLike = Pick<Storage, "getItem" | "setItem">;

function store(get: () => StoreLike | undefined): StoreLike | null {
  try {
    return get() ?? null;
  } catch {
    return null;
  }
}

/** Off unless the visitor turned it on. */
export function loadFxMode(local: StoreLike | null = store(() => globalThis.localStorage)): FxMode {
  try {
    const v = local?.getItem(FX_KEY);
    return v === "intro" || v === "live" ? v : "off";
  } catch {
    return "off";
  }
}

export function saveFxMode(mode: FxMode, local: StoreLike | null = store(() => globalThis.localStorage)): void {
  try {
    local?.setItem(FX_KEY, mode);
  } catch {
    // storage blocked: the choice lasts for this page view only
  }
}

/** The intro plays once per tab; later views show the settled scene. */
export function takeIntro(session: StoreLike | null = store(() => globalThis.sessionStorage)): boolean {
  try {
    if (session?.getItem(INTRO_SEEN)) return false;
    session?.setItem(INTRO_SEEN, "1");
    return true;
  } catch {
    return true;
  }
}
