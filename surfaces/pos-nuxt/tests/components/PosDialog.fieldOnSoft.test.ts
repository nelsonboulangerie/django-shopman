import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it, vi } from "vitest";

import PosCustomerModal from "~/components/PosCustomerModal.vue";
import PosFulfillmentModal from "~/components/PosFulfillmentModal.vue";

// NO DIÁLOGO, O BLOCO QUE AGRUPA CAMPOS É CARTÃO `soft`, SEM BORDA, E O CAMPO DENTRO DELE É
// BRANCO NO CLARO (seguimento do DEV-2026-1442). A superfície do diálogo faz o papel do cartão de
// fora (D1). O bloco do diálogo Cliente era um `div` com borda e `bg-muted/30`: o campo, no tom
// da página (#fcf6f1), quase sumia no bloco (#fdfaf8). O fundo de cada campo se resolve pelas
// classes renderizadas, pela variável que o ancestral declara (`[--field:...]`) e pelos tokens
// do tema do kit; o CSS de verdade é medido em `tests/geometry/dialogFieldOnSoft.spec.ts`.
const THEME = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), "../../../operator-kit/app/assets/css/operator-theme.css"), "utf8");
const ROOT: Record<string, string> = Object.fromEntries(
  [...THEME.matchAll(/(?:^|\n):root\s*\{([\s\S]*?)\n\}/g)].flatMap((b) =>
    [...b[1]!.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6}|var\(--[\w-]+\))\s*;/g)].map((m) => [m[1]!, m[2]!])),
);

/** O tom (claro) que o campo pinta: a variável da utilidade `bg-field`, resolvida pelos ancestrais e pelo tema. */
function fieldTone(field: Element): string {
  expect([...field.classList], "o campo pinta `bg-field`").toContain("bg-field");
  const tone = (value: string, from: Element | null): string => {
    const name = value.match(/^var\(--([\w-]+)\)$/)?.[1];
    if (!name) return value.toLowerCase();
    for (let el = from; el; el = el.parentElement) {
      const own = [...el.classList].map((c) => c.match(/^\[--([\w-]+):(.+)\]$/)).find((m) => m?.[1] === name);
      if (own) return tone(own[2]!, el.parentElement);
    }
    expect(ROOT[name], `token --${name}`).toBeDefined();
    return tone(ROOT[name]!, null);
  };
  return tone("var(--field)", field);
}

function expectSoftBlockWithWhiteFields(selector: string, minimum: number) {
  const block = document.body.querySelector<HTMLElement>(selector);
  expect(block, `${selector} no diálogo`).not.toBeNull();
  expect(block!.closest("[role='dialog']"), `${selector} está dentro do diálogo`).not.toBeNull();
  const fields = [...block!.querySelectorAll("input:not([type=checkbox]):not([type=hidden]), textarea")];
  expect(fields.length, `${selector}: campos no bloco`).toBeGreaterThanOrEqual(minimum);
  for (const field of fields) {
    const name = field.getAttribute("aria-label") || field.getAttribute("placeholder") || field.tagName;
    expect(fieldTone(field), `${name}: campo dentro do bloco do diálogo não é branco`).toBe("#ffffff");
  }
  expect(block!.className.split(/\s+/).filter((c) => /^border(-|$)/.test(c)), `${selector}: o bloco tem borda`).toEqual([]);
  expect(block!.dataset.slot, `${selector}: o bloco é cartão do kit`).toBe("root");
  expect(block!.className, `${selector}: o bloco é soft`).toContain("bg-elevated/50");
}

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn().mockResolvedValue({}) }));
mockNuxtImport("$fetch", () => fetchMock);

const MARIA = {
  ref: "MARIA", name: "Maria Santos", phone: "+5543991111111", email: "maria@exemplo.com.br", tax_id: "",
  fiscal_prefs: {}, notes: "", dietary_restrictions: "", birthday_display: "", is_birthday_today: false,
  is_birthday_month: false, memory: { total_orders: 0, last_order_items: [] },
};
const customer = (lookup: typeof MARIA | null) => ({
  open: true, customerName: lookup?.name ?? "", customerPhone: lookup?.phone ?? "", customerTaxId: "",
  customerEmail: lookup?.email ?? "", customerLookup: lookup, searchResults: [], searchBusy: false, lookupBusy: false,
});

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

describe("diálogo de operador: o bloco de campos é soft sem borda e o campo é branco", () => {
  it("Cliente novo: Nome, WhatsApp, CPF/CNPJ e E-mail no bloco soft, brancos", async () => {
    mounted = await mountSuspended(PosCustomerModal, { props: customer(null), global: { stubs: { Icon: true } } });
    expectSoftBlockWithWhiteFields("[data-customer-state]", 4);
  });

  it("do cadastro: os campos e as Restrições e Observações dos Padrões, brancos; a lista dos Padrões é soft", async () => {
    mounted = await mountSuspended(PosCustomerModal, { props: customer(MARIA), global: { stubs: { Icon: true } } });
    expectSoftBlockWithWhiteFields("[data-customer-state]", 6);
    const list = document.body.querySelector<HTMLElement>("[data-customer-defaults-list]")!;
    expect(list.className.split(/\s+/).filter((c) => /^border(-|$)/.test(c)), "a lista dos Padrões tem borda").toEqual([]);
    expect(list.dataset.slot, "a lista dos Padrões é cartão do kit").toBe("root");
    expect(list.className, "a lista dos Padrões é soft").toContain("bg-elevated/50");
  });

  it("Recebimento: a taxa combinada fica no bloco soft da taxa, branca", async () => {
    mounted = await mountSuspended(PosFulfillmentModal, {
      props: {
        open: true, fulfillmentOptions: [], fulfillmentType: "delivery", fulfillmentConfirmed: true, savedAddresses: [],
        addressAutocomplete: null, deliveryAddress: "Rua Pará", deliveryStreetNumber: "86", deliveryNeighborhood: "Centro",
        deliveryComplement: "", deliveryInstructions: "", scheduleLabel: "Hoje", deliveryFeeOverride: true,
        deliveryFeeOverrideInput: "", deliveryFeeQ: 0, deliveryFeeSource: "", deliveryDistanceKm: null, orderNotes: "",
      },
    });
    expectSoftBlockWithWhiteFields("[data-pos-delivery-fee]", 1);
  });
});
