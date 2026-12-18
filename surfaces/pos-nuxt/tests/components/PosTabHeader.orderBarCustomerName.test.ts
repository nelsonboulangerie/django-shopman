import { expect, it } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import type { DOMWrapper } from "@vue/test-utils";
import PosTabHeader from "~/components/PosTabHeader.vue";

// #5518: na encomenda, "Maria Santos" saía "Ma…" no chip Cliente a 1024 px e a 1280 px (sonda viva
// de texto cortado, run 50303717148: 37 px a 1024, 56 px a 1024 com a barra lateral aberta, 68 px a
// 1280 com ela aberta, e o nome pede 93 px). Regra: em cada largura em que o PDV roda, o que a barra
// mostra cabe nela, o nome do cliente aparece inteiro onde cabe e, onde nem com os chips só em ícone
// ele cabe, aparece o primeiro nome inteiro (o nome inteiro fica no `title` e no leitor de tela).
//
// Larguras em px no Chromium do Linux, o do balcão: o nome e a data vêm da sonda viva; o resto é
// desenho (ícone, padding, gap), igual em qualquer sistema (`tests/geometry/saleBarCustomerName.spec.ts`
// mede tudo no navegador e escreve no log da CI).
const PX = {
  modes: 84, // Balcão | Encomendas, só ícone
  title: 88, // "#1010", renomeável
  chip: 36, // chip só com ícone
  customerChrome: 44, // padding, ícone e gap do chip Cliente
  gap: 8,
  name: 93, // "Maria Santos"
  firstName: 41, // "Maria"
  scheduleLabel: 179, // gap e "Amanhã, a partir das 9h" (1024 px com a barra compacta: 536 px menos o resto)
  fulfillmentLabel: 124, // gap e "Entrega · Centro"
};

// A barra da venda é o `@container`: largura da janela menos a barra lateral (aberta 14rem, compacta
// 4rem), a comanda (25rem) e o padding (1,5rem). Acima de 50rem entram as teclas, fora desta conta.
const COMBOS = [
  { name: "1024 px, barra lateral aberta", rem: 23.5 },
  { name: "1024 px, barra lateral compacta", rem: 33.5 },
  { name: "1280 px, barra lateral aberta", rem: 39.5 },
  { name: "1366 px, barra lateral aberta", rem: 44.875 },
  { name: "1280 px, barra lateral compacta", rem: 49.5 },
];

const order = {
  salesMode: "order", tabDisplay: "1010", tabNumber: "1010", hasOpenTab: true, canRename: true,
  customerName: "Maria Santos", customerPhone: "43991111111", customerTaxId: "", customerEmail: "",
  customerLookup: null, lookupBusy: false, searchResults: [], searchBusy: false,
  fulfillmentType: "delivery", fulfillmentLabel: "Entrega · Centro",
  scheduleLabel: "Amanhã, a partir das 9h", scheduled: true, loading: false,
} as const;

/** O elemento aparece numa barra de `rem` de largura, pelos cortes de `@container` das classes? */
function shownAt(el: DOMWrapper<Element>, rem: number): boolean {
  const classes = el.classes();
  const cut = (pattern: RegExp) => classes.map((name) => pattern.exec(name)).filter(Boolean).map((m) => Number(m![1]));
  if (cut(/^@max-\[(\d+(?:\.\d+)?)rem\]:(?:hidden|sr-only)$/).some((x) => rem < x)) return false;
  if (!classes.includes("hidden")) return true;
  return cut(/^(?:lg:)?@min-\[(\d+(?:\.\d+)?)rem\]:(?:inline|inline-flex|block)$/).some((x) => rem >= x);
}

it("na barra da encomenda, o que aparece cabe, com o nome do cliente inteiro onde cabe e o primeiro nome inteiro onde não", async () => {
  const w = await mountSuspended(PosTabHeader, { props: { ...order }, global: { stubs: { PosCustomerModal: true } } });
  const scheduleLabel = w.find('[data-context-entry="schedule"] span.whitespace-nowrap');
  const fulfillmentLabel = w.find('[data-context-entry="fulfillment"] span.whitespace-nowrap');
  const divider = w.find("[data-pos-sale-bar-divider]");
  const rest = w.find("[data-pos-customer-name-rest]");
  expect(scheduleLabel.text()).toBe("Amanhã, a partir das 9h");
  expect(fulfillmentLabel.text()).toBe("Entrega · Centro");
  const nameEl = w.find('[data-context-entry="customer"] span[title="Maria Santos"]');
  expect(nameEl.text()).toBe("Maria Santos");
  // O que fica à vista sem o resto é o primeiro nome INTEIRO, não um pedaço dele.
  const visible = Array.from(nameEl.element.childNodes).filter((node) => node.nodeType === 3).map((node) => node.textContent).join("");
  if (rest.exists()) expect(visible).toBe("Maria");

  for (const combo of COMBOS) {
    const room = combo.rem * 16;
    const pieces = [
      PX.modes,
      PX.title,
      ...(shownAt(divider, combo.rem) ? [1] : []),
      PX.customerChrome,
      PX.chip + (shownAt(scheduleLabel, combo.rem) ? PX.scheduleLabel : 0),
      PX.chip + (shownAt(fulfillmentLabel, combo.rem) ? PX.fulfillmentLabel : 0),
    ];
    const others = pieces.reduce((sum, px) => sum + px, 0) + PX.gap * (pieces.length - 1);
    const whole = !rest.exists() || shownAt(rest, combo.rem);
    const name = whole ? PX.name : PX.firstName;
    expect(others + name, `${combo.name}: a barra pede ${others + name} px e tem ${room} px; o nome fica com ${room - others} px`).toBeLessThanOrEqual(room);
    if (others + PX.name <= room) expect(whole, `${combo.name}: o nome inteiro cabe e só o primeiro nome aparece`).toBe(true);
  }
  w.unmount();
});
