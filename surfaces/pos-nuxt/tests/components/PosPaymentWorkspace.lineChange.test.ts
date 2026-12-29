import { afterEach, expect, it, vi } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";

import PosPaymentWorkspace from "~/components/PosPaymentWorkspace.vue";
import PosSaleResult from "~/components/PosSaleResult.vue";
import { buildCustomerDisplaySnapshot } from "~/presentation/customerDisplay";
import { pendingCashLine } from "~/presentation/drawerOpening";
import { receiptPayments } from "~/presentation/receipt";
import * as split from "~/presentation/splitBill";
import type { POSPaymentTenderDraft } from "~/types/pos";
import { makeProjection, makeSale } from "../composables/_posSaleHarness";
import { review, workspaceProps } from "../support/paymentWorkspaceProps";

// O troco de cada pessoa sai da gaveta quando ela paga. Somado no número grande, no fim, a gaveta paga duas vezes.
afterEach(() => { document.body.innerHTML = ""; });

const line = (method: string, amount_q: number, _part?: number): POSPaymentTenderDraft => ({ method, amount_q, collection: "terminal", _part });
const flat = (text: string) => text.replace(/\s+/g, " ").trim();
const pay = async (owed: number[], tenders: POSPaymentTenderDraft[]) => {
  const parts = split.splitParts(owed, tenders);
  const totalQ = split.sumQ(owed) || 3600;
  return mountSuspended(PosPaymentWorkspace, { props: workspaceProps({
    review: review(), paymentTenders: tenders, splitParts: parts, selectedTenderIndex: 0, selectedTenderMethod: "cash", paymentTotalQ: totalQ,
    paymentCovered: split.splitTurn(parts) < 0, paymentChangeQ: owed.length ? split.sumQ(parts.map((part) => part.changeQ)) : 1400,
  }) });
};
const shares = [1200, 1200, 1200];

it.each([
  ["nota maior e nota menor", shares, [line("cash", 2000, 0), line("cash", 1000, 1)], ["troco R$ 8,00", ""]],
  ["duas notas da mesma pessoa: o troco vai na última", shares, [line("cash", 1000, 0), line("debit", 1200, 1), line("cash", 500, 0)], ["", "", "troco R$ 3,00"]],
  ["cartão acima da parte não tem troco", shares, [line("credit", 2000, 0)], [""]],
  ["sem conta dividida, o troco fica só no valor grande", [], [line("cash", 5000)], [""]],
])("na linha: %s", async (_name, owed, tenders, expected) => {
  const w = await pay(owed, tenders);
  expect(w.findAll('button[aria-label^="Editar "]').map((button) => flat(button.text()).match(/troco R\$ [\d,]+/)?.[0] ?? "")).toEqual(expected);
});

it.each([
  ["cobrando a segunda", shares, [line("cash", 2000, 0)], "Troco · pessoa 1 de 3 R$ 8,00", ""],
  ["coberta: só o da última, nunca a soma", [1200, 1200, 2400], [line("cash", 2000, 0), line("debit", 1200, 1), line("cash", 5000, 2)], "Troco · pessoa 3 de 3 R$ 26,00", "Pessoa 1 já levou R$ 8,00 de troco."],
  ["coberta no cartão: ninguém leva troco agora", shares, [line("cash", 2000, 0), line("cash", 1500, 1), line("debit", 1200, 2)], "Total", "Pessoa 1 já levou R$ 8,00 de troco. Pessoa 2 já levou R$ 3,00 de troco."],
  ["sem conta dividida", [], [line("cash", 5000)], "Troco R$ 14,00", ""],
])("no número grande: %s", async (_name, owed, tenders, hero, given) => {
  const w = await pay(owed, tenders);
  const [title, value, , said] = [...w.findAll("[data-pos-total] p").map((p) => flat(p.text())), "", ""];
  expect(`${title} ${value}`.startsWith(hero)).toBe(true);
  expect(given ? flat(w.find("[data-pos-total]").text()) : said).toContain(given);
});

it("troco alto se confere na hora, por pessoa, e não pela soma", async () => {
  const alarm = async (owed: number[], tenders: POSPaymentTenderDraft[]) => /Troco de R\$ [\d,]+/.exec(flat((await pay(owed, tenders)).text()))?.[0] ?? "";
  expect(await alarm(shares, [line("cash", 30000, 0)])).toBe("Troco de R$ 288,00");
  expect(await alarm([1200, 1200], [line("cash", 15000, 0), line("cash", 15000, 1)])).toBe("");
});

it("a venda fecha: a tela, o cliente e a gaveta não repetem o que já saiu; o gravado e o papel seguem com o total", async () => {
  const actionCall = vi.fn(async (path: string) => (path.includes("/sale/close/") ? { ok: true, order_ref: "PED-1" } : {}));
  const h = makeSale({ actionCall, projection: makeProjection({ checkout: { intent_version: 1, capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } } } as never }) });
  h.sale.cart.items = [{ sku: "PAO", name: "Pão", price_q: 1200, qty: 3, notes: "" }] as never;
  h.sale.checkoutMode.value = true;
  h.sale.review.value = { ...review(), total_q: 3600, total_display: "R$ 36,00" };
  h.sale.setSplitCount(3);
  for (const bill of [2000, 1200, 5000]) { h.sale.addTender("cash"); if (bill !== 1200) h.sale.tenderAdd(bill); }
  await h.sale.submitSale();
  const result = h.sale.result.value!;
  expect([result.changeQ, result.splitChange?.nowQ, result.receipt.changeQ]).toEqual([4600, 3800, 4600]);
  const w = await mountSuspended(PosSaleResult, { props: { result, pixStatus: "idle", canCancel: true, danfeScreenUrl: "", printingReceipt: false, printingDanfe: false } });
  expect(flat(w.text())).toMatch(/Troco · pessoa 3 de 3 ?R\$ 38,00/);
  expect(flat(w.text())).toContain("Pessoa 1 já levou R$ 8,00 de troco.");
  const wall = buildCustomerDisplaySnapshot({ shopName: "", items: [], review: null, checkoutMode: false, result, pixStatus: "idle" } as never);
  expect(flat(wall.changeDisplay)).toBe("R$ 38,00");
  expect(flat(pendingCashLine({ orderRef: "1", tabDisplay: "", changeQ: result.changeQ, split: true }, ""))).toBe("troco R$ 46,00 da conta toda · leve ao Balcão");
  const paper = receiptPayments(result.receipt, []).map((entry) => flat(entry.amountDisplay));
  expect([paper.slice(0, 3), paper.at(-1)]).toEqual([["R$ 20,00", "R$ 12,00", "R$ 4,00"], "R$ 46,00"]);
  h.handles.dispose();
});
