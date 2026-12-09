import { expect, signInWithGoogle, test } from "./fixtures";

// C4: download, status, docs, access and developer pages on the shared UI kit.

const RELEASE = {
  tag_name: "v9.9.9",
  html_url: "https://github.com/Ragam111/9nammon/releases/tag/v9.9.9",
  published_at: "2026-12-01T00:00:00Z",
  assets: ["windows-x64.exe", "linux-x64.tar.gz", "macos-arm64.zip"].map((n) => ({
    name: `LCA-Desktop-${n}`,
    browser_download_url: `https://github.com/Ragam111/9nammon/releases/download/v9.9.9/LCA-Desktop-${n}`,
    size: 50_000_000,
  })),
};

test("download: lists the release, install steps open in a dialog and Esc closes it", async ({ page }) => {
  await page.route("https://api.github.com/**", (r) =>
    r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(RELEASE) }),
  );
  await page.goto("/#/download");
  await expect(page.getByText("v9.9.9", { exact: true })).toBeVisible();
  await expect(page.locator("main").getByRole("link", { name: /^ดาวน์โหลด/ })).toHaveCount(3);
  await expect(page.getByText("ยังไม่มีใน v9.9.9")).toBeVisible(); // Windows ARM64 has no file
  await expect(page.getByText(/คีย์สำหรับแอป Desktop สร้างได้ใน/)).toContainText("หลังเข้าสู่ระบบด้วย Google");
  await expect(page.getByRole("link", { name: "Console › API Keys" })).toHaveAttribute("href", "#/platform/keys");

  const open = page.getByRole("button", { name: "วิธีติดตั้งบน macOS (Apple silicon)" });
  await open.click();
  const dialog = page.getByRole("dialog", { name: "ติดตั้งบน macOS (Apple silicon)" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("listitem")).toHaveCount(4);
  await expect(dialog.getByText(/คลิกขวาที่แอปแล้วเลือก Open/)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(open).toBeFocused();
});

test("download: a GitHub failure offers a retry that works", async ({ page }) => {
  let calls = 0;
  await page.route("https://api.github.com/**", (r) => {
    calls += 1;
    return calls === 1
      ? r.fulfill({ status: 500, body: "{}" })
      : r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(RELEASE) });
  });
  await page.goto("/#/download");
  await page.getByRole("button", { name: "ลองอีกครั้ง" }).click();
  await expect(page.getByText("v9.9.9", { exact: true })).toBeVisible();
});

test("status: live node and key checks, node facts without machine details", async ({ page }) => {
  await signInWithGoogle(page);
  await page.goto("/#/status");
  const main = page.locator("main");
  await expect(main.getByText("ออนไลน์")).toBeVisible();
  await expect(main.getByText("คีย์ใช้งานได้")).toBeVisible();
  const facts = page.getByRole("region", { name: "เครื่องนี้ทำงานอย่างไร" });
  await expect(facts.getByText("qwen2.5-coder:1.5b", { exact: false })).toBeVisible();
  await expect(facts).not.toContainText(/i3|i5|GB RAM|127\.0\.0\.1/);
  await main.getByRole("button", { name: "ตรวจอีกครั้ง" }).click();
  await expect(main.getByText(/ตรวจล่าสุด/)).toBeVisible();
});

test("status: an offline node reads as offline", async ({ page, core }) => {
  core.health = "down";
  await page.goto("/#/status");
  await expect(page.locator("main").getByText("ออฟไลน์", { exact: true })).toBeVisible();
});

test("docs: node section and snippet language switch", async ({ page }) => {
  await page.goto("/#/docs");
  await expect(page.getByRole("heading", { name: "เครื่องประมวลผล" })).toBeVisible();
  await page.getByText("Python", { exact: true }).click();
  await expect(page.locator("pre").filter({ hasText: "import requests" })).toBeVisible();
  await page.getByText("JavaScript", { exact: true }).click();
  await expect(page.locator("pre").filter({ hasText: "await fetch" })).toBeVisible();
});

test("access page: sign in with Google, no key box", async ({ page }) => {
  await page.goto("/#/access");
  const main = page.locator("main");
  await expect(main.getByRole("heading", { name: "เข้าสู่ระบบ LCA" })).toBeVisible();
  await expect(main.getByRole("button", { name: "เข้าสู่ระบบด้วย Google" })).toBeVisible();
  await expect(main.getByLabel("Access Key")).toHaveCount(0);
  await expect(main.locator("input")).toHaveCount(0);
});

test("developer page: switching to enrol shows the enrolment form", async ({ page }) => {
  await page.goto("/#/dev");
  await expect(page.getByLabel("รหัสลงทะเบียน")).toHaveCount(0);
  await page.getByText("ลงทะเบียนกุญแจครั้งแรก", { exact: true }).click();
  await expect(page.getByLabel("รหัสลงทะเบียน")).toBeVisible();
  await expect(page.getByLabel("รหัสผ่านบัญชี")).toBeVisible();
});
