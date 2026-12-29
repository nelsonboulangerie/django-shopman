import { afterEach, expect, it } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";

import PosPaymentWorkspace from "~/components/PosPaymentWorkspace.vue";
import { splitParts } from "~/presentation/splitBill";
import type { POSPaymentTenderDraft } from "~/types/pos";
import { review, workspaceProps } from "../support/paymentWorkspaceProps";

// A linha diz o troco de quem já pagou: sem ele, R$ 20,00 e R$ 10,00 numa conta de R$ 36,00 com R$ 14,00 restantes parece conta errada.
afterEach(() => { document.body.innerHTML = ""; });

const line = (method: string, amount_q: number, _part?: number): POSPaymentTenderDraft => ({ method, amount_q, collection: "terminal", _part });
const lines = async (owed: number[], tenders: POSPaymentTenderDraft[]) => {
  const w = await mountSuspended(PosPaymentWorkspace, { props: workspaceProps({
    review: review(), paymentTenders: tenders, splitParts: splitParts(owed, tenders), selectedTenderIndex: 0, selectedTenderMethod: "cash", paymentTotalQ: 3600,
  }) });
  return w.findAll('button[aria-label^="Editar "]').map((button) => button.text().replace(/\s+/g, " "));
};
const shares = [1200, 1200, 1200];

it.each([
  ["nota maior e nota menor", shares, [line("cash", 2000, 0), line("cash", 1000, 1)], ["troco R$ 8,00", ""]],
  ["duas notas da mesma pessoa: o troco vai na última", shares, [line("cash", 1000, 0), line("debit", 1200, 1), line("cash", 500, 0)], ["", "", "troco R$ 3,00"]],
  ["cartão acima da parte não tem troco", shares, [line("credit", 2000, 0)], [""]],
  ["sem conta dividida, o troco fica só no valor grande", [], [line("cash", 5000)], [""]],
])("%s", async (_name, owed, tenders, expected) => {
  const seen = await lines(owed, tenders);
  expect(seen.map((text) => text.match(/troco R\$ [\d,]+/)?.[0] ?? "")).toEqual(expected);
});
