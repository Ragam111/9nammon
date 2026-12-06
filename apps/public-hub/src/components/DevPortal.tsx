import { type FormEvent, useCallback, useEffect, useId, useState } from "react";
import { type DevResult, devCall } from "../lib/coreApi";
import { clearDevSession, type DevSession, loadDevSession, saveDevSession } from "../lib/devSession";
import { ceremonyErrorText, devErrorText } from "../lib/devView";
import { createCredential, getAssertion, webauthnAvailable } from "../lib/webauthn";

interface KeyRow {
  id: string;
  label: string;
  created_ms: number;
  last_used_ms: number | null;
}

const input = "rounded-sm border border-line bg-surface px-3 py-2";
const primary =
  "rounded-pill bg-accent px-5 py-2 font-medium text-accent-fg hover:opacity-90 disabled:opacity-60";
const ghost =
  "rounded-pill border border-line bg-surface-raised px-4 py-1.5 text-sm font-medium hover:border-accent disabled:opacity-60";

const when = (ms: number | null) => (ms ? new Date(ms).toLocaleString("th-TH") : "ยังไม่เคยใช้");

function Field(props: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  type?: string;
  autoComplete?: string;
  hint?: string;
}) {
  const id = useId();
  return (
    <div className="grid gap-1">
      <label htmlFor={id} className="text-sm font-medium">
        {props.label}
      </label>
      <input
        id={id}
        type={props.type ?? "text"}
        autoComplete={props.autoComplete}
        value={props.value}
        onChange={(e) => props.onChange(e.target.value)}
        className={input}
      />
      {props.hint && <p className="text-xs text-muted">{props.hint}</p>}
    </div>
  );
}

/** #/dev: developer sign-in with a hardware security key (Titan) or passkey. coreApi only. */
export function DevPortal({ coreBase }: { coreBase: string | null }) {
  const [session, setSession] = useState<DevSession | null>(() => loadDevSession());
  const [mode, setMode] = useState<"login" | "enroll">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [keys, setKeys] = useState<KeyRow[]>([]);
  const supported = webauthnAvailable();

  const fail = useCallback((r: DevResult) => {
    if (r.kind === "ok") return;
    setError(devErrorText(r));
    if (r.kind === "refused" && r.error === "dev_session_required") {
      clearDevSession();
      setSession(null);
    }
  }, []);

  const signIn = (body: Record<string, unknown>) => {
    const s: DevSession = {
      token: String(body.token),
      username: String(body.username),
      expiresMs: Number(body.expires_ms),
    };
    saveDevSession(s);
    setSession(s);
    setPassword("");
    setCode("");
  };

  const refresh = useCallback(
    async (s: DevSession) => {
      const r = await devCall(coreBase, "me", s.token);
      if (r.kind !== "ok") return fail(r);
      setKeys(Array.isArray(r.body.keys) ? (r.body.keys as KeyRow[]) : []);
    },
    [coreBase, fail],
  );

  useEffect(() => {
    if (session) refresh(session);
  }, [session, refresh]);

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await work();
    } catch (err) {
      setError(ceremonyErrorText(err));
    } finally {
      setBusy(false);
    }
  };

  const login = (e: FormEvent) => {
    e.preventDefault();
    run(async () => {
      const opts = await devCall(coreBase, "login/options", null, { username: username.trim() });
      if (opts.kind !== "ok") return fail(opts);
      const credential = await getAssertion(opts.body.publicKey as Record<string, unknown>);
      const done = await devCall(coreBase, "login/finish", null, { challenge_id: opts.body.challenge_id, credential });
      if (done.kind !== "ok") return fail(done);
      signIn(done.body);
    });
  };

  const enroll = (e?: FormEvent) => {
    e?.preventDefault();
    run(async () => {
      const token = session?.token ?? null;
      const ask = token ? {} : { username: username.trim(), password, code: code.trim() };
      const opts = await devCall(coreBase, "enroll/options", token, ask);
      if (opts.kind !== "ok") return fail(opts);
      const credential = await createCredential(opts.body.publicKey as Record<string, unknown>);
      const done = await devCall(coreBase, "enroll/finish", token, {
        challenge_id: opts.body.challenge_id,
        credential,
        label: label.trim().slice(0, 64),
      });
      if (done.kind !== "ok") return fail(done);
      setLabel("");
      if (!token) signIn(done.body);
      else {
        setNotice("เพิ่มกุญแจแล้ว");
        await refresh(session as DevSession);
      }
    });
  };

  const remove = (id: string) =>
    run(async () => {
      if (!session) return;
      if (!globalThis.confirm("ลบกุญแจนี้? กุญแจที่ลบแล้วจะใช้เข้าสู่ระบบไม่ได้อีก")) return;
      const r = await devCall(coreBase, "keys/remove", session.token, { id });
      if (r.kind !== "ok") return fail(r);
      setNotice("ลบกุญแจแล้ว");
      await refresh(session);
    });

  const logout = () =>
    run(async () => {
      if (session) await devCall(coreBase, "logout", session.token, {});
      clearDevSession();
      setSession(null);
      setKeys([]);
    });

  return (
    <main className="mx-auto max-w-3xl px-4 py-12">
      <h1 className="text-3xl">ผู้พัฒนา</h1>
      <p className="mt-3 text-muted">
        เข้าสู่ระบบด้วยกุญแจความปลอดภัยแบบฮาร์ดแวร์ (เช่น Titan) หรือ passkey ในมือถือ ไม่มีรหัสให้จำหรือถูกขโมย
        ต้องแตะกุญแจทุกครั้ง
      </p>

      {!supported && (
        <p className="mt-6 rounded-sm border border-line bg-surface-raised p-4 text-sm text-bad">
          เบราว์เซอร์นี้ไม่รองรับกุญแจความปลอดภัย ใช้ Chrome, Edge, Safari หรือ Firefox รุ่นใหม่
        </p>
      )}

      <div aria-live="polite" className="mt-6 grid gap-2">
        {error && <p className="text-sm text-bad">{error}</p>}
        {notice && <p className="text-sm text-ok">{notice}</p>}
      </div>

      {session ? (
        <section className="mt-6 rounded-lg border border-line bg-surface-raised p-6 shadow-1">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p>
              เข้าสู่ระบบเป็น <strong>{session.username}</strong>
              <span className="block text-sm text-muted">หมดเวลา {when(session.expiresMs)}</span>
            </p>
            <button type="button" onClick={logout} disabled={busy} className={ghost}>
              ออกจากระบบ
            </button>
          </div>

          <h2 className="mt-8 text-xl">กุญแจของคุณ</h2>
          <ul className="mt-3 rounded-lg border border-line">
            {keys.map((k) => (
              <li
                key={k.id}
                className="flex flex-col gap-2 border-t border-line px-4 py-3 first:border-t-0 sm:flex-row sm:items-center sm:justify-between"
              >
                <span>
                  <span className="font-medium">{k.label || "กุญแจไม่มีชื่อ"}</span>
                  <span className="block text-xs text-muted">
                    เพิ่มเมื่อ {when(k.created_ms)} · ใช้ล่าสุด {when(k.last_used_ms)}
                  </span>
                </span>
                <button
                  type="button"
                  onClick={() => remove(k.id)}
                  disabled={busy || keys.length < 2}
                  title={keys.length < 2 ? "ต้องมีกุญแจอย่างน้อย 1 อัน" : undefined}
                  className={ghost}
                >
                  ลบ
                </button>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-muted">ควรมีกุญแจสำรองอย่างน้อย 2 อัน เผื่ออันหนึ่งหาย</p>

          <form onSubmit={enroll} className="mt-6 flex flex-wrap items-end gap-3">
            <div className="min-w-56 flex-1">
              <Field label="ชื่อกุญแจใหม่ (ไม่บังคับ)" value={label} onChange={setLabel} />
            </div>
            <button type="submit" disabled={busy || !supported} className={primary}>
              {busy ? "แตะกุญแจ…" : "เพิ่มกุญแจ"}
            </button>
          </form>
        </section>
      ) : (
        <section className="mt-6 rounded-lg border border-line bg-surface-raised p-6 shadow-1">
          <div role="tablist" className="flex gap-2">
            {(["login", "enroll"] as const).map((m) => (
              <button
                key={m}
                type="button"
                role="tab"
                aria-selected={mode === m}
                onClick={() => setMode(m)}
                className={mode === m ? primary : ghost}
              >
                {m === "login" ? "เข้าสู่ระบบ" : "ลงทะเบียนกุญแจครั้งแรก"}
              </button>
            ))}
          </div>

          {mode === "login" ? (
            <form onSubmit={login} className="mt-6 grid max-w-md gap-4">
              <Field label="ชื่อผู้ใช้" value={username} onChange={setUsername} autoComplete="username" />
              <button type="submit" disabled={busy || !supported || !username.trim()} className={primary}>
                {busy ? "แตะกุญแจ…" : "เข้าสู่ระบบด้วยกุญแจ"}
              </button>
            </form>
          ) : (
            <form onSubmit={enroll} className="mt-6 grid max-w-md gap-4">
              <Field label="ชื่อผู้ใช้" value={username} onChange={setUsername} autoComplete="username" />
              <Field
                label="รหัสผ่านบัญชี"
                type="password"
                value={password}
                onChange={setPassword}
                autoComplete="current-password"
              />
              <Field
                label="รหัสลงทะเบียน"
                value={code}
                onChange={setCode}
                autoComplete="one-time-code"
                hint="ผู้ดูแลเครื่อง LCA ออกให้ ใช้ได้ครั้งเดียว ภายใน 15 นาที (รูปแบบ XXXX-XXXX-XXXX)"
              />
              <Field label="ชื่อกุญแจ (ไม่บังคับ)" value={label} onChange={setLabel} />
              <button
                type="submit"
                disabled={busy || !supported || !username.trim() || !password || !code.trim()}
                className={primary}
              >
                {busy ? "แตะกุญแจ…" : "ลงทะเบียนและเข้าสู่ระบบ"}
              </button>
            </form>
          )}
        </section>
      )}
    </main>
  );
}
