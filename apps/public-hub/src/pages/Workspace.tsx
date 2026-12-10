import { useEffect, useId, useMemo, useRef, useState } from "react";
import { GoogleSignInPanel } from "../components/GoogleSignInPanel";
import { activeAccount, saveAccount, signOutAccount } from "../lib/accounts";
import { type Attachment, withAttachments } from "../lib/attach";
import { type ChatMessage, checkKey, contextNote, fallbackNote, type Identity, sendChatStream } from "../lib/coreApi";
import { clearHandoff, PROMPT_CHIPS, peekHandoff } from "../lib/handoff";
import { append, type Conversation, loadHistory, newConversation, saveHistory, upsert } from "../lib/history";
import { clearKey, saveKey } from "../lib/keyStore";
import type { Quota } from "../lib/quota";
import { href } from "../lib/router";
import { chatErrorText } from "../lib/statusView";
import { filterConversations, loadSidebarOpen, modelName, modelNote, saveSidebarOpen } from "../lib/workspaceView";
import { Badge, type BadgeTone, BrandMark, Button, ButtonLink, Card, cx, Drawer } from "../ui";
import { ChatSidebar } from "./workspace/ChatSidebar";
import { Composer } from "./workspace/Composer";
import { Message } from "./workspace/Message";

type Status =
  | { kind: "checking" }
  | { kind: "connected"; me: Identity }
  | { kind: "restarting"; retryAfter: number }
  | { kind: "offline" }
  | { kind: "error"; message: string };

const STATUS_TONE: Record<Status["kind"], BadgeTone> = {
  checking: "neutral",
  connected: "ok",
  restarting: "warn",
  offline: "bad",
  error: "warn",
};

function statusLabel(s: Status): string {
  if (s.kind === "checking") return "กำลังตรวจ…";
  if (s.kind === "connected") return s.me.tier ? `เชื่อมต่อแล้ว · ${s.me.tier}` : "เชื่อมต่อแล้ว";
  if (s.kind === "restarting") return "กำลังรีสตาร์ต…";
  if (s.kind === "offline") return "เครื่องออฟไลน์";
  return "มีปัญหา";
}

interface Props {
  coreBase: string | null;
  coreAppUrl: string;
}

/**
 * The chat app: owns the whole viewport (AppLayout: sidebar + conversation).
 * It chats with the Web Chat key of the Google account signed in on this browser
 * (accounts.finishSignIn made it). Nobody signed in: the Google sign-in panel, no key box.
 */
export function Workspace({ coreBase, coreAppUrl }: Props) {
  const inputId = useId();
  const sidebarId = useId();
  const [key, setKey] = useState<string | null>(() => activeAccount()?.webKey ?? null);
  const [status, setStatus] = useState<Status>({ kind: "checking" });
  const [notice, setNotice] = useState("");
  const [history, setHistory] = useState<Conversation[]>(() => loadHistory());
  const [current, setCurrent] = useState<Conversation>(() => newConversation());
  const [draft, setDraft] = useState(peekHandoff); // text from the home page box, cleared below
  const [files, setFiles] = useState<Attachment[]>([]);
  const [sending, setSending] = useState(false);
  const [streamed, setStreamed] = useState(""); // the answer so far while it streams in
  const [chatError, setChatError] = useState("");
  const [fitNote, setFitNote] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(loadSidebarOpen); // desktop
  const [drawer, setDrawer] = useState(false); // phones
  const [query, setQuery] = useState("");
  const [recheck, setRecheck] = useState(0);
  const [model, setModel] = useState<string | null>(null); // null = the node's default
  const [remaining, setRemaining] = useState<number | null>(null);
  const [quota, setQuota] = useState<Quota | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  // No account: forget any key an older version of this site kept from a pasted Access Key.
  useEffect(() => {
    if (!key) clearKey();
  }, [key]);

  // Re-check the account's key once per visit. Never redirects: a dead key shows the panel in place.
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
        dropWebKey();
        setNotice("คีย์ Web Chat ของบัญชีนี้ใช้ไม่ได้แล้ว (ถูกเพิกถอนหรือหมดอายุ)");
      } else if (r.kind === "restarting") setStatus({ kind: "restarting", retryAfter: r.retryAfter });
      else if (r.kind === "offline") setStatus({ kind: "offline" });
      else if (r.kind === "unconfigured") setStatus({ kind: "error", message: "เว็บนี้ยังไม่ได้เชื่อมกับเครื่อง LCA" });
      else setStatus({ kind: "error", message: `เครื่องตอบกลับรหัส ${r.status}` });
    });
    return () => {
      live = false;
    };
  }, [key, coreBase, recheck]);

  // The node is restarting: check the key again once the gateway's retry_after has passed.
  useEffect(() => {
    if (status.kind !== "restarting") return;
    const t = setTimeout(() => setRecheck((n) => n + 1), status.retryAfter * 1000);
    return () => clearTimeout(t);
  }, [status]);

  useEffect(() => clearHandoff(), []); // a reload must not prefill it again
  useEffect(() => {
    saveHistory(history);
  }, [history]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: scroll when a message, the spinner or a streamed piece appears
  useEffect(() => {
    // braces matter: newer browsers return a Promise from scrollIntoView, and React would
    // call whatever an effect returns as its cleanup.
    endRef.current?.scrollIntoView({ block: "end" });
  }, [current.messages.length, sending, streamed]);

  const listed = useMemo(
    () => filterConversations([...history].sort((a, b) => b.updated - a.updated), query),
    [history, query],
  );
  const empty = current.messages.length === 0;

  if (!key) {
    // signed in but no Web Chat key (making one failed, e.g. the account already has 10 keys,
    // or it was revoked): signing in with Google again would not help, the Console does
    if (activeAccount()) return <NoWebKey notice={notice} />;
    return <GoogleSignInPanel coreBase={coreBase} back="workspace" notice={notice} />;
  }

  /** The account's Web Chat key was revoked or expired: stop using it on this browser. */
  function dropWebKey() {
    const account = activeAccount();
    if (account) saveAccount({ ...account, webKey: null, webKeyId: null });
    clearKey();
    setKey(null);
  }

  /** Sign the active Google account out (revokes this browser's Web Chat key); another signed-in account takes over. */
  async function disconnect() {
    const account = activeAccount();
    const next = account ? await signOutAccount(coreBase, account) : null;
    if (next?.webKey) saveKey(next.webKey, true);
    else clearKey();
    setNotice("");
    setKey(next?.webKey ?? null);
  }

  function startNew() {
    setCurrent(newConversation());
    setFitNote(null);
    setChatError("");
    setDrawer(false);
    document.getElementById(inputId)?.focus();
  }

  function open(conv: Conversation) {
    setCurrent(conv);
    setFitNote(null);
    setChatError("");
    setDrawer(false);
  }

  function remove(id: string) {
    setHistory((h) => h.filter((c) => c.id !== id));
    if (current.id === id) startNew();
  }

  function toggleSidebar() {
    setSidebarOpen((v) => {
      saveSidebarOpen(!v);
      return !v;
    });
  }

  async function send() {
    const text = withAttachments(draft, files);
    if (!text || sending || !key) return;
    const withUser = append(current, { role: "user", content: text });
    setCurrent(withUser);
    setHistory((h) => upsert(h, withUser));
    const typed = draft;
    const attached = files;
    setDraft("");
    setFiles([]);
    setChatError("");
    setSending(true);
    const result = await sendChatStream(coreBase, key, withUser.messages as ChatMessage[], setStreamed, undefined, undefined, model);
    setSending(false);
    setStreamed("");
    if (result.kind === "ok") {
      setRemaining(result.remaining);
      if (result.quota) setQuota(result.quota);
      // Honest about who answered: the node may have used another model than the one picked.
      const info = status.kind === "connected" ? status.me.modelInfo : undefined;
      const notes = [fallbackNote(result, (m) => modelName(m, info)), contextNote(result.context)].filter(Boolean);
      setFitNote(notes.length ? notes.join(" · ") : null);
      const done = append(withUser, { role: "assistant", content: result.reply || "(ไม่มีคำตอบ)" });
      setCurrent(done);
      setHistory((h) => upsert(h, done));
      if (status.kind !== "connected") setRecheck((n) => n + 1); // the node is back: refresh the badge
      return;
    }
    if (result.kind === "invalid") {
      dropWebKey();
      setNotice("เครื่องไม่รับคีย์ Web Chat ของบัญชีนี้แล้ว เข้าสู่ระบบด้วย Google อีกครั้ง");
      return;
    }
    if (result.kind === "offline") setStatus({ kind: "offline" });
    if (result.kind === "restarting") setStatus({ kind: "restarting", retryAfter: result.retryAfter });
    if (result.kind === "modelNotAllowed") setModel(null);
    if (result.kind === "quota" && result.quota) setQuota(result.quota);
    setChatError(chatErrorText(result) ?? "");
    setDraft(typed); // nothing was answered: give the text and files back
    setFiles(attached);
  }

  const me = status.kind === "connected" ? status.me : null;
  const models = me?.models ?? [];
  const activeModel = model ?? models[0] ?? me?.defaultModel ?? null;
  const activeNote = activeModel ? modelNote(activeModel, me?.modelInfo) : null;

  const sidebar = (
    <ChatSidebar
      conversations={listed}
      query={query}
      onQuery={setQuery}
      currentId={current.id}
      onNew={startNew}
      onOpen={open}
      onRemove={remove}
      quota={quota}
      remaining={remaining}
      who={me ? [me.username, me.tier].filter(Boolean).join(" · ") : null}
      coreAppUrl={coreAppUrl}
      onDisconnect={disconnect}
    />
  );

  const composer = (
    <Composer
      inputId={inputId}
      draft={draft}
      onDraft={setDraft}
      files={files}
      onFiles={setFiles}
      models={models}
      modelInfo={me?.modelInfo}
      model={model}
      onModel={setModel}
      sending={sending}
      onSend={() => void send()}
      big={empty}
    />
  );

  return (
    <div className="flex h-dvh overflow-hidden bg-bg font-sans text-fg">
      <aside
        id={sidebarId}
        aria-label="แถบข้าง Workspace"
        className={cx("hidden shrink-0 flex-col border-r border-line bg-surface md:flex", sidebarOpen ? "w-72" : "w-0 border-r-0")}
      >
        {sidebarOpen && (
          <>
            <div className="flex items-center justify-between px-4 pt-3">
              <a href={href("home")} className="flex min-h-11 items-center gap-2 font-display font-bold">
                <BrandMark />
                LCA
              </a>
            </div>
            {sidebar}
          </>
        )}
      </aside>

      <Drawer open={drawer} onClose={() => setDrawer(false)} title="แชต">
        <div className="-m-4 h-[calc(100dvh-4rem)]">{sidebar}</div>
      </Drawer>

      <section aria-label="แชต" className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-2 border-b border-line px-3 py-2">
          <Button
            variant="ghost"
            size="sm"
            className="hidden md:inline-flex"
            aria-controls={sidebarId}
            aria-expanded={sidebarOpen}
            onClick={toggleSidebar}
          >
            {sidebarOpen ? "ซ่อนแถบข้าง" : "แสดงแถบข้าง"}
          </Button>
          <Button variant="secondary" size="sm" className="md:hidden" aria-haspopup="dialog" onClick={() => setDrawer(true)}>
            แชต
          </Button>
          {!sidebarOpen && (
            <Button variant="ghost" size="sm" className="hidden md:inline-flex" onClick={startNew}>
              + แชตใหม่
            </Button>
          )}
          <h1 className="min-w-0 flex-1 truncate px-1 font-sans text-sm font-semibold">{empty ? "แชตใหม่" : current.title}</h1>
          {activeModel && (
            <span className="hidden items-center gap-1 sm:inline-flex">
              <Badge>{modelName(activeModel, me?.modelInfo)}</Badge>
              {activeNote && <Badge tone="accent">{activeNote}</Badge>}
            </span>
          )}
          <output aria-live="polite" title={status.kind === "error" ? status.message : undefined}>
            <Badge tone={STATUS_TONE[status.kind]} dot>
              {statusLabel(status)}
            </Badge>
          </output>
        </header>

        {empty ? (
          <div className="flex flex-1 flex-col items-center justify-center overflow-y-auto px-4 pb-16">
            <div className="w-full max-w-content">
              <h2 className="text-center text-[clamp(1.75rem,5vw,var(--text-3xl))]">
                {me?.username ? `สวัสดี ${me.username}` : "วันนี้ให้ช่วยเรื่องโค้ดอะไร?"}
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
                      className="min-h-9 rounded-pill border border-line bg-bg px-3 text-sm text-muted hover:border-accent hover:text-fg"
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
                  // biome-ignore lint/suspicious/noArrayIndexKey: messages are append-only
                  <Message key={i} message={m} />
                ))}
                {sending && streamed && (
                  <div data-testid="stream-reply" aria-busy="true">
                    <Message message={{ role: "assistant", content: streamed }} />
                  </div>
                )}
                {sending && !streamed && (
                  <p className="flex items-center gap-2 text-sm text-muted" role="status">
                    <span aria-hidden="true" className="size-2 animate-pulse rounded-full bg-brand" />
                    LCA กำลังคิด… (เครื่องรันบน CPU อาจใช้เวลาสักครู่)
                  </p>
                )}
                {fitNote && !sending && (
                  <p className="text-xs text-muted" data-testid="context-note">
                    {fitNote}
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

/** Signed in with Google, but this browser has no Web Chat key for the account. */
function NoWebKey({ notice }: { notice: string }) {
  return (
    <main className="grid place-items-center px-4 py-12 sm:py-20">
      <Card className="grid w-full max-w-sm gap-4 p-6">
        <h1 className="text-xl">ยังไม่มีคีย์ Web Chat</h1>
        {notice && (
          <p className="rounded-md bg-warn-bg p-3 text-sm text-warn" role="status">
            {notice}
          </p>
        )}
        <p className="text-sm text-muted">
          บัญชีนี้ยังไม่มีคีย์ Web Chat (อาจมีคีย์ครบ 10 แล้ว) ไปที่ Console › API Keys
          เพื่อเพิกถอนคีย์ที่ไม่ใช้ แล้วสร้างคีย์ Web Chat
        </p>
        <ButtonLink href={href("platform/keys")} className="w-full">
          ไปที่ Console › API Keys
        </ButtonLink>
      </Card>
    </main>
  );
}

function SoftError({ text }: { text: string }) {
  return (
    <p className="mt-4 rounded-md border border-line bg-warn-bg px-4 py-3 text-sm text-warn" role="alert">
      {text}
    </p>
  );
}
