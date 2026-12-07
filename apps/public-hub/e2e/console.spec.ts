import { BAD_KEY, expect, GOOD_KEY, test } from "./fixtures";

// C5: the developer console (overview, API keys, usage and credit).

test("keys: add a key in a dialog, check status, use it, remove it with a confirm", async ({ page }) => {
  await page.goto("/#/platform/keys");
  await expect(page.getByRole("heading", { name: "API Keys", level: 1 })).toBeVisible();
  await expect(page.getByRole("button", { name: "สร้างคีย์ใหม่" })).toBeDisabled();

  await page.getByRole("button", { name: "+ เพิ่มคีย์ที่มีอยู่" }).click();
  const add = page.getByRole("dialog", { name: "เพิ่มคีย์ที่คุณได้รับ" });
  await add.getByLabel("ชื่อ (ไม่บังคับ)").fill("laptop");
  await add.getByLabel("Access Key").fill(BAD_KEY);
  await add.getByRole("button", { name: "ตรวจและเพิ่ม" }).click();
  await expect(add.getByText("เครื่องไม่ยอมรับคีย์นี้")).toBeVisible();
  await add.getByLabel("Access Key").fill(GOOD_KEY);
  await add.getByRole("button", { name: "ตรวจและเพิ่ม" }).click();
  await expect(add).toBeHidden();

  const row = page.getByRole("row", { name: /laptop/ });
  await expect(row).toContainText("ยังไม่ได้ตรวจ");
  await expect(row).not.toContainText(GOOD_KEY); // only the masked key is shown
  await page.getByRole("button", { name: "ตรวจสถานะทุกคีย์" }).click();
  await expect(row).toContainText("ใช้งานได้");

  await row.getByRole("button", { name: "ลบคีย์ laptop" }).click();
  const confirm = page.getByRole("dialog", { name: "ลบคีย์ออกจากเบราว์เซอร์นี้?" });
  await confirm.getByRole("button", { name: "ยกเลิก" }).click();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "ลบคีย์ laptop" }).click();
  await confirm.getByRole("button", { name: "ลบ", exact: true }).click();
  await expect(page.getByText("ยังไม่มีคีย์ในเบราว์เซอร์นี้")).toBeVisible();
});

test("keys: 'use this key' opens the Workspace with it", async ({ page }) => {
  await page.goto("/#/platform/keys");
  await page.getByRole("button", { name: "+ เพิ่มคีย์ที่มีอยู่" }).click();
  const add = page.getByRole("dialog", { name: "เพิ่มคีย์ที่คุณได้รับ" });
  await add.getByLabel("ชื่อ (ไม่บังคับ)").fill("ci");
  await add.getByLabel("Access Key").fill(GOOD_KEY);
  await add.getByRole("button", { name: "ตรวจและเพิ่ม" }).click();
  await page.getByRole("button", { name: "ใช้คีย์ ci" }).click();
  await expect(page).toHaveURL(/#\/new$/);
});

test("usage: quota of the key in use, credit not live yet, terminal snippets without a key", async ({ page }) => {
  await page.goto("/#/");
  await page.evaluate((k) => sessionStorage.setItem("lca.accessKey", k), GOOD_KEY);
  await page.goto("/#/platform/usage");
  await expect(page.getByRole("heading", { name: "การใช้งานและเครดิต" })).toBeVisible();
  await expect(page.getByRole("progressbar").first()).toBeVisible();
  const credit = page.getByRole("region", { name: "ยอดเครดิต" });
  await expect(credit).toContainText("ยังไม่เปิด");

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
