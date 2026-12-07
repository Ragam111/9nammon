import { useEffect, useRef, useState } from "react";
import { useSession } from "../layouts/SiteLayout";
import { PURPOSE_LABEL, type StoredAccount } from "../lib/accounts";
import { baht, LEDGER_LABEL } from "../lib/console";
import { type AccountKey, accountKeyUsage, accountMe, accountWallet, type KeyUsage, type Wallet } from "../lib/coreApi";
import { Badge, Card, ScrollArea, Select } from "../ui";

const when = (ms: number) => new Date(ms).toLocaleString("th-TH", { dateStyle: "medium", timeStyle: "short" });
const num = (n: number | null) => (n === null ? "-" : n.toLocaleString("en-US"));

type Load<T> = "loading" | { ok: T } | { error: string };
const failed = (kind: string) =>
  kind === "offline" ? "ติดต่อเครื่อง LCA ไม่ได้ในตอนนี้" : kind === "signedOut" ? "เซสชันหมดอายุ" : "โหลดข้อมูลไม่สำเร็จ";

/**
 * F5b PR 2: the signed-in account's prepaid credit — balance, ledger, and each key's history.
 * Reads only; credit is added by the operator (scripts/wallet_topup.py).
 */
export function AccountCredit({ coreBase, account }: { coreBase: string | null; account: StoredAccount }) {
  const { dropAccount } = useSession();
  const drop = useRef(dropAccount);
  drop.current = dropAccount;
  const [wallet, setWallet] = useState<Load<Wallet>>("loading");
  const [keys, setKeys] = useState<AccountKey[]>([]);
  const [keyId, setKeyId] = useState("");
  const [usage, setUsage] = useState<Load<KeyUsage> | null>(null);

  useEffect(() => {
    let live = true;
    accountWallet(coreBase, account.token).then((r) => {
      if (!live) return;
      if (r.kind === "signedOut") drop.current();
      setWallet(r.kind === "ok" ? { ok: r.value } : { error: failed(r.kind) });
    });
    accountMe(coreBase, account.token).then((r) => {
      if (!live || r.kind !== "ok") return;
      setKeys(r.value.keys);
      setKeyId((k) => k || r.value.keys[0]?.id || "");
    });
    return () => {
      live = false;
    };
  }, [coreBase, account.token]);

  useEffect(() => {
    if (!keyId) return setUsage(null);
    let live = true;
    setUsage("loading");
    accountKeyUsage(coreBase, account.token, keyId).then((r) => {
      if (live) setUsage(r.kind === "ok" ? { ok: r.value } : { error: failed(r.kind) });
    });
    return () => {
      live = false;
    };
  }, [coreBase, account.token, keyId]);

  const w = typeof wallet === "object" && "ok" in wallet ? wallet.ok : null;
  const u = usage && typeof usage === "object" && "ok" in usage ? usage.ok : null;

  return (
    <>
      <Card as="section" aria-labelledby="credit-h" className="mt-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="credit-h" className="text-lg">
            เครดิตของ {account.email}
          </h2>
          {w && (
            <Badge tone={w.billing ? "accent" : "neutral"}>
              {w.billing ? `คิด ${baht(w.priceSatangPer1k)} ต่อ 1,000 token` : "ยังไม่เปิดคิดเครดิต"}
            </Badge>
          )}
        </div>
        <div aria-live="polite">
          {wallet === "loading" && <p className="mt-3 text-sm text-muted">กำลังโหลดยอด…</p>}
          {typeof wallet === "object" && "error" in wallet && <p className="mt-3 text-sm text-bad">{wallet.error}</p>}
          {w && (
            <>
              <dl className="mt-4 grid gap-4 sm:grid-cols-3">
                <div>
                  <dt className="text-xs text-muted">ยอดคงเหลือ</dt>
                  <dd className="mt-1 font-display text-3xl" data-testid="balance">
                    {baht(w.balanceSatang)}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-muted">ใช้ได้ตอนนี้</dt>
                  <dd className="mt-1 text-lg">{baht(w.availableSatang)}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted">กันไว้ให้คำขอที่กำลังตอบ</dt>
                  <dd className="mt-1 text-lg">{baht(w.heldSatang)}</dd>
                </div>
              </dl>
              <p className="mt-3 text-sm text-muted">
                {w.billing
                  ? "คีย์ที่สร้างจาก Console หักเครดิตตาม token จริงหลังได้คำตอบ ถ้าโมเดลล้มจะไม่หัก ตอนนี้เติมเครดิตผ่านผู้ดูแล"
                  : "เครื่องนี้ยังไม่คิดเครดิต คีย์ของบัญชีใช้ได้ตามโควตาฟรี เมื่อเปิดคิดเครดิต ยอดและรายการจะแสดงที่นี่"}
              </p>
            </>
          )}
        </div>
      </Card>

      {w && (
        <Card as="section" aria-labelledby="ledger-h" className="mt-4">
          <h2 id="ledger-h" className="text-lg">
            รายการเครดิต
          </h2>
          {w.history.length === 0 ? (
            <p className="mt-3 text-sm text-muted">ยังไม่มีรายการ</p>
          ) : (
            <ScrollArea label="รายการเครดิต" className="relative mt-3 rounded-md border border-line">
              <table className="w-full min-w-[32rem] text-left text-sm">
                <thead className="border-b border-line bg-surface text-xs text-muted">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-medium">เวลา</th>
                    <th scope="col" className="px-3 py-2 font-medium">รายการ</th>
                    <th scope="col" className="px-3 py-2 font-medium">คีย์</th>
                    <th scope="col" className="px-3 py-2 text-right font-medium">token</th>
                    <th scope="col" className="px-3 py-2 text-right font-medium">ยอด</th>
                  </tr>
                </thead>
                <tbody>
                  {w.history.map((h) => (
                    <tr key={h.id} className="border-t border-line first:border-t-0">
                      <td className="px-3 py-2 text-muted">{when(h.atMs)}</td>
                      <td className="px-3 py-2">{LEDGER_LABEL[h.reason]}</td>
                      <td className="px-3 py-2">{h.keyLabel || (h.keyPrefix ? `${h.keyPrefix}…` : "-")}</td>
                      <td className="px-3 py-2 text-right">{num(h.tokens)}</td>
                      <td className={`px-3 py-2 text-right font-mono ${h.deltaSatang < 0 ? "text-bad" : "text-ok"}`}>
                        {h.deltaSatang > 0 ? "+" : ""}
                        {baht(h.deltaSatang)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </ScrollArea>
          )}
        </Card>
      )}

      <Card as="section" aria-labelledby="key-usage-h" className="mt-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <h2 id="key-usage-h" className="text-lg">
            ประวัติการใช้ต่อคีย์
          </h2>
          {keys.length > 0 && (
            <div className="w-full sm:w-72">
              <Select label="คีย์" value={keyId} onChange={(e) => setKeyId(e.target.value)}>
                {keys.map((k) => (
                  <option key={k.id} value={k.id}>
                    {(k.label || k.prefix) + (k.purpose ? ` · ${PURPOSE_LABEL[k.purpose]}` : "")}
                  </option>
                ))}
              </Select>
            </div>
          )}
        </div>
        <div aria-live="polite">
          {keys.length === 0 && <p className="mt-3 text-sm text-muted">บัญชีนี้ยังไม่มีคีย์ สร้างได้ที่หน้า API Keys</p>}
          {usage === "loading" && <p className="mt-3 text-sm text-muted">กำลังโหลด…</p>}
          {usage && typeof usage === "object" && "error" in usage && (
            <p className="mt-3 text-sm text-bad">{usage.error}</p>
          )}
          {u && (
            <>
              <p className="mt-3 text-sm" data-testid="key-totals">
                {num(u.totals.requests)} คำขอ · {num(u.totals.tokens)} token · ใช้เครดิต {baht(u.totals.satang)}
              </p>
              {u.events.length > 0 && (
                <ScrollArea label="ประวัติการใช้ของคีย์" className="relative mt-3 rounded-md border border-line">
                  <table className="w-full min-w-[32rem] text-left text-sm">
                    <thead className="border-b border-line bg-surface text-xs text-muted">
                      <tr>
                        <th scope="col" className="px-3 py-2 font-medium">เวลา</th>
                        <th scope="col" className="px-3 py-2 font-medium">โมเดล</th>
                        <th scope="col" className="px-3 py-2 text-right font-medium">ถาม / ตอบ</th>
                        <th scope="col" className="px-3 py-2 text-right font-medium">token ที่นับ</th>
                        <th scope="col" className="px-3 py-2 text-right font-medium">เครดิต</th>
                      </tr>
                    </thead>
                    <tbody>
                      {u.events.map((e) => (
                        <tr key={e.id} className="border-t border-line first:border-t-0">
                          <td className="px-3 py-2 text-muted">{when(e.atMs)}</td>
                          <td className="px-3 py-2 font-mono text-xs">{e.model}</td>
                          <td className="px-3 py-2 text-right">
                            {num(e.promptTokens)} / {num(e.completionTokens)}
                          </td>
                          <td className="px-3 py-2 text-right">{num(e.chargedTokens)}</td>
                          <td className="px-3 py-2 text-right font-mono">{baht(e.satang)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </ScrollArea>
              )}
            </>
          )}
        </div>
      </Card>
    </>
  );
}
