import { type FormEvent, useState } from "react";
import { checkKey, type Identity, looksLikeAccessKey, type NodeHealth } from "../lib/coreApi";
import { href } from "../lib/router";
import { readyMethods } from "../lib/signIn";
import { accessError } from "../lib/statusView";
import { Button, Input, Modal } from "../ui";

interface Props {
  open: boolean;
  onClose: () => void;
  coreBase: string | null;
  health: NodeHealth | "checking";
  /** The node has Google sign-in switched on. */
  googleReady: boolean;
  onGoogle: () => void;
  onSignedIn: (key: string, remember: boolean, me: Identity) => void;
}

/** Sign in from any page: Google (F5b) or an Access Key (lib/signIn.ts). */
export function SignInDialog({ open, onClose, coreBase, health, googleReady, onGoogle, onSignedIn }: Props) {
  const methods = readyMethods();
  const [key, setKey] = useState("");
  const [shown, setShown] = useState(false);
  const [remember, setRemember] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!looksLikeAccessKey(key)) {
      setError("รูปแบบไม่ใช่ Access Key คีย์ต้องขึ้นต้นด้วย lca_f_ หรือ lca_p_");
      return;
    }
    setBusy(true);
    setError("");
    const r = await checkKey(coreBase, key);
    setBusy(false);
    if (r.kind === "connected") {
      setKey("");
      onSignedIn(key.trim(), remember, r.me);
      return;
    }
    setError(accessError(r, health));
  }

  return (
    <Modal open={open} onClose={onClose} title="เข้าสู่ระบบ LCA">
      {methods.some((m) => m.id === "google") && (
        <div className="mb-5 grid gap-2 border-b border-line pb-5">
          <Button onClick={onGoogle} disabled={!googleReady} aria-describedby="google-note">
            เข้าสู่ระบบด้วย Google
          </Button>
          <p id="google-note" className="text-sm text-muted">
            {googleReady
              ? methods.find((m) => m.id === "google")?.note
              : "เครื่อง LCA ยังไม่เปิดการเข้าสู่ระบบด้วย Google ใช้ Access Key ไปก่อนได้"}
          </p>
        </div>
      )}
      {methods.some((m) => m.id === "access-key") && (
        <form onSubmit={submit} noValidate className="grid gap-4">
          <p className="text-sm text-muted">{methods.find((m) => m.id === "access-key")?.note}</p>
          <Input
            label="Access Key"
            type={shown ? "text" : "password"}
            autoComplete="off"
            spellCheck={false}
            placeholder="lca_f_…"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            error={error || undefined}
            hint="คีย์อยู่ในเบราว์เซอร์นี้เท่านั้น ไม่ถูกส่งไปที่อื่นนอกจากเครื่อง LCA"
            className="font-mono text-sm"
          />
          <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
            <label className="flex min-h-11 items-center gap-2">
              <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
              จำคีย์ไว้ในเครื่องนี้
            </label>
            <Button variant="ghost" size="sm" aria-pressed={shown} onClick={() => setShown((v) => !v)}>
              {shown ? "ซ่อนคีย์" : "แสดงคีย์"}
            </Button>
          </div>
          <Button type="submit" disabled={busy}>
            {busy ? "กำลังตรวจคีย์…" : "เข้าสู่ระบบ"}
          </Button>
          <p className="text-center text-sm text-muted">
            ยังไม่มีคีย์?{" "}
            <a href={href("pricing")} onClick={onClose} className="text-accent underline underline-offset-2">
              ดูแพ็กเกจและขอคีย์
            </a>
          </p>
        </form>
      )}
    </Modal>
  );
}
