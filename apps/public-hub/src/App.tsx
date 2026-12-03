import { AccessPanel } from "./components/AccessPanel";
import { Download } from "./components/Download";
import { Home } from "./components/Home";
import { Workspace } from "./components/Workspace";
import { coreApiBase } from "./lib/coreApi";
import { saveKey } from "./lib/keyStore";
import { href, navigate, useRoute } from "./lib/router";
import { subscriptionApiBase } from "./lib/subscriptionApi";

const CORE_APP_URL = (import.meta.env.VITE_CORE_APP_URL ?? "").trim();
const CORE_API = coreApiBase(import.meta.env.VITE_CORE_API_URL);
const API_BASE = subscriptionApiBase(import.meta.env.VITE_SUBSCRIPTION_API_URL);
const RELEASE_REPO = (import.meta.env.VITE_RELEASE_REPO ?? "").trim() || "Ragam111/9nammon";

export function App() {
  const route = useRoute();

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
      {route === "home" && <Home apiBase={API_BASE} />}

      <footer className="border-t border-line">
        <p className="mx-auto max-w-5xl px-4 py-6 text-xs text-muted">
          Prices are planning figures. Payment isn't live yet, so paid keys are issued by hand for now.
        </p>
      </footer>
    </div>
  );
}
