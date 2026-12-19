// O CAMPO DENTRO DO CARTÃO DA ETAPA LEVA O PRÓPRIO FUNDO (dono, 19/12/2026: "não observou
// a cor correta de fundo dos campos do formulario dentro do card"). O campo do Nuxt UI
// (`outline`) pinta `bg-default`, o tom da página, e só se lê como campo sobre o cartão
// (`bg-card`), como no diálogo Cliente e no Recebimento. A etapa do assistente era um
// `div` com borda e sem fundo de cartão: a busca e os campos do endereço tinham a cor do
// chão, e o tom da etapa pendente os deixava mais claros que o bloco. A regra: entre o
// campo e a página há um cartão (`NuxtCard` outline). O bloco `soft` de dentro é camada
// translúcida sobre ele (D1), não outra superfície.
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";

import PosCustomerModal from "~/components/PosCustomerModal.vue";
import PosFulfillmentModal from "~/components/PosFulfillmentModal.vue";
import PosOrderEntry from "~/components/PosOrderEntry.vue";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn().mockResolvedValue({}) }));
mockNuxtImport("$fetch", () => fetchMock);

const RESULT = { ref: "CUST-B", name: "Bruno Souza", phone: "+5543999990022", email: "", document: "" };

// A página, em miniatura: o assistente com as duas peças sem moldura nos slots.
const Page = (issue: "customer" | "address") => defineComponent({
  setup() {
    return () => h(PosOrderEntry, {
      issue,
      delivery: issue === "address",
      chosenFulfillment: issue === "address" ? "delivery" : "",
      scheduleLabel: "Amanhã",
      loading: false,
      fulfillmentOptions: [],
      savedAddresses: [],
    }, {
      customer: ({ active, bind }: { active: boolean; bind: (piece: unknown) => void }) => h(PosCustomerModal, {
        ref: bind, inline: true, open: active, customerName: "", customerPhone: "", customerTaxId: "",
        customerEmail: "", customerLookup: null, searchResults: [RESULT], searchBusy: false, lookupBusy: false,
      }),
      address: ({ active, bind }: { active: boolean; bind: (piece: unknown) => void }) => h(PosFulfillmentModal, {
        ref: bind, inline: true, open: active, fulfillmentOptions: [], fulfillmentType: "delivery",
        fulfillmentConfirmed: true, savedAddresses: [], addressAutocomplete: null, deliveryAddressStructured: {},
        deliveryAddress: "", deliveryStreetNumber: "", deliveryNeighborhood: "", deliveryComplement: "",
        deliveryInstructions: "", scheduleLabel: "Amanhã", deliveryFeeOverride: false, deliveryFeeOverrideInput: "",
        deliveryFeeQ: 0, deliveryFeeSource: "", deliveryFeeStatus: "resolved", deliveryDistanceKm: null, orderNotes: "",
      }),
    });
  },
});

type Wrapper = Awaited<ReturnType<typeof mountSuspended>>;
let mounted: Wrapper | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

// O fundo do campo: `bg-field`, no campo do Nuxt UI e no `UiInput` da busca de cliente. Fora
// do `soft` é o tom da página; dentro dele, o cartão de fora no claro (dono, 19/12/2026,
// `operator-kit/tests/components/fieldOnSoftCard.test.ts`).
const PAGE = ["bg-field"];
const FIELDS = "input:not([type=checkbox]):not([type=radio]):not([type=hidden]), textarea, button[role=combobox]";
// Fundo opaco é a classe `bg-<token>` sem transparência; `bg-elevated/50` (o `soft`) e
// `bg-primary/5` são camadas sobre o que está atrás.
const fill = (el: Element) => [...el.classList].find((c) => /^bg-[a-z]+$/.test(c) && c !== "bg-transparent");
function surfaceUnder(field: Element) {
  for (let n = field.parentElement; n && n !== document.body; n = n.parentElement) {
    const opaque = fill(n);
    if (opaque) return opaque;
  }
  return "a página";
}

describe("assistente da encomenda: o campo sobre o cartão da etapa", () => {
  it("as quatro etapas são o cartão do kit, com o fundo de cartão", async () => {
    mounted = await mountSuspended(Page("customer"), { attachTo: document.body, global: { stubs: { Icon: true } } });
    for (const key of ["customer", "schedule", "fulfillment", "address"]) {
      const step = document.querySelector<HTMLElement>(`[data-order-step='${key}']`);
      expect(step, `a etapa ${key} está montada`).not.toBeNull();
      expect(fill(step!), `a etapa ${key} pinta o fundo de cartão`).toBe("bg-card");
    }
  });

  for (const [issue, label] of [["customer", "Cliente"], ["address", "Onde entregar?"]] as const) {
    it(`na etapa ${label}, cada campo pinta o próprio fundo sobre o cartão, como no diálogo`, async () => {
      mounted = await mountSuspended(Page(issue), { attachTo: document.body, global: { stubs: { Icon: true } } });
      const step = document.querySelector<HTMLElement>(`[data-order-step='${issue}']`)!;
      const fields = [...step.querySelectorAll(FIELDS)];
      expect(fields.length, "a etapa traz os campos da peça").toBeGreaterThan(0);
      for (const field of fields) {
        const name = field.getAttribute("aria-label") || field.getAttribute("placeholder") || field.tagName;
        expect(PAGE, `${name}: o campo pinta o próprio fundo`).toContain(fill(field));
        expect(surfaceUnder(field), `${name}: o campo assenta no cartão, não na página`).toBe("bg-card");
      }
    });
  }
});
