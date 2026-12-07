import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test as base } from "@playwright/test";

export const CORE = "https://core.e2e.test";
// Built at run time so the secret scan never sees a key-shaped literal.
export const GOOD_KEY = `lca_f_${"e".repeat(40)}`;
export const BAD_KEY = `lca_f_${"x".repeat(40)}`;

export interface FakeCore {
  health: "ok" | "degraded" | "down";
}

/** Answer the fake core and GitHub from inside the test; block anything else off-site. */
export async function fakeNetwork(page: Page, core: FakeCore = { health: "ok" }) {
  const cors = { "access-control-allow-origin": "*", "content-type": "application/json" };
  await page.route(`${CORE}/**`, async (route) => {
    const url = new URL(route.request().url());
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: { ...cors, "access-control-allow-headers": "*" } });
    if (url.pathname === "/api/health") {
      if (core.health === "down") return route.abort("connectionrefused");
      return route.fulfill({ status: 200, headers: cors, body: JSON.stringify({ status: core.health }) });
    }
    if (url.pathname === "/api/whoami") {
      const auth = route.request().headers().authorization ?? "";
      if (auth !== `Bearer ${GOOD_KEY}`) return route.fulfill({ status: 401, headers: cors, body: "{}" });
      return route.fulfill({
        status: 200,
        headers: cors,
        body: JSON.stringify({ username: "e2e", tier: "free", default_model: "qwen2.5-coder:1.5b", models: ["qwen2.5-coder:1.5b"] }),
      });
    }
    return route.fulfill({ status: 404, headers: cors, body: "{}" });
  });
  await page.route("https://api.github.com/**", (route) => route.fulfill({ status: 404, body: "{}" }));
}

export const test = base.extend<{ net: void }>({
  net: [
    async ({ page }, use) => {
      await fakeNetwork(page);
      await use();
    },
    { auto: true },
  ],
});

export { expect };

/** WCAG 2 A/AA violations on the page, as short strings (empty when clean). */
export async function axe(page: Page): Promise<string[]> {
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  return r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
}

export async function noHorizontalScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow, "page scrolls sideways").toBeLessThanOrEqual(0);
}
