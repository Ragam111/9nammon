import { type FormEvent, type KeyboardEvent, useId, useState } from "react";
import { PROMPT_CHIPS, saveHandoff } from "../lib/handoff";
import type { FxMode, FxStyle } from "../lib/pixelScene";
import { href, navigate } from "../lib/router";
import { PixelBackdrop } from "./PixelBackdrop";

interface Props {
  scenery: FxMode;
  sceneryStyle: FxStyle;
}

/**
 * The home page opener: a prompt box like a chat composer. Nothing is sent from here; the
 * text waits in this tab for the workspace, where the person presses Send.
 */
export function Hero({ scenery, sceneryStyle }: Props) {
  const id = useId();
  const [text, setText] = useState("");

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
    <section className="relative isolate overflow-hidden border-b border-line">
      <PixelBackdrop mode={scenery} style={sceneryStyle} />
      <div className="mx-auto max-w-3xl px-4 pt-16 pb-14 text-center sm:pt-24">
        <p className="text-sm text-muted">ผู้ช่วยเขียนโค้ดที่รันบนเครื่องของคุณเอง</p>
        <h1 className="mt-3 text-[clamp(2rem,6vw,var(--text-3xl))] leading-tight">อยากให้ช่วยเรื่องโค้ดอะไร?</h1>

        <form onSubmit={go} className="mt-8 text-left">
          <label htmlFor={id} className="sr-only">
            พิมพ์คำถามหรือวางโค้ด
          </label>
          <div className="rounded-lg border border-line bg-surface-raised p-3 shadow-1 focus-within:border-accent">
            <textarea
              id={id}
              rows={3}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder="พิมพ์คำถาม หรือวางโค้ดที่อยากให้ช่วย…"
              className="block w-full resize-none bg-transparent px-1 py-1 text-base outline-none"
              maxLength={4000}
            />
            <div className="mt-2 flex items-center justify-between gap-3">
              <span className="text-xs text-muted">ข้อความจะไปรอใน Workspace คุณกดส่งเองที่นั่น</span>
              <button
                type="submit"
                className="rounded-pill bg-accent px-4 py-1.5 text-sm font-medium whitespace-nowrap text-accent-fg hover:opacity-90"
              >
                เปิดใน Workspace →
              </button>
            </div>
          </div>
        </form>

        <ul className="mt-4 flex flex-wrap justify-center gap-2" aria-label="ตัวอย่างคำสั่ง">
          {PROMPT_CHIPS.map((c) => (
            <li key={c.label}>
              <button
                type="button"
                onClick={() => {
                  setText(c.text);
                  document.getElementById(id)?.focus();
                }}
                className="rounded-pill border border-line bg-bg px-3 py-1 text-sm text-muted hover:border-accent hover:text-fg"
              >
                {c.label}
              </button>
            </li>
          ))}
        </ul>

        <p className="mt-8 text-sm text-muted">
          ยังไม่มี LCA บนเครื่อง?{" "}
          <a href={href("download")} className="text-accent underline underline-offset-2">
            ดาวน์โหลด
          </a>{" "}
          หรือ{" "}
          <a href="#get-access" className="text-accent underline underline-offset-2">
            ขอ Access Key
          </a>
        </p>
      </div>
    </section>
  );
}
