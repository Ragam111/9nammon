import { createContext, type ReactNode, useContext, useEffect, useMemo, useState } from "react";
import { PleaseWait } from "../components/PleaseWait";
import {
  activeAccount,
  loadAccounts,
  setActiveAccount,
  signOutAccount,
  type StoredAccount,
} from "../lib/accounts";
import { accountConfig, checkHealth, googleStartUrl, type NodeHealth, type SignInReturn } from "../lib/coreApi";
import { clearKey, loadKey, saveKey } from "../lib/keyStore";
import { href, isPlatformRoute, navigate, type Route } from "../lib/router";
import { FOOTER_COLUMNS, NAV } from "../lib/siteNav";
import { Badge, BrandMark, Button, ButtonLink, cx, Drawer, Modal } from "../ui";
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
  /** The active Google account on this browser (F5b), or null. */
  account: StoredAccount | null;
  /** The node says Google sign-in is switched on (accountConfig in coreApi). */
  googleReady: boolean;
  /** Open the sign-in dialog (header button, home connect box). */
  openSignIn: () => void;
  /** Show "โปรดรอสักครู่..." and go to Google; back at #/signin, then the Console or Workspace. */
  startGoogle: (back: SignInReturn) => void;
  /** The account was signed out by the core (401): forget it here. */
  dropAccount: () => void;
}

const SessionContext = createContext<Session>({
  health: "checking",
  configured: false,
  signedIn: false,
  account: null,
  googleReady: false,
  openSignIn: () => {},
  startGoogle: () => {},
  dropAccount: () => {},
});

/** Node status and sign-in state for pages inside SiteLayout. */
export const useSession = (): Session => useContext(SessionContext);

/** Header, page, footer for every page except the Workspace (which owns the whole viewport). */
export function SiteLayout({ route, coreBase, extra, footerExtra, children }: Props) {
  const [health, setHealth] = useState<NodeHealth | "checking">("checking");
  const [signedIn, setSignedIn] = useState(() => loadKey() !== null);
  const [account, setAccount] = useState<StoredAccount | null>(() => activeAccount());
  const [googleReady, setGoogleReady] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const [signIn, setSignIn] = useState(false);
  const [accountsOpen, setAccountsOpen] = useState(false);
  const [menu, setMenu] = useState(false);

  // One public status check per visit (no key is sent), shared by the header and the dialog.
  useEffect(() => {
    let live = true;
    checkHealth(coreBase).then((h) => live && setHealth(h));
    accountConfig(coreBase).then((c) => live && setGoogleReady(c.kind === "ok" && c.value.google));
    return () => {
      live = false;
    };
  }, [coreBase]);

  // Following a link in the phone menu closes it.
  // It also re-reads who is signed in: #/signin saves the account, then moves on.
  // biome-ignore lint/correctness/useExhaustiveDependencies: run on every route change
  useEffect(() => {
    setMenu(false);
    setAccount(activeAccount());
    setSignedIn(loadKey() !== null);
  }, [route]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: applyAccount only sets state
  const session = useMemo<Session>(
    () => ({
      health,
      configured: coreBase !== null,
      signedIn,
      account,
      googleReady,
      openSignIn: () => setSignIn(true),
      startGoogle: (back) => {
        const url = googleStartUrl(coreBase, back);
        if (!url) return;
        setSignIn(false);
        setLeaving(true);
        globalThis.location.assign(url);
      },
      dropAccount: () => {
        if (!account) return;
        void signOutAccount(coreBase, account).then(applyAccount);
      },
    }),
    [health, coreBase, signedIn, account, googleReady],
  );

  /** Make `next` the active account here, and its Web Chat key the Workspace's key. */
  function applyAccount(next: StoredAccount | null) {
    setAccount(next);
    if (next?.webKey) saveKey(next.webKey, true);
    else clearKey();
    setSignedIn(next?.webKey != null);
  }

  const signOut = async () => {
    setAccountsOpen(false);
    if (account) return applyAccount(await signOutAccount(coreBase, account));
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
            {account ? (
              <>
                <Button
                  variant="secondary"
                  size="sm"
                  aria-haspopup="dialog"
                  onClick={() => setAccountsOpen(true)}
                  className="hidden max-w-44 sm:inline-flex"
                  title={account.email}
                >
                  <span className="truncate">{account.name}</span>
                </Button>
                <ButtonLink href={href("new")} size="sm">
                  เปิด Workspace
                </ButtonLink>
              </>
            ) : signedIn ? (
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
          {account && (
            <li>
              <button
                type="button"
                onClick={() => {
                  setMenu(false);
                  setAccountsOpen(true);
                }}
                className="flex min-h-11 w-full items-center px-2.5 text-muted hover:text-fg"
              >
                บัญชี: {account.name}
              </button>
            </li>
          )}
          {(signedIn || account) && (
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
        googleReady={googleReady}
        onGoogle={() => session.startGoogle(isPlatformRoute(route) ? "console" : "workspace")}
        onSignedIn={(key, remember) => {
          saveKey(key, remember);
          setSignedIn(true);
          setSignIn(false);
          navigate("new");
        }}
      />

      <AccountMenu
        open={accountsOpen}
        onClose={() => setAccountsOpen(false)}
        active={account}
        googleReady={googleReady}
        onSwitch={(username) => {
          setAccountsOpen(false);
          applyAccount(setActiveAccount(username));
        }}
        onAdd={() => session.startGoogle(isPlatformRoute(route) ? "console" : "workspace")}
        onSignOut={signOut}
      />

      {leaving && <PleaseWait />}

      <div id="main" tabIndex={-1} className="flex-1 outline-none">
        <SessionContext.Provider value={session}>{children}</SessionContext.Provider>
      </div>

      <SiteFooter extra={footerExtra} />
    </div>
  );
}

/** Google accounts signed in on this browser: switch, add another, sign the active one out. */
function AccountMenu({
  open,
  onClose,
  active,
  googleReady,
  onSwitch,
  onAdd,
  onSignOut,
}: {
  open: boolean;
  onClose: () => void;
  active: StoredAccount | null;
  googleReady: boolean;
  onSwitch: (username: string) => void;
  onAdd: () => void;
  onSignOut: () => void;
}) {
  const accounts = open ? loadAccounts() : [];
  return (
    <Modal open={open} onClose={onClose} title="บัญชี Google">
      <ul className="grid gap-2" aria-label="บัญชีที่เข้าสู่ระบบไว้">
        {accounts.map((a) => (
          <li key={a.username} className="flex items-center justify-between gap-3 rounded-md border border-line p-3">
            <div className="min-w-0">
              <p className="truncate font-medium">{a.name}</p>
              <p className="truncate text-sm text-muted">{a.email}</p>
            </div>
            {a.username === active?.username ? (
              <Badge tone="accent">ใช้อยู่</Badge>
            ) : (
              <Button variant="secondary" size="sm" onClick={() => onSwitch(a.username)} aria-label={`สลับไปใช้ ${a.email}`}>
                สลับไปใช้
              </Button>
            )}
          </li>
        ))}
      </ul>
      <div className="mt-4 grid gap-2">
        <Button variant="secondary" onClick={onAdd} disabled={!googleReady}>
          + เพิ่มบัญชี Google
        </Button>
        <Button variant="ghost" onClick={onSignOut}>
          ออกจากระบบ{active ? ` (${active.email})` : ""}
        </Button>
      </div>
      <p className="mt-3 text-xs text-muted">
        เก็บได้สูงสุด 5 บัญชีในเบราว์เซอร์นี้ ออกจากระบบจะเพิกถอนคีย์ Web Chat ที่เบราว์เซอร์นี้สร้างไว้ให้บัญชีนั้น
      </p>
    </Modal>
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
