import { type FormEvent, type KeyboardEvent, useId, useState } from "react";
import { PixelBackdrop } from "../../components/PixelBackdrop";
import { useSession } from "../../layouts/SiteLayout";
import { MyTokens } from "../../components/MyTokens";
import { NodeStatus } from "../../layouts/NodeStatus";
import { PROMPT_CHIPS, saveHandoff } from "../../lib/handoff";
import type { FxMode, FxStyle } from "../../lib/pixelScene";
import { href, navigate } from "../../lib/router";
import { Button, ButtonLink } from "../../ui";

/**
 * A centered overview: what LCA is, then one main way in — "เข้าสู่ระบบด้วย Google" (F5b) —
 * with an Access Key as the second. Below, a prompt box (nothing is sent from here; the text
 * waits in this tab for the Workspace).
 */
export function HomeHero({
  scenery,
  sceneryStyle,
  coreBase,
}: {
  scenery: FxMode;
  sceneryStyle: FxStyle;
  coreBase: string | null;
}) {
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
      <div className="mx-auto flex max-w-3xl flex-col items-center px-4 py-16 text-center sm:py-24">
        <p className="text-sm font-semibold text-accent">Local Code Assistant</p>
        <h1 id="hero-title" className="mt-3 text-[clamp(2rem,5.5vw,3.25rem)] leading-tight">
          AI ช่วยเขียนโค้ด ที่รันบนเครื่องของคุณเอง
        </h1>
        <p className="mt-4 max-w-xl text-lg text-muted">
          โมเดลทำงานบนฮาร์ดแวร์ของคุณ โค้ดไม่ถูกส่งไปไหน เข้าสู่ระบบด้วย Google แล้วใช้ได้ทั้ง Workspace, Terminal และ Agent
        </p>

        <div className="mt-8 grid w-full max-w-sm gap-2">
          {session.account ? (
            <>
              <ButtonLink href={href("new")}>
                เปิด Workspace
              </ButtonLink>
              <ButtonLink href={href("packages")} variant="secondary">
                แพ็กเกจและ token
              </ButtonLink>
            </>
          ) : (
            <>
              <Button
               
                onClick={() => session.startGoogle("packages")}
                disabled={!session.googleReady}
                aria-describedby={session.googleReady ? undefined : "google-off"}
              >
                เข้าสู่ระบบด้วย Google
              </Button>
              {session.signedIn ? (
                <ButtonLink href={href("new")} variant="secondary">
                  เปิด Workspace
                </ButtonLink>
              ) : (
                <Button variant="secondary" onClick={session.openSignIn}>
                  ใช้ Access Key
                </Button>
              )}
              {!session.googleReady && (
                <p id="google-off" className="text-sm text-muted">
                  เครื่อง LCA ยังไม่เปิดการเข้าสู่ระบบด้วย Google ใช้ Access Key ไปก่อนได้
                </p>
              )}
            </>
          )}
        </div>
        {session.signedIn && (
          <div className="mt-6 w-full max-w-xl">
            <MyTokens coreBase={coreBase} compact />
          </div>
        )}
        <div className="mt-4 flex flex-wrap items-center justify-center gap-3 text-sm text-muted">
          <NodeStatus health={session.health} configured={session.configured} />
          <span aria-hidden="true">·</span>
          <span>qwen2.5-coder 1.5b และ 0.5b</span>
        </div>

        <form onSubmit={go} className="mt-12 w-full text-left">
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
        <ul className="mt-3 flex flex-wrap justify-center gap-2" aria-label="ตัวอย่างคำสั่ง">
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
        <p className="mt-6 text-sm text-muted">
          <a href={href("download")} className="text-accent underline underline-offset-2">
            ดาวน์โหลด LCA
          </a>
          <span aria-hidden="true"> · </span>
          <a href="#get-access" className="text-accent underline underline-offset-2">
            ขอ Access Key
          </a>
        </p>
      </div>
    </section>
  );
}
