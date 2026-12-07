import assert from "node:assert/strict";
import { test } from "node:test";
import { href, parseRoute } from "../src/lib/router.ts";
import { FOOTER_COLUMNS, NAV } from "../src/lib/siteNav.ts";

test("header nav is Workspace, Docs, Packages, Download, Status and every link resolves", () => {
  assert.deepEqual(
    NAV.map((n) => n.label),
    ["Workspace", "Docs", "Packages", "Download", "Status"],
  );
  for (const n of NAV) assert.equal(parseRoute(href(n.route)), n.route, n.label);
});

test("footer has 4 columns; internal links resolve, external links are https GitHub only", () => {
  assert.equal(FOOTER_COLUMNS.length, 4);
  for (const col of FOOTER_COLUMNS) {
    assert.ok(col.links.length > 0, col.title);
    for (const l of col.links) {
      if ("route" in l) assert.equal(parseRoute(href(l.route)), l.route, l.label);
      else assert.match(l.url, /^https:\/\/github\.com\/Ragam111\/9nammon(\/|$)/, l.label);
    }
  }
});
