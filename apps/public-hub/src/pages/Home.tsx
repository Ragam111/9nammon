import { useEffect, useState } from "react";
import { AccessForm } from "../components/AccessForm";
import { FeatureMatrix } from "../components/FeatureMatrix";
import { BONUS_TOKENS, FAQ, FREE_START, PILLARS, shortTokens, STEPS, TIERS, type TierId, WEEKLY_RESET } from "../lib/catalog";
import type { FxMode, FxStyle } from "../lib/pixelScene";
import { href } from "../lib/router";
import { Accordion, Button, ButtonLink, Card } from "../ui";
import { HomeHero } from "./home/HomeHero";

interface Props {
  apiBase: string | null;
  coreBase: string | null;
  scenery?: FxMode;
  sceneryStyle?: FxStyle;
  /** Section to scroll to on arrival (#/pricing). */
  section?: string;
}

export function Home({ apiBase, coreBase, scenery = "off", sceneryStyle = "nature", section }: Props) {
  const [tier, setTier] = useState<TierId>("free");

  // Arriving with #/pricing (or an old #pricing link): scroll once the section exists.
  useEffect(() => {
    const hash = globalThis.location?.hash.slice(1);
    const id = section ?? (hash && !hash.startsWith("/") ? hash : "");
    if (id) document.getElementById(id)?.scrollIntoView();
  }, [section]);

  return (
    <main id="top">
      <HomeHero scenery={scenery} sceneryStyle={sceneryStyle} coreBase={coreBase} />

      <section aria-labelledby="how" className="mx-auto max-w-6xl px-4 py-16">
        <h2 id="how" className="text-2xl">
          เริ่มใช้ใน 3 ขั้น
        </h2>
        <ol className="mt-8 grid gap-4 md:grid-cols-3">
          {STEPS.map((s, i) => (
            <Card as="li" key={s.title}>
              <span
                aria-hidden="true"
                className="grid size-9 place-items-center rounded-pill bg-accent-weak font-display font-bold text-accent"
              >
                {i + 1}
              </span>
              <h3 className="mt-4 font-sans text-lg font-semibold">{s.title}</h3>
              <p className="mt-1 text-muted">{s.body}</p>
            </Card>
          ))}
        </ol>
      </section>

      <section aria-labelledby="why" className="border-y border-line bg-surface">
        <div className="mx-auto max-w-6xl px-4 py-16">
          <h2 id="why" className="text-2xl">
            ทำไมต้อง LCA
          </h2>
          <ul className="mt-8 grid gap-8 md:grid-cols-3">
            {PILLARS.map((p) => (
              <li key={p.title} className="border-t-2 border-fg pt-4">
                <h3 className="font-sans text-lg font-semibold">{p.title}</h3>
                <p className="mt-2 text-muted">{p.body}</p>
              </li>
            ))}
          </ul>
        </div>
      </section>

      <FeatureMatrix />

      <section id="pricing" aria-labelledby="pricing-title" className="mx-auto max-w-5xl px-4 py-16">
        <h2 id="pricing-title" className="text-2xl">
          แพ็กเกจรายสัปดาห์
        </h2>
        <p className="mt-2 text-muted">
          เริ่มต้นฟรี: API key 50M + Chat AI 50M token ต่อสัปดาห์ {WEEKLY_RESET} แพ็กเกจ 50M และ 1000M เร็วๆ นี้
          บัญชีใหม่ได้โบนัส {shortTokens(BONUS_TOKENS)} token ครั้งเดียว{" "}
          <a href={href("packages")} className="text-accent underline underline-offset-2">ดูแพ็กเกจและ token ของคุณ</a>
        </p>
        <ul className="mt-8 grid gap-4 md:grid-cols-3">
          {TIERS.map((t) => (
            <Card as="li" key={t.id} className={t.id === "paid" ? "flex flex-col ring-2 ring-accent" : "flex flex-col"}>
              <h3 className="font-sans text-lg font-semibold">{t.name}</h3>
              <p className="mt-3">
                <span className="font-display text-4xl font-bold">{t.price}</span>{" "}
                <span className="text-sm text-muted">{t.priceNote}</span>
              </p>
              <p className="mt-3 text-muted">{t.summary}</p>
              <ul className="mt-4 grid gap-1.5 text-sm">
                {t.id === "free" ? (
                  FREE_START.map((line) => <li key={line}>✓ {line}</li>)
                ) : (
                  <>
                    <li>✓ API key และ Chat AI อย่างละ {shortTokens(t.weeklyTokens)} token ต่อสัปดาห์</li>
                    <li>✓ {shortTokens(t.burstTokens)} token ต่อ 5 ชั่วโมง</li>
                    <li>✓ ไม่จำกัดจำนวนคำขอต่อวัน</li>
                  </>
                )}
              </ul>
              <Button
                variant={t.id === "paid" ? "primary" : "secondary"}
                className="mt-6 w-full"
                onClick={() => {
                  setTier(t.id);
                  document.getElementById("get-access")?.scrollIntoView({ behavior: "smooth" });
                }}
              >
                {t.cta}
              </Button>
            </Card>
          ))}
        </ul>
      </section>

      <AccessForm apiBase={apiBase} tier={tier} onTierChange={setTier} />

      <section aria-labelledby="faq" className="mx-auto max-w-3xl px-4 py-16">
        <h2 id="faq" className="text-2xl">
          คำถามที่พบบ่อย
        </h2>
        <div className="mt-6">
          <Accordion items={FAQ.map((f) => ({ id: f.id, title: f.q, body: f.a }))} />
        </div>
      </section>

      <section aria-labelledby="start" className="mx-auto max-w-6xl px-4 pb-16">
        <div className="flex flex-col items-start justify-between gap-6 rounded-lg bg-fg p-8 text-bg sm:flex-row sm:items-center">
          <div>
            <h2 id="start" className="text-2xl">
              พร้อมลองหรือยัง?
            </h2>
            <p className="mt-2 opacity-80">ลองถามใน Workspace ได้ทันทีถ้ามีคีย์ หรือติดตั้ง LCA บนเครื่องของคุณก่อน</p>
          </div>
          <div className="flex flex-wrap gap-3">
            <ButtonLink href={href("new")}>เปิด Workspace</ButtonLink>
            <ButtonLink href={href("download")} variant="secondary">
              ดาวน์โหลด LCA
            </ButtonLink>
          </div>
        </div>
      </section>
    </main>
  );
}
