import { useEffect, useState } from "react";
import { CREDIT_STATUS, KEY_ENV, terminalSnippets } from "../lib/console";
import { checkKey, type KeyCheck } from "../lib/coreApi";
import { activeAccount } from "../lib/accounts";
import { maskKey } from "../lib/keyVault";
import { href } from "../lib/router";
import { Badge, ButtonLink, Card, Segmented } from "../ui";
import { useSession } from "../layouts/SiteLayout";
import { AccountCredit } from "./AccountCredit";
import { CodeBlock } from "./CodeBlock";
import { QuotaBars } from "./QuotaBars";

/** #/platform/usage: quota of the key in use, credit status and Terminal use. coreApi only. */
export function ConsoleUsage({ coreBase }: { coreBase: string | null }) {
  const { account } = useSession();
  const [active] = useState(() => activeAccount()?.webKey ?? null);
  const [me, setMe] = useState<KeyCheck | "checking" | "none">(active ? "checking" : "none");
  const snippets = terminalSnippets(coreBase);
  const [lang, setLang] = useState<(typeof snippets)[number]["lang"]>("setup");
  const shown = snippets.find((s) => s.lang === lang) ?? snippets[0];

  useEffect(() => {
    let live = true;
    if (active) checkKey(coreBase, active).then((k) => live && setMe(k));
    return () => {
      live = false;
    };
  }, [coreBase, active]);

  const ident = typeof me === "object" && me.kind === "connected" ? me.me : null;

  return (
    <>
      <h1 className="text-3xl">การใช้งานและเครดิต</h1>
      <p className="mt-2 text-muted">โควตาของคีย์ที่ใช้อยู่ ยอดเครดิต และวิธีใช้คีย์จาก Terminal</p>

      <div className={`mt-8 grid gap-4 ${account ? "" : "lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]"}`}>
        <Card as="section" aria-labelledby="usage-quota-h">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id="usage-quota-h" className="text-lg">
              โควตาของคีย์ที่ใช้อยู่
            </h2>
            {active && <span className="font-mono text-xs text-muted">{maskKey(active)}</span>}
          </div>
          <div className="mt-4" aria-live="polite">
            {me === "none" && (
              <p className="text-sm text-muted">
                ยังไม่ได้เลือกคีย์ในเบราว์เซอร์นี้{" "}
                <a href={href("platform/keys")} className="text-accent underline underline-offset-2">
                  เลือกคีย์ใน API Keys
                </a>
              </p>
            )}
            {me === "checking" && <p className="text-sm text-muted">กำลังถามเครื่อง LCA…</p>}
            {ident?.quota && <QuotaBars quota={ident.quota} />}
            {ident && !ident.quota && <p className="text-sm text-muted">เครื่องนี้ยังไม่ส่งข้อมูลโควตา</p>}
            {typeof me === "object" && me.kind !== "connected" && (
              <p className="text-sm text-bad">ตรวจคีย์ไม่ผ่าน ดูรายละเอียดที่หน้า API Keys</p>
            )}
          </div>
        </Card>

        {!account && (
          <Card as="section" aria-labelledby="usage-credit-h">
            <div className="flex items-center justify-between gap-2">
              <h2 id="usage-credit-h" className="text-lg">
                ยอดเครดิต
              </h2>
              <Badge tone="neutral">{CREDIT_STATUS.label}</Badge>
            </div>
            <p className="mt-3 text-sm text-muted">{CREDIT_STATUS.detail}</p>
          </Card>
        )}
      </div>

      {account ? (
        <AccountCredit key={account.username} coreBase={coreBase} account={account} />
      ) : (
        <Card as="section" aria-labelledby="usage-history-h" className="mt-4">
          <h2 id="usage-history-h" className="text-lg">
            ประวัติการใช้จ่าย
          </h2>
          <p className="mt-3 text-sm text-muted">
            เข้าสู่ระบบด้วย Google เพื่อดูยอดเครดิต รายการหักเครดิต และประวัติการใช้ของแต่ละคีย์ (วันเวลา, โมเดล, token,
            ยอดที่หัก)
          </p>
        </Card>
      )}

      <h2 className="mt-12 text-2xl">ใช้จาก Terminal หรือแอปของคุณ</h2>
      <p className="mt-2 text-sm text-muted">
        เก็บคีย์ในตัวแปร {KEY_ENV} แทนการพิมพ์ลงในคำสั่ง แล้วเรียกเครื่อง LCA ได้จากทุกโปรแกรมที่ส่ง HTTP ได้
      </p>
      <div className="mt-4">
        <Segmented
          label="ตัวอย่างคำสั่ง"
          options={snippets.map((s) => ({ value: s.lang, label: s.label }))}
          value={lang}
          onChange={setLang}
        />
      </div>
      <CodeBlock code={shown.code} label="bash" />
      <p className="mt-6">
        <ButtonLink variant="secondary" size="sm" href={href("docs")}>
          อ่านคู่มือ API
        </ButtonLink>
      </p>
    </>
  );
}
