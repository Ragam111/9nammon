import { type ReactNode, useEffect, useId, useRef } from "react";
import { Button } from "./Button";

/**
 * A panel that slides in from the side (the phone menu). Same native <dialog> as Modal:
 * the page behind is inert, Esc closes, focus returns to the opener.
 */
export function Drawer({
  open,
  onClose,
  title,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      onClose={onClose}
      onClick={(e) => {
        if (e.target === ref.current) onClose(); // a click on the backdrop
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") e.stopPropagation();
      }}
      className="ml-auto mr-0 h-dvh max-h-dvh w-[min(20rem,100%-3rem)] max-w-none border-l border-line bg-surface-raised p-0 text-fg shadow-2 backdrop:bg-fg/40"
    >
      <div className="flex items-center justify-between border-b border-line px-4 py-3">
        <h2 id={titleId} className="text-lg">
          {title}
        </h2>
        <Button variant="ghost" size="sm" onClick={onClose} aria-label="ปิดเมนู">
          ✕
        </Button>
      </div>
      <div className="p-4">{children}</div>
    </dialog>
  );
}
