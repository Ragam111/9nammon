import { QuotaBars } from "../../components/QuotaBars";
import type { Conversation } from "../../lib/history";
import type { Quota } from "../../lib/quota";
import { href } from "../../lib/router";
import { Button, cx, Input } from "../../ui";

interface Props {
  conversations: Conversation[];
  query: string;
  onQuery: (q: string) => void;
  currentId: string;
  onNew: () => void;
  onOpen: (c: Conversation) => void;
  onRemove: (id: string) => void;
  quota: Quota | null;
  remaining: number | null;
  who: string | null;
  coreAppUrl: string;
  onDisconnect: () => void;
}

/** New chat, search, history, then quota and account links at the bottom. */
export function ChatSidebar(p: Props) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="grid gap-2 px-3 pt-3">
        <Button onClick={p.onNew} className="w-full justify-start">
          <span aria-hidden="true">+</span> แชตใหม่
        </Button>
        <Input
          label="ค้นหาแชต"
          hideLabel
          type="search"
          placeholder="ค้นหาแชต…"
          value={p.query}
          onChange={(e) => p.onQuery(e.target.value)}
          className="min-h-10 text-sm"
        />
      </div>
      <nav aria-label="ประวัติแชต" className="mt-3 min-h-0 flex-1 overflow-y-auto px-3">
        <h2 className="px-2 font-sans text-xs font-semibold text-muted">ล่าสุด</h2>
        {p.conversations.length === 0 ? (
          <p className="px-2 py-2 text-sm text-muted">
            {p.query ? "ไม่พบแชตที่ตรงกับคำค้น" : "แชตของคุณจะอยู่ตรงนี้ และเก็บไว้ในเบราว์เซอร์นี้เท่านั้น"}
          </p>
        ) : (
          <ul className="mt-1 grid gap-0.5">
            {p.conversations.map((c) => (
              <li key={c.id} className="group flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => p.onOpen(c)}
                  aria-current={c.id === p.currentId ? "true" : undefined}
                  className={cx(
                    "min-h-10 min-w-0 flex-1 truncate rounded-md px-2 text-left text-sm",
                    c.id === p.currentId ? "bg-surface-2 font-semibold" : "hover:bg-surface-2",
                  )}
                >
                  {c.title}
                </button>
                <button
                  type="button"
                  onClick={() => p.onRemove(c.id)}
                  aria-label={`ลบแชต ${c.title}`}
                  className="grid size-9 place-items-center rounded-sm text-xs text-muted opacity-70 group-hover:opacity-100 hover:text-fg"
                >
                  ✕
                </button>
              </li>
            ))}
          </ul>
        )}
      </nav>
      <div className="grid gap-1 border-t border-line px-3 py-3 text-sm">
        {p.quota ? (
          <div className="px-2 pb-2">
            <QuotaBars quota={p.quota} compact />
          </div>
        ) : (
          p.remaining !== null &&
          p.remaining >= 0 && <p className="px-2 pb-1 text-xs text-muted">เหลือวันนี้ {p.remaining} คำขอ</p>
        )}
        {p.who && <p className="truncate px-2 pb-1 text-xs text-muted">คีย์: {p.who}</p>}
        {p.coreAppUrl && (
          <a href={p.coreAppUrl} rel="noopener" className="flex min-h-10 items-center rounded-md px-2 hover:bg-surface-2">
            แอปเต็ม (โปรเจกต์และไฟล์)
          </a>
        )}
        <a href={href("platform")} className="flex min-h-10 items-center rounded-md px-2 hover:bg-surface-2">
          Console / API Keys
        </a>
        <button
          type="button"
          onClick={p.onDisconnect}
          className="flex min-h-10 items-center rounded-md px-2 text-left hover:bg-surface-2"
        >
          ออกจากระบบในเบราว์เซอร์นี้
        </button>
      </div>
    </div>
  );
}
