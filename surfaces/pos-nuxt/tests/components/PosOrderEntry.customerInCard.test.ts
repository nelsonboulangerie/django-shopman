// A ETAPA CLIENTE PERGUNTA NO PRÓPRIO CARTÃO (#2578, resto do WP-E10). Recebimento e
// data já se escolhiam no cartão do assistente; o cliente ainda abria a busca do
// cabeçalho num diálogo por cima dele. Agora a etapa traz a mesma busca, sem a
// moldura do diálogo (`PosCustomerModal` com `inline`, no slot `customer`): o foco
// chega na busca, o cadastro escolhido fica à vista com o foco no Concluir (como no
// diálogo, #2825), e o Concluir segue para a data, com o foco no dia.
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, reactive, ref } from "vue";

import PosCustomerModal from "~/components/PosCustomerModal.vue";
import PosOrderEntry from "~/components/PosOrderEntry.vue";
import PosTabHeader from "~/components/PosTabHeader.vue";
import type { CustomerDecision } from "~/presentation/customerDecision";
import type { OrderSetupIssue } from "~/presentation/orderSetup";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn().mockResolvedValue({}) }));
mockNuxtImport("$fetch", () => fetchMock);

const RESULT = { ref: "CUST-B", name: "Bruno Souza", phone: "+5543999990022", email: "", document: "" };
const LOOKUP = { ref: "CUST-B", name: "Bruno Souza", phone: "+5543999990022", email: "", tax_id: "", fiscal_prefs: {} };
const SCHEDULE = {
  today: "2099-09-10",
  availableDates: ["2099-09-10", "2099-09-11", "2099-09-12"],
  maxDate: "2099-10-10",
  windows: [{ ref: "slot-10", label: "10h às 10h30", enabled: true }],
  bottleneckName: "",
  readyAt: "",
  pending: false,
  failed: false,
};

// A página, em miniatura: o assistente com a busca de cliente no slot, e o estado da
// venda que a escolha muda (o lookup do cadastro e, com ele, a regra da encomenda).
const sale = reactive({
  issue: "customer" as OrderSetupIssue,
  name: "",
  phone: "",
  lookup: null as typeof LOOKUP | null,
  lookupBusy: false,
  results: [RESULT],
});
const entry = ref<{ focusCurrent: () => void } | null>(null);
const Page = defineComponent({
  setup() {
    return () => h(PosOrderEntry, {
      ref: entry,
      issue: sale.issue,
      scheduleLabel: "",
      loading: false,
      fulfillmentOptions: [],
      schedule: SCHEDULE,
    }, {
      customer: ({ active, bind, open }: { active: boolean; bind: (piece: unknown) => void; open: (value: boolean) => void }) =>
        h(PosCustomerModal, {
          ref: bind,
          inline: true,
          open: active,
          customerName: sale.name,
          customerPhone: sale.phone,
          customerTaxId: "",
          customerEmail: "",
          customerLookup: sale.lookup,
          searchResults: sale.results,
          searchBusy: false,
          lookupBusy: sale.lookupBusy,
          "onUpdate:open": open,
          onSelectResult: () => {
            sale.name = RESULT.name;
            sale.results = [];
            sale.lookupBusy = true;
          },
        }),
    });
  },
});

type Wrapper = Awaited<ReturnType<typeof mountSuspended>>;
let mounted: Wrapper | null = null;
async function mount() {
  Object.assign(sale, { issue: "customer", name: "", phone: "", lookup: null, lookupBusy: false, results: [RESULT] });
  mounted = await mountSuspended(Page, { attachTo: document.body, global: { stubs: { Icon: true } } });
  return mounted;
}
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

const settled = () => new Promise((resolve) => setTimeout(resolve, 80));
const step = () => document.querySelector("[data-order-step='customer']") as HTMLElement;
const search = () => step().querySelector("input[aria-label='Buscar cliente']") as HTMLInputElement | null;
const conclude = () => step().querySelector("[data-pos-customer-conclude]") as HTMLButtonElement | null;
const visibleStep = () => [...document.querySelectorAll<HTMLElement>("[data-order-step]")]
  .filter((el) => el.style.display !== "none").map((el) => el.dataset.orderStep);
const currentNav = () => [...document.querySelectorAll("[data-order-step-nav]")]
  .findIndex((el) => el.getAttribute("aria-current") === "step");

describe("assistente da encomenda: o cliente no próprio cartão (#2578)", () => {
  it("a etapa Cliente traz a busca do cabeçalho, sem diálogo por cima do assistente", async () => {
    await mount();
    expect(search(), "a busca de cliente mora no cartão da etapa").not.toBeNull();
    expect(conclude(), "o gesto que conclui mora no cartão da etapa").not.toBeNull();
    expect(document.querySelector("[role='dialog']"), "nenhum diálogo aberto").toBeNull();
    expect([...step().querySelectorAll("button")].some((b) => b.textContent?.trim() === "Identificar cliente")).toBe(false);
    // Sem cadastro e sem nada escrito, não há o que concluir.
    expect(conclude()!.disabled).toBe(true);
  });

  it("chegando na etapa, o foco está na busca", async () => {
    await mount();
    entry.value!.focusCurrent();
    await settled();
    expect(document.activeElement).toBe(search());
  });

  it("escolhido o cadastro, a etapa fica à vista com o foco no Concluir; o Concluir segue para a data, com o foco no dia", async () => {
    await mount();
    await settled();
    const option = step().querySelector<HTMLElement>("[role='option']");
    expect(option, "o cadastro achado aparece na lista do cartão").not.toBeNull();
    option!.click();
    await settled();
    // O lookup chegou: a venda tem cliente, e a regra da encomenda passa a pedir a data.
    Object.assign(sale, { lookup: LOOKUP, phone: LOOKUP.phone, lookupBusy: false, issue: "schedule" });
    await settled();
    expect(visibleStep(), "o cadastro escolhido fica à vista para conferir").toEqual(["customer"]);
    expect(currentNav()).toBe(0);
    expect(step().textContent).toContain("Cadastro existente · Bruno Souza");
    expect(document.activeElement).toBe(conclude());
    conclude()!.click();
    await settled();
    expect(visibleStep()).toEqual(["schedule"]);
    expect(document.activeElement).toBe(document.querySelector("[data-order-step='schedule'] [data-day-option][tabindex='0']"));
  });

  it("a pergunta de contato da etapa não abre o diálogo do cabeçalho por cima do cartão", async () => {
    // A mesma decisão chega ao cartão e à barra da venda; com a etapa no cartão, o
    // diálogo do cabeçalho não a recebe e segue fechado.
    const conflict: CustomerDecision = {
      kind: "contact_conflict",
      field: "phone",
      typed: "(43) 99999-0022",
      current: { ref: "CUST-A", name: "Ana Prado", value: "+5543999990011" },
      other: { ref: "CUST-B", name: "Bruno Souza", value: "+5543999990022" },
    };
    const header = await mountSuspended(PosTabHeader, { props: {
      salesMode: "order", tabDisplay: "", hasOpenTab: true, canRename: false,
      customerName: "Ana Prado", customerPhone: "", customerTaxId: "", customerEmail: "", customerLookup: null,
      lookupBusy: false, searchResults: [], searchBusy: false, fulfillmentType: "pickup",
      fulfillmentLabel: "Retirada", scheduleLabel: "", scheduled: false, loading: false,
      customerInline: true,
    } });
    await header.setProps({ customerDecision: conflict });
    await settled();
    const modal = header.findComponent(PosCustomerModal);
    expect(modal.props("customerDecision"), "a decisão é do cartão, não do diálogo do cabeçalho").toBeNull();
    expect(modal.emitted("update:open"), "o diálogo do cabeçalho não pede para abrir").toBeUndefined();
    expect(document.querySelector("[role='dialog']")).toBeNull();
    header.unmount();
  });
});
