import { createContext, type ReactNode, useContext, useEffect, useMemo, useState } from "react";
import { checkHealth, type NodeHealth } from "../lib/coreApi";
import { clearKey, loadKey, saveKey } from "../lib/keyStore";
import { href, isPlatformRoute, navigate, type Route } from "../lib/router";
import { FOOTER_COLUMNS, NAV } from "../lib/siteNav";
import { BrandMark, Button, ButtonLink, cx, Drawer } from "../ui";
import { NodeStatus } from "./NodeStatus";
import { SignInDialog } from "./SignInDialog";

interface Props {
  route: Route;
  coreBase: string | null;
  /** Extra header controls (the scenery picker on the home page). */
  extra?: ReactNode;
  /** Extra footer controls. */
  footerExtra?: ReactNode;
  children: ReactNode;
}

export interface Session {
  health: NodeHealth | "checking";
  configured: boolean;
  signedIn: boolean;
  /** Open the sign-in dialog (header button, home connect box). */
  openSignIn: () => void;
}

const SessionContext = createContext<Session>({
  health: "checking",
  configured: false,
  signedIn: false,
  openSignIn: () => {},
});

/** Node status and sign-in state for pages inside SiteLayout. */
export const useSession = (): Session => useContext(SessionContext);

/** Header, page, footer for every page except the Workspace (which owns the whole viewport). */
export function SiteLayout({ route, coreBase, extra, footerExtra, children }: Props) {
  const [health, setHealth] = useState<NodeHealth | "checking">("checking");
  const [signedIn, setSignedIn] = useState(() => loadKey() !== null);
  const [signIn, setSignIn] = useState(false);
  const [menu, setMenu] = useState(false);

  // One public status check per visit (no key is sent), shared by the header and the dialog.
  useEffect(() => {
    let live = true;
    checkHealth(coreBase).then((h) => live && setHealth(h));
    return () => {
      live = false;
    };
  }, [coreBase]);

  // Following a link in the phone menu closes it.
  // biome-ignore lint/correctness/useExhaustiveDependencies: close on every route change
  useEffect(() => setMenu(false), [route]);

  const session = useMemo<Session>(
    () => ({ health, configured: coreBase !== null, signedIn, openSignIn: () => setSignIn(true) }),
    [health, coreBase, signedIn],
  );

  const signOut = () => {
    clearKey();
    setSignedIn(false);
  };

  const navLink = (r: Route, label: string, block = false) => (
    <a
      href={href(r)}
      aria-current={r === route ? "page" : undefined}
      className={cx(
        "rounded-sm px-2.5 py-2",
        block && "flex min-h-11 items-center",
        r === route ? "font-semibold text-fg" : "text-muted hover:text-fg",
      )}
    >
      {label}
    </a>
  );

  return (
    <div className="flex min-h-dvh flex-col bg-bg font-sans text-fg">
      {/* a button, not a #main link: the hash is the router */}
      <button
        type="button"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-surface-raised focus:px-3 focus:py-2"
        onClick={() => document.getElementById("main")?.focus()}
      >
        ข้ามไปที่เนื้อหา
      </button>
      <header className="sticky top-0 z-30 border-b border-line bg-bg/95 backdrop-blur supports-[backdrop-filter]:bg-bg/80">
        <nav aria-label="หลัก" className="mx-auto flex max-w-6xl items-center gap-3 px-4 py-2">
          <a href={href("home")} className="flex min-h-11 shrink-0 items-center gap-2 font-display font-bold">
            <BrandMark />
            <span>LCA</span>
          </a>
          <ul className="hidden items-center text-sm lg:flex">
            {NAV.map((n) => (
              <li key={n.route}>{navLink(n.route, n.label)}</li>
            ))}
          </ul>

          <div className="ml-auto flex items-center gap-2 text-sm">
            {extra}
            <span className="hidden sm:inline-flex">
              <NodeStatus health={health} configured={coreBase !== null} />
            </span>
            <ButtonLink
              href={href("platform/keys")}
              variant="ghost"
              size="sm"
              aria-current={isPlatformRoute(route) ? "page" : undefined}
              className="hidden md:inline-flex"
            >
              Console
            </ButtonLink>
            {signedIn ? (
              <>
                <Button variant="secondary" size="sm" onClick={signOut} className="hidden sm:inline-flex">
                  ออกจากระบบ
                </Button>
                <ButtonLink href={href("new")} size="sm">
                  เปิด Workspace
                </ButtonLink>
              </>
            ) : (
              <Button size="sm" onClick={() => setSignIn(true)}>
                เข้าสู่ระบบ
              </Button>
            )}
            <Button
              variant="secondary"
              size="sm"
              className="lg:hidden"
              aria-haspopup="dialog"
              aria-expanded={menu}
              onClick={() => setMenu(true)}
            >
              เมนู
            </Button>
          </div>
        </nav>
      </header>

      <Drawer open={menu} onClose={() => setMenu(false)} title="เมนู">
        <ul className="grid gap-1">
          {NAV.map((n) => (
            <li key={n.route}>{navLink(n.route, n.label, true)}</li>
          ))}
          <li className="mt-2 border-t border-line pt-2">{navLink("platform/keys", "Console / API Keys", true)}</li>
          {signedIn && (
            <li>
              <button type="button" onClick={signOut} className="flex min-h-11 w-full items-center px-2.5 text-muted hover:text-fg">
                ออกจากระบบ
              </button>
            </li>
          )}
        </ul>
        <div className="mt-4 border-t border-line pt-4">
          <NodeStatus health={health} configured={coreBase !== null} />
        </div>
      </Drawer>

      <SignInDialog
        open={signIn}
        onClose={() => setSignIn(false)}
        coreBase={coreBase}
        health={health}
        onSignedIn={(key, remember) => {
          saveKey(key, remember);
          setSignedIn(true);
          setSignIn(false);
          navigate("new");
        }}
      />

      <div id="main" tabIndex={-1} className="flex-1 outline-none">
        <SessionContext.Provider value={session}>{children}</SessionContext.Provider>
      </div>

      <SiteFooter extra={footerExtra} />
    </div>
  );
}

function SiteFooter({ extra }: { extra?: ReactNode }) {
  return (
    <footer className="border-t border-line bg-surface">
      <div className="mx-auto grid max-w-6xl gap-8 px-4 py-12 sm:grid-cols-2 lg:grid-cols-[1.3fr_repeat(4,1fr)]">
        <div>
          <a href={href("home")} className="flex items-center gap-2 font-display font-bold">
            <BrandMark />
            <span>Local Code Assistant</span>
          </a>
          <p className="mt-3 max-w-xs text-sm text-muted">ผู้ช่วยเขียนโค้ดที่รันบนเครื่องของคุณเอง โค้ดอยู่บนฮาร์ดแวร์ของคุณ</p>
        </div>
        {FOOTER_COLUMNS.map((col) => (
          <nav key={col.title} aria-label={col.title}>
            <h2 className="font-sans text-sm font-semibold">{col.title}</h2>
            <ul className="mt-3 grid gap-1 text-sm">
              {col.links.map((l) => (
                <li key={l.label}>
                  <a
                    href={"route" in l ? href(l.route) : l.url}
                    rel={"route" in l ? undefined : "noopener"}
                    className="inline-flex min-h-8 items-center text-muted hover:text-fg"
                  >
                    {l.label}
                  </a>
                </li>
              ))}
            </ul>
          </nav>
        ))}
      </div>
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-4 text-xs text-muted">
        <p>ราคาเป็นตัวเลขวางแผน ระบบชำระเงินยังไม่เปิด คีย์แบบเสียเงินออกให้ด้วยมือในตอนนี้</p>
        {extra}
      </div>
    </footer>
  );
}
