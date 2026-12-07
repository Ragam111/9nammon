import assert from "node:assert/strict";
import { test } from "node:test";
import { baht, LEDGER_LABEL } from "../src/lib/console.ts";
import { accountKeyUsage, accountWallet, parseCredit, sendChat } from "../src/lib/coreApi.ts";
import { chatErrorText } from "../src/lib/statusView.ts";

const BASE = "https://core.example.test";
const reply = (status: number, body: unknown) => async () =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

test("baht: satang shown as baht with two decimals and a sign", () => {
  assert.equal(baht(0), "฿0.00");
  assert.equal(baht(5), "฿0.05");
  assert.equal(baht(123456), "฿1,234.56");
  assert.equal(baht(-500), "-฿5.00");
  for (const r of ["topup", "chat", "refund", "adjust"] as const) assert.ok(LEDGER_LABEL[r]);
});

test("credit: parsed from the core, integers only", () => {
  assert.deepEqual(parseCredit({ balance_satang: 990, held_satang: 10, available_satang: 980 }), {
    balanceSatang: 990,
    heldSatang: 10,
    availableSatang: 980,
  });
  assert.equal(parseCredit({ balance_satang: 1.5 }), null);
  assert.equal(parseCredit(null), null);
});

test("chat: 402 insufficient_credit is its own state with friendly text", async () => {
  const msgs = [{ role: "user" as const, content: "hi" }];
  const r = await sendChat(BASE, "lca_f_x", msgs, reply(402, { error: "insufficient_credit", credit: null, price_satang_per_1k: 10 }));
  assert.deepEqual(r, { kind: "credit", credit: null, priceSatangPer1k: 10 });
  assert.match(chatErrorText(r) ?? "", /ยังไม่มีเครดิต/);
  const low = await sendChat(BASE, "lca_f_x", msgs, reply(402, { error: "insufficient_credit", credit: { balance_satang: 3, available_satang: 3 } }));
  assert.match(chatErrorText(low) ?? "", /฿0\.03/);
  const ok = await sendChat(BASE, "lca_f_x", msgs, reply(200, { reply: "a", model: "m", credit: { balance_satang: 7 } }));
  assert.equal(ok.kind === "ok" && ok.credit?.availableSatang, 7);
});

test("wallet and key usage replies are parsed; billing needs a price", async () => {
  const w = await accountWallet(
    BASE,
    "lca_s_t",
    reply(200, {
      wallet: {
        balance_satang: 995,
        held_satang: 0,
        available_satang: 995,
        history: [
          { id: 2, at_ms: 2, delta_satang: -5, reason: "chat", key_prefix: "lca_f_abc", key_label: "laptop", tokens: 500 },
          { id: 1, at_ms: 1, delta_satang: 1000, reason: "topup" },
          { id: 0, at_ms: 0, delta_satang: 1, reason: "steal" },
        ],
      },
      price_satang_per_1k: 10,
      billing: true,
    }),
  );
  assert.equal(w.kind, "ok");
  if (w.kind === "ok") {
    assert.equal(w.value.billing, true);
    assert.deepEqual(
      w.value.history.map((h) => h.reason),
      ["chat", "topup"],
    );
  }
  const off = await accountWallet(BASE, "lca_s_t", reply(200, { wallet: { balance_satang: 0 }, price_satang_per_1k: 0, billing: true }));
  assert.equal(off.kind === "ok" && off.value.billing, false);
  const u = await accountKeyUsage(
    BASE,
    "lca_s_t",
    "k1",
    reply(200, { usage: { totals: { requests: 1, tokens: 500, satang: 5 }, events: [{ id: 9, at_ms: 5, model: "m", charged_tokens: 500, satang: 5 }] } }),
  );
  assert.equal(u.kind === "ok" && u.value.events[0].satang, 5);
  assert.equal((await accountKeyUsage(BASE, "lca_s_t", "k1", reply(404, { error: "not_found" }))).kind, "refused");
});
