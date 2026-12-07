import { useState } from "react";
import { ScrollArea } from "../ui";

/** A code block with a Copy button. Copying uses the clipboard only; nothing is sent anywhere. */
export function CodeBlock({ code, label }: { code: string; label?: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false); // clipboard blocked: the text is still selectable
    }
  }

  return (
    <div className="my-3 overflow-hidden rounded-md border border-line bg-surface">
      <div className="flex items-center justify-between border-b border-line px-3 py-1.5 text-xs text-muted">
        <span>{label ?? "code"}</span>
        <button type="button" onClick={copy} className="rounded-sm px-2 py-0.5 hover:bg-bg hover:text-fg">
          <span aria-live="polite">{copied ? "คัดลอกแล้ว" : "คัดลอก"}</span>
        </button>
      </div>
      <ScrollArea label={label ?? "code"}>
        <pre className="p-3 font-mono text-sm">
          <code>{code}</code>
        </pre>
      </ScrollArea>
    </div>
  );
}
