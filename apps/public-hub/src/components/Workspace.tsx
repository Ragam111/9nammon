import { type FormEvent, type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { type ChatMessage, checkKey, type Identity, sendChat } from "../lib/coreApi";
import type { Quota } from "../lib/quota";
import { append, type Conversation, loadHistory, newConversation, saveHistory, upsert } from "../lib/history";
import { clearHandoff, PROMPT_CHIPS, peekHandoff } from "../lib/handoff";
import { clearKey, loadKey, saveKey } from "../lib/keyStore";
import { parseBlocks, splitInline } from "../lib/markdown";
import { href } from "../lib/router";
import { chatErrorText } from "../lib/statusView";
import { AccessPanel } from "./AccessPanel";
import { CodeBlock } from "./CodeBlock";
import { BrandMark } from "./SiteHeader";
import { QuotaBars } from "./QuotaBars";

type Status =
  | { kind: "checking" }
  | { kind: "connected"; me: Identity }
  | { kind: "offline" }
  | { kind: "error"; message: string };

interface Props {
  coreBase: string | null;
  coreAppUrl: string;
}

const STATUS_STYLE = {
  checking: "bg-surface-2 text-muted",
  connected: "bg-ok-bg text-ok",
  offline: "bg-bad-bg text-bad",
  error: "bg-warn-bg text-warn",
} as const;

function statusLabel(s: Status): string {
  if (s.kind === "checking") return "กำลังตรวจ…";
  if (s.kind === "connected") return s.me.tier ? `เชื่อมต่อแล้ว · ${s.me.tier}` : "เชื่อมต่อแล้ว";
  if (s.kind === "offline") return "เครื่องออฟไลน์";
  return "มีปัญหา";
}

function Inline({ text }: { text: string }) {
  return (
    <>
      {splitInline(text).map((run, i) =>
        i % 2 === 1 ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: runs of one immutable string
          <code key={i} className="rounded-sm bg-surface px-1 py-0.5 font-mono text-[0.9em]">
            {run}
          </code>
        ) : (
          run
        ),
      )}
    </>
  );
}

function MessageBody({ text }: { text: string }) {
  // Text only, never HTML: fences become code blocks with a Copy button.
  return (
    <>
      {parseBlocks(text).map((b, i) =>
        b.kind === "code" ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: blocks of one immutable string
          <CodeBlock key={i} code={b.code} label={b.lang || "code"} />
        ) : (
          // biome-ignore lint/suspicious/noArrayIndexKey: blocks of one immutable string
          <p key={i} className="my-2 whitespace-pre-wrap">
            <Inline text={b.text} />
          </p>
        ),
      )}
    </>
  );
}

export function Workspace({ coreBase, coreAppUrl }: Props) {
  const inputId = useId();
  const [key, setKey] = useState<string | null>(() => loadKey()?.key ?? null);
  const [status, setStatus] = useState<Status>({ kind: "checking" });
  const [notice, setNotice] = useState("");
  const [history, setHistory] = useState<Conversation[]>(() => loadHistory());
  const [current, setCurrent] = useState<Conversation>(() => newConversation());
  const [draft, setDraft] = useState(peekHandoff); // text from the home page box, cleared below
  const [sending, setSending] = useState(false);
  const [chatError, setChatError] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [recheck, setRecheck] = useState(0);
  const [model, setModel] = useState<string | null>(null); // null = the node's default
  const [remaining, setRemaining] = useState<number | null>(null);
  const [quota, setQuota] = useState<Quota | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  // Re-check a stored key once per visit. Never redirects: a bad key shows the panel in place.
  // biome-ignore lint/correctness/useExhaustiveDependencies: recheck is a deliberate re-run trigger
  useEffect(() => {
    if (!key) return;
    let live = true;
    setStatus({ kind: "checking" });
    checkKey(coreBase, key).then((r) => {
      if (!live) return;
      if (r.kind === "connected") {
        setStatus({ kind: "connected", me: r.me });
        setQuota(r.me.quota);
      } else if (r.kind === "invalid") {
        clearKey();
        setKey(null);
        setNotice("คีย์ที่บันทึกไว้ใช้ไม่ได้แล้ว วางคีย์ที่ใช้ได้อีกครั้ง");
      } else if (r.kind === "offline") setStatus({ kind: "offline" });
      else if (r.kind === "unconfigured") setStatus({ kind: "error", message: "เว็บนี้ยังไม่ได้เชื่อมกับเครื่อง LCA" });
      else setStatus({ kind: "error", message: `เครื่องตอบกลับรหัส ${r.status}` });
    });
    return () => {
      live = false;
    };
  }, [key, coreBase, recheck]);

  useEffect(() => clearHandoff(), []); // a reload must not prefill it again
  useEffect(() => {
    saveHistory(history);
  }, [history]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: scroll when a message or the spinner appears
  useEffect(() => {
    // braces matter: newer browsers return a Promise from scrollIntoView, and React would
    // call whatever an effect returns as its cleanup.
    endRef.current?.scrollIntoView({ block: "end" });
  }, [current.messages.length, sending]);

  const sorted = useMemo(() => [...history].sort((a, b) => b.updated - a.updated), [history]);
  const empty = current.messages.length === 0;

  if (!key) {
    return (
      <AccessPanel
        coreBase={coreBase}
        notice={notice}
        onConnected={(k, remember, me) => {
          saveKey(k, remember);
          setNotice("");
          setStatus({ kind: "connected", me });
          setQuota(me.quota);
          setKey(k);
        }}
      />
    );
  }

  function disconnect() {
    clearKey();
    setKey(null);
    setNotice("");
  }

  function startNew() {
    setCurrent(newConversation());
    setChatError("");
    setSidebarOpen(false);
  }

  function open(conv: Conversation) {
    setCurrent(conv);
    setChatError("");
    setSidebarOpen(false);
  }

  function remove(id: string) {
    setHistory((h) => h.filter((c) => c.id !== id));
    if (current.id === id) startNew();
  }

  async function send(e?: FormEvent) {
    e?.preventDefault();
    const text = draft.trim();
    if (!text || sending || !key) return;
    const withUser = append(current, { role: "user", content: text });
    setCurrent(withUser);
    setHistory((h) => upsert(h, withUser));
    setDraft("");
    setChatError("");
    setSending(true);
    const result = await sendChat(coreBase, key, withUser.messages as ChatMessage[], undefined, undefined, model);
    setSending(false);
    if (result.kind === "ok") {
      setRemaining(result.remaining);
      if (result.quota) setQuota(result.quota);
      const done = append(withUser, { role: "assistant", content: result.reply || "(ไม่มีคำตอบ)" });
      setCurrent(done);
      setHistory((h) => upsert(h, done));
      if (status.kind !== "connected") setRecheck((n) => n + 1); // the node is back: refresh the badge
      return;
    }
    if (result.kind === "invalid") {
      clearKey();
      setKey(null);
      setNotice("เครื่องไม่รับคีย์นี้แล้ว วางคีย์ที่ใช้ได้อีกครั้ง");
      return;
    }
    if (result.kind === "offline") setStatus({ kind: "offline" });
    if (result.kind === "modelNotAllowed") setModel(null);
    if (result.kind === "quota" && result.quota) setQuota(result.quota);
    setChatError(chatErrorText(result) ?? "");
    setDraft(text);
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void send();
    }
  }

  const name = status.kind === "connected" ? status.me.username : null;

  const composer = (
    <form onSubmit={send} className="w-full">
      <label htmlFor={inputId} className="sr-only">
        ข้อความ
      </label>
      <div className="rounded-lg border border-line bg-surface-raised p-3 shadow-1 focus-within:border-accent">
        <textarea
          id={inputId}
          rows={empty ? 3 : 2}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="ถาม LCA… (Enter ส่ง, Shift+Enter ขึ้นบรรทัดใหม่)"
          className="block max-h-64 w-full resize-none bg-transparent px-1 py-1 text-base outline-none"
          maxLength={16000}
        />
        <div className="mt-2 flex items-center justify-between gap-2">
          {status.kind === "connected" && status.me.models.length > 1 ? (
            <label className="flex min-w-0 items-center gap-1 text-xs text-muted">
              <span className="sr-only">โมเดล</span>
              <select
                value={model ?? ""}
                onChange={(e) => setModel(e.target.value || null)}
                className="max-w-44 truncate rounded-pill border border-line bg-bg px-2 py-1 text-fg"
              >
                {status.me.models.map((m, i) => (
                  <option key={m} value={i === 0 ? "" : m}>
                    {i === 0 ? `auto (${m})` : m}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <span className="text-xs text-muted">โมเดล: auto</span>
          )}
          <button
            type="submit"
            disabled={sending || !draft.trim()}
            aria-label="ส่ง"
            className="grid size-9 shrink-0 place-items-center rounded-pill bg-accent text-lg font-medium text-accent-fg hover:opacity-90 disabled:opacity-40"
          >
            ↑
          </button>
        </div>
      </div>
    </form>
  );

  return (
    <div className="flex h-dvh overflow-hidden bg-bg font-sans text-fg">
      <aside
        className={`${sidebarOpen ? "flex" : "hidden"} fixed inset-y-0 left-0 z-20 w-72 flex-col border-r border-line bg-surface md:static md:flex`}
        aria-label="แถบข้าง Workspace"
      >
        <div className="flex items-center justify-between px-4 py-3">
          <a href={href("home")} className="flex items-center gap-2 font-semibold">
            <BrandMark />
            LCA
          </a>
          <button type="button" className="text-sm text-muted md:hidden" onClick={() => setSidebarOpen(false)}>
            ปิด
          </button>
        </div>
        <div className="px-3">
          <button
            type="button"
            onClick={startNew}
            className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left font-medium hover:bg-bg"
          >
            <span aria-hidden="true" className="grid size-6 place-items-center rounded-pill bg-accent text-accent-fg">
              +
            </span>
            แชตใหม่
          </button>
        </div>
        <nav className="mt-4 flex-1 overflow-y-auto px-3" aria-label="ประวัติแชต">
          <h2 className="px-2 font-sans text-xs font-medium text-muted">ล่าสุด</h2>
          {sorted.length === 0 ? (
            <p className="px-2 py-2 text-sm text-muted">แชตของคุณจะอยู่ตรงนี้ และเก็บไว้ในเบราว์เซอร์นี้เท่านั้น</p>
          ) : (
            <ul className="mt-1 grid gap-0.5">
              {sorted.map((c) => (
                <li key={c.id} className="group flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => open(c)}
                    aria-current={c.id === current.id ? "true" : undefined}
                    className={`min-w-0 flex-1 truncate rounded-md px-2 py-1.5 text-left text-sm ${c.id === current.id ? "bg-bg font-medium" : "hover:bg-bg"}`}
                  >
                    {c.title}
                  </button>
                  <button
                    type="button"
                    onClick={() => remove(c.id)}
                    className="rounded-sm px-1.5 text-xs text-muted opacity-60 group-hover:opacity-100 hover:text-fg"
                    aria-label={`ลบ ${c.title}`}
                  >
                    ✕
                  </button>
                </li>
              ))}
            </ul>
          )}
        </nav>
        <div className="grid gap-1 border-t border-line px-3 py-3 text-sm">
          {quota ? (
            <div className="px-2 pb-2">
              <QuotaBars quota={quota} compact />
            </div>
          ) : (
            remaining !== null &&
            remaining >= 0 && <p className="px-2 pb-1 text-xs text-muted">เหลือวันนี้ {remaining} คำขอ</p>
          )}
          {coreAppUrl && (
            <a href={coreAppUrl} rel="noopener" className="rounded-md px-2 py-1.5 hover:bg-bg">
              แอปเต็ม (โปรเจกต์และไฟล์)
            </a>
          )}
          <a href={href("platform")} className="rounded-md px-2 py-1.5 hover:bg-bg">
            Console / API Keys
          </a>
          <button type="button" onClick={disconnect} className="rounded-md px-2 py-1.5 text-left hover:bg-bg">
            ยกเลิกการเชื่อมต่อเบราว์เซอร์นี้
          </button>
        </div>
      </aside>

      <section className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between gap-3 px-4 py-2">
          <button
            type="button"
            className="rounded-md border border-line px-2 py-1 text-sm md:hidden"
            onClick={() => setSidebarOpen(true)}
          >
            เมนู
          </button>
          <h1 className="min-w-0 truncate font-sans text-sm font-medium">{empty ? "" : current.title}</h1>
          <output
            className={`shrink-0 rounded-pill px-2.5 py-0.5 text-xs font-medium ${STATUS_STYLE[status.kind]}`}
            aria-live="polite"
            title={status.kind === "error" ? status.message : undefined}
          >
            {statusLabel(status)}
          </output>
        </header>

        {empty ? (
          <div className="flex flex-1 flex-col items-center justify-center overflow-y-auto px-4 pb-16">
            <div className="w-full max-w-content">
              <h2 className="text-center text-[clamp(1.75rem,5vw,var(--text-3xl))]">
                {name ? `สวัสดี ${name}` : "วันนี้ให้ช่วยเรื่องโค้ดอะไร?"}
              </h2>
              <p className="mt-2 text-center text-sm text-muted">คำถามของคุณรันบนเครื่อง LCA ของคุณเอง เว็บนี้ไม่เก็บอะไรไว้</p>
              <div className="mt-8">{composer}</div>
              <ul className="mt-4 flex flex-wrap justify-center gap-2" aria-label="ตัวอย่างคำสั่ง">
                {PROMPT_CHIPS.map((c) => (
                  <li key={c.label}>
                    <button
                      type="button"
                      onClick={() => {
                        setDraft(c.text);
                        document.getElementById(inputId)?.focus();
                      }}
                      className="rounded-pill border border-line bg-bg px-3 py-1 text-sm text-muted hover:border-accent hover:text-fg"
                    >
                      {c.label}
                    </button>
                  </li>
                ))}
              </ul>
              {chatError && <SoftError text={chatError} />}
            </div>
          </div>
        ) : (
          <>
            <div className="flex-1 overflow-y-auto">
              <div className="mx-auto grid max-w-content gap-5 px-4 py-6">
                {current.messages.map((m, i) => (
                  <article
                    // biome-ignore lint/suspicious/noArrayIndexKey: messages are append-only
                    key={i}
                    className={
                      m.role === "user"
                        ? "ml-auto max-w-[85%] rounded-lg bg-surface px-4 py-2"
                        : "flex max-w-full gap-3 leading-relaxed"
                    }
                    aria-label={m.role === "user" ? "คุณ" : "LCA"}
                  >
                    {m.role === "assistant" && (
                      <span className="mt-2.5 shrink-0">
                        <BrandMark />
                      </span>
                    )}
                    <div className="min-w-0 flex-1">
                      <MessageBody text={m.content} />
                    </div>
                  </article>
                ))}
                {sending && (
                  <p className="flex items-center gap-2 text-sm text-muted" role="status">
                    <span aria-hidden="true" className="size-2 animate-pulse rounded-full bg-brand" />
                    LCA กำลังคิด… (เครื่องรันบน CPU อาจใช้เวลาสักครู่)
                  </p>
                )}
                {chatError && <SoftError text={chatError} />}
                <div ref={endRef} />
              </div>
            </div>
            <div className="px-4 pb-4">
              <div className="mx-auto max-w-content">{composer}</div>
            </div>
          </>
        )}
      </section>
    </div>
  );
}

function SoftError({ text }: { text: string }) {
  return (
    <p className="mt-4 rounded-md border border-line bg-warn-bg px-4 py-3 text-sm text-warn" role="alert">
      {text}
    </p>
  );
}
