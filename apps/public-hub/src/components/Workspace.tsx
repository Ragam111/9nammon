import { type FormEvent, type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { type ChatMessage, checkKey, type Identity, sendChat } from "../lib/coreApi";
import { append, type Conversation, loadHistory, newConversation, saveHistory, upsert } from "../lib/history";
import { clearHandoff, peekHandoff } from "../lib/handoff";
import { clearKey, loadKey, saveKey } from "../lib/keyStore";
import { href } from "../lib/router";
import { AccessPanel } from "./AccessPanel";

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
  if (s.kind === "checking") return "Checking…";
  if (s.kind === "connected") return s.me.tier ? `Connected · ${s.me.tier}` : "Connected";
  if (s.kind === "offline") return "Gateway offline";
  return "Problem";
}

function MessageBody({ text }: { text: string }) {
  // ``` fences become code blocks; everything is rendered as text, never as HTML.
  const parts = text.split(/```/);
  return (
    <>
      {parts.map((part, i) =>
        i % 2 === 1 ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: parts of one immutable string
          <pre key={i} className="my-2 overflow-x-auto rounded-sm bg-surface-2 p-3 font-mono text-sm">
            <code>{part.replace(/^[\w+-]*\n/, "")}</code>
          </pre>
        ) : (
          part && (
            // biome-ignore lint/suspicious/noArrayIndexKey: parts of one immutable string
            <p key={i} className="whitespace-pre-wrap">
              {part.trim()}
            </p>
          )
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
  const endRef = useRef<HTMLDivElement>(null);

  // Re-check a stored key once per visit. Never redirects: a bad key shows the panel in place.
  // biome-ignore lint/correctness/useExhaustiveDependencies: recheck is a deliberate re-run trigger
  useEffect(() => {
    if (!key) return;
    let live = true;
    setStatus({ kind: "checking" });
    checkKey(coreBase, key).then((r) => {
      if (!live) return;
      if (r.kind === "connected") setStatus({ kind: "connected", me: r.me });
      else if (r.kind === "invalid") {
        clearKey();
        setKey(null);
        setNotice("Your saved key is no longer accepted. Paste a current one.");
      } else if (r.kind === "offline") setStatus({ kind: "offline" });
      else if (r.kind === "unconfigured") setStatus({ kind: "error", message: "This site isn't connected to a node." });
      else setStatus({ kind: "error", message: `The node answered ${r.status}.` });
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

  if (!key) {
    return (
      <AccessPanel
        coreBase={coreBase}
        notice={notice}
        onConnected={(k, remember, me) => {
          saveKey(k, remember);
          setNotice("");
          setStatus({ kind: "connected", me });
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
      const done = append(withUser, { role: "assistant", content: result.reply || "(empty answer)" });
      setCurrent(done);
      setHistory((h) => upsert(h, done));
      if (status.kind !== "connected") setRecheck((n) => n + 1); // the node is back: refresh the badge
      return;
    }
    if (result.kind === "invalid") {
      clearKey();
      setKey(null);
      setNotice("The node stopped accepting your key. Paste a current one.");
      return;
    }
    if (result.kind === "offline") setStatus({ kind: "offline" });
    if (result.kind === "modelNotAllowed") setModel(null);
    setChatError(
      result.kind === "quota"
        ? "You've used today's quota for this key. It resets tomorrow, or upgrade to paid."
        : result.kind === "busy"
          ? "The node is answering someone else. Try again in a moment. This didn't use your quota."
          : result.kind === "model"
            ? `The model ${result.model || ""} didn't answer: it may still be loading, timed out, or isn't installed (ollama pull ${result.model || "<model>"}). This didn't use your quota.`
            : result.kind === "modelNotAllowed"
              ? `That model isn't offered by this node. Switched back to the default${result.models.length ? ` (${result.models.join(", ")})` : ""}.`
              : result.kind === "offline"
              ? "Couldn't reach the node. Check that the PC, gateway and tunnel are running."
              : result.kind === "rejected"
                ? result.message
                : result.kind === "unconfigured"
                  ? "This site isn't connected to a node."
                  : `The node answered ${result.status}.`,
    );
    setDraft(text);
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void send();
    }
  }

  return (
    <div className="flex h-dvh overflow-hidden bg-bg text-fg">
      <aside
        className={`${sidebarOpen ? "flex" : "hidden"} fixed inset-y-0 left-0 z-20 w-72 flex-col border-r border-line bg-surface md:static md:flex`}
        aria-label="Workspace"
      >
        <div className="flex items-center justify-between px-4 py-3">
          <a href={href("home")} className="font-semibold">
            LCA
          </a>
          <button type="button" className="text-sm text-muted md:hidden" onClick={() => setSidebarOpen(false)}>
            Close
          </button>
        </div>
        <div className="px-3">
          <button
            type="button"
            onClick={startNew}
            className="w-full rounded-sm bg-accent px-3 py-2 text-left font-medium text-accent-fg"
          >
            + New chat
          </button>
        </div>
        <nav className="mt-4 flex-1 overflow-y-auto px-3" aria-label="History">
          <h2 className="px-1 text-xs font-medium uppercase tracking-wide text-muted">History</h2>
          {sorted.length === 0 ? (
            <p className="px-1 py-2 text-sm text-muted">Your chats appear here. They stay in this browser.</p>
          ) : (
            <ul className="mt-1 grid gap-0.5">
              {sorted.map((c) => (
                <li key={c.id} className="group flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => open(c)}
                    aria-current={c.id === current.id ? "true" : undefined}
                    className={`min-w-0 flex-1 truncate rounded-sm px-2 py-1.5 text-left text-sm ${c.id === current.id ? "bg-surface-2 font-medium" : "hover:bg-surface-2"}`}
                  >
                    {c.title}
                  </button>
                  <button
                    type="button"
                    onClick={() => remove(c.id)}
                    className="rounded-sm px-1.5 text-xs text-muted opacity-60 hover:opacity-100"
                    aria-label={`Delete ${c.title}`}
                  >
                    ✕
                  </button>
                </li>
              ))}
            </ul>
          )}
        </nav>
        <div className="grid gap-1 border-t border-line px-3 py-3 text-sm">
          {coreAppUrl && (
            <a href={coreAppUrl} rel="noopener" className="rounded-sm px-2 py-1.5 hover:bg-surface-2">
              Projects &amp; workspace (full app)
            </a>
          )}
          <a href={href("download")} className="rounded-sm px-2 py-1.5 hover:bg-surface-2">
            Download LCA
          </a>
          <button type="button" onClick={disconnect} className="rounded-sm px-2 py-1.5 text-left hover:bg-surface-2">
            Disconnect this browser
          </button>
        </div>
      </aside>

      <section className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between gap-3 border-b border-line px-4 py-2">
          <button
            type="button"
            className="rounded-sm border border-line px-2 py-1 text-sm md:hidden"
            onClick={() => setSidebarOpen(true)}
          >
            Menu
          </button>
          <h1 className="min-w-0 truncate text-sm font-medium">{current.title}</h1>
          {status.kind === "connected" && status.me.models.length > 1 && (
            <label className="flex shrink-0 items-center gap-1 text-xs text-muted">
              <span className="sr-only sm:not-sr-only">Model</span>
              <select
                value={model ?? ""}
                onChange={(e) => setModel(e.target.value || null)}
                className="rounded-sm border border-line bg-surface px-1.5 py-0.5 text-fg"
              >
                {status.me.models.map((m, i) => (
                  <option key={m} value={i === 0 ? "" : m}>
                    {m}
                    {i === 0 ? " (default)" : ""}
                  </option>
                ))}
              </select>
            </label>
          )}
          {remaining !== null && remaining >= 0 && (
            <span className="shrink-0 text-xs text-muted" title="Answers left on this key today">
              {remaining} left today
            </span>
          )}
          <output
            className={`shrink-0 rounded-full px-2.5 py-0.5 text-xs font-medium ${STATUS_STYLE[status.kind]}`}
            aria-live="polite"
            title={status.kind === "error" ? status.message : undefined}
          >
            {statusLabel(status)}
          </output>
        </header>

        <div className="flex-1 overflow-y-auto">
          <div className="mx-auto grid max-w-content gap-4 px-4 py-6">
            {current.messages.length === 0 && (
              <div className="py-16 text-center">
                <h2 className="text-2xl font-semibold">What are we building?</h2>
                <p className="mt-2 text-muted">Your question runs on your own node. Nothing is stored on this site.</p>
              </div>
            )}
            {current.messages.map((m, i) => (
              <article
                // biome-ignore lint/suspicious/noArrayIndexKey: messages are append-only
                key={i}
                className={
                  m.role === "user" ? "ml-auto max-w-[85%] rounded-md bg-accent-weak px-4 py-2" : "max-w-full leading-relaxed"
                }
                aria-label={m.role === "user" ? "You" : "LCA"}
              >
                <MessageBody text={m.content} />
              </article>
            ))}
            {sending && <p className="text-sm text-muted">LCA is thinking…</p>}
            {chatError && (
              <p className="rounded-md bg-bad-bg p-3 text-sm text-bad" role="alert">
                {chatError}
              </p>
            )}
            <div ref={endRef} />
          </div>
        </div>

        <form onSubmit={send} className="border-t border-line bg-surface px-4 py-3">
          <div className="mx-auto flex max-w-content items-end gap-2">
            <label htmlFor={inputId} className="sr-only">
              Message
            </label>
            <textarea
              id={inputId}
              rows={2}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder="Ask LCA… (Enter to send, Shift+Enter for a new line)"
              className="min-h-[2.75rem] flex-1 resize-y rounded-sm border border-line bg-bg px-3 py-2"
              maxLength={16000}
            />
            <button
              type="submit"
              disabled={sending || !draft.trim()}
              className="rounded-sm bg-accent px-4 py-2 font-medium text-accent-fg disabled:opacity-50"
            >
              Send
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
