import { useSession } from "../layouts/SiteLayout";
import { BONUS_TOKENS, FREE_START, shortTokens, TIERS, WEEKLY_RESET } from "../lib/catalog";
import { href } from "../lib/router";
import { Badge, Button, ButtonLink, Card } from "../ui";
import { MyTokens } from "./MyTokens";

/**
 * #/packages: where Google sign-in lands. The person's own tokens first, then the three
 * weekly packages (per bucket: API key and Chat AI). Only the free one can be taken here; 50M and
 * 1000M are "coming soon" with no price and are moved onto an account by the operator
 * (scripts/account_plan.py) until payment opens.
 */
export function Packages({ coreBase }: { coreBase: string | null }) {
  const session = useSession();
  return (
    <main className="mx-auto grid max-w-5xl gap-8 px-4 py-10">
      <header>
        <h1 className="text-3xl">แพ็กเกจ</h1>
        <p className="mt-2 text-muted">
          เริ่มต้นฟรี: API key 50M + Chat AI 50M token ต่อสัปดาห์ แยกกันคนละก้อน จำกัดรอบ 5 ชั่วโมง ใช้ได้ทุกโมเดล{" "}
          {WEEKLY_RESET} บัญชีใหม่ได้โบนัส {shortTokens(BONUS_TOKENS)} token ครั้งเดียว ใช้หลังโควตาสัปดาห์หมด
        </p>
      </header>

      {session.signedIn ? (
        <MyTokens coreBase={coreBase} />
      ) : (
        <Card as="section" aria-labelledby="pk-signin-h">
          <h2 id="pk-signin-h" className="font-sans text-base font-semibold">
            เข้าสู่ระบบเพื่อดู token ของคุณ
          </h2>
          <Button className="mt-3" onClick={() => session.startGoogle("packages")} disabled={!session.googleReady}>
            เข้าสู่ระบบด้วย Google
          </Button>
        </Card>
      )}

      <ul className="grid gap-4 md:grid-cols-3" aria-label="แพ็กเกจรายสัปดาห์">
        {TIERS.map((t) => (
          <Card as="li" key={t.id} className={t.id === "paid" ? "flex flex-col ring-2 ring-accent" : "flex flex-col"}>
            <div className="flex items-center justify-between gap-2">
              <h2 className="font-sans text-lg font-semibold">{t.id === "free" ? "ฟรี" : t.name}</h2>
              {t.id !== "free" && <Badge>เร็วๆ นี้</Badge>}
            </div>
            <p className="mt-3">
              <span className="font-display text-4xl font-bold">{shortTokens(t.weeklyTokens)}</span>{" "}
              <span className="text-sm text-muted">token ต่อสัปดาห์ ต่อก้อน</span>
            </p>
            <p className="mt-1 text-sm text-muted">{t.id === "free" ? `${t.price} · ${t.priceNote}` : "เร็วๆ นี้"}</p>
            <p className="mt-3 text-muted">{t.summary}</p>
            <ul className="mt-4 grid gap-1.5 text-sm">
              {t.id === "free" ? (
                FREE_START.map((line) => <li key={line}>✓ {line}</li>)
              ) : (
                <>
                  <li>✓ {shortTokens(t.burstTokens)} token ต่อ 5 ชั่วโมง</li>
                  <li>✓ ไม่จำกัดจำนวนคำขอต่อวัน</li>
                </>
              )}
              {t.id === "free" && <li>✓ วันละ {t.dailyLimit} คำขอต่อก้อน</li>}
            </ul>
            <div className="mt-auto pt-6">
              {t.id === "free" ? (
                <ButtonLink href={href("platform/keys")} className="w-full">
                  {t.cta}
                </ButtonLink>
              ) : (
                <Button variant="secondary" className="w-full" disabled>
                  ยังไม่เปิดชำระเงิน
                </Button>
              )}
            </div>
          </Card>
        ))}
      </ul>
    </main>
  );
}
