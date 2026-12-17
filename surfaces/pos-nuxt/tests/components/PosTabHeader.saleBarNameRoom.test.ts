import { expect, it } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import PosTabHeader from "~/components/PosTabHeader.vue";

// #5486: a 1366 px (Linux) a barra da venda tem menos de 50rem, onde os chips largam as teclas,
// e "Maria Santos" saía "Maria S…": o lápis e o traço do título, enfeites, comiam a folga do nome.
// Regra: o enfeite do título só aparece onde as teclas aparecem. Medida: `tests/geometry/saleBarCustomerName.spec.ts`.
const order = {
  salesMode: "order", tabDisplay: "1010", tabNumber: "1010", hasOpenTab: true, canRename: true,
  customerName: "Maria Santos", customerPhone: "43991111111", customerTaxId: "", customerEmail: "",
  customerLookup: null, lookupBusy: false, searchResults: [], searchBusy: false,
  fulfillmentType: "delivery", fulfillmentLabel: "Entrega · Centro",
  scheduleLabel: "Amanhã, a partir das 9h", scheduled: true, loading: false,
} as const;

function containerCut(classes: string[], kind: "min" | "max"): number | null {
  for (const name of classes) {
    const match = new RegExp(`@${kind}-\\[(\\d+(?:\\.\\d+)?)rem\\]:`).exec(name);
    if (match) return Number(match[1]);
  }
  return null;
}

it("na barra sem teclas, o lápis e o traço do título saem e a folga fica com o nome do cliente", async () => {
  const w = await mountSuspended(PosTabHeader, { props: { ...order }, global: { stubs: { PosCustomerModal: true } } });
  const kbd = w.find('[data-context-entry="customer"] kbd');
  expect(kbd.exists()).toBe(true);
  const keysFrom = containerCut(kbd.classes(), "min");
  expect(keysFrom).not.toBeNull();

  // O lápis (único ícone do botão do título) some abaixo do mesmo corte.
  const pencil = w.find('[aria-label="Renomear comanda"]').findAll("svg");
  expect(pencil).toHaveLength(1);
  expect(pencil[0]!.classes()).toContain(`@max-[${keysFrom}rem]:hidden`);

  // O traço entre o título e os chips só aparece a partir do mesmo corte.
  const divider = w.find("[data-pos-sale-bar-divider]");
  expect(divider.exists()).toBe(true);
  expect(divider.classes()).toContain("hidden");
  expect(divider.classes().some((name) => name.endsWith(`@min-[${keysFrom}rem]:block`))).toBe(true);

  // O nome continua cortando com o texto inteiro no `title` quando nem assim cabe.
  const name = w.find('[data-context-entry="customer"] span[title="Maria Santos"]');
  expect(name.text()).toBe("Maria Santos");
  expect(name.classes()).toContain("truncate");
  w.unmount();
});
