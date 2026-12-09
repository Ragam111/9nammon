import { href, type Route } from "../lib/router";
import { Card } from "../ui";

const SURFACES: readonly { title: string; body: string; route: Route; cta: string }[] = [
  {
    title: "LCA Chat (Workspace)",
    body: "แชตถามเรื่องโค้ดบนเว็บ ใช้คีย์ Web Chat ที่ได้ตอนเข้าสู่ระบบด้วย Google",
    route: "new",
    cta: "เปิด Workspace",
  },
  {
    title: "API",
    body: "เรียกแชตจากโปรแกรมของคุณด้วย Bearer key ตัวอย่างโค้ด curl, Python และ JavaScript อยู่ในคู่มือ",
    route: "docs",
    cta: "อ่านคู่มือ API",
  },
  {
    title: "Terminal และ Agent",
    body: "สร้างคีย์แยกสำหรับ Terminal หรือ Agent ได้ ทุกคีย์ใช้โควตาก้อน API key ร่วมกัน (แยกจาก Chat AI)",
    route: "platform/keys",
    cta: "จัดการ API Keys",
  },
  {
    title: "แพ็กเกจและ token",
    body: "เริ่มต้นฟรี API key 50M + Chat AI 50M token ต่อสัปดาห์ ดูยอดที่ใช้และโบนัสที่เหลือ",
    route: "packages",
    cta: "ดูแพ็กเกจ",
  },
];

/** #/platform/ecosystem: the "LCA AI / Chat ecosystem" menu, every way to use one account. */
export function Ecosystem() {
  return (
    <>
      <h1 className="text-3xl">LCA AI / Chat ecosystem</h1>
      <p className="mt-2 text-muted">
        บัญชีเดียวใช้ได้ทุกช่องทาง โมเดลรันบนเครื่อง LCA: qwen2.5-coder 1.5b และ 0.5b และ LCA AI ที่เทรนเอง
        เมื่อเครื่องเปิดให้ใช้ (เลือกได้ในตัวเลือกโมเดลของ Workspace)
      </p>
      <ul className="mt-6 grid gap-4 sm:grid-cols-2">
        {SURFACES.map((s) => (
          <Card as="li" key={s.title} className="flex flex-col">
            <h2 className="font-sans text-lg font-semibold">{s.title}</h2>
            <p className="mt-2 text-muted">{s.body}</p>
            <a href={href(s.route)} className="mt-4 text-sm font-medium text-accent underline-offset-2 hover:underline">
              {s.cta} →
            </a>
          </Card>
        ))}
      </ul>
    </>
  );
}
