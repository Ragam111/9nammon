// Installer downloads, read from the public GitHub Releases API at view time.
// Asset names come from .github/workflows/build-exe.yml:
//   LCA-Desktop-windows-x64.exe, LCA-Desktop-windows-arm64.exe,
//   LCA-Desktop-linux-x64.tar.gz, LCA-Desktop-macos-arm64.zip
// Older releases with a plain LCA-Desktop.exe still count as Windows x64.

export type PlatformId = "windows-x64" | "windows-arm64" | "linux-x64" | "macos-arm64";

export const PLATFORMS: { id: PlatformId; label: string; note: string }[] = [
  { id: "windows-x64", label: "Windows (x64)", note: "Windows 10 หรือ 11 บน Intel หรือ AMD" },
  { id: "windows-arm64", label: "Windows (ARM64)", note: "Windows 11 บน Snapdragon และพีซี ARM อื่นๆ" },
  { id: "linux-x64", label: "Linux (x64)", note: "Linux 64 บิต glibc 2.35 ขึ้นไป (Ubuntu 22.04+)" },
  { id: "macos-arm64", label: "macOS (Apple silicon)", note: "macOS 15 ขึ้นไป บน Mac ชิป M" },
];

/** What to do after the download finishes, per platform (the files are not code-signed yet). */
export const INSTALL_STEPS: Record<PlatformId, readonly string[]> = {
  "windows-x64": [
    "เปิดไฟล์ .exe ที่ดาวน์โหลดมา",
    "ถ้า Windows ขึ้นว่า \"Windows protected your PC\" ให้กด More info แล้ว Run anyway (ไฟล์ยังไม่ได้ลงนามโค้ด)",
    "ติดตั้ง Ollama จาก ollama.com แล้วรัน ollama pull qwen2.5-coder:1.5b",
    "เปิด LCA Desktop แล้วใส่ Access Key",
  ],
  "windows-arm64": [
    "เปิดไฟล์ .exe ที่ดาวน์โหลดมา",
    "ถ้า Windows ขึ้นว่า \"Windows protected your PC\" ให้กด More info แล้ว Run anyway (ไฟล์ยังไม่ได้ลงนามโค้ด)",
    "ติดตั้ง Ollama จาก ollama.com แล้วรัน ollama pull qwen2.5-coder:1.5b",
    "เปิด LCA Desktop แล้วใส่ Access Key",
  ],
  "linux-x64": [
    "แตกไฟล์: tar -xzf LCA-Desktop-linux-x64.tar.gz",
    "ติดตั้ง Ollama: ดูคำสั่งที่ ollama.com/download แล้วรัน ollama pull qwen2.5-coder:1.5b",
    "รันไฟล์ LCA-Desktop ในโฟลเดอร์ที่แตกออกมา แล้วใส่ Access Key",
  ],
  "macos-arm64": [
    "แตกไฟล์ .zip แล้วลาก LCA Desktop ไปไว้ใน Applications",
    "ครั้งแรกให้คลิกขวาที่แอปแล้วเลือก Open (แอปยังไม่ได้ลงนามโค้ด)",
    "ติดตั้ง Ollama จาก ollama.com แล้วรัน ollama pull qwen2.5-coder:1.5b",
    "เปิด LCA Desktop แล้วใส่ Access Key",
  ],
};

export interface Asset {
  platform: PlatformId;
  name: string;
  url: string;
  size: number;
}

export type ReleaseState =
  | { kind: "ok"; tag: string; url: string; published: string | null; assets: Asset[] }
  | { kind: "none" }
  | { kind: "error"; message: string };

const MATCHERS: [PlatformId, RegExp][] = [
  ["windows-arm64", /^LCA-Desktop-windows-arm64\.exe$/i],
  ["windows-x64", /^LCA-Desktop(-windows-x64)?\.exe$/i],
  ["linux-x64", /^LCA-Desktop-linux-x64\.(tar\.gz|AppImage)$/i],
  ["macos-arm64", /^LCA-Desktop-macos-arm64\.(zip|dmg)$/i],
];

export function platformOf(name: string): PlatformId | null {
  for (const [id, re] of MATCHERS) if (re.test(name)) return id;
  return null;
}

export function releasesPage(repo: string): string {
  return `https://github.com/${repo}/releases`;
}

const SAFE_DOWNLOAD = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/releases\/download\//;

interface GhAsset {
  name?: unknown;
  browser_download_url?: unknown;
  size?: unknown;
}

export function parseRelease(body: unknown): ReleaseState {
  const r = body as { tag_name?: unknown; html_url?: unknown; published_at?: unknown; assets?: unknown };
  if (!r || typeof r.tag_name !== "string" || !Array.isArray(r.assets)) {
    return { kind: "error", message: "ข้อมูลรุ่นจาก GitHub ไม่อยู่ในรูปแบบที่คาดไว้" };
  }
  const assets: Asset[] = [];
  for (const a of r.assets as GhAsset[]) {
    if (typeof a?.name !== "string" || typeof a.browser_download_url !== "string") continue;
    if (!SAFE_DOWNLOAD.test(a.browser_download_url)) continue;
    const platform = platformOf(a.name);
    if (platform && !assets.some((x) => x.platform === platform)) {
      assets.push({ platform, name: a.name, url: a.browser_download_url, size: typeof a.size === "number" ? a.size : 0 });
    }
  }
  return {
    kind: "ok",
    tag: r.tag_name,
    url: typeof r.html_url === "string" ? r.html_url : "",
    published: typeof r.published_at === "string" ? r.published_at : null,
    assets,
  };
}

export const RELEASE_TIMEOUT_MS = 10_000;

export async function latestRelease(
  repo: string,
  fetchImpl: typeof fetch = fetch,
  timeoutMs = RELEASE_TIMEOUT_MS,
): Promise<ReleaseState> {
  let res: Response;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    res = await fetchImpl(`https://api.github.com/repos/${repo}/releases/latest`, {
      headers: { Accept: "application/vnd.github+json" },
      credentials: "omit",
      signal: ctrl.signal,
    });
  } catch {
    clearTimeout(timer);
    return { kind: "error", message: "ติดต่อ GitHub ไม่ได้ ตรวจการเชื่อมต่อแล้วลองใหม่" };
  }
  clearTimeout(timer);
  if (res.status === 404) return { kind: "none" };
  if (res.status === 403 || res.status === 429) {
    return { kind: "error", message: "เรียก GitHub ถี่เกินกำหนด ลองใหม่ในอีกไม่กี่นาที" };
  }
  if (!res.ok) return { kind: "error", message: `GitHub ตอบกลับรหัส ${res.status}` };
  return parseRelease(await res.json().catch(() => null));
}

export function detectPlatform(userAgent: string, platformHint = ""): PlatformId | null {
  const ua = `${userAgent} ${platformHint}`.toLowerCase();
  if (ua.includes("windows")) return ua.includes("arm") || ua.includes("aarch64") ? "windows-arm64" : "windows-x64";
  if (ua.includes("mac os") || ua.includes("macintosh") || ua.includes("macos")) return "macos-arm64";
  if (ua.includes("linux") && !ua.includes("android")) return "linux-x64";
  return null;
}

export function formatSize(bytes: number): string {
  if (!bytes) return "";
  const mb = bytes / (1024 * 1024);
  return mb >= 1 ? `${mb.toFixed(0)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}
