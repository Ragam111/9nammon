import { lazy, Suspense, useId, useState } from "react";
import { coreApiBase } from "./lib/coreApi";
import { saveKey } from "./lib/keyStore";
import { type FxMode, type FxStyle, loadFxMode, loadFxStyle, saveFxMode, saveFxStyle } from "./lib/pixelScene";
import { isHomeRoute, isPlatformRoute, navigate, useRoute } from "./lib/router";
import { subscriptionApiBase } from "./lib/subscriptionApi";
import { SiteLayout } from "./layouts/SiteLayout";
import { Home } from "./pages/Home";

// Only the home page ships in the first bundle; every other route is its own chunk, fetched
// when someone opens it. Keeps the first load small on low-end phones and laptops.
const AccessPanel = lazy(() => import("./components/AccessPanel").then((m) => ({ default: m.AccessPanel })));
const DevPortal = lazy(() => import("./components/DevPortal").then((m) => ({ default: m.DevPortal })));
const Docs = lazy(() => import("./components/Docs").then((m) => ({ default: m.Docs })));
const Download = lazy(() => import("./components/Download").then((m) => ({ default: m.Download })));
const Packages = lazy(() => import("./components/Packages").then((m) => ({ default: m.Packages })));
const Platform = lazy(() => import("./components/Platform").then((m) => ({ default: m.Platform })));
const Status = lazy(() => import("./components/Status").then((m) => ({ default: m.Status })));
const SignIn = lazy(() => import("./pages/SignIn").then((m) => ({ default: m.SignIn })));
const UiShowcase = lazy(() => import("./pages/UiShowcase").then((m) => ({ default: m.UiShowcase })));
const Workspace = lazy(() => import("./pages/Workspace").then((m) => ({ default: m.Workspace })));

/** Keeps the footer below the fold while a route chunk loads, so it does not jump into view and back. */
const routeFallback = <div className="min-h-screen" aria-busy="true" />;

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
  if (route === "new")
    return (
      <Suspense fallback={null}>
        <Workspace coreBase={CORE_API} coreAppUrl={CORE_APP_URL} />
      </Suspense>
    );

  const scenerySelect = isHomeRoute(route) ? (
    <ScenerySelect
      value={scenery === "off" ? "off" : style}
      onPick={pickScenery}
      className="hidden max-w-32 text-xs text-muted md:block"
    />
  ) : null;

  const footerControls = (
    <p className="flex items-center gap-2">
      {/* phones: the header has no room, so the picker lives here */}
      {isHomeRoute(route) && (
        <ScenerySelect value={scenery === "off" ? "off" : style} onPick={pickScenery} className="text-fg md:hidden" />
      )}
      {scenery !== "off" && (
        <>
          <label htmlFor={sceneryId}>การเคลื่อนไหว</label>
          <select
            id={sceneryId}
            value={scenery}
            onChange={(e) => setMode(e.target.value as FxMode)}
            className="rounded-sm border border-line bg-surface px-2 py-1 text-fg"
          >
            <option value="intro">เล่นครั้งเดียว</option>
            <option value="live">เล่นต่อเนื่อง</option>
          </select>
        </>
      )}
    </p>
  );

  return (
    <SiteLayout route={route} coreBase={CORE_API} extra={scenerySelect} footerExtra={footerControls}>
      <Suspense fallback={routeFallback}>
      {route === "download" && <Download repo={RELEASE_REPO} />}
      {route === "docs" && <Docs coreBase={CORE_API} />}
      {route === "status" && <Status coreBase={CORE_API} />}
      {route === "dev" && <DevPortal coreBase={CORE_API} />}
      {route === "signin" && <SignIn coreBase={CORE_API} />}
      {route === "packages" && <Packages coreBase={CORE_API} />}
      {route === "ui" && <UiShowcase />}
      {isPlatformRoute(route) && <Platform route={route} coreBase={CORE_API} />}
      {route === "access" && (
        <AccessPanel
          coreBase={CORE_API}
          onConnected={(key, remember) => {
            saveKey(key, remember);
            navigate("new"); // one forward step; the workspace never sends people back here
          }}
        />
      )}
      {isHomeRoute(route) && (
        <Home
          apiBase={API_BASE}
          coreBase={CORE_API}
          scenery={scenery}
          sceneryStyle={style}
          section={route === "pricing" ? "pricing" : undefined}
        />
      )}
      </Suspense>
    </SiteLayout>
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
      aria-label="ฉากพื้นหลัง"
      title="ฉากพื้นหลัง (ปิดไว้เป็นค่าเริ่มต้น)"
      value={value}
      onChange={(e) => onPick(e.target.value as FxStyle | "off")}
      className={`rounded-sm border border-line bg-surface px-1.5 py-1 ${className}`}
    >
      <option value="off">ฉาก: ปิด</option>
      <option value="nature">ธรรมชาติพิกเซล</option>
      <option value="cosmic">ดวงดาว</option>
      <option value="ascii">ทุ่ง ASCII</option>
    </select>
  );
}
