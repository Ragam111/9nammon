import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useReducer, useRef } from "react";
import { Button } from "./Button";
import { cx, TOAST_MS, type Toast, type ToastTone, toastReducer, toastStays } from "./logic";

type Notify = (text: string, tone?: ToastTone) => void;
const ToastContext = createContext<Notify>(() => {});

/** Show a short message ("คัดลอกแล้ว", "บันทึกไม่สำเร็จ"). Needs <ToastProvider> above. */
export const useToast = (): Notify => useContext(ToastContext);

const TONES: Record<ToastTone, string> = {
  ok: "border-ok/40 text-ok",
  warn: "border-warn/40 text-warn",
  bad: "border-bad/40 text-bad",
  info: "border-line text-fg",
};

export function ToastProvider({ children }: { children: ReactNode }) {
  const [list, dispatch] = useReducer(toastReducer, []);
  const nextId = useRef(1);
  const notify = useCallback<Notify>((text, tone = "info") => {
    dispatch({ type: "add", toast: { id: nextId.current++, tone, text } });
  }, []);
  const value = useMemo(() => notify, [notify]);
  const dismiss = useCallback((id: number) => dispatch({ type: "remove", id }), []);

  return (
    <ToastContext.Provider value={value}>
      {children}
      {/* polite: read after whatever the screen reader is saying; errors use role=alert below */}
      <div aria-live="polite" className="pointer-events-none fixed inset-x-4 bottom-4 z-50 grid justify-items-center gap-2 sm:inset-x-auto sm:right-4 sm:justify-items-end">
        {list.map((t) => (
          <ToastItem key={t.id} toast={t} dismiss={dismiss} />
        ))}
      </div>
    </ToastContext.Provider>
  );
}

function ToastItem({ toast, dismiss }: { toast: Toast; dismiss: (id: number) => void }) {
  const onClose = () => dismiss(toast.id);
  useEffect(() => {
    if (toastStays(toast.tone)) return;
    const t = setTimeout(() => dismiss(toast.id), TOAST_MS);
    return () => clearTimeout(t);
  }, [toast.id, toast.tone, dismiss]);
  return (
    <div
      role={toast.tone === "bad" ? "alert" : "status"}
      className={cx(
        "pointer-events-auto flex w-full max-w-sm items-center gap-3 rounded-md border bg-surface-raised py-1 pl-4 pr-1 text-sm font-semibold shadow-2",
        TONES[toast.tone],
      )}
    >
      <span className="flex-1">{toast.text}</span>
      <Button variant="ghost" size="sm" onClick={onClose} aria-label="ปิดข้อความ">
        ✕
      </Button>
    </div>
  );
}
