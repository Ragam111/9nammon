// Attaching files in the Workspace: the browser reads a text file and its content is put into
// the message as a fenced code block. Nothing is uploaded anywhere; the text travels inside the
// chat request like anything typed. Pure helpers here; the File reading is in the Composer.

export interface Attachment {
  name: string;
  lang: string;
  text: string;
}

/** Largest file accepted, in bytes. Small models have small context windows. */
export const ATTACH_MAX_BYTES = 100_000;
/** All attachments of one message together, in characters. */
export const ATTACH_MAX_CHARS = 12_000;
export const ATTACH_MAX_FILES = 3;

const LANGS: Record<string, string> = {
  py: "python", ts: "ts", tsx: "tsx", js: "js", jsx: "jsx", mjs: "js", cjs: "js", json: "json",
  md: "markdown", txt: "", sh: "bash", bash: "bash", ps1: "powershell", bat: "bat", sql: "sql",
  html: "html", css: "css", yml: "yaml", yaml: "yaml", toml: "toml", ini: "ini", env: "",
  go: "go", rs: "rust", java: "java", kt: "kotlin", c: "c", h: "c", cpp: "cpp", hpp: "cpp",
  cs: "csharp", php: "php", rb: "ruby", swift: "swift", xml: "xml", csv: "csv", log: "",
  dockerfile: "dockerfile",
};

export function langFor(name: string): string | null {
  const lower = name.toLowerCase();
  const ext = lower === "dockerfile" ? "dockerfile" : lower.includes(".") ? lower.slice(lower.lastIndexOf(".") + 1) : "";
  return Object.hasOwn(LANGS, ext) ? LANGS[ext] : null;
}

/** Thai reason a file can't be attached, or null when it can. */
export function refuseFile(name: string, size: number, current: Attachment[]): string | null {
  if (current.length >= ATTACH_MAX_FILES) return `แนบได้ครั้งละไม่เกิน ${ATTACH_MAX_FILES} ไฟล์`;
  if (langFor(name) === null) return `${name}: แนบได้เฉพาะไฟล์ข้อความและโค้ด`;
  if (size > ATTACH_MAX_BYTES) return `${name}: ไฟล์ใหญ่เกิน ${ATTACH_MAX_BYTES / 1000} KB`;
  return null;
}

/** Thai reason the read text can't be used (binary, too long together), or null. */
export function refuseText(name: string, text: string, current: Attachment[]): string | null {
  if (text.includes("\0")) return `${name}: ดูเหมือนไฟล์ไบนารี แนบได้เฉพาะไฟล์ข้อความ`;
  const used = current.reduce((n, a) => n + a.text.length, 0);
  if (used + text.length > ATTACH_MAX_CHARS) return `ไฟล์แนบรวมกันยาวเกิน ${ATTACH_MAX_CHARS.toLocaleString("en-US")} ตัวอักษร`;
  return null;
}

/** The message as sent: what was typed, then each file as a labelled fenced block. */
export function withAttachments(text: string, files: Attachment[]): string {
  const blocks = files.map((f) => {
    const fence = f.text.includes("```") ? "~~~~" : "```";
    return `${fence}${f.lang} ${f.name}\n${f.text.replace(/\n$/, "")}\n${fence}`;
  });
  return [text.trim(), ...blocks].filter(Boolean).join("\n\n");
}
