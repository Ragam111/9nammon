// Ways to sign in, as data. The header's "เข้าสู่ระบบ" button and the sign-in dialog list
// what is here. The website signs in with Google only: Access Keys are made in the Console
// after Google sign-in and used by the Terminal, Agent and API calls, never typed into the site.
// Only `ready` methods are offered. Google also needs the node to say it is switched on
// (accountConfig in coreApi); until then the dialog shows it as not yet open.

export type SignInMethodId = "google";

export interface SignInMethod {
  id: SignInMethodId;
  label: string;
  /** Shown under the label in the dialog. */
  note: string;
  ready: boolean;
}

export const SIGN_IN_METHODS: readonly SignInMethod[] = [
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
