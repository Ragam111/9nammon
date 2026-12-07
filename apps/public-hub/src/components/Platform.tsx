import { type FormEvent, useEffect, useId, useState } from "react";
import { checkHealth, checkKey, type KeyCheck, looksLikeAccessKey, type NodeHealth } from "../lib/coreApi";
import { chatSnippets } from "../lib/docs";
import { browserStores, loadKey, saveKey } from "../lib/keyStore";
import { addToVault, loadVault, markUsed, maskKey, removeFromVault, type VaultKey } from "../lib/keyVault";
import { href, navigate, type Route } from "../lib/router";
import { accessError, healthLine, keyLine, type Tone } from "../lib/statusView";
import { CodeBlock } from "./CodeBlock";
import { QuotaBars } from "./QuotaBars";
import { ScrollArea } from "../ui";

const TONE: Record<Tone, string> = { ok: "text-ok", warn: "text-warn", bad: "text-bad", muted: "text-muted" };
const date = (t: number | null) => (t ? new Date(t).toLocaleDateString("th-TH", { dateStyle: "medium" }) : "-");

/** #/platform and #/platform/keys: the developer console. Calls the core only through coreApi. */
export function Platform({ route, coreBase }: { route: Route; coreBase: string | null }) {
  const items: { route: Route; label: string }[] = [
    { route: "platform", label: "ภาพรวม" },
    { route: "platform/keys", label: "API Keys" },
  ];
  return (
    <div className="mx-auto grid max-w-6xl grid-cols-[minmax(0,1fr)] gap-8 px-4 py-10 md:grid-cols-[12rem_minmax(0,1fr)]">
      <nav aria-label="Console" className="md:sticky md:top-20 md:self-start">
        <p className="px-2 text-xs font-semibold text-muted">Console</p>
        <ul className="mt-2 flex gap-1 text-sm md:grid">
          {items.map((i) => (
            <li key={i.route}>
              <a
                href={href(i.route)}
                aria-current={route === i.route ? "page" : undefined}
                className={`block rounded-md px-2 py-1.5 ${route === i.route ? "bg-surface font-medium text-fg" : "text-muted hover:text-fg"}`}
              >
                {i.label}
              </a>
            </li>
          ))}
          <li>
            <a href={href("docs")} className="block rounded-md px-2 py-1.5 text-muted hover:text-fg">
              คู่มือเชื่อมต่อ
            </a>
          </li>
        </ul>
      </nav>
      <main className="min-w-0">
        {route === "platform/keys" ? <Keys coreBase={coreBase} /> : <Overview coreBase={coreBase} />}
      </main>
    </div>
  );
}

function Overview({ coreBase }: { coreBase: string | null }) {
  const [active] = useState(() => loadKey()?.key ?? null); // read once per visit
  const [health, setHealth] = useState<NodeHealth | "checking">("checking");
  const [me, setMe] = useState<KeyCheck | "checking" | "none">(active ? "checking" : "none");
  const snippets = chatSnippets(coreBase, active ? maskKey(active) : undefined);
  const [lang, setLang] = useState(0);

  useEffect(() => {
    let live = true;
    checkHealth(coreBase).then((h) => live && setHealth(h));
    if (active) checkKey(coreBase, active).then((k) => live && setMe(k));
    return () => {
      live = false;
    };
  }, [coreBase, active]);

  const node = healthLine(health, coreBase !== null);
  const key = keyLine(me);
  const ident = typeof me === "object" && me.kind === "connected" ? me.me : null;

  return (
    <>
      <h1 className="text-3xl">ภาพรวม</h1>
      <p className="mt-2 text-muted">สถานะการเชื่อมต่อและวิธีเรียก API จากโปรแกรมของคุณ</p>

      <dl className="mt-8 grid gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-2 lg:grid-cols-4">
        {[
          ["เครื่อง LCA", node.label, node.tone],
          ["คีย์ที่ใช้อยู่", key.label, key.tone],
          ["ผู้ใช้ / แพ็กเกจ", ident ? `${ident.username ?? "-"} · ${ident.tier ?? "-"}` : "-", "muted"],
          ["โมเดลเริ่มต้น", ident?.defaultModel ?? "-", "muted"],
        ].map(([k, v, tone]) => (
          <div key={k} className="bg-surface-raised p-4">
            <dt className="text-xs text-muted">{k}</dt>
            <dd className={`mt-1 truncate font-medium ${tone === "muted" ? "text-fg" : TONE[tone as Tone]}`}>{v}</dd>
          </div>
        ))}
      </dl>
      {ident?.quota ? (
        <section className="mt-6 rounded-lg border border-line bg-surface-raised p-4" aria-label="โควตา">
          <h2 className="mb-3 font-sans text-sm font-semibold">โควตาของคีย์นี้</h2>
          <QuotaBars quota={ident.quota} />
        </section>
      ) : (
        <p className="mt-3 text-sm text-muted">โควตาจะแสดงที่นี่เมื่อเชื่อมต่อคีย์กับเครื่องที่รองรับ</p>
      )}
      <p className="mt-3 text-sm text-muted">
        โควตานับเป็น token: หน้าต่าง 5 ชั่วโมง (เริ่มนับที่คำขอแรก) และรายสัปดาห์ที่รีเซ็ตทุกวันพุธ 15:00 น.
        ทุกคำตอบ API มีค่า quota บอกยอดที่ใช้และเวลารีเซ็ต
      </p>

      <h2 className="mt-12 text-2xl">เริ่มเรียก API</h2>
      <p className="mt-2 text-sm text-muted">
        ส่ง {"{ messages, model, params }"} แล้วได้ {"{ reply, model, remaining, quota }"} กลับมา
        {active ? " ตัวอย่างใช้คีย์ที่ใช้อยู่แบบปิดบัง แทนด้วยคีย์เต็มตอนรันจริง" : " แทน lca_f_xxxxxxxx ด้วยคีย์ของคุณ"}
      </p>
      <div role="tablist" aria-label="ภาษาตัวอย่าง" className="mt-4 flex gap-1">
        {snippets.map((s, i) => (
          <button
            key={s.lang}
            type="button"
            role="tab"
            aria-selected={i === lang}
            onClick={() => setLang(i)}
            className={`rounded-pill px-3 py-1 text-sm ${i === lang ? "bg-fg text-bg" : "text-muted hover:text-fg"}`}
          >
            {s.label}
          </button>
        ))}
      </div>
      <CodeBlock code={snippets[lang].code} label={snippets[lang].label} />
      <p className="mt-6 text-sm">
        <a href={href("platform/keys")} className="text-accent underline underline-offset-2">
          จัดการ API Keys →
        </a>
      </p>
    </>
  );
}

function Keys({ coreBase }: { coreBase: string | null }) {
  const stores = browserStores();
  const [keys, setKeys] = useState<VaultKey[]>(() => loadVault(stores));
  const [adding, setAdding] = useState(false);
  const active = loadKey()?.key ?? null;
  const reload = () => setKeys(loadVault(browserStores()));

  function use(k: VaultKey) {
    saveKey(k.key, k.remembered);
    markUsed(browserStores(), k.id);
    navigate("new");
  }

  function remove(k: VaultKey) {
    if (!globalThis.confirm?.(`ลบ "${k.name}" ออกจากเบราว์เซอร์นี้? คีย์ยังใช้งานได้จนกว่าผู้ดูแลจะเพิกถอน`)) return;
    removeFromVault(browserStores(), k.id);
    reload();
  }

  async function copy(k: VaultKey) {
    try {
      await navigator.clipboard.writeText(k.key);
    } catch {
      /* clipboard blocked */
    }
  }

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-3xl">API Keys</h1>
          <p className="mt-2 max-w-2xl text-sm text-muted">
            คีย์ที่คุณเพิ่มไว้ในเบราว์เซอร์นี้ เว็บนี้สร้างหรือเพิกถอนคีย์จริงไม่ได้ คีย์ออกโดยผู้ดูแลระบบ
            การลบที่นี่แค่ลืมคีย์ในเบราว์เซอร์นี้
          </p>
        </div>
        <button
          type="button"
          onClick={() => setAdding(true)}
          className="rounded-pill bg-accent px-4 py-2 text-sm font-medium text-accent-fg hover:opacity-90"
        >
          + เพิ่ม API Key
        </button>
      </div>

      {adding && (
        <AddKey
          coreBase={coreBase}
          onDone={(added) => {
            setAdding(false);
            if (added) reload();
          }}
        />
      )}

      <ScrollArea label="รายการคีย์" className="relative mt-6 rounded-lg border border-line bg-surface-raised">
        <table className="w-full min-w-[40rem] text-left text-sm">
          <thead className="border-b border-line bg-surface text-xs text-muted">
            <tr>
              <th scope="col" className="px-4 py-2.5 font-medium">ชื่อ</th>
              <th scope="col" className="px-4 py-2.5 font-medium">คีย์</th>
              <th scope="col" className="px-4 py-2.5 font-medium">เก็บที่</th>
              <th scope="col" className="px-4 py-2.5 font-medium">เพิ่มเมื่อ</th>
              <th scope="col" className="px-4 py-2.5 font-medium">ใช้ล่าสุด</th>
              <th scope="col" className="px-4 py-2.5 font-medium">
                <span className="sr-only">การทำงาน</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {keys.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-10 text-center text-muted">
                  ยังไม่มีคีย์ในเบราว์เซอร์นี้ กด "+ เพิ่ม API Key" แล้ววางคีย์ที่ได้รับจากผู้ดูแล
                </td>
              </tr>
            )}
            {keys.map((k) => (
              <tr key={k.id} className="border-t border-line first:border-t-0">
                <th scope="row" className="px-4 py-3 font-medium">
                  {k.name}
                  {k.key === active && (
                    <span className="ml-2 rounded-pill bg-ok-bg px-2 py-0.5 text-xs font-normal text-ok">ใช้อยู่</span>
                  )}
                </th>
                <td className="px-4 py-3 font-mono text-xs">{maskKey(k.key)}</td>
                <td className="px-4 py-3 text-muted">{k.remembered ? "เครื่องนี้" : "แท็บนี้"}</td>
                <td className="px-4 py-3 text-muted">{date(k.added)}</td>
                <td className="px-4 py-3 text-muted">{date(k.lastUsed)}</td>
                <td className="px-4 py-3">
                  <div className="flex justify-end gap-1 whitespace-nowrap">
                    <button type="button" onClick={() => use(k)} className="rounded-md px-2 py-1 text-accent hover:bg-surface">
                      ใช้คีย์นี้
                    </button>
                    <button type="button" onClick={() => copy(k)} className="rounded-md px-2 py-1 text-muted hover:bg-surface hover:text-fg">
                      คัดลอก
                    </button>
                    <button type="button" onClick={() => remove(k)} className="rounded-md px-2 py-1 text-muted hover:bg-surface hover:text-bad">
                      ลบ
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollArea>
      <p className="mt-3 text-xs text-muted">
        "แท็บนี้" หายไปเมื่อปิดแท็บ "เครื่องนี้" อยู่จนกว่าจะลบ คีย์เต็มไม่แสดงบนหน้าจอและส่งไปที่เครื่อง LCA เท่านั้น
      </p>
    </>
  );
}

function AddKey({ coreBase, onDone }: { coreBase: string | null; onDone: (added: boolean) => void }) {
  const nameId = useId();
  const keyId = useId();
  const rememberId = useId();
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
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
    const [health, result] = await Promise.all([checkHealth(coreBase), checkKey(coreBase, key)]);
    setBusy(false);
    if (result.kind !== "connected") return setError(accessError(result, health));
    const added = addToVault(browserStores(), { name, key, tier: result.me.tier, remember });
    if (!added.ok)
      return setError(
        added.reason === "duplicate"
          ? "คีย์นี้อยู่ในรายการแล้ว"
          : added.reason === "full"
            ? "เก็บได้สูงสุด 20 คีย์ ลบคีย์ที่ไม่ใช้ก่อน"
            : "เบราว์เซอร์นี้ไม่ให้บันทึกข้อมูล (โหมดส่วนตัวหรือปิด site data)",
      );
    onDone(true);
  }

  return (
    <form onSubmit={submit} noValidate className="mt-6 grid gap-4 rounded-lg border border-line bg-surface p-5 sm:grid-cols-2">
      <h2 className="font-sans text-base font-semibold sm:col-span-2">เพิ่มคีย์ที่คุณได้รับ</h2>
      <div className="grid gap-1.5">
        <label htmlFor={nameId} className="text-sm font-medium">
          ชื่อ (ไม่บังคับ)
        </label>
        <input
          id={nameId}
          value={name}
          maxLength={60}
          onChange={(e) => setName(e.target.value)}
          placeholder="เช่น โน้ตบุ๊ก, สคริปต์ CI"
          className="rounded-md border border-line bg-bg px-3 py-2 text-sm"
        />
      </div>
      <div className="grid gap-1.5">
        <label htmlFor={keyId} className="text-sm font-medium">
          Access Key
        </label>
        <input
          id={keyId}
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={key}
          onChange={(e) => setKey(e.target.value)}
          placeholder="lca_f_…"
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${keyId}-err` : undefined}
          className="rounded-md border border-line bg-bg px-3 py-2 font-mono text-sm"
        />
      </div>
      <div className="flex items-center gap-2 text-sm sm:col-span-2">
        <input id={rememberId} type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
        <label htmlFor={rememberId}>จำไว้ในเครื่องนี้ (ไม่ติ๊ก = เฉพาะแท็บนี้)</label>
      </div>
      {error && (
        <p id={`${keyId}-err`} role="alert" className="text-sm text-bad sm:col-span-2">
          {error}
        </p>
      )}
      <div className="flex gap-2 sm:col-span-2">
        <button
          type="submit"
          disabled={busy}
          className="rounded-pill bg-accent px-4 py-2 text-sm font-medium text-accent-fg hover:opacity-90 disabled:opacity-60"
        >
          {busy ? "กำลังตรวจกับเครื่อง LCA…" : "ตรวจและเพิ่ม"}
        </button>
        <button type="button" onClick={() => onDone(false)} className="rounded-pill px-4 py-2 text-sm text-muted hover:text-fg">
          ยกเลิก
        </button>
      </div>
    </form>
  );
}
