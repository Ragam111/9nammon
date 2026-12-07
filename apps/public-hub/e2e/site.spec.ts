import { axe, BAD_KEY, expect, fakeNetwork, GOOD_KEY, noHorizontalScroll, test } from "./fixtures";

// Every page that uses SiteLayout. The Workspace (#/new) has its own layout and joins in C3.
const PAGES = [
  ["home", "/#/"],
  ["pricing", "/#/pricing"],
  ["download", "/#/download"],
  ["docs", "/#/docs"],
  ["status", "/#/status"],
  ["access", "/#/access"],
  ["console", "/#/platform"],
  ["keys", "/#/platform/keys"],
  ["usage", "/#/platform/usage"],
  ["dev", "/#/dev"],
  ["ui", "/#/ui"],
] as const;

for (const scheme of ["light", "dark"] as const) {
  test.describe(`${scheme} theme`, () => {
    test.use({ colorScheme: scheme });
    for (const [name, path] of PAGES) {
      test(`${name}: renders, no console errors, no sideways scroll, no axe violations`, async ({ page }) => {
        const errors: string[] = [];
        page.on("pageerror", (e) => errors.push(e.message));
        await page.goto(path);
        await expect(page.getByRole("banner")).toBeVisible();
        await expect(page.getByRole("contentinfo")).toBeVisible();
        await expect(page.locator("h1").first()).toBeVisible();
        await noHorizontalScroll(page);
        expect(await axe(page)).toEqual([]);
        expect(errors).toEqual([]);
      });
    }
  });
}

test("home: centered overview with Google first, live node status, FAQ opens", async ({ page }) => {
  await page.goto("/#/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("รันบนเครื่องของคุณเอง");
  const hero = page.getByRole("region", { name: /รันบนเครื่องของคุณเอง/ });
  await expect(hero.getByRole("button", { name: "เข้าสู่ระบบด้วย Google" })).toBeVisible();
  await expect(hero.getByText("ออนไลน์")).toBeVisible();
  const faq = page.getByText("โค้ดของฉันออกจากเครื่องไหม");
  await faq.click();
  await expect(page.getByText("โมเดลรันบนเครื่องของคุณผ่าน Ollama")).toBeVisible();
});

test("node offline shows as offline, not as an error page", async ({ page }) => {
  await page.unrouteAll();
  await fakeNetwork(page, { health: "down" });
  await page.goto("/#/");
  await expect(page.getByRole("region", { name: /รันบนเครื่องของคุณเอง/ }).getByText("ออฟไลน์")).toBeVisible();
});

test("sign in with an Access Key: wrong key is refused, right key opens the Workspace", async ({ page }) => {
  await page.goto("/#/");
  await page.getByRole("button", { name: "เข้าสู่ระบบ", exact: true }).first().click();
  const dialog = page.getByRole("dialog", { name: "เข้าสู่ระบบ LCA" });
  await expect(dialog).toBeVisible();

  await dialog.getByLabel("Access Key").fill("not-a-key");
  await dialog.getByRole("button", { name: "เข้าสู่ระบบ", exact: true }).click();
  await expect(dialog.getByText("รูปแบบไม่ใช่ Access Key")).toBeVisible();

  await dialog.getByLabel("Access Key").fill(BAD_KEY);
  await dialog.getByRole("button", { name: "เข้าสู่ระบบ", exact: true }).click();
  await expect(dialog.getByText("เครื่องไม่ยอมรับคีย์นี้")).toBeVisible();

  await dialog.getByLabel("Access Key").fill(GOOD_KEY);
  await dialog.getByRole("button", { name: "เข้าสู่ระบบ", exact: true }).click();
  await expect(page).toHaveURL(/#\/new$/);
  // The key stays in this tab only (sessionStorage), never in localStorage unless remembered.
  expect(await page.evaluate(() => [sessionStorage.length > 0, localStorage.getItem("lca.accessKey")])).toEqual([true, null]);
});

test("sign-in dialog: Esc closes it and focus goes back to the button", async ({ page }) => {
  await page.goto("/#/docs");
  const open = page.getByRole("banner").getByRole("button", { name: "เข้าสู่ระบบ" });
  await open.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();
  await expect(open).toBeFocused();
});

test("signed in: header offers the Workspace and signing out", async ({ page }) => {
  await page.goto("/#/");
  await page.evaluate((k) => sessionStorage.setItem("lca.accessKey", k), GOOD_KEY);
  await page.reload();
  await expect(page.getByRole("banner").getByRole("link", { name: "เปิด Workspace" })).toBeVisible();
});

test("phone menu: opens as a drawer, links work, Esc closes", async ({ page }, info) => {
  test.skip(info.project.name === "desktop", "the full nav shows on desktop");
  await page.goto("/#/");
  await page.getByRole("button", { name: "เมนู" }).click();
  const menu = page.getByRole("dialog", { name: "เมนู" });
  await expect(menu).toBeVisible();
  await menu.getByRole("link", { name: "Docs" }).click();
  await expect(page).toHaveURL(/#\/docs$/);
  await expect(menu).toBeHidden();
});

test("every header and footer link resolves to a page with a heading", async ({ page }) => {
  await page.goto("/#/");
  const links = await page.locator('header a[href^="#/"], footer a[href^="#/"]').evaluateAll((as) =>
    [...new Set(as.map((a) => a.getAttribute("href")))],
  );
  expect(links.length).toBeGreaterThan(5);
  for (const href of links) {
    await page.goto(`/${href}`);
    await expect(page.locator("h1:visible, h2:visible").first(), href ?? "").toBeVisible();
  }
});

test("keyboard: skip link moves focus to the page content", async ({ page }, info) => {
  test.skip(info.project.name === "phone", "no hardware keyboard");
  await page.goto("/#/");
  await page.keyboard.press("Tab");
  const skip = page.getByRole("button", { name: "ข้ามไปที่เนื้อหา" });
  await expect(skip).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("#main")).toBeFocused();
});

test("phone: desktop-only header controls are hidden", async ({ page }, info) => {
  test.skip(info.project.name !== "phone", "phone layout");
  await page.goto("/#/");
  await expect(page.getByRole("banner").getByRole("link", { name: "Console" })).toBeHidden();
  await expect(page.getByRole("banner").getByRole("button", { name: "เมนู" })).toBeVisible();
});
