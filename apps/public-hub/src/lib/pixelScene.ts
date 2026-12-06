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
  field: { x: number; y: number; layer: number; twinkle: number }[]; // cosmic style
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
  const field = [];
  for (let i = 0; i < Math.round((w * h) / 140); i++) {
    const layer = rand() < 0.6 ? 0 : rand() < 0.7 ? 1 : 2;
    field.push({ x: rand() * w, y: Math.floor(rand() * h), layer, twinkle: rand() * Math.PI * 2 });
  }
  return { w, h, horizon, far, near, blades, clouds, stars, field };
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

// ---- other styles ----------------------------------------------------------------------
//
// All styles draw on the same small canvas (at most MAX_W x MAX_H scene pixels, upscaled by
// css with `image-rendering: pixelated`), so devicePixelRatio never raises the cost: the
// backing store is the scene size, not the screen size.

export type FxStyle = "nature" | "cosmic" | "ascii";
export const FX_STYLES: readonly FxStyle[] = ["nature", "cosmic", "ascii"];

interface Tones {
  bg: string[];
  dim: string;
  mid: string;
  bright: string;
}

const COSMIC_DARK: Tones = { bg: NIGHT.sky, dim: "#1c2638", mid: "#33435e", bright: "#5b7091" };
const COSMIC_LIGHT: Tones = {
  bg: ["#e8ecf4", "#ebeef5", "#eef1f6", "#f1f3f7", "#f4f6f8", "#f7f8fa"],
  dim: "#e0e5ee",
  mid: "#cdd5e2",
  bright: "#aebbd0",
};
const ASCII_DARK: Tones = { bg: NIGHT.sky, dim: "#152a25", mid: "#1f3d33", bright: "#2d5a48" };
const ASCII_LIGHT: Tones = { bg: DAY.sky, dim: "#e3ece8", mid: "#cfe0d8", bright: "#b2cfc1" };

function bands(ctx: Ctx2D, w: number, h: number, colors: string[]): void {
  const band = Math.ceil(h / colors.length);
  colors.forEach((c, i) => {
    ctx.fillStyle = c;
    ctx.fillRect(0, i * band, w, band);
  });
}

/** Three parallax layers of stars drifting left; they appear one by one during the intro. */
export function drawCosmic(ctx: Ctx2D, s: Scene, dark: boolean, intro: number, seconds: number): void {
  const { w, h } = s;
  const t = dark ? COSMIC_DARK : COSMIC_LIGHT;
  bands(ctx, w, h, t.bg);
  const layers = [t.dim, t.mid, t.bright];
  const speed = [0.8, 1.8, 3.5];
  const shown = Math.floor(s.field.length * intro);
  for (let layer = 0; layer < 3; layer++) {
    ctx.fillStyle = layers[layer];
    for (let i = 0; i < shown; i++) {
      const st = s.field[i];
      if (st.layer !== layer) continue;
      const x = Math.floor((((st.x - seconds * speed[layer]) % w) + w) % w);
      // brighter layers stay out of the hero text column, like the night stars
      if (layer > 0 && x < w * 0.6 && st.y > h * 0.06) continue;
      if (layer === 2 && Math.sin(seconds * 1.7 + st.twinkle) < -0.6) continue;
      ctx.fillRect(x, st.y, 1, 1);
      if (layer === 2 && st.twinkle > 5.8) ctx.fillRect(x - 1, st.y, 3, 1); // a few cross-shaped stars
    }
  }
}

// 3x5 glyphs, one number per row, 3 bits (left = 4). Density ramp from empty to full.
const GLYPHS: readonly (readonly number[])[] = [
  [0, 0, 0, 0, 0], // " "
  [0, 0, 0, 0, 2], // "."
  [0, 2, 0, 2, 0], // ":"
  [0, 0, 7, 0, 0], // "-"
  [0, 7, 0, 7, 0], // "="
  [0, 2, 7, 2, 0], // "+"
  [5, 2, 7, 2, 5], // "*"
  [5, 7, 5, 7, 5], // "#"
];
export const ASCII_CELL = { w: 6, h: 8 }; // glyph plus spacing, in scene pixels

function glyph(ctx: Ctx2D, x: number, y: number, rows: readonly number[]): void {
  for (let r = 0; r < 5; r++) {
    const bits = rows[r];
    if (!bits) continue;
    if (bits === 7) ctx.fillRect(x, y + r, 3, 1);
    else if (bits === 5) {
      ctx.fillRect(x, y + r, 1, 1);
      ctx.fillRect(x + 2, y + r, 1, 1);
    } else if (bits === 2) ctx.fillRect(x + 1, y + r, 1, 1);
    else {
      for (let c = 0; c < 3; c++) if (bits & (4 >> c)) ctx.fillRect(x + c, y + r, 1, 1);
    }
  }
}

/** Level 0..GLYPHS-1 of the ASCII field at a cell; pure so tests can check the left column. */
export function asciiLevel(col: number, row: number, cols: number, rows: number, intro: number, seconds: number): number {
  if (row < rows * (1 - intro)) return 0; // the field rises from the bottom during the intro
  const v =
    Math.sin(col * 0.21 + seconds * 0.6) + Math.sin(row * 0.37 - seconds * 0.45) + Math.sin((col + row) * 0.13 + seconds * 0.25);
  let d = (v + 3) / 6; // 0..1
  d *= 0.35 + 0.65 * (row / Math.max(1, rows - 1)); // denser toward the bottom, calm sky
  if (col < cols * 0.6) d *= 0.45; // keep the hero text readable
  return Math.max(0, Math.min(GLYPHS.length - 1, Math.floor(d * GLYPHS.length * 1.15) - 2));
}

/** A slow-moving field of ASCII glyphs drawn as pixel art (no font, nothing fetched). */
export function drawAscii(ctx: Ctx2D, s: Scene, dark: boolean, intro: number, seconds: number): void {
  const { w, h } = s;
  const t = dark ? ASCII_DARK : ASCII_LIGHT;
  bands(ctx, w, h, t.bg);
  const cols = Math.floor(w / ASCII_CELL.w);
  const rows = Math.floor(h / ASCII_CELL.h);
  const tones = [t.dim, t.mid, t.bright];
  const tick = Math.floor(seconds * 12) / 12; // the field changes 12 times a second: calm and cheap
  for (let tone = 0; tone < 3; tone++) {
    ctx.fillStyle = tones[tone];
    for (let row = 0; row < rows; row++) {
      for (let col = 0; col < cols; col++) {
        const lvl = asciiLevel(col, row, cols, rows, intro, tick);
        if (!lvl || Math.min(2, Math.floor((lvl - 1) / 2.4)) !== tone) continue;
        glyph(ctx, col * ASCII_CELL.w + 1, row * ASCII_CELL.h + 1, GLYPHS[lvl]);
      }
    }
  }
}

/** Draw one frame of the chosen style. */
export function drawStyle(ctx: Ctx2D, s: Scene, style: FxStyle, dark: boolean, intro: number, seconds: number): void {
  if (style === "cosmic") drawCosmic(ctx, s, dark, intro, seconds);
  else if (style === "ascii") drawAscii(ctx, s, dark, intro, seconds);
  else drawFrame(ctx, s, dark ? NIGHT : DAY, intro, seconds);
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
const STYLE_KEY = "lca.scenery.style";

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

/** Pixel nature unless the visitor picked another style. */
export function loadFxStyle(local: StoreLike | null = store(() => globalThis.localStorage)): FxStyle {
  try {
    const v = local?.getItem(STYLE_KEY);
    return FX_STYLES.includes(v as FxStyle) ? (v as FxStyle) : "nature";
  } catch {
    return "nature";
  }
}

export function saveFxStyle(style: FxStyle, local: StoreLike | null = store(() => globalThis.localStorage)): void {
  try {
    local?.setItem(STYLE_KEY, style);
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
