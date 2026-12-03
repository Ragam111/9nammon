import { useState } from "react";
import { AccessForm } from "./components/AccessForm";
import { FeatureMatrix } from "./components/FeatureMatrix";
import { Pricing } from "./components/Pricing";
import { PILLARS, type TierId } from "./lib/catalog";
import { subscriptionApiBase } from "./lib/subscriptionApi";

const CORE_APP_URL = (import.meta.env.VITE_CORE_APP_URL ?? "").trim();
const API_BASE = subscriptionApiBase(import.meta.env.VITE_SUBSCRIPTION_API_URL);

export function App() {
  const [tier, setTier] = useState<TierId>("free");

  return (
    <div className="min-h-dvh bg-bg text-fg font-sans">
      <header className="border-b border-line bg-surface">
        <nav className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-4 py-3" aria-label="Main">
          <a href="#top" className="font-semibold">
            Local Code Assistant
          </a>
          <div className="flex items-center gap-4 text-sm">
            <a href="#features" className="text-muted hover:text-fg">
              Features
            </a>
            <a href="#pricing" className="text-muted hover:text-fg">
              Pricing
            </a>
            {CORE_APP_URL && (
              <a
                href={CORE_APP_URL}
                rel="noopener"
                className="rounded-sm bg-accent px-3 py-1.5 font-medium text-accent-fg"
              >
                Open LCA
              </a>
            )}
          </div>
        </nav>
      </header>

      <main id="top">
        <section className="mx-auto max-w-5xl px-4 py-16">
          <h1 className="max-w-2xl text-4xl font-semibold leading-tight">
            An AI coding assistant that runs on your own machine.
          </h1>
          <p className="mt-4 max-w-2xl text-lg text-muted">
            LCA runs local models through Ollama, keeps your code on your hardware, and lets you reach your node from
            anywhere with one Access Key.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <a href="#get-access" className="rounded-sm bg-accent px-4 py-2 font-medium text-accent-fg">
              Get an Access Key
            </a>
            <a href="#pricing" className="rounded-sm border border-line px-4 py-2 font-medium">
              See pricing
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
        </section>

        <FeatureMatrix />
        <Pricing onChoose={setTier} />
        <AccessForm apiBase={API_BASE} tier={tier} onTierChange={setTier} />
      </main>

      <footer className="border-t border-line">
        <p className="mx-auto max-w-5xl px-4 py-6 text-xs text-muted">
          Prices are planning figures. Payment isn't live yet, so paid keys are issued by hand for now.
        </p>
      </footer>
    </div>
  );
}
