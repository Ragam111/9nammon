import { useCallback, useEffect, useState } from "react";
import { NODE_FACTS } from "../lib/docs";
import { Button, Card } from "../ui";
import { checkHealth, checkKey, type KeyCheck, type NodeHealth } from "../lib/coreApi";
import { activeAccount } from "../lib/accounts";
import { href } from "../lib/router";
import { healthLine, keyLine, type StatusLine, type Tone } from "../lib/statusView";

const DOT: Record<Tone, string> = { ok: "bg-ok", warn: "bg-warn", bad: "bg-bad", muted: "bg-muted" };
const TEXT: Record<Tone, string> = { ok: "text-ok", warn: "text-warn", bad: "text-bad", muted: "text-muted" };

function Row({ title, line }: { title: string; line: StatusLine }) {
  return (
    <li className="flex flex-col gap-1 border-t border-line px-5 py-4 first:border-t-0 sm:flex-row sm:items-center sm:justify-between">
      <span className="font-medium">{title}</span>
      <span className="sm:text-right">
        <span className={`inline-flex items-center gap-2 text-sm font-medium ${TEXT[line.tone]}`}>
          <span aria-hidden="true" className={`size-2 rounded-full ${DOT[line.tone]}`} />
          {line.label}
        </span>
        {line.detail && <span className="block text-sm text-muted">{line.detail}</span>}
      </span>
    </li>
  );
}

/** #/status: public node health (no key) and, if this browser holds one, a key check. coreApi only. */
export function Status({ coreBase }: { coreBase: string | null }) {
  const [health, setHealth] = useState<NodeHealth | "checking">("checking");
  const [key, setKey] = useState<KeyCheck | "checking" | "none">("checking");
  const [at, setAt] = useState<Date | null>(null);

  const refresh = useCallback(async () => {
    setHealth("checking");
    const saved = activeAccount()?.webKey ?? null; // the signed-in account's key, nothing else
    setKey(saved ? "checking" : "none");
    const [h, k] = await Promise.all([
      checkHealth(coreBase),
      saved ? checkKey(coreBase, saved) : Promise.resolve("none" as const),
    ]);
    setHealth(h);
    setKey(k);
    setAt(new Date());
  }, [coreBase]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const busy = health === "checking" || key === "checking";

  return (
    <main className="mx-auto max-w-3xl px-4 py-12">
      <h1 className="text-3xl">สถานะระบบ</h1>
      <p className="mt-3 text-muted">ตรวจจากเบราว์เซอร์ของคุณตรงไปที่เครื่อง LCA ไม่มีเซิร์ฟเวอร์อื่นมาคั่น</p>

      <ul aria-live="polite" aria-busy={busy} className="mt-8 rounded-lg border border-line bg-surface-raised shadow-1">
        <Row title="เครื่อง LCA" line={healthLine(health, coreBase !== null)} />
        <Row title="คีย์ Web Chat ของบัญชีคุณ" line={keyLine(key)} />
      </ul>

      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm text-muted">
        <span>{at ? `ตรวจล่าสุด ${at.toLocaleTimeString("th-TH")}` : "กำลังตรวจ…"}</span>
        <Button variant="secondary" size="sm" onClick={refresh} disabled={busy}>
          ตรวจอีกครั้ง
        </Button>
      </div>

      <Card as="section" aria-labelledby="node-facts-h" className="mt-10">
        <h2 id="node-facts-h" className="text-xl">
          เครื่องนี้ทำงานอย่างไร
        </h2>
        <p className="mt-2 text-sm text-muted">ค่าที่เครื่องบังคับใช้กับทุกคำขอ ถ้าคำตอบช้าหรือสั้น มักมาจากข้อนี้</p>
        <dl className="mt-4 grid gap-3 sm:grid-cols-[10rem_minmax(0,1fr)]">
          {NODE_FACTS.map((f) => (
            <div key={f.term} className="contents">
              <dt className="font-semibold">{f.term}</dt>
              <dd className="text-muted">{f.detail}</dd>
            </div>
          ))}
        </dl>
      </Card>

      <p className="mt-10 text-sm text-muted">
        ใช้งานไม่ได้?{" "}
        <a href={href("docs")} className="text-accent underline underline-offset-2">
          ดูข้อจำกัดและข้อผิดพลาดในคู่มือ
        </a>{" "}
        หรือ{" "}
        <a href={href("access")} className="text-accent underline underline-offset-2">
          เข้าสู่ระบบด้วย Google
        </a>
      </p>
    </main>
  );
}
