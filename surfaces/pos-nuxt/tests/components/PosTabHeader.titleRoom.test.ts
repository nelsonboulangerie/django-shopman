import { expect, it } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import PosTabHeader from "~/components/PosTabHeader.vue";

// #5489: a sonda viva de texto cortado, no Linux, achou o título da comanda ("#1008") cortado
// por cima e por baixo no Pagamento: o `op-heading` tem `line-height: 1`, e o `truncate` corta
// no limite da caixa; o Chromium do Linux desenha a letra 2 px mais alta que a linha. Regra: o
// título que corta pelo lado (`truncate`) tem folga vertical (`py-*`) para a letra inteira.
const tab = {
  salesMode: "order", tabDisplay: "1008", tabNumber: "1008", hasOpenTab: true,
  customerName: "", customerPhone: "", customerTaxId: "", customerEmail: "",
  customerLookup: null, lookupBusy: false, searchResults: [], searchBusy: false,
  fulfillmentType: "pickup", fulfillmentLabel: "Retirada", scheduleLabel: "", scheduled: false, loading: false,
} as const;

for (const [label, props] of [
  ["com o renomear", { canRename: true, readOnly: false }],
  ["só leitura (Pagamento)", { canRename: false, readOnly: true }],
] as const) {
  it(`o título da comanda ${label} corta pelo lado sem cortar a letra por cima nem por baixo`, async () => {
    const w = await mountSuspended(PosTabHeader, { props: { ...tab, ...props }, global: { stubs: { PosCustomerModal: true } } });
    const title = w.find("[data-pos-tab-title] h1");
    expect(title.exists()).toBe(true);
    expect(title.text()).toContain("1008");
    expect(title.classes()).toContain("truncate");
    expect(title.attributes("title")).toBeTruthy();
    expect(title.classes().some((name) => /^py-/.test(name)), title.classes().join(" ")).toBe(true);
    w.unmount();
  });
}
