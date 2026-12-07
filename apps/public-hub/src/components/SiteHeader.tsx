import type { ReactNode } from "react";
import { href, isPlatformRoute, type Route } from "../lib/router";
import { NAV } from "../lib/siteNav";


function current(route: Route, item: Route): "page" | undefined {
  return item === route ? "page" : undefined;
}

export function BrandMark({ className = "" }: { className?: string }) {
  // A small signal-green block with the initial: decoration only (--brand), the name is text.
  return (
    <span
      aria-hidden="true"
      className={`inline-grid size-7 place-items-center rounded-sm bg-brand font-display text-base font-bold text-accent-fg ${className}`}
    >
      L
    </span>
  );
}

interface Props {
  route: Route;
  /** Extra controls on the right (the scenery picker on the home page). */
  extra?: ReactNode;
}

export function SiteHeader({ route, extra }: Props) {
  const linkClass = (item: Route) =>
    `rounded-sm px-2 py-1.5 ${current(route, item) ? "font-medium text-fg" : "text-muted hover:text-fg"}`;

  return (
    <header className="sticky top-0 z-30 border-b border-line bg-bg/95 backdrop-blur supports-[backdrop-filter]:bg-bg/80">
      <nav className="mx-auto flex max-w-6xl items-center gap-4 px-4 py-2.5" aria-label="หลัก">
        <a href={href("home")} className="flex shrink-0 items-center gap-2 font-semibold">
          <BrandMark />
          <span>LCA</span>
        </a>

        <ul className="hidden items-center gap-1 text-sm lg:flex">
          {NAV.map((n) => (
            <li key={n.route}>
              <a href={href(n.route)} aria-current={current(route, n.route)} className={linkClass(n.route)}>
                {n.label}
              </a>
            </li>
          ))}
        </ul>

        <div className="ml-auto flex items-center gap-2 text-sm">
          {extra}
          <a
            href={href("platform/keys")}
            aria-current={isPlatformRoute(route) ? "page" : undefined}
            className="hidden rounded-pill border border-line px-3 py-1.5 text-fg hover:bg-surface sm:inline-block"
          >
            Console / API Keys
          </a>
          <a
            href={href("new")}
            className="rounded-pill bg-accent px-3.5 py-1.5 font-medium whitespace-nowrap text-accent-fg hover:opacity-90"
          >
            ลองใช้ Workspace
          </a>
          {/* phones and tablets: a native disclosure, no script needed to open it */}
          <details className="relative lg:hidden">
            <summary className="cursor-pointer list-none rounded-sm border border-line px-2.5 py-1.5 [&::-webkit-details-marker]:hidden">
              เมนู
            </summary>
            <ul className="absolute right-0 mt-2 grid w-56 gap-0.5 rounded-md border border-line bg-surface-raised p-2 shadow-1">
              {NAV.map((n) => (
                <li key={n.route}>
                  <a
                    href={href(n.route)}
                    aria-current={current(route, n.route)}
                    className={`block ${linkClass(n.route)}`}
                  >
                    {n.label}
                  </a>
                </li>
              ))}
              <li className="mt-1 border-t border-line pt-1">
                <a href={href("platform/keys")} className="block rounded-sm px-2 py-1.5 text-muted hover:text-fg">
                  Console / API Keys
                </a>
              </li>
            </ul>
          </details>
        </div>
      </nav>
    </header>
  );
}
