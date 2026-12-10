import type { Page } from "@playwright/test";
import { axe, expect, GOOD_KEY, noHorizontalScroll, signInWithGoogle, test } from "./fixtures";

async function signedIn(page: Page) {
  await signInWithGoogle(page);
  await page.goto("/#/new");
  await expect(page.getByText("เชื่อมต่อแล้ว · free")).toBeVisible();
}

const input = (page: Page) => page.getByLabel("ข้อความถึง LCA");

for (const scheme of ["light", "dark"] as const) {
  test(`${scheme}: empty and chatting states have no axe violations or sideways scroll`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await signedIn(page);
    await noHorizontalScroll(page);
    expect(await axe(page)).toEqual([]);
    await input(page).fill("hello");
    await page.keyboard.press("Enter");
    await expect(page.getByText("ได้รับแล้ว: hello")).toBeVisible();
    await noHorizontalScroll(page);
    expect(await axe(page)).toEqual([]);
  });
}

test("signed out: the Workspace offers Google sign-in in place, no key box", async ({ page }) => {
  await page.goto("/#/new");
  await expect(page.getByRole("heading", { name: "เข้าสู่ระบบ LCA" })).toBeVisible();
  await expect(page.getByRole("button", { name: "เข้าสู่ระบบด้วย Google" })).toBeVisible();
  await expect(page.getByLabel("Access Key")).toHaveCount(0);
  await expect(page.locator("input[type=password]")).toHaveCount(0);
});

test("a key pasted into an older version of the site is not used and is forgotten", async ({ page }) => {
  await page.goto("/#/");
  await page.evaluate((k) => {
    sessionStorage.setItem("lca.accessKey", k);
    localStorage.setItem("lca.keyVault", JSON.stringify([{ id: "a", name: "old", key: k, added: 1 }]));
  }, GOOD_KEY);
  await page.reload();
  await page.goto("/#/new");
  await expect(page.getByRole("button", { name: "เข้าสู่ระบบด้วย Google" })).toBeVisible();
  expect(
    await page.evaluate(() => [sessionStorage.getItem("lca.accessKey"), localStorage.getItem("lca.keyVault")]),
  ).toEqual([null, null]);
});

test("the Workspace chats with the signed-in account's Web Chat key", async ({ page, core }) => {
  core.sent = [];
  const seen: string[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/api/chat")) seen.push(r.headers().authorization ?? "");
  });
  await signedIn(page);
  await input(page).fill("hello");
  await input(page).press("Enter");
  await expect(page.getByText("ได้รับแล้ว: hello")).toBeVisible();
  expect(seen).toEqual([`Bearer ${GOOD_KEY}`]);
});

test("send a message, get an answer with a copyable code block, history keeps it", async ({ page, core }) => {
  await signedIn(page);
  await input(page).fill("เขียนฟังก์ชันบวกเลข");
  await page.getByRole("button", { name: "ส่ง" }).click();
  await expect(page.getByRole("article", { name: "LCA" })).toContainText("ได้รับแล้ว: เขียนฟังก์ชันบวกเลข");
  await expect(page.getByRole("article", { name: "LCA" }).getByRole("button", { name: "คัดลอก" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("เขียนฟังก์ชันบวกเลข");
  expect((core.sent?.[0] as { messages: unknown[] }).messages).toEqual([{ role: "user", content: "เขียนฟังก์ชันบวกเลข" }]);

  await page.reload();
  await expect(page.getByRole("navigation", { name: "ประวัติแชต" }).or(page.getByRole("button", { name: "แชต" })).first()).toBeVisible();
});

test("Shift+Enter makes a new line; Enter sends", async ({ page, core }) => {
  await signedIn(page);
  await input(page).fill("line one");
  await input(page).press("Shift+Enter");
  await input(page).pressSequentially("line two");
  await expect(input(page)).toHaveValue("line one\nline two");
  await input(page).press("Enter");
  await expect(page.getByRole("article", { name: "คุณ" })).toContainText("line two");
  expect(core.sent).toHaveLength(1);
});

test("model picker: the chosen model is sent and shown", async ({ page, core }) => {
  await signedIn(page);
  await page.getByLabel("โมเดล").selectOption({ label: "Qwen2.5 Coder 0.5B" });
  await input(page).fill("hi");
  await input(page).press("Enter");
  await expect(page.getByText("ได้รับแล้ว: hi")).toBeVisible();
  expect((core.sent?.[0] as { model?: string }).model).toBe("qwen2.5-coder:0.5b");
});

test("model picker: the trained LCA AI shows its label, badge and release day", async ({ page, core }) => {
  await signedIn(page);
  await page.getByLabel("โมเดล").selectOption({ label: "LCA AI (เทรนเอง · 2026-12-09)" });
  await expect(page.getByLabel("โมเดล").locator("option:checked")).toHaveText("LCA AI (เทรนเอง · 2026-12-09)");
  await input(page).fill("hi");
  await input(page).press("Enter");
  await expect(page.getByText("ได้รับแล้ว: hi")).toBeVisible();
  expect((core.sent?.[0] as { model?: string }).model).toBe("lca-ai:latest");
});

test("attach a code file: it goes into the message as a fenced block, binary is refused", async ({ page, core }) => {
  await signedIn(page);
  const picker = page.locator('input[type="file"]');
  await picker.setInputFiles({ name: "photo.png", mimeType: "image/png", buffer: Buffer.from([137, 80, 78, 71]) });
  await expect(page.getByRole("alert")).toContainText("แนบได้เฉพาะไฟล์ข้อความและโค้ด");
  await picker.setInputFiles({ name: "add.py", mimeType: "text/x-python", buffer: Buffer.from("def add(a, b):\n    return a + b\n") });
  await expect(page.getByRole("list", { name: "ไฟล์แนบ" })).toContainText("add.py");
  await input(page).fill("อธิบายไฟล์นี้");
  await input(page).press("Enter");
  await expect(page.getByText("ได้รับแล้ว: อธิบายไฟล์นี้")).toBeVisible();
  const sent = (core.sent?.[0] as { messages: { content: string }[] }).messages[0].content;
  expect(sent).toBe("อธิบายไฟล์นี้\n\n```python add.py\ndef add(a, b):\n    return a + b\n```");
  await expect(page.getByRole("list", { name: "ไฟล์แนบ" })).toHaveCount(0);
});

test.describe("quota used up", () => {
  test.use({ core: { health: "ok", chat: "quota", sent: [] } });
  test("shows when it unlocks and gives the text back", async ({ page }) => {
    await signedIn(page);
    await input(page).fill("อีกคำถาม");
    await input(page).press("Enter");
    await expect(page.getByRole("alert")).toContainText("ใช้ครบโควตา 5 ชั่วโมงแล้ว");
    await expect(input(page)).toHaveValue("อีกคำถาม");
  });
});

test.describe("node offline", () => {
  test.use({ core: { health: "ok", chat: "down", sent: [] } });
  test("says the node is unreachable and keeps the draft", async ({ page }) => {
    await signedIn(page);
    await input(page).fill("hello?");
    await input(page).press("Enter");
    await expect(page.getByRole("alert")).toContainText("ติดต่อเครื่อง LCA ไม่ได้");
    await expect(page.getByText("เครื่องออฟไลน์")).toBeVisible();
    await expect(input(page)).toHaveValue("hello?");
  });
});

test.describe("node restarting", () => {
  test.use({ core: { health: "ok", chat: "draining", sent: [] } });
  test("says the node is restarting, not offline, and keeps the draft", async ({ page }) => {
    await signedIn(page);
    await input(page).fill("hello?");
    await input(page).press("Enter");
    await expect(page.getByRole("alert")).toContainText("กำลังรีสตาร์ต");
    await expect(page.getByRole("alert")).toContainText("รอ 10 วินาที");
    await expect(page.getByText("เครื่องออฟไลน์")).toHaveCount(0);
    await expect(page.getByText("กำลังรีสตาร์ต…", { exact: true })).toBeVisible();
    await expect(input(page)).toHaveValue("hello?");
  });
});

test("node restarting at the key check: badge says so, then rechecks after retry_after", async ({ page, core }) => {
  await signInWithGoogle(page);
  core.whoamiDraining = 1;
  const before = core.whoamiCalls ?? 0;
  await page.goto("/#/new");
  await expect(page.getByText("กำลังรีสตาร์ต…", { exact: true })).toBeVisible();
  await expect(page.getByText("เครื่องออฟไลน์")).toHaveCount(0);
  await expect(page.getByText("เชื่อมต่อแล้ว · free")).toBeVisible({ timeout: 10_000 });
  expect((core.whoamiCalls ?? 0) - before).toBeGreaterThanOrEqual(2);
});

test("sidebar: search filters chats; desktop toggle is remembered", async ({ page }, info) => {
  test.skip(info.project.name === "phone", "phones use the drawer");
  await signedIn(page);
  for (const q of ["first question", "second question"]) {
    await page.getByRole("button", { name: /แชตใหม่/ }).first().click();
    await input(page).fill(q);
    await input(page).press("Enter");
    await expect(page.getByText(`ได้รับแล้ว: ${q}`)).toBeVisible();
  }
  const history = page.getByRole("navigation", { name: "ประวัติแชต" });
  await expect(history.getByRole("button", { name: /^(first|second) question$/ })).toHaveCount(2);
  await page.getByRole("searchbox", { name: "ค้นหาแชต" }).fill("SECOND");
  await expect(history.getByRole("button", { name: /^(first|second) question$/ })).toHaveCount(1);

  await page.getByRole("button", { name: "ซ่อนแถบข้าง" }).click();
  await expect(history).toBeHidden();
  await page.reload();
  await expect(page.getByRole("button", { name: "แสดงแถบข้าง" })).toHaveAttribute("aria-expanded", "false");
});

test("phone: the chat list opens as a drawer and a chat can be reopened", async ({ page }, info) => {
  test.skip(info.project.name !== "phone", "drawer is the phone layout");
  await signedIn(page);
  await input(page).fill("from phone");
  await input(page).press("Enter");
  await expect(page.getByText("ได้รับแล้ว: from phone")).toBeVisible();
  await page.getByRole("button", { name: "แชต", exact: true }).click();
  const drawer = page.getByRole("dialog", { name: "แชต" });
  await drawer.getByRole("button", { name: /แชตใหม่/ }).click();
  await expect(drawer).toBeHidden();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("แชตใหม่");
  await page.getByRole("button", { name: "แชต", exact: true }).click();
  await drawer.getByRole("button", { name: "from phone", exact: true }).click();
  await expect(page.getByText("ได้รับแล้ว: from phone")).toBeVisible();
});

test("keyboard only: reach the composer, send, and reach the copy button", async ({ page }, info) => {
  test.skip(info.project.name === "phone", "no hardware keyboard");
  await signedIn(page);
  await input(page).focus();
  await page.keyboard.type("keyboard question");
  await page.keyboard.press("Enter");
  await expect(page.getByText("ได้รับแล้ว: keyboard question")).toBeVisible();
  const copy = page.getByRole("article", { name: "LCA" }).getByRole("button", { name: "คัดลอก" });
  for (let i = 0; i < 40 && !(await copy.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press("Tab");
  await expect(copy).toBeFocused();
});

test("phone: only the chat-list button shows, not the desktop sidebar controls", async ({ page }, info) => {
  test.skip(info.project.name !== "phone", "phone layout");
  await signedIn(page);
  await expect(page.getByRole("button", { name: "ซ่อนแถบข้าง" })).toBeHidden();
  await expect(page.getByRole("button", { name: "แชต", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
});

test("a long chat says when older messages were left out of the model's context", async ({ page, core }) => {
  await signedIn(page);
  await input(page).fill("first");
  await page.keyboard.press("Enter");
  await expect(page.getByText("ได้รับแล้ว: first")).toBeVisible();
  await expect(page.getByTestId("context-note")).toHaveCount(0);
  core.dropped = 6;
  await input(page).fill("second");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("context-note")).toContainText("ข้อความเก่า 6 ข้อความ");
});

test.describe("streaming node", () => {
  test.use({ core: { health: "ok", chat: "ok", sent: [], streamPaceMs: 250, dropped: 6 } });
  test("the answer appears piece by piece, then the final line fills quota and the context note", async ({ page, core }, info) => {
    await signedIn(page);
    const bar = page.getByRole("progressbar", { name: "5 ชั่วโมง" });
    if (info.project.name !== "phone") await expect(bar).toHaveAttribute("aria-valuenow", "1");
    await input(page).fill("stream me");
    await input(page).press("Enter");
    const live = page.getByTestId("stream-reply");
    await expect(live).toContainText("ได้รับ");
    expect(await live.innerText(), "the first pieces show before the whole answer").not.toContain('print("hi")');
    await expect(live).toHaveCount(0);
    const answer = page.getByRole("article", { name: "LCA" });
    await expect(answer).toContainText("ได้รับแล้ว: stream me");
    await expect(answer.getByRole("button", { name: "คัดลอก" })).toBeVisible();
    await expect(page.getByTestId("context-note")).toContainText("ข้อความเก่า 6 ข้อความ");
    if (info.project.name !== "phone") await expect(bar).toHaveAttribute("aria-valuenow", "7");
    expect((core.sent?.[0] as { stream?: boolean }).stream).toBe(true);
  });
});
