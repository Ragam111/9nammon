import { useEffect, useState } from "react";
import { CREDIT_STATUS } from "../lib/console";
import { checkHealth, checkKey, type KeyCheck, type NodeHealth } from "../lib/coreApi";
import { chatSnippets } from "../lib/docs";
import { activeAccount } from "../lib/accounts";
import { maskKey } from "../lib/keyVault";
import { href, type Route } from "../lib/router";
import { healthLine, keyLine, type Tone } from "../lib/statusView";
import { CodeBlock } from "./CodeBlock";
import { QuotaBars } from "./QuotaBars";
import { Badge, Button, Segmented } from "../ui";
import { ConsoleUsage } from "./ConsoleUsage";
import { AccountKeys } from "./AccountKeys";
import { useSession } from "../layouts/SiteLayout";
import { Ecosystem } from "./Ecosystem";

const TONE: Record<Tone, string> = { ok: "text-ok", warn: "text-warn", bad: "text-bad", muted: "text-muted" };

/** #/platform and #/platform/keys: the developer console. Calls the core only through coreApi. */
export function Platform({ route, coreBase }: { route: Route; coreBase: string | null }) {
  const items: { route: Route; label: string }[] = [
    { route: "platform", label: "ภาพรวม" },
    { route: "platform/keys", label: "API Keys" },
    { route: "platform/usage", label: "การใช้งานและเครดิต" },
    { route: "platform/ecosystem", label: "LCA AI / Chat ecosystem" },
  ];
  return (
    <div className="mx-auto grid max-w-6xl grid-cols-[minmax(0,1fr)] gap-8 px-4 py-10 md:grid-cols-[12rem_minmax(0,1fr)]">
      <nav aria-label="Console" className="md:sticky md:top-20 md:self-start">
        <p className="px-2 text-xs font-semibold text-muted">Console</p>
        <ul className="mt-2 flex flex-wrap gap-1 text-sm md:grid">
          {items.map((i) => (
            <li key={i.route}>
              <a
                href={href(i.route)}
                aria-current={route === i.route ? "page" : undefined}
                className={`block rounded-md px-2 py-1.5 ${route === i.route ? "bg-surface font-medium text-fg" : "text-muted hover:text-fg"}`}
              >
                {i.label}
              </a>
            </li>
          ))}
          <li>
            <a href={href("docs")} className="block rounded-md px-2 py-1.5 text-muted hover:text-fg">
              คู่มือเชื่อมต่อ
            </a>
          </li>
        </ul>
      </nav>
      <main className="min-w-0">
        {route === "platform/keys" && <Keys coreBase={coreBase} />}
        {route === "platform/usage" && <ConsoleUsage coreBase={coreBase} />}
        {route === "platform" && <Overview coreBase={coreBase} />}
        {route === "platform/ecosystem" && <Ecosystem />}
      </main>
    </div>
  );
}

function Overview({ coreBase }: { coreBase: string | null }) {
  const [active] = useState(() => activeAccount()?.webKey ?? null); // read once per visit
  const [health, setHealth] = useState<NodeHealth | "checking">("checking");
  const [me, setMe] = useState<KeyCheck | "checking" | "none">(active ? "checking" : "none");
  const snippets = chatSnippets(coreBase, active ? maskKey(active) : undefined);
  const [lang, setLang] = useState(0);

  useEffect(() => {
    let live = true;
    checkHealth(coreBase).then((h) => live && setHealth(h));
    if (active) checkKey(coreBase, active).then((k) => live && setMe(k));
    return () => {
      live = false;
    };
  }, [coreBase, active]);

  const node = healthLine(health, coreBase !== null);
  const key = keyLine(me);
  const ident = typeof me === "object" && me.kind === "connected" ? me.me : null;

  return (
    <>
      <h1 className="text-3xl">ภาพรวม</h1>
      <p className="mt-2 text-muted">สถานะการเชื่อมต่อและวิธีเรียก API จากโปรแกรมของคุณ</p>

      <dl className="mt-8 grid gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-2 lg:grid-cols-5">
        {[
          ["เครื่อง LCA", node.label, node.tone],
          ["คีย์ที่ใช้อยู่", key.label, key.tone],
          ["ผู้ใช้ / แพ็กเกจ", ident ? `${ident.username ?? "-"} · ${ident.tier ?? "-"}` : "-", "muted"],
          ["โมเดลเริ่มต้น", ident?.defaultModel ?? "-", "muted"],
          ["เครดิต", CREDIT_STATUS.label, "muted"],
        ].map(([k, v, tone]) => (
          <div key={k} className="bg-surface-raised p-4">
            <dt className="text-xs text-muted">{k}</dt>
            <dd className={`mt-1 truncate font-medium ${tone === "muted" ? "text-fg" : TONE[tone as Tone]}`}>{v}</dd>
          </div>
        ))}
      </dl>
      {ident?.quota ? (
        <section className="mt-6 rounded-lg border border-line bg-surface-raised p-4" aria-label="โควตา">
          <h2 className="mb-3 font-sans text-sm font-semibold">โควตาของคีย์นี้</h2>
          <QuotaBars quota={ident.quota} />
        </section>
      ) : (
        <p className="mt-3 text-sm text-muted">โควตาจะแสดงที่นี่เมื่อเชื่อมต่อคีย์กับเครื่องที่รองรับ</p>
      )}
      <p className="mt-3 text-sm text-muted">
        โควตานับเป็น token: หน้าต่าง 5 ชั่วโมง (เริ่มนับที่คำขอแรก) และรายสัปดาห์ที่รีเซ็ตทุกวันพุธ 15:00 น.
        ทุกคำตอบ API มีค่า quota บอกยอดที่ใช้และเวลารีเซ็ต
      </p>

      <h2 className="mt-12 text-2xl">เริ่มเรียก API</h2>
      <p className="mt-2 text-sm text-muted">
        ส่ง {"{ messages, model, params }"} แล้วได้ {"{ reply, model, remaining, quota }"} กลับมา
        {active ? " ตัวอย่างใช้คีย์ที่ใช้อยู่แบบปิดบัง แทนด้วยคีย์เต็มตอนรันจริง" : " แทน lca_f_xxxxxxxx ด้วยคีย์ของคุณ"}
      </p>
      <div className="mt-4">
        <Segmented
          label="ภาษาตัวอย่าง"
          options={snippets.map((s, i) => ({ value: String(i), label: s.label }))}
          value={String(lang)}
          onChange={(v) => setLang(Number(v))}
        />
      </div>
      <CodeBlock code={snippets[lang].code} label={snippets[lang].label} />
      <p className="mt-6 text-sm">
        <a href={href("platform/keys")} className="text-accent underline underline-offset-2">
          จัดการ API Keys →
        </a>
      </p>
    </>
  );
}

/**
 * #/platform/keys: the signed-in Google account's keys (AccountKeys): create for Web Chat, Terminal
 * or Agent, and revoke. Keys are only made here after Google sign-in; the site has no box to paste one.
 */
function Keys({ coreBase }: { coreBase: string | null }) {
  const session = useSession();

  return (
    <>
      <h1 className="text-3xl">API Keys</h1>
      {session.account ? (
        <AccountKeys key={session.account.username} coreBase={coreBase} account={session.account} />
      ) : (
        <div className="mt-4 rounded-lg border border-line bg-surface-raised p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="max-w-xl text-sm">
              เข้าสู่ระบบด้วย Google เพื่อสร้างและเพิกถอนคีย์ของคุณเอง ได้หลายคีย์สำหรับ Web Chat, Terminal และ Agent
            </p>
            <Button
              onClick={() => session.startGoogle("console")}
              disabled={!session.googleReady}
              aria-describedby="create-key-note"
            >
              สร้างคีย์ใหม่
            </Button>
          </div>
          <p id="create-key-note" className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted">
            {session.googleReady ? (
              "กดแล้วจะไปเข้าสู่ระบบด้วย Google ก่อน แล้วกลับมาที่หน้านี้"
            ) : (
              <>
                <Badge tone="neutral">ยังไม่เปิด</Badge>
                เครื่อง LCA ยังไม่เปิดการเข้าสู่ระบบด้วย Google ตอนนี้คีย์ออกให้โดยผู้ดูแลระบบ
              </>
            )}
          </p>
        </div>
      )}
    </>
  );
}
