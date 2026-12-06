import { useEffect, useState } from "react";
import {
  detectPlatform,
  formatSize,
  latestRelease,
  PLATFORMS,
  type PlatformId,
  type ReleaseState,
  releasesPage,
} from "../lib/releases";

interface Props {
  repo: string;
}

export function Download({ repo }: Props) {
  const [state, setState] = useState<ReleaseState | null>(null);
  const [attempt, setAttempt] = useState(0);
  const mine: PlatformId | null = detectPlatform(
    globalThis.navigator?.userAgent ?? "",
    (globalThis.navigator as { userAgentData?: { platform?: string } } | undefined)?.userAgentData?.platform ?? "",
  );

  // biome-ignore lint/correctness/useExhaustiveDependencies: attempt is the "Try again" trigger
  useEffect(() => {
    let live = true;
    setState(null);
    latestRelease(repo).then((s) => live && setState(s));
    return () => {
      live = false;
    };
  }, [repo, attempt]);

  const ordered = [...PLATFORMS].sort((a, b) => Number(b.id === mine) - Number(a.id === mine));

  return (
    <main className="mx-auto max-w-5xl px-4 py-12">
      <h1 className="text-3xl">ดาวน์โหลด LCA</h1>
      <p className="mt-2 max-w-2xl text-muted">
        LCA Desktop รวมแอปและเซิร์ฟเวอร์บนเครื่องไว้ในไฟล์เดียว ถ้าต้องการคำตอบแบบส่วนตัวและออฟไลน์ ให้ติดตั้ง{" "}
        <a href="https://ollama.com/download" rel="noopener noreferrer" className="underline">
          Ollama
        </a>{" "}
        ด้วย
      </p>

      {state === null && (
        <p className="mt-8 text-muted" role="status">
          กำลังหารุ่นล่าสุด…
        </p>
      )}

      {state?.kind === "error" && (
        <div className="mt-8 rounded-md bg-warn-bg p-4 text-warn" role="alert">
          <p>{state.message}</p>
          <div className="mt-3 flex flex-wrap gap-3">
            <button
              type="button"
              onClick={() => setAttempt((n) => n + 1)}
              className="rounded-sm border border-line bg-surface px-3 py-1.5 text-fg"
            >
              ลองอีกครั้ง
            </button>
            <a href={releasesPage(repo)} rel="noopener noreferrer" className="px-1 py-1.5 underline">
              เปิดหน้ารุ่นทั้งหมด
            </a>
          </div>
        </div>
      )}

      {state?.kind === "none" && (
        <div className="mt-8 rounded-md bg-surface-2 p-4" role="status">
          <p>ยังไม่มีรุ่นที่เผยแพร่ ไฟล์จะขึ้นที่นี่ทันทีที่ออกรุ่นแรก</p>
          <a href={releasesPage(repo)} rel="noopener noreferrer" className="mt-2 inline-block underline">
            ติดตามหน้ารุ่นทั้งหมด
          </a>
        </div>
      )}

      {state?.kind === "ok" && (
        <>
          <p className="mt-6 text-sm text-muted">
            รุ่นล่าสุด <span className="font-medium text-fg">{state.tag}</span>
            {state.published && <> · เผยแพร่ {new Date(state.published).toLocaleDateString("th-TH")}</>}
            {state.url && (
              <>
                {" · "}
                <a href={state.url} rel="noopener noreferrer" className="underline">
                  บันทึกรุ่น
                </a>
              </>
            )}
          </p>
          <ul className="mt-6 grid gap-4 sm:grid-cols-2">
            {ordered.map((p) => {
              const asset = state.assets.find((a) => a.platform === p.id);
              return (
                <li
                  key={p.id}
                  className={`flex flex-col rounded-lg border bg-surface-raised p-4 shadow-1 ${p.id === mine ? "border-accent" : "border-line"}`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="font-semibold">{p.label}</h2>
                    {p.id === mine && (
                      <span className="rounded-full bg-accent-weak px-2 py-0.5 text-xs text-accent">ระบบของคุณ</span>
                    )}
                  </div>
                  <p className="mt-1 text-sm text-muted">{p.note}</p>
                  <div className="mt-4 flex-1" />
                  {asset ? (
                    <a
                      href={asset.url}
                      rel="noopener noreferrer"
                      className="rounded-pill bg-accent px-4 py-2 text-center font-medium text-accent-fg hover:opacity-90"
                    >
                      ดาวน์โหลด {asset.name}
                      {asset.size ? ` (${formatSize(asset.size)})` : ""}
                    </a>
                  ) : (
                    <p className="rounded-sm bg-surface-2 px-4 py-2 text-center text-sm text-muted">
                      ยังไม่มีใน {state.tag}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
          <p className="mt-6 text-sm text-muted">
            Windows อาจเตือนว่าไฟล์มาจากผู้เผยแพร่ที่ไม่รู้จัก (ไฟล์ยังไม่ได้ลงนามโค้ด) ให้กด More info แล้ว Run anyway
            ส่วน macOS ครั้งแรกให้คลิกขวาที่แอปแล้วเลือก Open
          </p>
        </>
      )}
    </main>
  );
}
