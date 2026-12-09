import { useEffect, useState } from "react";
import { accountConfig, checkHealth, googleStartUrl, type NodeHealth, type SignInReturn } from "../lib/coreApi";
import { href } from "../lib/router";
import { healthLine } from "../lib/statusView";
import { BrandMark, Button, Card } from "../ui";
import { PleaseWait } from "./PleaseWait";

interface Props {
  coreBase: string | null;
  /** Where #/signin sends the browser after Google. */
  back: SignInReturn;
  notice?: string;
}

const DOT = { ok: "bg-ok", warn: "bg-warn", bad: "bg-bad", muted: "bg-line" } as const;

/**
 * The only way in on this site: Google. Shown by the Workspace when nobody is signed in and on
 * #/access. After Google, #/signin makes this browser a Web Chat key for the account
 * (accounts.finishSignIn); API keys for Terminal and Agent are made in the Console.
 */
export function GoogleSignInPanel({ coreBase, back, notice }: Props) {
  const [health, setHealth] = useState<NodeHealth | "checking">("checking");
  const [googleReady, setGoogleReady] = useState(false);
  const [leaving, setLeaving] = useState(false);

  // Public status only (nothing secret is sent).
  useEffect(() => {
    let live = true;
    checkHealth(coreBase).then((h) => live && setHealth(h));
    accountConfig(coreBase).then((c) => live && setGoogleReady(c.kind === "ok" && c.value.google));
    return () => {
      live = false;
    };
  }, [coreBase]);

  function start() {
    const url = googleStartUrl(coreBase, back);
    if (!url) return;
    setLeaving(true);
    globalThis.location.assign(url);
  }

  const status = healthLine(health, coreBase !== null);

  return (
    <main className="grid place-items-center px-4 py-12 sm:py-20">
      <div className="w-full max-w-sm">
        <div className="text-center">
          <span className="inline-flex scale-125">
            <BrandMark />
          </span>
          <h1 className="mt-5 text-2xl">เข้าสู่ระบบ LCA</h1>
          <p className="mt-2 text-sm text-muted">เข้าสู่ระบบด้วยบัญชี Google แล้วใช้ Workspace ได้เลย ไม่ต้องใส่คีย์</p>
        </div>

        <Card className="mt-8 grid gap-4 p-6">
          <p className="flex items-center gap-2 text-sm" aria-live="polite">
            <span aria-hidden="true" className={`inline-block size-2 rounded-full ${DOT[status.tone]}`} />
            <span className="text-muted">เครื่อง LCA: {status.label}</span>
          </p>
          {notice && (
            <p className="rounded-md bg-warn-bg p-3 text-sm text-warn" role="status">
              {notice}
            </p>
          )}
          <Button onClick={start} disabled={!googleReady} aria-describedby="google-signin-note" className="w-full">
            เข้าสู่ระบบด้วย Google
          </Button>
          <p id="google-signin-note" className="text-sm text-muted">
            {googleReady
              ? "บัญชีเดียวใช้ได้ทั้ง Workspace และ Console สร้าง API Key สำหรับ Terminal และ Agent ได้ใน Console"
              : "เครื่อง LCA ยังไม่เปิดการเข้าสู่ระบบด้วย Google ลองใหม่ภายหลัง"}
          </p>
        </Card>

        <p className="mt-6 text-center text-sm text-muted">
          <a href={href("packages")} className="text-accent underline underline-offset-2">
            ดูแพ็กเกจ
          </a>{" "}
          ·{" "}
          <a href={href("docs")} className="text-accent underline underline-offset-2">
            คู่มือ
          </a>
        </p>
      </div>
      {leaving && <PleaseWait />}
    </main>
  );
}
