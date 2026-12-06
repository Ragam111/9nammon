import type { ReactNode } from "react";
import { href } from "../lib/router";
import { FOOTER_COLUMNS } from "../lib/siteNav";
import { BrandMark } from "./SiteHeader";


export function SiteFooter({ children }: { children?: ReactNode }) {
  return (
    <footer className="border-t border-line bg-surface">
      <div className="mx-auto grid max-w-6xl gap-8 px-4 py-10 sm:grid-cols-2 lg:grid-cols-[1.2fr_repeat(4,1fr)]">
        <div>
          <a href={href("home")} className="flex items-center gap-2 font-semibold">
            <BrandMark />
            <span>Local Code Assistant</span>
          </a>
          <p className="mt-3 max-w-xs text-sm text-muted">ผู้ช่วยเขียนโค้ดที่รันบนเครื่องของคุณเอง โค้ดอยู่บนฮาร์ดแวร์ของคุณ</p>
          <p className="mt-3 text-sm">
            <span className="rounded-pill border border-line px-2 py-0.5 text-xs text-muted">ภาษา: ไทย</span>
          </p>
        </div>
        {FOOTER_COLUMNS.map((col) => (
          <nav key={col.title} aria-label={col.title}>
            <h2 className="font-sans text-sm font-semibold">{col.title}</h2>
            <ul className="mt-3 grid gap-2 text-sm">
              {col.links.map((l) => (
                <li key={l.label}>
                  {"route" in l ? (
                    <a href={href(l.route)} className="text-muted hover:text-fg">
                      {l.label}
                    </a>
                  ) : (
                    <a href={l.url} rel="noopener" className="text-muted hover:text-fg">
                      {l.label}
                    </a>
                  )}
                </li>
              ))}
            </ul>
          </nav>
        ))}
      </div>
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-4 text-xs text-muted">
        <p>ราคาเป็นตัวเลขวางแผน ระบบชำระเงินยังไม่เปิด คีย์แบบเสียเงินออกให้ด้วยมือในตอนนี้</p>
        {children}
      </div>
    </footer>
  );
}
