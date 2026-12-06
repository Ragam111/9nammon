import { useState } from "react";
import { chatSnippets, type DocBlock, docSections, REPO_URL } from "../lib/docs";
import { CodeBlock } from "./CodeBlock";

function Block({ block }: { block: DocBlock }) {
  if ("p" in block) return <p className="mt-3 text-muted">{block.p}</p>;
  if ("list" in block)
    return (
      <ul className="mt-3 grid list-disc gap-1.5 pl-5 text-muted">
        {block.list.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    );
  return <CodeBlock code={block.code} label={block.lang} />;
}

/** #/docs: short Thai guides in the hub, with the full docs one click away on GitHub. */
export function Docs({ coreBase }: { coreBase: string | null }) {
  const snippets = chatSnippets(coreBase);
  const sections = docSections(coreBase);
  const [lang, setLang] = useState<(typeof snippets)[number]["lang"]>("curl");
  const shown = snippets.find((s) => s.lang === lang) ?? snippets[0];

  return (
    <main className="mx-auto grid max-w-6xl gap-10 px-4 py-12 grid-cols-[minmax(0,1fr)] lg:grid-cols-[13rem_minmax(0,1fr)]">
      <nav aria-label="หัวข้อในคู่มือ" className="lg:sticky lg:top-20 lg:self-start">
        <p className="text-xs font-semibold tracking-wide text-muted uppercase">คู่มือ</p>
        <ul className="mt-3 flex flex-wrap gap-2 text-sm lg:grid lg:gap-1">
          {sections.map((s) => (
            <li key={s.id}>
              {/* the hash holds the route, so these scroll instead of linking */}
              <button
                type="button"
                onClick={() => document.getElementById(s.id)?.scrollIntoView({ behavior: "smooth" })}
                className="block w-full rounded-sm px-2 py-1 text-left text-muted hover:bg-surface hover:text-fg"
              >
                {s.title}
              </button>
            </li>
          ))}
        </ul>
      </nav>

      <article className="min-w-0 max-w-3xl">
        <h1 className="text-3xl">คู่มือการใช้งาน</h1>
        <p className="mt-3 text-muted">สรุปสั้นๆ ในหน้านี้ ฉบับเต็มอยู่ในโฟลเดอร์ docs บน GitHub</p>
        <p className="mt-4">
          <a
            href={`${REPO_URL}/tree/main/docs`}
            rel="noopener"
            className="inline-block rounded-pill border border-line bg-surface-raised px-4 py-1.5 text-sm font-medium hover:border-accent"
          >
            เปิดเอกสารทั้งหมดบน GitHub ↗
          </a>
        </p>

        {sections.map((s) => (
          <section key={s.id} id={s.id} aria-labelledby={`${s.id}-h`} className="mt-12 scroll-mt-20">
            <h2 id={`${s.id}-h`} className="text-2xl">
              {s.title}
            </h2>
            {s.blocks.map((b, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: static content, order never changes
              <Block key={i} block={b} />
            ))}
            {s.id === "api" && (
              <div className="mt-4">
                <div role="tablist" aria-label="ภาษาตัวอย่าง" className="flex gap-1">
                  {snippets.map((sn) => (
                    <button
                      key={sn.lang}
                      type="button"
                      role="tab"
                      aria-selected={sn.lang === lang}
                      onClick={() => setLang(sn.lang)}
                      className={`rounded-pill px-3 py-1 text-sm ${
                        sn.lang === lang ? "bg-fg text-bg" : "text-muted hover:text-fg"
                      }`}
                    >
                      {sn.label}
                    </button>
                  ))}
                </div>
                <CodeBlock code={shown.code} label={shown.label} />
                <p className="text-xs text-muted">แทน lca_f_xxxxxxxx ด้วยคีย์ของคุณ อย่าใส่คีย์จริงลงในโค้ดที่แชร์</p>
              </div>
            )}
            {s.more && (
              <p className="mt-4 text-sm">
                <a href={s.more.url} rel="noopener" className="text-accent underline underline-offset-2">
                  {s.more.label} ↗
                </a>
              </p>
            )}
          </section>
        ))}
      </article>
    </main>
  );
}
