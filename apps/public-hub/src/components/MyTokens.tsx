import { useEffect, useState } from "react";
import { checkKey, type KeyCheck } from "../lib/coreApi";
import { activeAccount } from "../lib/accounts";
import { planName } from "../lib/catalog";
import { href } from "../lib/router";
import { QuotaBars } from "./QuotaBars";
import { Card } from "../ui";

/**
 * "Your tokens": the signed-in person's package and how much of it is left, read from the core
 * with the key this browser already holds (whoami). Nothing shows without a key.
 */
export function MyTokens({ coreBase, compact = false }: { coreBase: string | null; compact?: boolean }) {
  const [key] = useState(() => activeAccount()?.webKey ?? null);
  const [me, setMe] = useState<KeyCheck | "checking" | null>(key ? "checking" : null);

  useEffect(() => {
    if (!key) return;
    let live = true;
    checkKey(coreBase, key).then((k) => live && setMe(k));
    return () => {
      live = false;
    };
  }, [coreBase, key]);

  if (me === null) return null;
  const quota = typeof me === "object" && me.kind === "connected" ? me.me.quota : null;
  return (
    <Card as="section" aria-labelledby="my-tokens-h" className="w-full text-left" data-testid="my-tokens">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="my-tokens-h" className="font-sans text-base font-semibold">
          token ของคุณ
        </h2>
        {quota?.plan && (
          <a href={href("packages")} className="text-sm text-accent underline-offset-2 hover:underline">
            แพ็กเกจ {planName(quota.plan.tier)}
          </a>
        )}
      </div>
      <div className="mt-3">
        {me === "checking" && <p className="text-sm text-muted">กำลังอ่านโควตาจากเครื่อง LCA...</p>}
        {quota && <QuotaBars quota={quota} compact={compact} />}
        {typeof me === "object" && !quota && (
          <p className="text-sm text-muted">
            {me.kind === "connected" ? "เครื่องนี้ยังไม่ส่งข้อมูลโควตา" : "อ่านโควตาไม่ได้ตอนนี้ ลองใหม่ภายหลัง"}
          </p>
        )}
      </div>
    </Card>
  );
}
