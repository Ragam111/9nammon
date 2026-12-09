import { readyMethods } from "../lib/signIn";
import { Button, Modal } from "../ui";

interface Props {
  open: boolean;
  onClose: () => void;
  /** The node has Google sign-in switched on. */
  googleReady: boolean;
  onGoogle: () => void;
}

/** Sign in from any page: Google only (lib/signIn.ts). The site has no Access Key box. */
export function SignInDialog({ open, onClose, googleReady, onGoogle }: Props) {
  const methods = readyMethods();

  return (
    <Modal open={open} onClose={onClose} title="เข้าสู่ระบบ LCA">
      {methods.some((m) => m.id === "google") && (
        <div className="grid gap-2">
          <Button onClick={onGoogle} disabled={!googleReady} aria-describedby="google-note">
            เข้าสู่ระบบด้วย Google
          </Button>
          <p id="google-note" className="text-sm text-muted">
            {googleReady
              ? methods.find((m) => m.id === "google")?.note
              : "เครื่อง LCA ยังไม่เปิดการเข้าสู่ระบบด้วย Google ลองใหม่ภายหลัง"}
          </p>
        </div>
      )}
    </Modal>
  );
}
