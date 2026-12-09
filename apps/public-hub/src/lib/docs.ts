// In-hub docs (decision A): short Thai guides, every fact taken from the repo today
// (docs/SETUP.md, docs/FRONTEND_BACKEND_CONTRACT.md, app/tier_params.py, the gateway's limits).
// Paths come from coreApi.ts so this file names no core route itself (rule A4). Plain data.

import { coreUrl } from "./coreApi.ts";
import { TIERS } from "./catalog.ts";

export const REPO_URL = "https://github.com/Ragam111/9nammon";
export const repoDoc = (path: string) => `${REPO_URL}/blob/main/${path}`;

/** Never a real key: what snippets show in place of one. */
export const KEY_PLACEHOLDER = "lca_f_xxxxxxxx";

export type DocBlock = { p: string } | { list: readonly string[] } | { code: string; lang: string };

export interface DocSection {
  id: string;
  title: string;
  blocks: readonly DocBlock[];
  more?: { label: string; url: string };
}

/** Quickstart snippets for a chat request. Shared with the developer console (step 10). */
export function chatSnippets(base: string | null, key = KEY_PLACEHOLDER) {
  const url = coreUrl(base, "chat");
  const body = { messages: [{ role: "user", content: "อธิบายฟังก์ชันนี้ให้หน่อย" }], model: "auto" };
  const json = JSON.stringify(body);
  return [
    {
      lang: "curl",
      label: "cURL",
      code: `curl ${url} \\\n  -H "Authorization: Bearer ${key}" \\\n  -H "Content-Type: application/json" \\\n  -d '${json}'`,
    },
    {
      lang: "python",
      label: "Python",
      code: `import requests\n\nr = requests.post(\n    "${url}",\n    headers={"Authorization": "Bearer ${key}"},\n    json=${JSON.stringify(body, null, 4).replace(/\n/g, "\n    ")},\n    timeout=140,\n)\nr.raise_for_status()\ndata = r.json()\nprint(data["reply"], data["remaining"])`,
    },
    {
      lang: "javascript",
      label: "JavaScript",
      code: `const res = await fetch("${url}", {\n  method: "POST",\n  headers: {\n    Authorization: "Bearer ${key}",\n    "Content-Type": "application/json",\n  },\n  body: JSON.stringify(${JSON.stringify(body)}),\n});\nconst { reply, model, remaining } = await res.json();`,
    },
  ] as const;
}

/**
 * How the node serves requests, for #/status and the docs. Only what the gateway enforces
 * (the gateway limits and the core pod settings, see docs/DEPLOYMENT_8GB_NODE.md);
 * no hardware, host names or paths: the public site does not describe the machine.
 */
export const NODE_FACTS: readonly { term: string; detail: string }[] = [
  { term: "ประมวลผลบน CPU", detail: "ไม่มี GPU คำตอบออกมาทีละส่วนด้วยความเร็วระดับ CPU" },
  {
    term: "โมเดล",
    detail: "qwen2.5-coder:1.5b เป็นค่าเริ่มต้น เครื่องสลับไป qwen2.5-coder:0.5b เองเมื่อหน่วยความจำเหลือน้อย",
  },
  { term: "ทีละคำขอ", detail: "โหลดโมเดลไว้ครั้งละ 1 ตัว และตอบครั้งละ 1 คำขอ คนอื่นต่อคิวแบบผลัดกันทีละคีย์" },
  { term: "บริบท", detail: "อ่านบริบทได้ราว 8,192 โทเคนต่อคำขอ ข้อความละไม่เกิน 16,000 ตัวอักษร" },
  { term: "ความยาวคำตอบ", detail: "ไม่เกินราว 600 โทเคน เพื่อให้จบก่อนการเชื่อมต่อหมดเวลา" },
];

const free = TIERS.find((t) => t.id === "free");

export function docSections(base: string | null): readonly DocSection[] {
  return [
  {
    id: "start",
    title: "เริ่มต้นใช้งาน",
    blocks: [
      { p: "LCA เป็นผู้ช่วยเขียนโค้ดที่รันโมเดลบนเครื่องของคุณผ่าน Ollama โค้ดอยู่บนฮาร์ดแวร์ของคุณ" },
      {
        list: [
          "ดาวน์โหลดตัวติดตั้งจากหน้า ดาวน์โหลด แล้วติดตั้ง Ollama",
          "โมเดลเริ่มต้นคือ qwen2.5-coder:1.5b และสำรองเป็น qwen2.5-coder:0.5b สำหรับเครื่อง RAM น้อย",
          "เปิด Workspace เข้าสู่ระบบด้วย Google แล้วเริ่มถามได้ (ไม่ต้องใส่คีย์บนเว็บ)",
        ],
      },
    ],
    more: { label: "คู่มือติดตั้งฉบับเต็ม (SETUP.md)", url: repoDoc("docs/SETUP.md") },
  },
  {
    id: "access-key",
    title: "Access Key",
    blocks: [
      {
        p: "คำขอจากโปรแกรมของคุณ (Terminal, Agent, สคริปต์) ไปยังเครื่อง LCA ต้องแนบ Access Key ในส่วนหัว Authorization: Bearer คีย์ขึ้นต้นด้วย lca_f_ (ฟรี) หรือ lca_p_ (จ่ายตามการใช้งาน) บนเว็บไม่ต้องใส่คีย์: เข้าสู่ระบบด้วย Google",
      },
      {
        list: [
          "เก็บคีย์เป็นความลับ อย่าใส่ในโค้ดที่ commit หรือแชร์ในแชต",
          "สร้างคีย์ได้ที่ Console › API Keys หลังเข้าสู่ระบบด้วย Google คีย์เต็มแสดงครั้งเดียว",
          "ถ้าคีย์หลุด เพิกถอนที่ Console › API Keys ได้ทันที แล้วสร้างคีย์ใหม่",
        ],
      },
    ],
  },
  {
    id: "api",
    title: "เรียก API",
    blocks: [
      { p: `ส่ง POST ไปที่ ${coreUrl(base, "chat")} พร้อม JSON { messages, model, params } แล้วจะได้ { reply, model, remaining } กลับมาในครั้งเดียว (ไม่มีการสตรีม)` },
      {
        list: [
          `${coreUrl(base, "whoami")} (GET, ต้องมีคีย์): ชื่อผู้ใช้ แพ็กเกจ และโมเดลที่ใช้ได้`,
          `${coreUrl(base, "health")} (GET, ไม่ต้องมีคีย์): สถานะเครื่องอย่างเดียว`,
          "model ใส่ auto หรือเว้นไว้ เพื่อใช้โมเดลเริ่มต้นของเครื่อง",
          "params รับได้แค่ temperature, top_p, max_tokens, num_ctx, stop ชื่ออื่นจะถูกปฏิเสธ",
        ],
      },
    ],
    more: { label: "สัญญา API ฉบับเต็ม", url: repoDoc("docs/FRONTEND_BACKEND_CONTRACT.md") },
  },
  {
    id: "node",
    title: "เครื่องประมวลผล",
    blocks: [
      { p: "LCA ตอบจากเครื่องเดียวที่ผู้ดูแลเปิดไว้ ไม่ใช่คลาวด์ ข้อจำกัดด้านล่างจึงมาจากตัวเครื่องจริง" },
      { list: NODE_FACTS.map((f) => `${f.term}: ${f.detail}`) },
    ],
    more: { label: "การตั้งค่าเครื่อง 8 GB (DEPLOYMENT_8GB_NODE.md)", url: repoDoc("docs/DEPLOYMENT_8GB_NODE.md") },
  },
  {
    id: "limits",
    title: "ข้อจำกัดและข้อผิดพลาด",
    blocks: [
      {
        list: [
          `แพ็กเกจฟรี: วันละ ${free?.dailyLimit ?? "-"} คำขอ แพ็กเกจจ่ายตามการใช้งานไม่มีเพดานรายวัน`,
          "แต่ละข้อความยาวได้ไม่เกิน 16,000 ตัวอักษร",
          "เครื่องรันบน CPU คำตอบจึงถูกจำกัดความยาวไว้ให้จบภายในเวลาที่กำหนด",
          "401/403: คีย์ไม่ถูกต้อง · 429: ใช้ครบโควตา (quota_burst = 5 ชั่วโมง, quota_weekly = สัปดาห์นี้รวมโบนัส (รีเซ็ตพุธ 15:00 น.), daily_quota_used = คำขอวันนี้) ดูเวลาปลดล็อกใน quota.*.resets_at; rate_limited = ส่งถี่เกินไป รอตาม retry_after วินาที · 503: เครื่องกำลังตอบคนอื่นอยู่ ลองใหม่อีกครู่",
          "ถ้าไม่มีคำตอบภายในราว 2 นาที ให้ถือว่าเครื่องออฟไลน์ ดูได้ที่หน้า สถานะระบบ",
        ],
      },
    ],
    more: { label: "การคิดค่าใช้งาน (USAGE_BILLING.md)", url: repoDoc("docs/USAGE_BILLING.md") },
  },
];
}
