import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

// WCAG AA contrast for every text/background pair the components use, in both themes.
// Values are read from src/tokens.css, so a color change that breaks contrast fails here.

const css = readFileSync(new URL("../src/tokens.css", import.meta.url), "utf8");

function block(selector: string): Record<string, string> {
  const start = css.indexOf(selector);
  assert.ok(start >= 0, `missing ${selector}`);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  const out: Record<string, string> = {};
  for (const m of body.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) out[m[1]] = m[2].toLowerCase();
  return out;
}

const LIGHT = block(':root,\n[data-theme="light"]');
const DARK = block('[data-theme="dark"] {');
const DARK_MEDIA = block(':root:not([data-theme="light"])');

function luminance(hex: string): number {
  const ch = [1, 3, 5].map((i) => Number.parseInt(hex.slice(i, i + 2), 16) / 255);
  const [r, g, b] = ch.map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// [text, background, minimum]: 4.5 for body text, 3 for borders/large text/focus rings.
const PAIRS: Array<[string, string, number]> = [
  ["fg", "bg", 4.5],
  ["fg", "surface", 4.5],
  ["fg", "surface-2", 4.5],
  ["muted", "bg", 4.5],
  ["muted", "surface", 4.5],
  ["muted", "surface-raised", 4.5],
  ["accent-fg", "accent", 4.5],
  ["accent-fg", "accent-hover", 4.5],
  ["accent", "bg", 4.5],
  ["accent", "accent-weak", 4.5],
  ["ok", "ok-bg", 4.5],
  ["warn", "warn-bg", 4.5],
  ["bad", "bad-bg", 4.5],
  ["bad", "bg", 4.5],
  ["focus", "bg", 3],
  ["bg", "fg", 4.5], // the selected segment is bg text on fg
];

for (const [name, theme] of [
  ["light", LIGHT],
  ["dark", DARK],
] as const) {
  test(`${name} theme: every text pair meets WCAG AA`, () => {
    for (const [fg, bg, min] of PAIRS) {
      assert.ok(theme[fg] && theme[bg], `${name}: --${fg} or --${bg} missing`);
      const c = contrast(theme[fg], theme[bg]);
      assert.ok(c >= min, `${name}: --${fg} on --${bg} is ${c.toFixed(2)}:1, needs ${min}:1`);
    }
  });
}

test("the dark theme is the same under prefers-color-scheme and data-theme=dark", () => {
  assert.deepEqual(DARK_MEDIA, DARK);
});

test("no leftover colors from the old cream/terracotta theme", () => {
  for (const old of ["#faf9f5", "#ae4f2e", "#c96442", "#191918", "noto serif thai"]) {
    assert.ok(!css.toLowerCase().includes(old), old);
  }
});

test("fonts are self-hosted: no font CDN anywhere in the source", () => {
  const fonts = readFileSync(new URL("../src/fonts.css", import.meta.url), "utf8");
  const index = readFileSync(new URL("../index.html", import.meta.url), "utf8");
  for (const text of [css, fonts, index]) assert.doesNotMatch(text, /fonts\.(googleapis|gstatic)\.com|https?:\/\//);
  assert.match(fonts, /@fontsource\/ibm-plex-sans-thai/);
  assert.match(fonts, /@fontsource\/anuphan/);
});
