import { expect, it } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import PosTabHeader from "~/components/PosTabHeader.vue";

// #3350: a 1024 px a barra da venda tem 400 px, e o chip Cliente era o único que encolhia
// (`min-w-0 shrink`), inclusive abaixo do rótulo, que não corta: "Cliente" encostava na
// borda direita do botão. Quem encolhe é o NOME (corta com reticências, nome no `title`);
// com o rótulo o chip guarda a largura inteira. O lápis do título, enfeite, sai da barra
// estreita (abaixo de 36rem), como já saía abaixo do `lg`. A geometria medida no navegador
// é a de `tests/geometry/saleBarPadding.spec.ts`.
const base = {
  salesMode: "counter", tabDisplay: "1009", tabNumber: "1009", hasOpenTab: true, canRename: true,
  customerName: "", customerPhone: "", customerTaxId: "", customerEmail: "", customerLookup: null,
  lookupBusy: false, searchResults: [], searchBusy: false, fulfillmentType: "pickup",
  fulfillmentLabel: "Retirada", scheduleLabel: "Para hoje", scheduled: false, loading: false,
} as const;

it("sem cliente, o chip mostra o rótulo e não encolhe abaixo dele", async () => {
  const w = await mountSuspended(PosTabHeader, { props: { ...base }, global: { stubs: { PosCustomerModal: true } } });
  const chip = w.find('[data-context-entry="customer"]');
  expect(chip.text()).toContain("Cliente");
  expect(chip.classes()).toContain("shrink-0");
  expect(chip.classes()).not.toContain("min-w-0");
  expect(chip.classes()).not.toContain("shrink");
  w.unmount();
});

it("com cliente, quem encolhe é o nome, que corta com reticências", async () => {
  const w = await mountSuspended(PosTabHeader, {
    props: { ...base, customerName: "Roberto Albuquerque" },
    global: { stubs: { PosCustomerModal: true } },
  });
  const chip = w.find('[data-context-entry="customer"]');
  expect(chip.classes()).toContain("min-w-0");
  expect(chip.classes()).toContain("shrink");
  expect(chip.classes()).not.toContain("shrink-0");
  expect(chip.find('span[title="Roberto Albuquerque"]').classes()).toContain("truncate");
  w.unmount();
});

it("o lápis do título sai da barra estreita, como já saía abaixo do lg", async () => {
  // Desde o #5486 ele sai já na barra sem teclas (abaixo de 50rem), que contém a estreita.
  const w = await mountSuspended(PosTabHeader, { props: { ...base }, global: { stubs: { PosCustomerModal: true } } });
  const title = w.find('[aria-label="Renomear comanda"]');
  // O único ícone do botão do título (o número da comanda sem nome não tem a ref ao lado).
  const icons = title.findAll("svg");
  expect(icons).toHaveLength(1);
  const pencil = icons[0]!;
  expect(pencil.classes()).toContain("max-lg:hidden");
  expect(pencil.classes()).toContain("@max-[50rem]:hidden");
  w.unmount();
});
