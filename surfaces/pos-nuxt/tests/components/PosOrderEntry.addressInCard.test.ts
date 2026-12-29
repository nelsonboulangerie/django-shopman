// O ENDEREÇO NOVO NO PRÓPRIO CARTÃO (#2578, resto do WP-E10). Cliente, data,
// recebimento e o endereço já cadastrado se escolhiam no cartão do assistente; o
// endereço novo ainda abria o formulário de entrega (`PosFulfillmentModal`: CEP,
// autocompletar, mapa e taxa) num diálogo por cima dele. Agora a etapa Endereço traz o
// mesmo formulário, sem a moldura do diálogo (`inline`, no slot `address`): o foco
// chega na busca, o CEP preenche os campos e a taxa aparece no cartão, e o gesto de
// avanço é um só, o "Montar encomenda", que só segue com o endereço completo.
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, defineComponent, h, reactive, ref } from "vue";

import PosFulfillmentModal from "~/components/PosFulfillmentModal.vue";
import PosOrderEntry from "~/components/PosOrderEntry.vue";
import type { SavedAddressProjection, StructuredAddressProjection } from "~/types/pos";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);

const CEP_CENTRO = {
  postal_code: "86010-000", route: "Rua Pará", neighborhood: "Centro", city: "Londrina", state_code: "PR",
  formatted_address: "Rua Pará, Centro, Londrina/PR",
};
const HOME: SavedAddressProjection = {
  id: 1, label: "Casa", label_key: "home", label_custom: "", formatted_address: "Rua 1, 100 · Centro · Londrina/PR",
  route: "Rua 1", street_number: "100", neighborhood: "Centro", city: "Londrina", state_code: "PR",
  postal_code: "86010-000", complement: "", delivery_instructions: "", is_default: true,
};

// A página, em miniatura: o assistente com o formulário de entrega no slot, e o estado
// da venda que ele escreve (o endereço e, com ele, a regra da encomenda).
const sale = reactive({
  saved: [] as SavedAddressProjection[],
  address: "",
  number: "",
  neighborhood: "",
  complement: "",
  instructions: "",
  structured: {} as StructuredAddressProjection,
  feeQ: 0,
  feeSource: "",
  completes: 0,
});
const chosen = computed(() => (sale.saved.some((a) => a.route === sale.address && a.street_number === sale.number) ? "1" : ""));
const entry = ref<{ focusCurrent: () => void } | null>(null);
const Page = defineComponent({
  setup() {
    return () => h(PosOrderEntry, {
      ref: entry,
      issue: sale.address.trim() ? "" : "address",
      delivery: true,
      scheduleLabel: "Amanhã",
      loading: false,
      chosenFulfillment: "delivery",
      savedAddresses: sale.saved,
      chosenAddress: chosen.value,
      addressSummary: sale.address ? `${sale.address}, ${sale.number}` : "",
      onPickAddress: (a: SavedAddressProjection) => Object.assign(sale, { address: a.route, number: a.street_number }),
      onComplete: () => { sale.completes += 1; },
    }, {
      address: ({ active, bind, open }: { active: boolean; bind: (piece: unknown) => void; open: (value: boolean) => void }) =>
        h(PosFulfillmentModal, {
          ref: bind,
          inline: true,
          open: active,
          fulfillmentOptions: [],
          fulfillmentType: "delivery",
          fulfillmentConfirmed: true,
          savedAddresses: sale.saved,
          addressAutocomplete: null,
          deliveryAddressStructured: sale.structured,
          deliveryAddress: sale.address,
          deliveryStreetNumber: sale.number,
          deliveryNeighborhood: sale.neighborhood,
          deliveryComplement: sale.complement,
          deliveryInstructions: sale.instructions,
          scheduleLabel: "Amanhã",
          deliveryFeeOverride: false,
          deliveryFeeOverrideInput: "",
          deliveryFeeQ: sale.feeQ,
          deliveryFeeSource: sale.feeSource,
          deliveryFeeStatus: "resolved",
          deliveryDistanceKm: null,
          orderNotes: "",
          "onUpdate:open": open,
          "onUpdate:deliveryAddressStructured": (v: StructuredAddressProjection) => { sale.structured = v; },
          "onUpdate:deliveryAddress": (v: string) => { sale.address = v; },
          "onUpdate:deliveryStreetNumber": (v: string) => { sale.number = v; },
          "onUpdate:deliveryNeighborhood": (v: string) => { sale.neighborhood = v; },
          "onUpdate:deliveryComplement": (v: string) => { sale.complement = v; },
          "onUpdate:deliveryInstructions": (v: string) => { sale.instructions = v; },
        }),
    });
  },
});

type Wrapper = Awaited<ReturnType<typeof mountSuspended>>;
let mounted: Wrapper | null = null;
async function mount(initial: Partial<typeof sale> = {}) {
  Object.assign(sale, {
    saved: [], address: "", number: "", neighborhood: "", complement: "", instructions: "",
    structured: {}, feeQ: 0, feeSource: "", completes: 0, ...initial,
  });
  mounted = await mountSuspended(Page, { attachTo: document.body, global: { stubs: { Icon: true } } });
  return mounted;
}
beforeEach(() => {
  fetchMock.mockReset();
  Element.prototype.scrollIntoView = vi.fn() as unknown as Element["scrollIntoView"];
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

const settled = () => new Promise((resolve) => setTimeout(resolve, 80));
const step = () => document.querySelector("[data-order-step='address']") as HTMLElement;
const field = (key: string) => step().querySelector<HTMLInputElement>(`[data-focus-target="delivery-${key}"] input`);
const complete = () => document.querySelector("[data-order-complete]") as HTMLButtonElement;
const gestures = () => [...document.querySelectorAll("button")]
  .map((b) => b.textContent?.trim() ?? "")
  .filter((text) => ["Entrega neste endereço", "Informar endereço", "Trocar endereço", "Continuar"].includes(text) || text.startsWith("Montar encomenda"));
const COMPLETE_ADDRESS = {
  address: "Rua Pará", number: "86", neighborhood: "Centro",
  structured: { route: "Rua Pará", street_number: "86", neighborhood: "Centro", city: "Londrina", state_code: "PR", postal_code: "86010-000" },
};

describe("assistente da encomenda: o endereço novo no próprio cartão (#2578)", () => {
  it("sem endereço do cliente, a etapa traz a busca, os campos e a taxa no cartão, sem diálogo por cima", async () => {
    await mount();
    expect(field("search"), "a busca do endereço mora no cartão da etapa").not.toBeNull();
    for (const key of ["route", "number", "neighborhood", "postal_code", "city"]) expect(field(key), key).not.toBeNull();
    expect(step().querySelector("[data-pos-delivery-fee-amount]"), "a taxa no cartão").not.toBeNull();
    expect(document.querySelector("[role='dialog']"), "nenhum diálogo aberto").toBeNull();
    expect(gestures(), "um gesto só de avanço: o do assistente").toEqual(["Montar encomenda"]);
    // D1: dentro do cartão da etapa, o bloco da taxa é cartão `soft`, sem borda.
    const fee = step().querySelector<HTMLElement>("[data-pos-delivery-fee]");
    expect(fee?.dataset.slot, "a taxa é cartão do kit").toBe("root");
    expect(fee!.className, "a taxa é soft").toContain("bg-elevated/50");
    expect(fee!.className.split(/\s+/).filter((c) => /^border(-|$)/.test(c)), "a taxa sem borda").toEqual([]);
    // Vazio, o "Montar encomenda" diz o que falta e leva à rua, sem montar (O3).
    expect(complete().disabled, "o gesto de avanço age com o endereço vazio").toBe(false);
    complete().click();
    await settled();
    expect(sale.completes).toBe(0);
    expect(document.activeElement).toBe(field("route"));
  });

  it("chegando na etapa, o foco está na busca do endereço", async () => {
    await mount();
    entry.value!.focusCurrent();
    await settled();
    expect(field("search"), "a busca do endereço mora no cartão da etapa").not.toBeNull();
    expect(document.activeElement).toBe(field("search"));
  });

  it("CEP na busca + Enter: preenche rua, bairro, cidade e UF no cartão, o foco vai ao número, e a taxa aparece", async () => {
    fetchMock.mockResolvedValue(CEP_CENTRO);
    await mount();
    const search = field("search");
    expect(search, "a busca do endereço mora no cartão da etapa").not.toBeNull();
    search!.focus();
    search!.value = "86010-000";
    search!.dispatchEvent(new Event("input", { bubbles: true }));
    search!.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.activeElement).toBe(field("number")));
    expect(sale.address).toBe("Rua Pará");
    expect(sale.structured).toMatchObject({ city: "Londrina", state_code: "PR", postal_code: "86010-000" });
    Object.assign(sale, { feeQ: 800, feeSource: "zone" });
    await settled();
    expect(step().querySelector("[data-pos-delivery-fee-amount]")!.textContent).toContain("8,00");
    expect(document.querySelector("[role='dialog']")).toBeNull();
  });

  it("o Montar encomenda confere o endereço: sem o número, aponta o campo e não monta; completo, monta", async () => {
    await mount({ ...COMPLETE_ADDRESS, number: "", structured: { ...COMPLETE_ADDRESS.structured, street_number: "" } });
    expect(field("number"), "os campos do endereço moram no cartão da etapa").not.toBeNull();
    expect(complete().disabled).toBe(false);
    complete().click();
    await settled();
    expect(sale.completes, "endereço sem número não monta a encomenda").toBe(0);
    expect(step().querySelector("[data-pos-address-row-error]")?.textContent).toBe('Informe o número (ou "s/n").');
    expect(document.activeElement).toBe(field("number"));
    sale.number = "86";
    await settled();
    complete().click();
    await settled();
    expect(sale.completes, "completo, o mesmo gesto monta a encomenda").toBe(1);
  });

  it("com endereço do cliente, \"Informar outro endereço\" traz o formulário ao cartão, com o foco na busca; escolher o da lista o recolhe", async () => {
    await mount({ saved: [HOME], address: "Rua 1", number: "100" });
    expect(field("search"), "com o endereço da lista marcado, o formulário fica recolhido").toBeNull();
    const other = step().querySelector<HTMLButtonElement>("[data-order-address-other]");
    expect(other?.textContent?.trim()).toBe("Informar outro endereço");
    other!.click();
    await settled();
    expect(field("search"), "o endereço novo no cartão, não num diálogo").not.toBeNull();
    expect(document.querySelector("[role='dialog']")).toBeNull();
    expect(document.activeElement).toBe(field("search"));
    step().querySelector<HTMLElement>("[data-pos-saved-addresses] [role='radio']")!.click();
    await settled();
    expect(field("search")).toBeNull();
  });
});
