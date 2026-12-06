import { useEffect, useState } from "react";
import { PILLARS, type TierId } from "../lib/catalog";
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
      <section className="mx-auto max-w-6xl px-4 py-12">
        <ul className="grid gap-4 sm:grid-cols-3">
          {PILLARS.map((p) => (
            <li key={p.title} className="rounded-md border border-line bg-surface p-4 shadow-1">
              <h2 className="font-semibold">{p.title}</h2>
              <p className="mt-2 text-sm text-muted">{p.body}</p>
            </li>
          ))}
        </ul>
      </section>

      <FeatureMatrix />
      <Pricing onChoose={setTier} />
      <AccessForm apiBase={apiBase} tier={tier} onTierChange={setTier} />
    </main>
  );
}
