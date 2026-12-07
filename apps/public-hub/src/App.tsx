import { AccessPanel } from "./components/AccessPanel";
import { DevPortal } from "./components/DevPortal";
import { Docs } from "./components/Docs";
import { Download } from "./components/Download";
import { Home } from "./components/Home";
import { Platform } from "./components/Platform";
import { SiteFooter } from "./components/SiteFooter";
import { SiteHeader } from "./components/SiteHeader";
import { Status } from "./components/Status";
import { useId, useState } from "react";
import { Workspace } from "./components/Workspace";
import { coreApiBase } from "./lib/coreApi";
import { saveKey } from "./lib/keyStore";
import { type FxMode, type FxStyle, loadFxMode, loadFxStyle, saveFxMode, saveFxStyle } from "./lib/pixelScene";
import { isHomeRoute, isPlatformRoute, navigate, useRoute } from "./lib/router";
import { subscriptionApiBase } from "./lib/subscriptionApi";
import { UiShowcase } from "./pages/UiShowcase";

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

  const scenerySelect = isHomeRoute(route) ? (
    <ScenerySelect
      value={scenery === "off" ? "off" : style}
      onPick={pickScenery}
      className="hidden max-w-32 text-xs text-muted md:block"
    />
  ) : null;

  return (
    <div className="flex min-h-dvh flex-col bg-bg font-sans text-fg">
      <SiteHeader route={route} extra={scenerySelect} />

      <div className="flex-1">
        {route === "download" && <Download repo={RELEASE_REPO} />}
        {route === "docs" && <Docs coreBase={CORE_API} />}
        {route === "status" && <Status coreBase={CORE_API} />}
        {route === "dev" && <DevPortal coreBase={CORE_API} />}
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
            scenery={scenery}
            sceneryStyle={style}
            section={route === "pricing" ? "pricing" : undefined}
          />
        )}
      </div>

      <SiteFooter>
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
      </SiteFooter>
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
