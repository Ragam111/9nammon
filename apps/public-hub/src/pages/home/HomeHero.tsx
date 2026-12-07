import { type FormEvent, type KeyboardEvent, useId, useState } from "react";
import { PixelBackdrop } from "../../components/PixelBackdrop";
import { useSession } from "../../layouts/SiteLayout";
import { NodeStatus } from "../../layouts/NodeStatus";
import { PROMPT_CHIPS, saveHandoff } from "../../lib/handoff";
import type { FxMode, FxStyle } from "../../lib/pixelScene";
import { href, navigate } from "../../lib/router";
import { Button, ButtonLink, Card } from "../../ui";

/**
 * Left: what LCA is and a prompt box (nothing is sent from here; the text waits in this tab
 * for the Workspace). Right: the connect box with live node status and sign-in.
 */
export function HomeHero({ scenery, sceneryStyle }: { scenery: FxMode; sceneryStyle: FxStyle }) {
  const id = useId();
  const [text, setText] = useState("");
  const session = useSession();

  function go(e?: FormEvent) {
    e?.preventDefault();
    saveHandoff(text);
    navigate("new");
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      go();
    }
  }

  return (
    <section aria-labelledby="hero-title" className="relative isolate overflow-hidden border-b border-line">
      <PixelBackdrop mode={scenery} style={sceneryStyle} />
      <div className="mx-auto grid max-w-6xl items-start gap-10 px-4 py-14 sm:py-20 lg:grid-cols-[1.35fr_1fr]">
        <div>
          <p className="text-sm font-semibold text-accent">Local Code Assistant</p>
          <h1 id="hero-title" className="mt-3 text-[clamp(2rem,5.5vw,3.25rem)] leading-tight">
            AI ช่วยเขียนโค้ด ที่รันบนเครื่องของคุณเอง
          </h1>
          <p className="mt-4 max-w-xl text-lg text-muted">
            โมเดลทำงานบนฮาร์ดแวร์ของคุณ โค้ดไม่ถูกส่งไปไหน และเปิดใช้จากเบราว์เซอร์ได้ทุกที่ด้วย Access Key
          </p>

          <form onSubmit={go} className="mt-8">
            <label htmlFor={id} className="text-sm font-semibold">
              ลองถามเรื่องโค้ด
            </label>
            <div className="mt-2 rounded-lg border border-line bg-surface-raised p-3 shadow-1 focus-within:border-accent">
              <textarea
                id={id}
                rows={3}
                value={text}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={onKeyDown}
                placeholder="พิมพ์คำถาม หรือวางโค้ดที่อยากให้ช่วย…"
                className="block w-full resize-none bg-transparent px-1 py-1 outline-none placeholder:text-muted"
                maxLength={4000}
              />
              <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
                <span className="text-xs text-muted">ข้อความจะไปรอใน Workspace คุณกดส่งเองที่นั่น</span>
                <Button type="submit" size="sm">
                  เปิดใน Workspace →
                </Button>
              </div>
            </div>
          </form>
          <ul className="mt-3 flex flex-wrap gap-2" aria-label="ตัวอย่างคำสั่ง">
            {PROMPT_CHIPS.map((c) => (
              <li key={c.label}>
                <button
                  type="button"
                  onClick={() => {
                    setText(c.text);
                    document.getElementById(id)?.focus();
                  }}
                  className="min-h-9 rounded-pill border border-line bg-bg px-3 text-sm text-muted hover:border-accent hover:text-fg"
                >
                  {c.label}
                </button>
              </li>
            ))}
          </ul>
        </div>

        <Card as="section" aria-labelledby="connect-title" className="lg:mt-8">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id="connect-title" className="text-xl">
              เชื่อมต่อเครื่องของคุณ
            </h2>
            <NodeStatus health={session.health} configured={session.configured} />
          </div>
          <ul className="mt-4 grid gap-2 text-sm text-muted">
            <li>✓ โมเดล qwen2.5-coder 1.5b และ 0.5b</li>
            <li>✓ คีย์อยู่ในเบราว์เซอร์นี้เท่านั้น</li>
            <li>✓ ใช้คีย์เดียวกันกับ API จาก Terminal ได้</li>
          </ul>
          <div className="mt-6 grid gap-2">
            {session.signedIn ? (
              <ButtonLink href={href("new")}>เปิด Workspace</ButtonLink>
            ) : (
              <Button onClick={session.openSignIn}>เข้าสู่ระบบด้วย Access Key</Button>
            )}
            <ButtonLink href={href("download")} variant="secondary">
              ดาวน์โหลด LCA
            </ButtonLink>
          </div>
          <p className="mt-4 text-center text-sm text-muted">
            ยังไม่มีคีย์?{" "}
            <a href="#get-access" className="text-accent underline underline-offset-2">
              ขอ Access Key
            </a>
          </p>
        </Card>
      </div>
    </section>
  );
}
