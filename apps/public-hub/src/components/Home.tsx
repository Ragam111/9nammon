import { useEffect, useState } from "react";
import { PILLARS, type TierId } from "../lib/catalog";
import type { FxMode, FxStyle } from "../lib/pixelScene";
import { href } from "../lib/router";
import { AccessForm } from "./AccessForm";
import { FeatureMatrix } from "./FeatureMatrix";
import { PixelBackdrop } from "./PixelBackdrop";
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
      <section className="relative isolate overflow-hidden">
        <PixelBackdrop mode={scenery} style={sceneryStyle} />
        <div className="mx-auto max-w-5xl px-4 py-16">
        <h1 className="max-w-2xl text-4xl font-semibold leading-tight">
          An AI coding assistant that runs on your own machine.
        </h1>
        <p className="mt-4 max-w-2xl text-lg text-muted">
          LCA runs local models through Ollama, keeps your code on your hardware, and lets you reach your node from
          anywhere with one Access Key.
        </p>
        <div className="mt-8 flex flex-wrap gap-3">
          <a href={href("new")} className="rounded-sm bg-accent px-4 py-2 font-medium text-accent-fg">
            Open the workspace
          </a>
          <a href={href("download")} className="rounded-sm border border-line px-4 py-2 font-medium">
            Download LCA
          </a>
          <a href="#get-access" className="rounded-sm border border-line px-4 py-2 font-medium">
            Get an Access Key
          </a>
        </div>
        <ul className="mt-12 grid gap-4 sm:grid-cols-3">
          {PILLARS.map((p) => (
            <li key={p.title} className="rounded-md border border-line bg-surface p-4 shadow-1">
              <h2 className="font-semibold">{p.title}</h2>
              <p className="mt-2 text-sm text-muted">{p.body}</p>
            </li>
          ))}
        </ul>
        </div>
      </section>

      <FeatureMatrix />
      <Pricing onChoose={setTier} />
      <AccessForm apiBase={apiBase} tier={tier} onTierChange={setTier} />
    </main>
  );
}
