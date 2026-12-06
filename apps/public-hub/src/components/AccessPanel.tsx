import { type FormEvent, useEffect, useId, useState } from "react";
import { checkHealth, checkKey, type Identity, looksLikeAccessKey, type NodeHealth } from "../lib/coreApi";
import { href } from "../lib/router";
import { accessError, healthLine } from "../lib/statusView";
import { BrandMark } from "./SiteHeader";

interface Props {
  coreBase: string | null;
  onConnected: (key: string, remember: boolean, me: Identity) => void;
  notice?: string;
}

const DOT = { ok: "bg-ok", warn: "bg-warn", bad: "bg-bad", muted: "bg-line" } as const;

export function AccessPanel({ coreBase, onConnected, notice }: Props) {
  const keyId = useId();
  const rememberId = useId();
  const [key, setKey] = useState("");
  const [remember, setRemember] = useState(false);
  const [shown, setShown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [health, setHealth] = useState<NodeHealth | "checking">("checking");

  // Public status only (no key): tells a visitor whether the node is up before they paste anything.
  useEffect(() => {
    let live = true;
    checkHealth(coreBase).then((h) => live && setHealth(h));
    return () => {
      live = false;
    };
  }, [coreBase]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!looksLikeAccessKey(key)) {
      setError("รูปแบบไม่ใช่ Access Key คีย์ต้องขึ้นต้นด้วย lca_f_ หรือ lca_p_");
      return;
    }
    setBusy(true);
    setError("");
    const result = await checkKey(coreBase, key);
    setBusy(false);
    if (result.kind === "connected") return onConnected(key.trim(), remember, result.me);
    setError(accessError(result, health));
  }

  const status = healthLine(health, coreBase !== null);

  return (
    <main className="grid place-items-center px-4 py-12 sm:py-20">
      <div className="w-full max-w-sm">
        <div className="text-center">
          <span className="inline-flex scale-125">
            <BrandMark />
          </span>
          <h1 className="mt-5 text-2xl">เข้าใช้ Workspace</h1>
          <p className="mt-2 text-sm text-muted">วาง Access Key ของคุณ เครื่อง LCA จะตรวจคีย์ และคีย์อยู่ในเบราว์เซอร์นี้เท่านั้น</p>
        </div>

        <div className="mt-8 rounded-lg border border-line bg-surface-raised p-6 shadow-1">
          <p className="flex items-center gap-2 text-sm" aria-live="polite">
            <span aria-hidden="true" className={`inline-block size-2 rounded-full ${DOT[status.tone]}`} />
            <span className="text-muted">เครื่อง LCA: {status.label}</span>
          </p>
          {notice && (
            <p className="mt-4 rounded-md bg-warn-bg p-3 text-sm text-warn" role="status">
              {notice}
            </p>
          )}
          <form onSubmit={onSubmit} noValidate className="mt-5 grid gap-4">
            <div className="grid gap-1.5">
              <label htmlFor={keyId} className="text-sm font-medium">
                Access Key
              </label>
              <div className="flex rounded-md border border-line bg-bg focus-within:border-accent">
                <input
                  id={keyId}
                  type={shown ? "text" : "password"}
                  autoComplete="off"
                  spellCheck={false}
                  placeholder="lca_f_…"
                  value={key}
                  onChange={(e) => setKey(e.target.value)}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? `${keyId}-err` : undefined}
                  className="min-w-0 flex-1 bg-transparent px-3 py-2 font-mono text-sm outline-none"
                />
                <button
                  type="button"
                  onClick={() => setShown((v) => !v)}
                  aria-pressed={shown}
                  aria-controls={keyId}
                  className="px-3 text-sm text-muted hover:text-fg"
                >
                  {shown ? "ซ่อน" : "แสดง"}
                </button>
              </div>
              {error && (
                <p id={`${keyId}-err`} className="text-sm text-bad" role="alert">
                  {error}
                </p>
              )}
            </div>
            <div className="flex items-center gap-2 text-sm">
              <input
                id={rememberId}
                type="checkbox"
                checked={remember}
                onChange={(e) => setRemember(e.target.checked)}
              />
              <label htmlFor={rememberId}>จำคีย์ไว้ในเครื่องนี้</label>
            </div>
            <button
              type="submit"
              disabled={busy}
              className="rounded-pill bg-accent px-4 py-2.5 font-medium text-accent-fg hover:opacity-90 disabled:opacity-60"
            >
              {busy ? "กำลังตรวจคีย์…" : "เข้าใช้ Workspace"}
            </button>
          </form>
        </div>

        <p className="mt-6 text-center text-sm text-muted">
          ยังไม่มีคีย์?{" "}
          <a href={href("pricing")} className="text-accent underline underline-offset-2">
            ดูแพ็กเกจและขอคีย์
          </a>{" "}
          ·{" "}
          <a href={href("docs")} className="text-accent underline underline-offset-2">
            คู่มือ
          </a>
        </p>
      </div>
    </main>
  );
}
