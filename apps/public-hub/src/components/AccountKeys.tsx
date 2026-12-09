import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { useSession } from "../layouts/SiteLayout";
import { activeAccount, PURPOSE_LABEL, saveAccount, type StoredAccount } from "../lib/accounts";
import {
  type AccountKey,
  accountMe,
  createAccountKey,
  type KeyPurpose,
  revokeAccountKey,
} from "../lib/coreApi";
import { clearKey, saveKey } from "../lib/keyStore";
import { navigate } from "../lib/router";
import { Badge, Button, Input, Modal, ScrollArea, Select } from "../ui";

type Load = "loading" | { keys: AccountKey[]; maxKeys: number } | { error: string };

const date = (s: string | null) => {
  const t = s ? Date.parse(s) : Number.NaN;
  return Number.isNaN(t) ? "-" : new Date(t).toLocaleDateString("th-TH", { dateStyle: "medium" });
};

const failText = (kind: string, message?: string) =>
  kind === "offline"
    ? "ติดต่อเครื่อง LCA ไม่ได้ในตอนนี้ ลองใหม่อีกครั้ง"
    : kind === "signedOut"
      ? "เซสชันหมดอายุ เข้าสู่ระบบด้วย Google อีกครั้ง"
      : message === "full" || message?.includes("10")
        ? "มีคีย์ครบ 10 คีย์แล้ว เพิกถอนคีย์ที่ไม่ใช้ก่อน"
        : "เครื่อง LCA ไม่รับคำขอนี้ ลองใหม่อีกครั้ง";

/**
 * Keys of the signed-in Google account (F5b): made and revoked at the core, so they work from
 * any device. A new key is shown in full once; after that only its prefix.
 */
export function AccountKeys({ coreBase, account }: { coreBase: string | null; account: StoredAccount }) {
  // a ref, so node status updates in the session do not reload the key list
  const { dropAccount } = useSession();
  const drop = useRef(dropAccount);
  drop.current = dropAccount;
  const [load, setLoad] = useState<Load>("loading");
  const [creating, setCreating] = useState(false);
  const [revoking, setRevoking] = useState<AccountKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [revokeError, setRevokeError] = useState("");

  const refresh = useCallback(async () => {
    const r = await accountMe(coreBase, account.token);
    if (r.kind === "ok") return setLoad({ keys: r.value.keys, maxKeys: r.value.maxKeys });
    if (r.kind === "signedOut") drop.current();
    setLoad({ error: failText(r.kind) });
  }, [coreBase, account.token]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function revoke(k: AccountKey) {
    setBusy(true);
    setRevokeError("");
    const r = await revokeAccountKey(coreBase, account.token, k.id);
    setBusy(false);
    if (r.kind !== "ok") return setRevokeError(failText(r.kind, r.kind === "refused" ? r.message : undefined));
    if (k.id === account.webKeyId) {
      // the Workspace key of this browser is gone: stop using it here too
      saveAccount({ ...account, webKey: null, webKeyId: null });
      clearKey();
    }
    setRevoking(null);
    void refresh();
  }

  const keys = typeof load === "object" && "keys" in load ? load.keys : [];
  const full = typeof load === "object" && "keys" in load && keys.length >= load.maxKeys;

  return (
    <section aria-labelledby="account-keys-h" className="mt-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 id="account-keys-h" className="text-2xl">
            คีย์ของบัญชี {account.email}
          </h2>
          <p className="mt-1 text-sm text-muted">
            ใช้ได้จากทุกเครื่อง แยกคีย์ตามงาน (Web Chat, Terminal, Agent) เพิกถอนคีย์ใดก็ได้โดยไม่กระทบคีย์อื่น
          </p>
        </div>
        <Button onClick={() => setCreating(true)} disabled={full || load === "loading"}>
          สร้างคีย์ใหม่
        </Button>
      </div>
      {full && <p className="mt-2 text-sm text-warn">มีคีย์ครบ 10 คีย์แล้ว เพิกถอนคีย์ที่ไม่ใช้ก่อนสร้างใหม่</p>}

      <div aria-live="polite">
        {load === "loading" && <p className="mt-4 text-sm text-muted">กำลังโหลดคีย์จากเครื่อง LCA…</p>}
        {typeof load === "object" && "error" in load && (
          <p className="mt-4 flex flex-wrap items-center gap-3 text-sm text-bad">
            {load.error}
            <Button variant="secondary" size="sm" onClick={() => void refresh()}>
              ลองใหม่
            </Button>
          </p>
        )}
      </div>

      {typeof load === "object" && "keys" in load && (
        <ScrollArea label="คีย์ของบัญชี" className="relative mt-4 rounded-lg border border-line bg-surface-raised">
          <table className="w-full min-w-[36rem] text-left text-sm">
            <thead className="border-b border-line bg-surface text-xs text-muted">
              <tr>
                <th scope="col" className="px-4 py-2.5 font-medium">ชื่อ</th>
                <th scope="col" className="px-4 py-2.5 font-medium">ใช้กับ</th>
                <th scope="col" className="px-4 py-2.5 font-medium">คีย์</th>
                <th scope="col" className="px-4 py-2.5 font-medium">สร้างเมื่อ</th>
                <th scope="col" className="px-4 py-2.5 font-medium">
                  <span className="sr-only">การทำงาน</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {keys.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-4 py-10 text-center text-muted">
                    ยังไม่มีคีย์ กด "สร้างคีย์ใหม่" เพื่อสร้างคีย์แรก
                  </td>
                </tr>
              )}
              {keys.map((k) => (
                <tr key={k.id} className="border-t border-line first:border-t-0">
                  <th scope="row" className="px-4 py-3 font-medium">
                    {k.label || "-"}
                    {k.id === account.webKeyId && (
                      <span className="ml-2 inline-flex">
                        <Badge tone="accent">เบราว์เซอร์นี้</Badge>
                      </span>
                    )}
                  </th>
                  <td className="px-4 py-3">{k.purpose ? PURPOSE_LABEL[k.purpose] : "-"}</td>
                  <td className="px-4 py-3 font-mono text-xs">{k.prefix}…</td>
                  <td className="px-4 py-3 text-muted">{date(k.createdAt)}</td>
                  <td className="px-4 py-3 text-right">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setRevokeError("");
                        setRevoking(k);
                      }}
                      aria-label={`เพิกถอน: ${k.label || k.prefix}`}
                    >
                      เพิกถอน
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollArea>
      )}

      <Modal open={creating} onClose={() => setCreating(false)} title="สร้างคีย์ใหม่">
        {creating && (
          <CreateKey
            coreBase={coreBase}
            token={account.token}
            onClose={(made) => {
              setCreating(false);
              if (made) void refresh();
            }}
            onMade={() => void refresh()}
          />
        )}
      </Modal>

      <Modal
        open={revoking !== null}
        onClose={() => setRevoking(null)}
        title="เพิกถอนคีย์นี้?"
        footer={
          <>
            <Button variant="ghost" onClick={() => setRevoking(null)}>
              ยกเลิก
            </Button>
            <Button variant="danger" disabled={busy} onClick={() => revoking && void revoke(revoking)}>
              {busy ? "กำลังเพิกถอน…" : "เพิกถอน"}
            </Button>
          </>
        }
      >
        <p className="text-sm">
          "{revoking?.label || revoking?.prefix}" จะใช้ไม่ได้ทันทีทุกที่ที่ใช้คีย์นี้อยู่ ย้อนกลับไม่ได้
          {revoking?.id === account.webKeyId && " (คีย์นี้คือคีย์ที่ Workspace ในเบราว์เซอร์นี้ใช้อยู่)"}
        </p>
        {revokeError && (
          <p role="alert" className="mt-3 text-sm text-bad">
            {revokeError}
          </p>
        )}
      </Modal>
    </section>
  );
}

function CreateKey({
  coreBase,
  token,
  onClose,
  onMade,
}: {
  coreBase: string | null;
  token: string;
  onClose: (made: boolean) => void;
  onMade: () => void;
}) {
  const [label, setLabel] = useState("");
  const [purpose, setPurpose] = useState<KeyPurpose>("terminal");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [made, setMade] = useState<{ id: string; secret: string; purpose: KeyPurpose | null } | null>(null);
  const [copied, setCopied] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!label.trim()) return setError("ตั้งชื่อคีย์ก่อน เช่น โน้ตบุ๊ก หรือ สคริปต์ CI");
    setBusy(true);
    setError("");
    const r = await createAccountKey(coreBase, token, label.trim(), purpose);
    setBusy(false);
    if (r.kind !== "ok") return setError(failText(r.kind, r.kind === "refused" ? r.message : undefined));
    setMade({ id: r.value.id, secret: r.value.secret, purpose: r.value.purpose });
    onMade();
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(made?.secret ?? "");
      setCopied(true);
    } catch {
      /* clipboard blocked: the key is selectable */
    }
  }

  if (made)
    return (
      <div className="grid gap-4">
        <p className="text-sm">คัดลอกคีย์เก็บไว้ตอนนี้ คีย์เต็มแสดงครั้งเดียว ปิดหน้าต่างนี้แล้วจะเห็นแค่ส่วนต้นของคีย์</p>
        <output
          aria-label="คีย์ใหม่"
          className="block break-all rounded-md border border-line bg-surface p-3 font-mono text-xs select-all"
        >
          {made.secret}
        </output>
        <div className="flex flex-wrap justify-end gap-2">
          {made.purpose === "web" && (
            <Button
              variant="secondary"
              onClick={() => {
                // the Workspace chats with the signed-in account's Web Chat key; only a web key can be it
                if (made.purpose !== "web") return;
                const account = activeAccount();
                if (account) saveAccount({ ...account, webKey: made.secret, webKeyId: made.id });
                saveKey(made.secret, true);
                navigate("new");
              }}
            >
              ใช้ใน Workspace
            </Button>
          )}
          <Button variant="secondary" onClick={copy}>
            {copied ? "คัดลอกแล้ว" : "คัดลอก"}
          </Button>
          <Button onClick={() => onClose(true)}>เสร็จแล้ว</Button>
        </div>
      </div>
    );

  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <Input
        label="ชื่อคีย์"
        value={label}
        maxLength={60}
        onChange={(e) => setLabel(e.target.value)}
        placeholder="เช่น โน้ตบุ๊ก, สคริปต์ CI"
        error={error || undefined}
      />
      <Select label="ใช้กับ" value={purpose} onChange={(e) => setPurpose(e.target.value as KeyPurpose)}>
        <option value="web">{PURPOSE_LABEL.web}</option>
        <option value="terminal">{PURPOSE_LABEL.terminal}</option>
        <option value="agent">{PURPOSE_LABEL.agent}</option>
      </Select>
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={() => onClose(false)}>
          ยกเลิก
        </Button>
        <Button type="submit" disabled={busy}>
          {busy ? "กำลังสร้าง…" : "สร้างคีย์"}
        </Button>
      </div>
    </form>
  );
}
