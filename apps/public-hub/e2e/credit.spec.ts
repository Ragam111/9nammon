import type { Page } from "@playwright/test";
import { axe, expect, type FakeCore, noHorizontalScroll, test } from "./fixtures";

// F5b PR 2: prepaid credit. The fake core charges CHAT_COST satang per chat on account keys
// when creditPrice > 0, answers 402 insufficient_credit without enough, and serves
// /api/account/wallet and /api/account/usage.

const ANN = { username: "ann@example.com", name: "Ann" };

async function signInToWorkspace(page: Page, core: FakeCore) {
  core.google = true;
  core.googleUser = ANN;
  await page.goto("/#/");
  await page.getByRole("button", { name: "เข้าสู่ระบบด้วย Google" }).click();
  await expect(page).toHaveURL(/#\/packages$/);
  await page.goto("/#/new");
  await expect(page.getByText("เชื่อมต่อแล้ว · free")).toBeVisible();
}

const send = async (page: Page, text: string) => {
  await page.getByLabel("ข้อความถึง LCA").fill(text);
  await page.keyboard.press("Enter");
};

test("no credit: the chat says so; after a top-up it answers and the Console shows the charge", async ({ page, core }) => {
  core.creditPrice = 10;
  await signInToWorkspace(page, core);
  await send(page, "hello");
  await expect(page.getByRole("alert").filter({ hasText: "ยังไม่มีเครดิต" })).toBeVisible();

  core.accounts?.wallets.set(ANN.username, 100); // the operator ran scripts/wallet_topup.py
  await send(page, "hello again");
  await expect(page.getByText("ได้รับแล้ว: hello again")).toBeVisible();

  await page.goto("/#/platform/usage");
  await expect(page.getByTestId("balance")).toHaveText("฿0.95");
  await expect(page.getByText("คิด ฿0.10 ต่อ 1,000 token")).toBeVisible();
  const ledger = page.getByRole("region", { name: "รายการเครดิต" });
  await expect(ledger.getByRole("row", { name: /แชต/ })).toContainText("-฿0.05");
  await expect(page.getByTestId("key-totals")).toContainText("1 คำขอ");
  await expect(page.getByTestId("key-totals")).toContainText("฿0.05");
});

test("credit off: the account sees its balance page say credit is not charged", async ({ page, core }) => {
  await signInToWorkspace(page, core);
  await send(page, "hi");
  await expect(page.getByText("ได้รับแล้ว: hi")).toBeVisible();
  await page.goto("/#/platform/usage");
  await expect(page.getByText("ยังไม่เปิดคิดเครดิต")).toBeVisible();
  await expect(page.getByTestId("balance")).toHaveText("฿0.00");
});

test("signed out: usage points to Google sign-in for credit and history", async ({ page }) => {
  await page.goto("/#/platform/usage");
  await expect(page.getByText("เข้าสู่ระบบด้วย Google เพื่อดูยอดเครดิต")).toBeVisible();
});

for (const scheme of ["light", "dark"] as const) {
  test(`${scheme}: credit page with history has no axe violations or sideways scroll`, async ({ page, core }) => {
    await page.emulateMedia({ colorScheme: scheme });
    core.creditPrice = 10;
    await signInToWorkspace(page, core);
    core.accounts?.wallets.set(ANN.username, 1000);
    await send(page, "x");
    await expect(page.getByText("ได้รับแล้ว: x")).toBeVisible();
    await page.goto("/#/platform/usage");
    await expect(page.getByTestId("key-totals")).toBeVisible();
    await noHorizontalScroll(page);
    expect(await axe(page)).toEqual([]);
  });
}
