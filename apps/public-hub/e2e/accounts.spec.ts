import type { Page } from "@playwright/test";
import { axe, BAD_KEY, expect, GOOD_KEY, noHorizontalScroll, signInWithGoogle, test } from "./fixtures";

// F5b PR 1: Google sign-in (faked at the core: /auth/google/start answers with a redirect back
// to #/signin with a one-time code), several accounts on one browser, keys per account.

const ANN = { username: "ann@example.com", name: "Ann" };
const BOB = { username: "bob@example.com", name: "Bob" };

/** The header account button on wide screens, the menu entry on phones. */
async function openAccounts(page: Page, name: string) {
  const header = page.getByRole("banner").getByRole("button", { name, exact: true });
  if (await header.isVisible()) return header.click();
  await page.getByRole("button", { name: "เมนู" }).click();
  await page.getByRole("button", { name: `บัญชี: ${name}` }).click();
}

test("Google is off: the home button says so and offers no Access Key instead", async ({ page }) => {
  await page.goto("/#/");
  await expect(page.getByRole("button", { name: "เข้าสู่ระบบด้วย Google" })).toBeDisabled();
  await expect(page.locator("#google-off")).toBeVisible();
  await expect(page.getByRole("button", { name: "ใช้ Access Key" })).toHaveCount(0);
});

test("home: Google sign-in shows please-wait, then the packages page with the account's tokens", async ({ page, core }) => {
  core.google = true;
  core.googleUser = ANN;
  core.slowSession = 800;
  await page.goto("/#/");
  await page.getByRole("button", { name: "เข้าสู่ระบบด้วย Google" }).click();
  await expect(page.getByText("โปรดรอสักครู่...")).toBeVisible();
  await expect(page).toHaveURL(/#\/packages$/);
  await expect(page.getByRole("heading", { name: "แพ็กเกจ", exact: true })).toBeVisible();
  const mine = page.getByTestId("my-tokens");
  await expect(mine.getByText("Chat AI · สัปดาห์นี้", { exact: true })).toBeVisible();
  await expect(mine.getByText("โบนัสครั้งเดียว")).toBeVisible();
  await expect(page.getByRole("list", { name: "แพ็กเกจรายสัปดาห์" }).getByRole("heading", { level: 2 })).toHaveCount(3);
  // one Web Chat key was made for this browser
  expect([...(core.accounts?.keys.get(ANN.username) ?? [])].map((k) => k.purpose)).toEqual(["web"]);
  // the account is remembered on the site pages, with its tokens on the home page
  await page.goto("/#/");
  await expect(page.getByRole("link", { name: "แพ็กเกจและ token", exact: true })).toBeVisible();
  await expect(page.getByTestId("my-tokens")).toBeVisible();
  await noHorizontalScroll(page);
});

test("console: LCA AI / Chat ecosystem menu", async ({ page }) => {
  await page.goto("/#/platform/ecosystem");
  const nav = page.getByRole("navigation", { name: "Console" });
  await expect(nav.getByRole("link", { name: "LCA AI / Chat ecosystem" })).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("heading", { name: "LCA AI / Chat ecosystem", level: 1 })).toBeVisible();
  await expect(page.getByRole("link", { name: "ดูแพ็กเกจ →" })).toHaveAttribute("href", "#/packages");
});

test("console: sign in, create a Terminal key shown once, revoke it", async ({ page, core }) => {
  core.google = true;
  core.googleUser = ANN;
  await page.goto("/#/platform/keys");
  await page.getByRole("button", { name: "สร้างคีย์ใหม่" }).click();
  await expect(page).toHaveURL(/#\/platform\/keys$/);
  const table = page.getByRole("region", { name: "คีย์ของบัญชี" });
  await expect(table.getByRole("row", { name: /Web Chat/ })).toContainText("เบราว์เซอร์นี้");

  await page.getByRole("button", { name: "สร้างคีย์ใหม่" }).click();
  const create = page.getByRole("dialog", { name: "สร้างคีย์ใหม่" });
  await create.getByRole("button", { name: "สร้างคีย์" }).click();
  await expect(create.getByText("ตั้งชื่อคีย์ก่อน")).toBeVisible();
  await create.getByLabel("ชื่อคีย์").fill("laptop");
  await create.getByLabel("ใช้กับ").selectOption("terminal");
  await create.getByRole("button", { name: "สร้างคีย์" }).click();
  await expect(create.getByLabel("คีย์ใหม่")).toContainText(/^lca_f_/);
  // only a Web Chat key can become the Workspace's key
  await expect(create.getByRole("button", { name: "ใช้ใน Workspace" })).toHaveCount(0);
  await create.getByRole("button", { name: "เสร็จแล้ว" }).click();
  await expect(create).toBeHidden();

  const row = table.getByRole("row", { name: /laptop/ });
  await expect(row).toContainText("Terminal");
  await expect(row).not.toContainText("kkkkkkkkkkkkkkkk"); // only the prefix after the dialog
  await row.getByRole("button", { name: "เพิกถอน: laptop" }).click();
  const confirm = page.getByRole("dialog", { name: "เพิกถอนคีย์นี้?" });
  await confirm.getByRole("button", { name: "เพิกถอน", exact: true }).click();
  await expect(row).toBeHidden();
  expect(core.accounts?.revoked).toHaveLength(1);
});

test("two Google accounts: add, switch, sign one out", async ({ page, core }) => {
  core.google = true;
  core.googleUser = ANN;
  await page.goto("/#/platform/keys");
  await page.getByRole("button", { name: "สร้างคีย์ใหม่" }).click();
  await expect(page.getByRole("heading", { name: `คีย์ของบัญชี ${ANN.username}` })).toBeVisible();

  core.googleUser = BOB;
  await openAccounts(page, "Ann");
  await page.getByRole("dialog", { name: "บัญชี Google" }).getByRole("button", { name: "+ เพิ่มบัญชี Google" }).click();
  await expect(page.getByRole("heading", { name: `คีย์ของบัญชี ${BOB.username}` })).toBeVisible();

  await openAccounts(page, BOB.name);
  const menu = page.getByRole("dialog", { name: "บัญชี Google" });
  await expect(menu.getByRole("listitem")).toHaveCount(2);
  await menu.getByRole("button", { name: `สลับไปใช้ ${ANN.username}` }).click();
  await expect(page.getByRole("heading", { name: `คีย์ของบัญชี ${ANN.username}` })).toBeVisible();

  await openAccounts(page, "Ann");
  await page.getByRole("dialog", { name: "บัญชี Google" }).getByRole("button", { name: /ออกจากระบบ/ }).click();
  await expect(page.getByRole("heading", { name: `คีย์ของบัญชี ${BOB.username}` })).toBeVisible();
  // Ann's Web Chat key was revoked on the way out
  expect(core.accounts?.keys.get(ANN.username)?.some((k) => k.purpose === "web")).toBe(false);
});

test("sign-in errors: cancelled at Google, and a spent code", async ({ page, core }) => {
  core.google = true;
  core.googleError = "cancelled";
  await page.goto("/#/platform/keys");
  await page.getByRole("button", { name: "สร้างคีย์ใหม่" }).click();
  await expect(page.getByRole("heading", { name: "เข้าสู่ระบบไม่สำเร็จ" })).toBeVisible();
  await expect(page.getByRole("alert")).toContainText("ยกเลิกการเข้าสู่ระบบ");
  expect(await axe(page)).toEqual([]);
  await noHorizontalScroll(page);

  await page.goto("/#/signin?code=spent&return=console");
  await expect(page.getByRole("alert")).toContainText("ถูกใช้ไปแล้ว");
  await expect(page.getByRole("button", { name: "ลองใหม่ด้วย Google" })).toBeEnabled();
});

test("an old pasted key left in this tab is never sent while a Google account is signed in", async ({ page, core }) => {
  const seen: string[] = [];
  page.on("request", (r) => {
    const auth = r.headers().authorization;
    if (auth) seen.push(auth);
  });
  await signInWithGoogle(page, core); // the account's Web Chat key is GOOD_KEY
  await page.evaluate((old) => sessionStorage.setItem("lca.accessKey", old), BAD_KEY);
  for (const route of ["/#/status", "/#/platform", "/#/packages", "/#/"]) {
    await page.goto(route);
    await page.reload(); // a fresh load reads the stores again
    await page.waitForLoadState("networkidle");
  }
  expect(seen.some((h) => h.includes(BAD_KEY))).toBe(false);
  expect(seen.some((h) => h === `Bearer ${GOOD_KEY}`)).toBe(true);
  expect(await page.evaluate(() => sessionStorage.getItem("lca.accessKey"))).toBeNull();
});

test("signed in but without a Web Chat key: the Workspace points to Console › API Keys", async ({ page, core }) => {
  await signInWithGoogle(page, core);
  await page.evaluate(() => {
    const [account] = JSON.parse(localStorage.getItem("lca.accounts.v1") ?? "[]");
    localStorage.setItem("lca.accounts.v1", JSON.stringify([{ ...account, webKey: null, webKeyId: null }]));
    localStorage.removeItem("lca.accessKey");
  });
  await page.goto("/#/new");
  await expect(page.getByText("บัญชีนี้ยังไม่มีคีย์ Web Chat (อาจมีคีย์ครบ 10 แล้ว)")).toBeVisible();
  await expect(page.getByRole("button", { name: "เข้าสู่ระบบด้วย Google" })).toHaveCount(0);
  await page.getByRole("link", { name: "ไปที่ Console › API Keys" }).click();
  await expect(page).toHaveURL(/#\/platform\/keys$/);
});

for (const scheme of ["light", "dark"] as const) {
  test(`${scheme}: console with an account and the account menu have no axe violations`, async ({ page, core }) => {
    await page.emulateMedia({ colorScheme: scheme });
    core.google = true;
    core.googleUser = ANN;
    await page.goto("/#/platform/keys");
    await page.getByRole("button", { name: "สร้างคีย์ใหม่" }).click();
    await expect(page.getByRole("region", { name: "คีย์ของบัญชี" }).getByRole("row", { name: /Web Chat/ })).toBeVisible();
    await noHorizontalScroll(page);
    expect(await axe(page)).toEqual([]);
    await openAccounts(page, "Ann");
    await expect(page.getByRole("dialog", { name: "บัญชี Google" })).toBeVisible();
    expect(await axe(page)).toEqual([]);
  });
}
