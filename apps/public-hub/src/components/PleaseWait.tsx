/** Full-screen "please wait" while the browser leaves for Google or the core prepares a session. */
export function PleaseWait({ text = "โปรดรอสักครู่..." }: { text?: string }) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="fixed inset-0 z-50 grid place-items-center bg-bg/90 backdrop-blur-sm"
      data-testid="please-wait"
    >
      <div className="flex flex-col items-center gap-4 text-center">
        <span
          aria-hidden="true"
          className="size-10 animate-spin rounded-full border-4 border-line border-t-accent motion-reduce:animate-none"
        />
        <p className="text-lg font-semibold">{text}</p>
      </div>
    </div>
  );
}
