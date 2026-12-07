import assert from "node:assert/strict";
import { test } from "node:test";
import { detectPlatform, formatSize, latestRelease, parseRelease, platformOf } from "../src/lib/releases.ts";

const dl = (name: string) => `https://github.com/Ragam111/9nammon/releases/download/v0.2.0/${name}`;

test("asset names map to platforms", () => {
  assert.equal(platformOf("LCA-Desktop-windows-x64.exe"), "windows-x64");
  assert.equal(platformOf("LCA-Desktop.exe"), "windows-x64");
  assert.equal(platformOf("LCA-Desktop-windows-arm64.exe"), "windows-arm64");
  assert.equal(platformOf("LCA-Desktop-linux-x64.tar.gz"), "linux-x64");
  assert.equal(platformOf("LCA-Desktop-macos-arm64.zip"), "macos-arm64");
  assert.equal(platformOf("TokenLCAlimit.exe"), null);
});

test("parseRelease keeps only GitHub download links and one asset per platform", () => {
  const s = parseRelease({
    tag_name: "v0.2.0",
    html_url: "https://github.com/Ragam111/9nammon/releases/tag/v0.2.0",
    published_at: "2026-12-01T00:00:00Z",
    assets: [
      { name: "LCA-Desktop-windows-x64.exe", browser_download_url: dl("LCA-Desktop-windows-x64.exe"), size: 50e6 },
      { name: "LCA-Desktop.exe", browser_download_url: dl("LCA-Desktop.exe"), size: 1 },
      { name: "LCA-Desktop-linux-x64.tar.gz", browser_download_url: "https://evil.example/x", size: 1 },
      { name: "LCA-Desktop-macos-arm64.zip", browser_download_url: dl("LCA-Desktop-macos-arm64.zip") },
    ],
  });
  assert.equal(s.kind, "ok");
  if (s.kind !== "ok") return;
  assert.deepEqual(
    s.assets.map((a) => a.platform),
    ["windows-x64", "macos-arm64"],
  );
  assert.equal(s.assets[0].name, "LCA-Desktop-windows-x64.exe");
  assert.equal(parseRelease({}).kind, "error");
});

test("latestRelease: 404 means no release, rate limit and network errors are readable", async () => {
  const f = (status: number, body: unknown = {}) =>
    (async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch;
  assert.deepEqual(await latestRelease("o/r", f(404)), { kind: "none" });
  assert.equal((await latestRelease("o/r", f(403))).kind, "error");
  const down = (async () => {
    throw new TypeError("x");
  }) as typeof fetch;
  assert.equal((await latestRelease("o/r", down)).kind, "error");
  const ok = await latestRelease("o/r", f(200, { tag_name: "v1", assets: [] }));
  assert.equal(ok.kind, "ok");
});

test("platform detection and sizes", () => {
  assert.equal(detectPlatform("Mozilla/5.0 (Windows NT 10.0; Win64; x64)"), "windows-x64");
  assert.equal(detectPlatform("Mozilla/5.0 (Windows NT 10.0; ARM64)"), "windows-arm64");
  assert.equal(detectPlatform("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)"), "macos-arm64");
  assert.equal(detectPlatform("Mozilla/5.0 (X11; Linux x86_64)"), "linux-x64");
  assert.equal(detectPlatform("Mozilla/5.0 (Linux; Android 14)"), null);
  assert.equal(formatSize(52_428_800), "50 MB");
  assert.equal(formatSize(0), "");
});

test("a stalled GitHub API gives an error state, not a spinner", async () => {
  const hang = ((_u: RequestInfo | URL, init?: RequestInit) =>
    new Promise<Response>((_, reject) => {
      init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
    })) as typeof fetch;
  const r = await latestRelease("o/r", hang, 20);
  assert.equal(r.kind, "error");
});

test("every platform has install steps that mention the Access Key", async () => {
  const { INSTALL_STEPS, PLATFORMS } = await import("../src/lib/releases.ts");
  for (const p of PLATFORMS) {
    assert.ok(INSTALL_STEPS[p.id].length >= 3, p.id);
    assert.ok(INSTALL_STEPS[p.id].some((s) => s.includes("Access Key")), p.id);
  }
});
