import { AccessPanel } from "./components/AccessPanel";
import { Download } from "./components/Download";
import { Home } from "./components/Home";
import { useId, useState } from "react";
import { Workspace } from "./components/Workspace";
import { coreApiBase } from "./lib/coreApi";
import { saveKey } from "./lib/keyStore";
import { type FxMode, type FxStyle, loadFxMode, loadFxStyle, saveFxMode, saveFxStyle } from "./lib/pixelScene";
import { href, navigate, useRoute } from "./lib/router";
import { subscriptionApiBase } from "./lib/subscriptionApi";

const CORE_APP_URL = (import.meta.env.VITE_CORE_APP_URL ?? "").trim();
const CORE_API = coreApiBase(import.meta.env.VITE_CORE_API_URL);
const API_BASE = subscriptionApiBase(import.meta.env.VITE_SUBSCRIPTION_API_URL);
const RELEASE_REPO = (import.meta.env.VITE_RELEASE_REPO ?? "").trim() || "Ragam111/9nammon";

export function App() {
  const route = useRoute();
  const sceneryId = useId();
  const [scenery, setScenery] = useState<FxMode>(() => loadFxMode());
  const [style, setStyle] = useState<FxStyle>(() => loadFxStyle());
  const setMode = (mode: FxMode) => {
    saveFxMode(mode);
    setScenery(mode);
  };
  const pickScenery = (v: FxStyle | "off") => {
    if (v === "off") return setMode("off");
    saveFxStyle(v);
    setStyle(v);
    if (scenery === "off") setMode("intro");
  };

  // The workspace owns the whole viewport (sidebar + chat), like a chat app.
  if (route === "new") return <Workspace coreBase={CORE_API} coreAppUrl={CORE_APP_URL} />;

  return (
    <div className="min-h-dvh bg-bg text-fg font-sans">
      <header className="border-b border-line bg-surface">
        <nav className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-4 py-3" aria-label="Main">
          <a href={href("home")} className="font-semibold">
            Local Code Assistant
          </a>
          <div className="flex items-center gap-4 text-sm">
            {route === "home" && (
              <ScenerySelect
                value={scenery === "off" ? "off" : style}
                onPick={pickScenery}
                className="hidden max-w-28 text-xs text-muted sm:block"
              />
            )}
            <a href="#features" className="hidden text-muted hover:text-fg sm:inline">
              Features
            </a>
            <a href="#pricing" className="hidden text-muted hover:text-fg sm:inline">
              Pricing
            </a>
            <a
              href={href("download")}
              aria-current={route === "download" ? "page" : undefined}
              className="text-muted hover:text-fg"
            >
              Download
            </a>
            <a href={href("new")} className="rounded-sm bg-accent px-3 py-1.5 font-medium text-accent-fg">
              Open workspace
            </a>
          </div>
        </nav>
      </header>

      {route === "download" && <Download repo={RELEASE_REPO} />}
      {route === "access" && (
        <AccessPanel
          coreBase={CORE_API}
          onConnected={(key, remember) => {
            saveKey(key, remember);
            navigate("new"); // one forward step; the workspace never sends people back here
          }}
        />
      )}
      {route === "home" && <Home apiBase={API_BASE} scenery={scenery} sceneryStyle={style} />}

      <footer className="border-t border-line">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-6 text-xs text-muted">
          <p>Prices are planning figures. Payment isn't live yet, so paid keys are issued by hand for now.</p>
          <p className="flex items-center gap-2">
            {/* phones: the header has no room, so the picker lives here */}
            <ScenerySelect
              value={scenery === "off" ? "off" : style}
              onPick={pickScenery}
              className="text-fg sm:hidden"
            />
            {scenery !== "off" && (
              <>
              <label htmlFor={sceneryId}>Motion</label>
              <select
                id={sceneryId}
                value={scenery}
                onChange={(e) => setMode(e.target.value as FxMode)}
                className="rounded-sm border border-line bg-surface px-2 py-1 text-fg"
              >
                <option value="intro">Intro once</option>
                <option value="live">Live</option>
              </select>
              </>
            )}
          </p>
        </div>
      </footer>
    </div>
  );
}

function ScenerySelect({
  value,
  onPick,
  className,
}: {
  value: FxStyle | "off";
  onPick: (v: FxStyle | "off") => void;
  className: string;
}) {
  return (
    <select
      aria-label="Background scenery"
      title="Background scenery (off by default)"
      value={value}
      onChange={(e) => onPick(e.target.value as FxStyle | "off")}
      className={`rounded-sm border border-line bg-surface px-1.5 py-1 ${className}`}
    >
      <option value="off">Scenery: off</option>
      <option value="nature">Pixel nature</option>
      <option value="cosmic">Cosmic stars</option>
      <option value="ascii">ASCII field</option>
    </select>
  );
}
