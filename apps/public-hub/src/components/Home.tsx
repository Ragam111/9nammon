import { useEffect, useState } from "react";
import { PILLARS, STEPS, type TierId } from "../lib/catalog";
import { href } from "../lib/router";
import type { FxMode, FxStyle } from "../lib/pixelScene";
import { AccessForm } from "./AccessForm";
import { FeatureMatrix } from "./FeatureMatrix";
import { Hero } from "./Hero";
import { Pricing } from "./Pricing";

interface Props {
  apiBase: string | null;
  scenery?: FxMode;
  sceneryStyle?: FxStyle;
  /** Section to scroll to on arrival (#/pricing). */
  section?: string;
}

export function Home({ apiBase, scenery = "off", sceneryStyle = "nature", section }: Props) {
  const [tier, setTier] = useState<TierId>("free");

  // Arriving with #/pricing (or an old #pricing link): scroll once the section exists.
  useEffect(() => {
    const hash = globalThis.location?.hash.slice(1);
    const id = section ?? (hash && !hash.startsWith("/") ? hash : "");
    if (id) document.getElementById(id)?.scrollIntoView();
  }, [section]);

  return (
    <main id="top">
      <Hero scenery={scenery} sceneryStyle={sceneryStyle} />
      <section aria-labelledby="why" className="mx-auto max-w-6xl px-4 py-14">
        <h2 id="why" className="text-2xl">ทำไมต้อง LCA</h2>
        <ul className="mt-6 grid gap-4 sm:grid-cols-3">
          {PILLARS.map((p) => (
            <li key={p.title} className="rounded-lg border border-line bg-surface-raised p-5 shadow-1">
              <h3 className="font-sans font-semibold">{p.title}</h3>
              <p className="mt-2 text-sm text-muted">{p.body}</p>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="how" className="border-y border-line bg-surface">
        <div className="mx-auto max-w-6xl px-4 py-14">
          <h2 id="how" className="text-2xl">เริ่มใช้ใน 3 ขั้น</h2>
          <ol className="mt-6 grid gap-4 sm:grid-cols-3">
            {STEPS.map((s, i) => (
              <li key={s.title} className="flex gap-4">
                <span
                  aria-hidden="true"
                  className="grid size-8 shrink-0 place-items-center rounded-pill bg-accent text-sm font-semibold text-accent-fg"
                >
                  {i + 1}
                </span>
                <div>
                  <h3 className="font-sans font-semibold">{s.title}</h3>
                  <p className="mt-1 text-sm text-muted">{s.body}</p>
                </div>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <FeatureMatrix />
      <Pricing onChoose={setTier} />
      <AccessForm apiBase={apiBase} tier={tier} onTierChange={setTier} />

      <section aria-labelledby="start" className="mx-auto max-w-6xl px-4 pb-16">
        <div className="flex flex-col items-start justify-between gap-6 rounded-lg border border-line bg-surface p-8 sm:flex-row sm:items-center">
          <div>
            <h2 id="start" className="text-2xl">พร้อมลองหรือยัง?</h2>
            <p className="mt-2 text-sm text-muted">ลองถามใน Workspace ได้ทันทีถ้ามีคีย์ หรือติดตั้ง LCA บนเครื่องของคุณก่อน</p>
          </div>
          <div className="flex flex-wrap gap-3">
            <a
              href={href("new")}
              className="rounded-pill bg-accent px-5 py-2 text-sm font-medium text-accent-fg hover:opacity-90"
            >
              เปิด Workspace
            </a>
            <a
              href={href("download")}
              className="rounded-pill border border-line bg-bg px-5 py-2 text-sm font-medium hover:border-accent"
            >
              ดาวน์โหลด LCA
            </a>
          </div>
        </div>
      </section>
    </main>
  );
}
