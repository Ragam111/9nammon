import { formatTokens, TIERS, type TierId } from "../lib/catalog";

export function Pricing({ onChoose }: { onChoose: (tier: TierId) => void }) {
  return (
    <section id="pricing" className="mx-auto max-w-5xl px-4 py-12">
      <h2 className="text-2xl">ราคา</h2>
      <p className="mt-2 text-sm text-muted">ตัวเลขสำหรับวางแผน ระบบชำระเงินยังไม่เปิด คีย์แบบจ่ายเงินออกให้ด้วยมือในตอนนี้</p>
      <ul className="mt-6 grid gap-4 sm:grid-cols-2">
        {TIERS.map((t) => (
          <li key={t.id} className="flex flex-col rounded-lg border border-line bg-surface-raised p-6 shadow-1">
            <h3 className="font-sans text-lg font-semibold">{t.name}</h3>
            <p className="mt-2">
              <span className="text-3xl font-semibold">{t.price}</span>{" "}
              <span className="text-sm text-muted">{t.priceNote}</span>
            </p>
            <p className="mt-3 text-sm text-muted">{t.summary}</p>
            <ul className="mt-3 space-y-1 text-sm">
              <li>{t.dailyLimit > 0 ? `วันละ ${t.dailyLimit} คำขอ` : "ไม่จำกัดจำนวนคำขอต่อวัน"}</li>
              <li>{formatTokens(t.burstTokens)} token ต่อ 5 ชั่วโมง</li>
              <li>{formatTokens(t.weeklyTokens)} token ต่อสัปดาห์ (รีเซ็ตพุธ 15:00 น.)</li>
            </ul>
            <button
              type="button"
              onClick={() => {
                onChoose(t.id);
                document.getElementById("get-access")?.scrollIntoView({ behavior: "smooth" });
              }}
              className="mt-6 rounded-pill bg-accent px-4 py-2 text-center font-medium text-accent-fg hover:opacity-90"
            >
              {t.cta}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
