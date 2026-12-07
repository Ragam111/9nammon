// Ways to sign in, as data. The header's "เข้าสู่ระบบ" button and the sign-in dialog list
// what is here, so adding Google sign-in (F5b) is one entry plus its panel, not a redesign.
// Only `ready` methods are offered. Google also needs the node to say it is switched on
// (accountConfig in coreApi); until then the dialog shows it as not yet open.

export type SignInMethodId = "access-key" | "google";

export interface SignInMethod {
  id: SignInMethodId;
  label: string;
  /** Shown under the label in the dialog. */
  note: string;
  ready: boolean;
}

export const SIGN_IN_METHODS: readonly SignInMethod[] = [
  {
    id: "access-key",
    label: "Access Key",
    note: "วางคีย์ lca_f_ หรือ lca_p_ ที่ได้รับ เครื่อง LCA จะตรวจคีย์ให้",
    ready: true,
  },
  {
    id: "google",
    label: "บัญชี Google",
    note: "บัญชีเดียวใช้ได้ทั้ง Workspace และ Console สร้างคีย์ของตัวเองได้หลายคีย์ และสลับหลายบัญชีได้",
    ready: true,
  },
];

/** Methods the dialog offers right now. */
export const readyMethods = (methods: readonly SignInMethod[] = SIGN_IN_METHODS): SignInMethod[] =>
  methods.filter((m) => m.ready);
