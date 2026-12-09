import { expect, GOOD_KEY, signInWithGoogle, test } from "./fixtures";

// C5: the developer console (overview, API keys, usage and credit).

test("keys: signed out, the only way to a key is Google sign-in; no box to paste one", async ({ page }) => {
  await page.goto("/#/platform/keys");
  await expect(page.getByRole("heading", { name: "API Keys", level: 1 })).toBeVisible();
  await expect(page.getByRole("button", { name: "สร้างคีย์ใหม่" })).toBeDisabled(); // Google is off in this fake
  await expect(page.getByRole("button", { name: "+ เพิ่มคีย์ที่มีอยู่" })).toHaveCount(0);
  await expect(page.getByLabel("Access Key")).toHaveCount(0);
});

test("usage: quota of the account's key, the account's credit, terminal snippets without a key", async ({ page, core }) => {
  await signInWithGoogle(page, core);
  await page.goto("/#/platform/usage");
  await expect(page.getByRole("heading", { name: "การใช้งานและเครดิต" })).toBeVisible();
  await expect(page.getByRole("progressbar").first()).toBeVisible();
  await expect(page.getByRole("region", { name: "เครดิตของ e2e@example.com" })).toBeVisible();

  await page.getByText("ดูโควตา", { exact: true }).click();
  const code = page.locator("pre").filter({ hasText: "/api/quota" });
  await expect(code).toContainText("$LCA_API_KEY");
  await expect(page.locator("main")).not.toContainText(GOOD_KEY);
});

test("usage: without a key it points to API Keys", async ({ page }) => {
  await page.goto("/#/platform/usage");
  await page.getByRole("link", { name: "เลือกคีย์ใน API Keys" }).click();
  await expect(page).toHaveURL(/#\/platform\/keys$/);
});

test("console nav marks the current page", async ({ page }) => {
  await page.goto("/#/platform");
  const nav = page.getByRole("navigation", { name: "Console" });
  await nav.getByRole("link", { name: "การใช้งานและเครดิต" }).click();
  await expect(nav.getByRole("link", { name: "การใช้งานและเครดิต" })).toHaveAttribute("aria-current", "page");
  await expect(page.locator("dl")).toHaveCount(0);
});
