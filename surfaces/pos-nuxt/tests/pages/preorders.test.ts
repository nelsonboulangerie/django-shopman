import { setResponseStatus } from "h3";
import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { flushPromises, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, reactive, ref } from "vue";

import DetailPage from "~/pages/preorders/[ref].vue";
import PreordersPage from "~/pages/preorders/index.vue";
import { TO_RECEIVE_CLASS } from "~/presentation/preorders";
import type { PreorderCard, PreorderDetail, PreorderListResponse, PreorderSearchResponse } from "~/types/preorders";

import { answerConfirm, useConfirmState } from "../../../operator-kit/app/composables/useConfirm";
import { toneBadge } from "../../../operator-kit/app/presentation/orderDetail";

import { makeProjection } from "../composables/_posSaleHarness";
import { warmUpMount } from "../support/mountWarmup";

// Este arquivo roda no primeiro lote, com o Vite frio: o primeiro mount paga a
// raiz do app num hook, fora do primeiro teste (ver `mountWarmup.ts`).
warmUpMount();

// A tela única das Encomendas (busca no topo, Dia | Semana, filtros, o lote das
// vias que faltam) e o detalhe — que imprime a Via Pedido e oferece cada gesto (entregar,
// editar, reagendar, cancelar) só quando o servidor diz que pode.

const printOne = vi.fn().mockResolvedValue(true);
const printBatch = vi.fn().mockResolvedValue(true);
const call = vi.fn();
// A espera do Pix é a da venda (`usePixStatusPoll`); aqui o teste diz como ela acaba.
const pixPoll = vi.hoisted(() => ({ start: vi.fn(), stop: vi.fn() }));
vi.mock("~/composables/usePixStatusPoll", () => ({ usePixStatusPoll: () => pixPoll }));
const kick = vi.fn().mockResolvedValue(true);
const agentPrint = vi.fn().mockResolvedValue({ status: "printed", detail: "" });
const danfeFetched = vi.fn();

mockNuxtImport("usePosTerminal", () => async () => ({
  // As formas da loja como o servidor as publica: o saldo da encomenda oferece só
  // as que a entrega no balcão recebe (dinheiro, débito, crédito).
  pos: computed(() => makeProjection({
    has_open_cash_session: true,
    payment_methods: [
      { ref: "cash", label: "Dinheiro" },
      { ref: "pix", label: "Pix" },
      { ref: "credit", label: "Crédito" },
      { ref: "debit", label: "Débito" },
    ],
  })),
  pending: ref(false),
  refresh: vi.fn().mockResolvedValue(undefined),
}));
mockNuxtImport("useOperatorLock", () => () => ({ operator: ref({ name: "Ana" }), lock: vi.fn() }));
mockNuxtImport("usePosAction", () => () => ({ call }));
mockNuxtImport("useCounterAgent", () => () => ({ kick, print: agentPrint, canPrint: ref(true) }));
mockNuxtImport("usePosOrderTickets", () => () => ({
  printOne,
  printBatch,
  printing: ref(false),
  printingRef: ref(""),
  hasPrinter: ref(true),
  printerUnavailableReason: ref(""),
}));
const navigate = vi.fn().mockResolvedValue(undefined);
mockNuxtImport("navigateTo", () => (...args: unknown[]) => navigate(...args));
// A rota é REATIVA: a tela guarda o estado na query, e o `replace` do router é
// o que muda a tela.
const route = reactive({ params: { ref: "NB-7" }, query: {} as Record<string, string>, path: "/preorders" });
const replace = vi.fn((to: { query: Record<string, string> }) => {
  route.query = { ...to.query };
  return Promise.resolve();
});
mockNuxtImport("useRoute", () => () => route);
mockNuxtImport("useRouter", () => () => ({
  replace,
  afterEach: vi.fn(),
  beforeResolve: vi.fn(),
}));

function card(partial: Partial<PreorderCard> = {}): PreorderCard {
  return {
    ref: "NB-7", channel_display_id: "", customer_name: "Ana Souza", channel_ref: "web",
    channel_label: "Loja online", fulfillment_type: "pickup", fulfillment_label: "Retirada",
    commitment_date: "2026-09-26", commitment_date_display: "hoje", window_label: "9h às 10h",
    window_start: "09:00", status: "accepted", situation: "to_pay", situation_label: "A pagar",
    payment_state: "to_receive",
    total_q: 3600, total_display: "R$ 36,00", balance_q: 3600, balance_display: "R$ 36,00",
    items_summary: "2x Pão", items_count: 2, ticket_printed: false, ...partial,
  };
}

let readFailure: { detail: string; error: { code: string } } | null = null;
let week: PreorderListResponse;
let detail: PreorderDetail;
let found: PreorderSearchResponse;
const searched = vi.fn();
const listed = vi.fn();

// Os favoritos do balcão (o painel e a faixa de filtros rápidos): um fixado.
registerEndpoint("/api/v1/backstage/saved-views/", () => ({
  views: [
    { id: 9, surface: "pos", screen: "preorders", name: "Entregas a receber", query: { filters: { fulfillment: ["delivery"], pay: ["to_receive"] } }, pinned: true },
  ],
}));
registerEndpoint("/api/v1/backstage/pos/preorders/", (event) => {
  listed(event.path);
  if (readFailure) { setResponseStatus(event, 403); return readFailure; }
  return week;
});
registerEndpoint("/api/v1/backstage/pos/preorders/search/", (event) => {
  searched(event.path);
  return found;
});
let paymentCheckDue = false;
const paymentChecked = vi.fn();
registerEndpoint("/api/v1/backstage/pos/preorders/NB-7/", (event) => {
  if (readFailure) { setResponseStatus(event, 403); return readFailure; }
  return { order: detail,
  payment_check_due: paymentCheckDue,
  generated_at: "2026-09-26T12:00:00Z",
  contract_version: 1,
  };
});
// A conferência do cartão é comando (A8-1): o detalhe só lê.
registerEndpoint("/api/v1/backstage/pos/preorders/NB-7/payment/check/", (event) => {
  paymentChecked(event.method);
  return { ok: true, changed: false, payment_check_due: true };
});
// A DANFE da encomenda entregue: o servidor compõe a bobina (P2-27).
registerEndpoint("/api/v1/backstage/pos/orders/NB-7/danfe-escpos/", () => {
  danfeFetched();
  return { ok: true, payload_b64: "REFORkU=", title: "danfe:NB-7", reprint: false };
});
registerEndpoint("/api/v1/backstage/pos/schedule/", () => ({
  ok: true, today: "2026-09-26", date: "2026-09-26", max_preorder_days: 30,
  available_dates: ["2026-09-26", "2026-09-27", "2026-09-28"],
  windows: [{ ref: "slot-09", label: "A partir das 9h" }], earliest_window_ref: "slot-09",
  ready_at: "", bottleneck_name: "", grid: "canonical", is_today: true, readiness_unavailable: false,
}));

const mounted: VueWrapper[] = [];
async function mount(page: unknown) {
  clearNuxtData();
  const wrapper = await mountSuspended(page as never, {
    global: { stubs: { PosFunctionRail: true, RailToggle: true, MoreBelow: true } },
  });
  mounted.push(wrapper as unknown as VueWrapper);
  await flushPromises();
  await flushPromises();
  return wrapper;
}

beforeEach(() => {
  readFailure = null;
  // Os dias virados na grade vivem no estado do app (sobrevivem à volta do detalhe):
  // cada teste começa com só hoje aberto.
  useState<string[]>("pos-preorders-flipped-days").value = [];
  week = {
    ok: true, date_from: "2026-09-26", date_to: "2026-10-02", today: "2026-09-26", max_batch: 200,
    count: 2, total_q: 6000, total_display: "R$ 60,00", to_receive_q: 3600, to_receive_display: "R$ 36,00",
    days: Array.from({ length: 7 }, (_, i) => ({
      date: `2026-09-${26 + i}`,
      date_display: "", weekday_display: ["sáb", "dom", "seg", "ter", "qua", "qui", "sex"][i]!,
      day_display: `${26 + i}/09`, is_today: i === 0,
      orders_count: i === 0 ? 2 : 0, total_q: i === 0 ? 6000 : 0,
      total_display: i === 0 ? "R$ 60,00" : "R$ 0,00",
      to_receive_q: i === 0 ? 3600 : 0, to_receive_display: i === 0 ? "R$ 36,00" : "R$ 0,00",
      orders: i === 0 ? [card(), card({ ref: "NB-8", customer_name: "Bia", fulfillment_type: "delivery", fulfillment_label: "Entrega", window_label: "14h às 15h", window_start: "14:00", total_q: 2400, total_display: "R$ 24,00", situation: "paid", situation_label: "Pago", payment_state: "paid", balance_q: 0, balance_display: "R$ 0,00", ticket_printed: true })] : [],
    })),
  };
  detail = {
    ref: "NB-7", status: "accepted", status_label: "Aceito", context: "pos",
    actions: [{ ref: "comment", label: "Comentar", enabled: true, reason: "", payload_schema: { base_revision: "rev-comment" } }],
    channel_ref: "web", channel_name: "Loja online", channel_icon: "language", total_display: "R$ 36,00",
    customer_name: "Ana Souza", customer_ref: "C-1", customer_phone: "(43) 99988-7766",
    customer_phone_uri: "tel:+5543999887766", customer_whatsapp_url: "https://wa.me/5543999887766",
    customer_email: "", customer_relay_phone: "", customer_relay_code: "", customer_relay_expires_at: "",
    fulfillment_type: "pickup", fulfillment_label: "Retirada", schedule_label: "Hoje · 9h às 10h",
    delivery_address: "", delivery_instructions: "", payment_method_label: "Dinheiro na retirada",
    payment_status_label: "Pendente", payment_link_notice: "", test_order_notice: "",
    is_gift: false, gift_recipient_name: "", gift_recipient_phone: "", gift_message: "", gift_hide_values: false,
    customer_profile: null, fiscal_status_label: "", fiscal_links: [],
    items: [{ sku: "PAO", name: "Pão", qty: "2", unit_price_display: "R$ 18,00", total_display: "R$ 36,00" }],
    customer_note: "Sem açúcar", kitchen_note: "Separar antes das 9h", timeline: [],
    counter: {
      card: card(), ticket_printed: false, revision: "rev-1", actor_id: 7,
      hand_over: {
        allowed: true, needs_payment: true, amount_q: 3600, amount_display: "R$ 36,00",
        suggested_method: "cash", block_reason: "", digital_charge_notice: "",
      },
      cancel: { allowed: true, requires_approval: false, block_reason: "" },
      reschedule: {
        allowed: true, block_reason: "", date: "2026-09-26", slot: "slot-09",
        skus: ["PAO"], revision: "rev-schedule",
      },
      edit: { allowed: true, block_reason: "", cancel_and_redo: false, revision: "rev-edit" },
    },
    managers: [{ username: "gerente", name: "Gerente" }],
    cancel_reasons: [
      { key: "customer_request", label: "O cliente pediu", customer_text: "Conforme sua solicitação." },
      { key: "other", label: "Outro motivo", customer_text: "Sentimos muito pelo imprevisto." },
    ],
  };
  found = {
    ok: true, query: "ana", today: "2026-09-26", include_completed: false, completed_days: 30,
    open_count: 1, open: [card()], completed_count: 0, completed: [],
  };
  printOne.mockClear();
  printBatch.mockClear();
  replace.mockClear();
  searched.mockClear();
  listed.mockClear();
  call.mockReset();
  pixPoll.start.mockClear();
  pixPoll.stop.mockClear();
  call.mockResolvedValue({ ok: true, received_q: 3600, status: "completed" });
  kick.mockClear();
  agentPrint.mockClear();
  danfeFetched.mockClear();
  paymentChecked.mockClear();
  paymentCheckDue = false;
  navigate.mockClear();
  route.query = {};
});
afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
  document.body.innerHTML = "";
});

describe("Detalhe — só lê e imprime a Via Pedido", () => {
  it("leva a entrega com saldo ao mesmo pedido no Gestor, sem receber pela navegação", async () => {
    detail.counter.card.fulfillment_type = "delivery";
    detail.counter.card.situation = "delivered";
    detail.counter.hand_over.allowed = false;
    const wrapper = await mount(DetailPage);
    const link = wrapper.get("[data-preorder-payment-manager]");
    expect(link.attributes("href")).toContain("/NB-7");
    expect(link.text()).toBe("Conferir recebimento no Gestor");
    expect(call).not.toHaveBeenCalled();
  });

  it("mostra quem, quanto falta, os itens e a observação do cliente", async () => {
    const wrapper = await mount(DetailPage);
    const text = wrapper.text();
    expect(text).toContain("Ana Souza");
    expect(wrapper.find("[data-order-detail]").attributes("data-order-context")).toBe("pos");
    expect(wrapper.find("[data-preorder-money]").text()).toBe("A receber R$ 36,00");
    expect(wrapper.find("[data-order-items]").text()).toContain("Pão");
    expect(text).toContain("Sem açúcar");
    expect(wrapper.find("[data-kitchen-note]").text()).toContain("Separar antes das 9h");
  });

  it("A8-1: a encomenda que deve cartão pede a conferência por POST ao abrir", async () => {
    paymentCheckDue = true;
    await mount(DetailPage);
    await vi.waitFor(() => expect(paymentChecked).toHaveBeenCalledTimes(1));
    expect(paymentChecked).toHaveBeenCalledWith("POST");
  });

  it("A8-1: sem cartão a conferir, abrir o detalhe não pede nada ao servidor além da leitura", async () => {
    await mount(DetailPage);
    await flushPromises();
    expect(paymentChecked).not.toHaveBeenCalled();
  });

  it("imprime a Via Pedido pela impressão individual que já existe", async () => {
    const wrapper = await mount(DetailPage);
    await wrapper.find("[data-preorder-print]").trigger("click");
    await flushPromises();
    expect(printOne).toHaveBeenCalledWith("NB-7");
  });

  it("P2: a via que já saiu se reimprime aqui, uma por vez (o lote da seção só leva o que falta)", async () => {
    detail.counter.ticket_printed = true;
    const wrapper = await mount(DetailPage);
    const button = wrapper.find("[data-preorder-print]");
    expect(button.text()).toBe("Imprimir 2ª via");
    await button.trigger("click");
    await flushPromises();
    expect(printOne).toHaveBeenCalledWith("NB-7");
  });

  it("⚠️ nenhum botão morto: Editar só existe quando o servidor diz que pode", async () => {
    detail.counter.edit = {
      ...detail.counter.edit,
      allowed: false,
      block_reason: "Esta encomenda já está pronta: não dá mais para editar.",
    };
    const wrapper = await mount(DetailPage);
    const buttons = wrapper.findAll("button").map((b) => b.text());
    expect(buttons.some((label) => label.includes("Editar"))).toBe(false);
  });

  it("Editar troca o detalhe no histórico: entregar depois volta à lista, não a outro detalhe", async () => {
    const wrapper = await mount(DetailPage);
    await wrapper.find("[data-preorder-edit]").trigger("click");
    expect(navigate).toHaveBeenLastCalledWith({ path: "/", query: { edit: "NB-7" } }, { replace: true });
  });
});

const body = () => document.body;
// Escolhe um motivo da lista única no diálogo de cancelar (rádio do Nuxt UI). O
// Nuxt UI 4.13 não põe mais `aria-label` no rádio: o nome vem do `<label>` que
// envolve o item, então o toque vai no rádio do item cujo texto é `label`.
function pickCancelReason(label: string) {
  const item = [...body().querySelectorAll<HTMLElement>('[data-reason-keyed] label[data-slot="item"]')]
    .find((el) => el.textContent?.replace(/\s+/g, " ").trim() === label);
  item!.querySelector<HTMLElement>('[role="radio"]')!.click();
}
async function settle() {
  await flushPromises();
  await flushPromises();
}

describe("Detalhe — receber e entregar (a tela de Pagamento da venda, WP-E5)", () => {
  // O "Receber e entregar" abre a MESMA tela de Pagamento da venda, com o saldo
  // como total: gesto de dinheiro tem uma tela só (dono, 16/11/2026).
  async function opensPayment(wrapper: VueWrapper) {
    await wrapper.find("[data-preorder-hand-over]").trigger("click");
    await settle();
    expect(wrapper.find("[data-preorder-balance-payment]").exists()).toBe(true);
  }
  async function tap(wrapper: VueWrapper, selector: string) {
    await wrapper.find(selector).trigger("click");
    await settle();
  }
  const cta = (wrapper: VueWrapper) => wrapper.find<HTMLButtonElement>("[data-payment-cta]");
  const heroText = (wrapper: VueWrapper) => wrapper.find("[data-pos-total]").text().replace(/\s+/g, " ");

  it("com saldo, o botão diz o gesto inteiro com o valor", async () => {
    const wrapper = await mount(DetailPage);
    expect(wrapper.find("[data-preorder-hand-over]").text()).toBe("Receber R$ 36,00 e entregar");
  });

  it("abre o Pagamento com o saldo como total, as formas da entrega e a encomenda à direita", async () => {
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    expect(heroText(wrapper)).toContain("A receber");
    expect(heroText(wrapper)).toContain("R$ 36,00");
    // O link não entra no saldo (a cliente está no balcão); o Pix entra (#2897).
    const methods = wrapper.findAll("[data-payment-method]").map((button) => button.attributes("data-payment-method"));
    expect(methods).toEqual(["cash", "pix", "credit", "debit"]);
    expect(wrapper.find("[data-balance-summary]").text()).toContain("Encomenda NB-7");
    const totals = wrapper.findAll("[data-balance-totals] > div").map((row) => row.findAll("dt, dd").map((cell) => cell.text().replace(/\s+/g, " ")));
    expect(totals).toEqual([["Total da encomenda", "R$ 36,00"], ["A receber", "R$ 36,00"]]);
    // Sem forma escolhida, Receber não acende (como na venda).
    expect(cta(wrapper).text()).toContain("Receber e entregar");
    expect(cta(wrapper).element.disabled).toBe(true);
    // O detalhe saiu de cena.
    expect(wrapper.find("[data-preorder-counter-panel]").exists()).toBe(false);
  });

  it("dinheiro com troco: a nota de R$ 50 vira o troco grande e o corpo leva a forma e a nota", async () => {
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="cash"]');
    const note50 = wrapper.findAll("button[aria-label^='Recebi nota de']")
      .find((button) => button.attributes("aria-label")!.replace(/\s+/g, " ") === "Recebi nota de R$ 50,00")!;
    await note50.trigger("click");
    await settle();
    expect(heroText(wrapper)).toContain("Troco");
    expect(heroText(wrapper)).toContain("R$ 14,00");
    expect(cta(wrapper).element.disabled).toBe(false);

    await cta(wrapper).trigger("click");
    await settle();

    expect(call).toHaveBeenCalledTimes(1);
    const [path, options] = call.mock.calls[0]!;
    expect(path).toBe("/api/v1/backstage/pos/preorders/NB-7/hand-over/");
    expect(options.body).toMatchObject({
      base_revision: "rev-1",
      tenders: [{ method: "cash", amount_q: 3600 }],
      cash_tendered_q: 5000,
    });
    expect(options.body.client_request_id).toBeTruthy();
    expect(kick).toHaveBeenCalledWith("preorder_cash");
  });

  it("valor absurdo pede a MESMA conferência da venda antes de receber (troco alto, #2212)", async () => {
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="cash"]');
    for (const digit of ["9", "0", "0", "0"]) await tap(wrapper, `button[aria-label="Dígito ${digit}"]`);
    expect(heroText(wrapper)).toContain("8.964,00");
    expect(cta(wrapper).element.disabled).toBe(true);
    expect(wrapper.text()).toContain("Confira o valor recebido");
    const confirmBig = wrapper.findAll("button").find((button) => button.text() === "O troco está certo")!;
    await confirmBig.trigger("click");
    await settle();
    expect(cta(wrapper).element.disabled).toBe(false);
  });

  it("cartão passa pela conferência da maquininha, e o corpo vai sem nota", async () => {
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="debit"]');
    await cta(wrapper).trigger("click");
    await settle();
    expect(call).not.toHaveBeenCalled();
    body().querySelector<HTMLButtonElement>("[data-pos-machine-charged]")!.click();
    await settle();
    expect(call.mock.calls[0]![1].body).toMatchObject({ tenders: [{ method: "debit", amount_q: 3600 }] });
    expect(call.mock.calls[0]![1].body.cash_tendered_q).toBeUndefined();
    expect(kick).not.toHaveBeenCalled();
  });

  it("o teclado é o da venda: letra lança a forma, dígitos editam, F10 divide e Esc volta", async () => {
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    const press = async (key: string) => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
      await settle();
    };
    await press("r");
    for (const digit of ["5", "0"]) await press(digit);
    expect(heroText(wrapper)).toContain("R$ 14,00");
    // O diálogo aberto é o do reka-ui (`data-state="open"`), a mesma régua do shell.
    const openDialog = () => body().querySelector<HTMLElement>('[role="dialog"][data-state="open"]');
    await press("F10");
    await vi.waitFor(() => expect(openDialog()?.textContent).toContain("Em quantas pessoas"));
    // Com o diálogo aberto, as teclas da tela se calam (o Esc é dele).
    openDialog()!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    await settle();
    await vi.waitFor(() => expect(openDialog()).toBeNull());
    await press("Escape");
    expect(wrapper.find("[data-preorder-balance-payment]").exists()).toBe(false);
  });

  it("P2-14: com o Pagamento aberto o PDV não trava por ociosidade; voltar solta a trava", async () => {
    const hold = useState<boolean>("pos-payment-hold", () => false);
    const wrapper = await mount(DetailPage);
    expect(hold.value).toBe(false);
    await opensPayment(wrapper);
    expect(hold.value).toBe(true);
    await tap(wrapper, "[data-preorder-balance-back]");
    expect(wrapper.find("[data-preorder-balance-payment]").exists()).toBe(false);
    expect(hold.value).toBe(false);
  });

  it("entregue, o PDV volta para o recorte de onde veio", async () => {
    const wrapper = await mount(DetailPage);
    route.query = { back: "/preorders?mode=week" };
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="cash"]');
    await cta(wrapper).trigger("click");
    await settle();
    expect(navigate).toHaveBeenCalledWith("/preorders?mode=week");
  });

  it("já paga: o gesto é só Entregar, uma pergunta e nenhuma forma", async () => {
    detail.counter.hand_over = {
      ...detail.counter.hand_over,
      needs_payment: false,
      amount_q: 0,
      amount_display: "R$ 0,00",
    };
    const wrapper = await mount(DetailPage);
    expect(wrapper.find("[data-preorder-hand-over]").text()).toBe("Entregar");
    await wrapper.find("[data-preorder-hand-over]").trigger("click");
    await settle();
    expect(wrapper.find("[data-preorder-balance-payment]").exists()).toBe(false);
    expect(useConfirmState().pending.value?.title).toBe("Entregar a encomenda de Ana Souza?");
    answerConfirm(true);
    await settle();
    expect(call.mock.calls[0]![1].body.tenders).toBeUndefined();
    expect(kick).not.toHaveBeenCalled();
  });

  it("Pix pendente: a tela de Pagamento diz que a cobrança do cliente será cancelada antes de receber", async () => {
    detail.counter.hand_over = {
      ...detail.counter.hand_over,
      suggested_method: "",
      digital_charge_notice: "O Pix enviado ao cliente será cancelado.",
    };
    const wrapper = await mount(DetailPage);
    expect(wrapper.find("[data-preorder-hand-over]").text()).toBe("Receber R$ 36,00 e entregar");
    await opensPayment(wrapper);
    expect(wrapper.text()).toContain("O Pix enviado ao cliente será cancelado.");
    await tap(wrapper, '[data-payment-method="cash"]');
    await cta(wrapper).trigger("click");
    await settle();
    expect(call.mock.calls[0]![1].body.tenders).toEqual([{ method: "cash", amount_q: 3600 }]);
  });

  it("o cliente acabou de pagar online: a tela volta ao detalhe, que avisa e oferece só Entregar", async () => {
    detail.counter.hand_over = {
      ...detail.counter.hand_over,
      digital_charge_notice: "O link de pagamento enviado ao cliente será cancelado.",
    };
    call.mockRejectedValueOnce({
      status: 409,
      data: {
        detail: "O cliente acabou de pagar online. Não receba no balcão: só entregue a encomenda.",
        error: { code: "preorder_paid_online" },
      },
    });
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="cash"]');
    // O servidor registrou o pagamento: a leitura seguinte diz que não há saldo.
    detail.counter.hand_over = {
      ...detail.counter.hand_over,
      needs_payment: false,
      amount_q: 0,
      amount_display: "R$ 0,00",
      digital_charge_notice: "",
    };
    await cta(wrapper).trigger("click");
    await settle();

    expect(wrapper.find("[data-preorder-balance-payment]").exists()).toBe(false);
    expect(wrapper.find("[data-preorder-paid-online]").text()).toContain("acabou de pagar online");
    expect(wrapper.find("[data-preorder-hand-over]").text()).toBe("Entregar");
    expect(kick).not.toHaveBeenCalled();
  });

  it("P2-27: entregue com a nota na fila, a DANFE sai sozinha na bobina, como na venda de balcão", async () => {
    call.mockResolvedValue({ ok: true, ref: "NB-7", received_q: 3600, status: "completed", fiscal_state: "queued" });
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="cash"]');
    await cta(wrapper).trigger("click");
    await settle();
    await flushPromises();

    expect(danfeFetched).toHaveBeenCalledTimes(1);
    expect(agentPrint).toHaveBeenCalledWith("REFORkU=", "danfe:NB-7");
  });

  it("P2-27: sem nota esperada, entregar não espera nem imprime DANFE", async () => {
    call.mockResolvedValue({ ok: true, ref: "NB-7", received_q: 3600, status: "completed", fiscal_state: "not_expected" });
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="cash"]');
    await cta(wrapper).trigger("click");
    await settle();
    await flushPromises();

    expect(danfeFetched).not.toHaveBeenCalled();
    expect(agentPrint).not.toHaveBeenCalled();
  });

  it("quando não pode entregar, diz por quê em vez de mostrar botão apagado", async () => {
    detail.counter.hand_over = {
      ...detail.counter.hand_over,
      allowed: false,
      block_reason: "Esta encomenda é para outro dia. Para entregar hoje, reagende para hoje.",
    };
    const wrapper = await mount(DetailPage);
    expect(wrapper.find("[data-preorder-hand-over]").exists()).toBe(false);
    expect(wrapper.find("[data-preorder-hand-over-blocked]").text()).toContain("reagende para hoje");
  });

  it("ainda na cozinha: o Pagamento diz que a encomenda sai da tela da cozinha", async () => {
    detail.counter.hand_over = {
      ...detail.counter.hand_over,
      kitchen_notice: "A cozinha ainda não marcou pronto. Ao entregar, a encomenda sai da tela da cozinha.",
    };
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    expect(wrapper.text()).toContain("sai da tela da cozinha");
  });
});

describe("Detalhe — o saldo em Pix no balcão (#2897)", () => {
  // O Pix entra pela MESMA tela de Pagamento: escolhido sozinho, a página pede a
  // cobrança Pix do pedido e mostra o QR da venda; a espera é a da venda
  // (`usePixStatusPoll`, aqui controlada pelo teste); pago, entrega.
  const PIX_PAYMENT = {
    method: "pix", amount_q: 3600, amount_display: "R$ 36,00", status: "pending",
    message: "Pagamento criado.", intent_ref: "INT-PIX-1", qr_code: "data:image/png;base64,QUFB",
    copy_paste: "00020101PIXBALCAO", expires_at: "2099-01-01T00:00:00Z",
  };
  function answerPix() {
    call.mockImplementation((path: string) => (
      path.endsWith("/pix/")
        ? Promise.resolve({ ok: true, ref: "NB-7", payment: PIX_PAYMENT })
        : Promise.resolve({ ok: true, received_q: 0, status: "completed" })
    ));
  }
  async function opensPayment(wrapper: VueWrapper) {
    await wrapper.find("[data-preorder-hand-over]").trigger("click");
    await settle();
  }
  async function tap(wrapper: VueWrapper, selector: string) {
    await wrapper.find(selector).trigger("click");
    await settle();
  }
  const cta = (wrapper: VueWrapper) => wrapper.find<HTMLButtonElement>("[data-payment-cta]");
  const lastPoll = () => pixPoll.start.mock.calls.at(-1)!;

  it("o Pix é uma das formas do saldo e, sozinho, vira o QR da venda", async () => {
    answerPix();
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    const methods = wrapper.findAll("[data-payment-method]").map((button) => button.attributes("data-payment-method"));
    expect(methods).toEqual(["cash", "pix", "credit", "debit"]);

    await tap(wrapper, '[data-payment-method="pix"]');
    expect(cta(wrapper).element.disabled).toBe(false);
    await cta(wrapper).trigger("click");
    await settle();

    const [path, options] = call.mock.calls[0]!;
    expect(path).toBe("/api/v1/backstage/pos/preorders/NB-7/pix/");
    expect(options.body).toMatchObject({ base_revision: "rev-1" });
    expect(options.body.client_request_id).toBeTruthy();
    // O MESMO componente da venda em Pix: QR, copia e cola, a espera.
    const pix = wrapper.find("[data-balance-pix]");
    expect(pix.exists()).toBe(true);
    expect(pix.find('img[alt="QR Code Pix"]').attributes("src")).toBe(PIX_PAYMENT.qr_code);
    expect(pix.text()).toContain("00020101PIXBALCAO");
    expect(pix.text()).toContain("A confirmação chega aqui sozinha.");
    expect(lastPoll()[0]).toBe("NB-7");
    expect(wrapper.find("[data-payment-cta]").exists()).toBe(false);
  });

  it("Pix misto (#2916): dinheiro e Pix na mesma tela, o Recebi o Pix confere, e a entrega leva o Pix atestado", async () => {
    answerPix();
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="cash"]');
    await tap(wrapper, "button[aria-label=\"Limpar: zera o valor da linha\"]");
    await tap(wrapper, "button[aria-label=\"Dígito 2\"]");
    await tap(wrapper, "button[aria-label=\"Dígito 0\"]");
    await tap(wrapper, '[data-payment-method="pix"]');

    // Nada trava: é o Pix misto da venda, com o mesmo degrau de conferência.
    expect(wrapper.text()).not.toContain("o Pix cobra o valor inteiro");
    expect(cta(wrapper).element.disabled).toBe(false);
    await cta(wrapper).trigger("click");
    await settle();
    expect(call.mock.calls.some(([path]) => String(path).endsWith("/pix/"))).toBe(false);
    const confirm = document.querySelector<HTMLButtonElement>("[data-pos-machine-charged]")!;
    expect(confirm.textContent).toContain("Recebi o Pix");
    confirm.click();
    await settle();

    const handOver = call.mock.calls.find(([path]) => String(path).endsWith("/hand-over/"))!;
    expect(handOver).toBeTruthy();
    expect(handOver[1].body.tenders).toEqual([
      { method: "cash", amount_q: 2000 },
      { method: "pix", amount_q: 1600, pix_confirmed: true },
    ]);
    // Nenhuma cobrança Pix no provedor: o Pix misto é a palavra do balcão.
    expect(call.mock.calls.some(([path]) => String(path).endsWith("/pix/"))).toBe(false);
  });

  it("pago, a encomenda é entregue pelo Entregar de sempre, sem forma nenhuma", async () => {
    answerPix();
    const wrapper = await mount(DetailPage);
    route.query = { back: "/preorders?mode=week" };
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="pix"]');
    await cta(wrapper).trigger("click");
    await settle();
    // O servidor registrou o Pix: a leitura seguinte não tem saldo.
    detail.counter.hand_over = { ...detail.counter.hand_over, needs_payment: false, amount_q: 0, amount_display: "R$ 0,00" };

    lastPoll()[1].onOutcome("paid");
    await settle();
    await flushPromises();

    const handOver = call.mock.calls.find(([path]) => String(path).endsWith("/hand-over/"))!;
    expect(handOver).toBeTruthy();
    expect(handOver[1].body.tenders).toBeUndefined();
    expect(navigate).toHaveBeenCalledWith("/preorders?mode=week");
  });

  it("o Pix que não confirmou: o QR sai, o aviso no topo traz Gerar outro Pix, e a outra forma segue à vista", async () => {
    answerPix();
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="pix"]');
    await cta(wrapper).trigger("click");
    await settle();

    lastPoll()[1].onOutcome("deadline");
    await settle();

    expect(wrapper.text()).toContain("O Pix não foi confirmado.");
    const header = wrapper.findComponent({ name: "OperatorPageHeader" });
    const alerts = header.props("alerts") as Array<{ title: string; action?: { label: string; onSelect?: () => void } }>;
    expect(alerts).toHaveLength(1);
    expect(alerts[0]!.action!.label).toBe("Gerar outro Pix");
    // Um aviso só: nem o cartão repete o aviso, nem o QR morto fica pagável.
    expect(wrapper.text().match(/não foi confirmado/g)).toHaveLength(1);
    expect(wrapper.find('[data-balance-pix] img[alt^="QR Code"]').exists()).toBe(false);
    expect(wrapper.find("[data-balance-pix]").text()).not.toContain("Copiar código");
    expect(wrapper.find("[data-balance-pix]").text()).toContain("Este Pix não pode mais ser pago.");
    expect(wrapper.find("[data-balance-pix-leave]").exists()).toBe(true);

    alerts[0]!.action!.onSelect!();
    await settle();
    expect(call.mock.calls.filter(([path]) => String(path).endsWith("/pix/"))).toHaveLength(2);
  });

  it("a encomenda cancelada enquanto o Pix esperava sai do recebimento e não manda receber de outra forma", async () => {
    const { toast } = await import("vue-sonner");
    const warning = vi.spyOn(toast, "warning");
    answerPix();
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="pix"]');
    await cta(wrapper).trigger("click");
    await settle();

    lastPoll()[1].onOutcome("terminal", { is_terminal: true, is_cancelled: true });
    await settle();
    await flushPromises();

    expect(wrapper.find("[data-preorder-balance-payment]").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("O Pix não foi confirmado.");
    expect(warning.mock.calls.at(-1)![0]).toMatch(/foi cancelada\. Não receba por ela\.$/);
    warning.mockRestore();
  });

  it("receber em outra forma volta às formas limpas (receber cancela o Pix no servidor)", async () => {
    answerPix();
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    await tap(wrapper, '[data-payment-method="pix"]');
    await cta(wrapper).trigger("click");
    await settle();

    await tap(wrapper, "[data-balance-pix-leave]");

    expect(wrapper.find("[data-balance-pix]").exists()).toBe(false);
    expect(wrapper.find("[data-payment-cta]").exists()).toBe(true);
    expect(wrapper.findAll('button[aria-label^="Editar "]')).toHaveLength(0);
  });

  it("o Pix do balcão ainda pagável volta direto ao QR ao abrir de novo", async () => {
    detail.counter.hand_over = { ...detail.counter.hand_over, counter_pix: PIX_PAYMENT };
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);

    expect(wrapper.find("[data-balance-pix]").exists()).toBe(true);
    expect(lastPoll()[0]).toBe("NB-7");
    expect(call).not.toHaveBeenCalled();
  });

  it("quando o servidor diz que o Pix não cobra este saldo, a forma fica apagada com a frase", async () => {
    detail.counter.hand_over = {
      ...detail.counter.hand_over,
      pix_block_reason: "Esta encomenda já tem parte paga: o Pix do balcão ainda não cobra só o saldo. Receba em dinheiro ou cartão.",
    };
    const wrapper = await mount(DetailPage);
    await opensPayment(wrapper);
    const pix = wrapper.find('[data-payment-method="pix"]');
    expect(pix.attributes("disabled")).toBeDefined();
    expect(pix.attributes("title")).toContain("já tem parte paga");
  });
});

describe("Detalhe — as seções do Gestor, no balcão", () => {
  it("cliente e nota fiscal aparecem como no Gestor, quando o servidor manda", async () => {
    detail.customer_profile = {
      orders_label: "12 pedidos", last_order_display: "há 3 dias", average_ticket_display: "",
      favorite_product: "", segment_label: "", segment_tone: "", notes: "",
      dietary_restrictions: "Sem lactose", birthday_display: "", is_birthday_today: false,
    };
    detail.fiscal_status_label = "NFC-e autorizada";
    detail.fiscal_links = [{ label: "DANFE", href: "/danfe/NB-7" }];
    const wrapper = await mount(DetailPage);

    expect(wrapper.find("[data-customer-history]").text()).toBe("12 pedidos · última compra há 3 dias");
    expect(wrapper.find("[data-customer-restrictions]").text()).toBe("Sem lactose");
    expect(wrapper.find("[data-order-fiscal]").text()).toContain("NFC-e autorizada");
  });

  it("comenta no histórico pela rota do Gestor, com a base que o servidor mandou", async () => {
    const wrapper = await mount(DetailPage);
    await wrapper.find("[data-order-comment] textarea").setValue("Cliente vem às 9h30");
    await wrapper.find("[data-order-comment-submit]").trigger("click");
    await flushPromises();

    const [path, options] = call.mock.calls[0]!;
    expect(path).toBe("/api/v1/backstage/orders/NB-7/comment/");
    expect(options.body).toMatchObject({ note: "Cliente vem às 9h30", base_revision: "rev-comment" });
    expect(options.body.idempotency_key).toBeTruthy();
  });

  it("sem a ação de comentar, o balcão não ganha o campo", async () => {
    detail.actions = [];
    const wrapper = await mount(DetailPage);
    expect(wrapper.find("[data-order-comment]").exists()).toBe(false);
  });

  it("a volta leva ao recorte da lista de onde o operador veio", async () => {
    const wrapper = await mount(DetailPage);
    // Depois de montar: o `mountSuspended` passa pelo `router.replace` (o mock),
    // que zera a query antes de a página existir.
    route.query = { back: "/preorders?mode=week&date=2026-09-26&payment=to_receive" };
    await wrapper.find("[data-preorder-back]").trigger("click");
    expect(navigate).toHaveBeenCalledWith("/preorders?mode=week&date=2026-09-26&payment=to_receive");
  });

  it("uma volta para fora da seção é ignorada (não vira redirecionamento aberto)", async () => {
    const wrapper = await mount(DetailPage);
    route.query = { back: "https://exemplo.com/preorders" };
    await wrapper.find("[data-preorder-back]").trigger("click");
    expect(navigate).not.toHaveBeenCalledWith("https://exemplo.com/preorders");
  });
});

describe("Detalhe — cancelar", () => {
  it("cancela pela rota do Gestor com o motivo da lista; o texto digitado é observação interna", async () => {
    const wrapper = await mount(DetailPage);
    await wrapper.find("[data-preorder-cancel]").trigger("click");
    await settle();
    const note = body().querySelector<HTMLTextAreaElement>("[data-reason-input]")!;
    note.value = "Ligou às 10h";
    note.dispatchEvent(new Event("input"));
    await settle();
    // Sem motivo escolhido, Cancelar não acende (nem com a observação escrita).
    expect(body().querySelector<HTMLButtonElement>("[data-reason-confirm]")!.disabled).toBe(true);
    pickCancelReason("O cliente pediu");
    await settle();
    expect(body().querySelector("[data-reason-preview]")?.textContent).toContain("Conforme sua solicitação.");
    body().querySelector<HTMLButtonElement>("[data-reason-confirm]")!.click();
    await settle();

    const [path, options] = call.mock.calls[0]!;
    expect(path).toBe("/api/v1/backstage/orders/NB-7/cancel/");
    expect(options.body).toMatchObject({
      reason_key: "customer_request", internal_note: "Ligou às 10h", base_revision: "rev-1", expected_actor_id: 7,
    });
    expect(options.body.reason).toBeUndefined();
    expect(options.body.idempotency_key).toBeTruthy();
  });

  it("cancelada, a tela volta para a lista em vez de reler um detalhe que não existe mais", async () => {
    // Beta test de 05/11/2026 (PDV2-12): o toast "Encomenda cancelada." vinha
    // seguido da página de erro "não é uma encomenda".
    const wrapper = await mount(DetailPage);
    route.query = { back: "/preorders?mode=week" };
    await wrapper.find("[data-preorder-cancel]").trigger("click");
    await settle();
    pickCancelReason("O cliente pediu");
    await settle();
    body().querySelector<HTMLButtonElement>("[data-reason-confirm]")!.click();
    await settle();
    expect(call).toHaveBeenCalledTimes(1);
    expect(navigate).toHaveBeenCalledWith("/preorders?mode=week");
  });

  it("encomenda paga: o servidor pede gerente e o PIN sobe; assinado, o gesto se repete com a assinatura", async () => {
    call.mockRejectedValueOnce({ status: 403, data: { detail: "Precisa de gerente.", error: { code: "manager_approval_required" } } });
    const wrapper = await mount(DetailPage);
    await wrapper.find("[data-preorder-cancel]").trigger("click");
    await settle();
    pickCancelReason("Outro motivo");
    await settle();
    body().querySelector<HTMLButtonElement>("[data-reason-confirm]")!.click();
    await settle();

    const auth = wrapper.findComponent({ name: "OperatorManagerAuth" });
    expect(auth.props("open")).toBe(true);
    auth.vm.$emit("authorize", "gerente", "1234");
    await settle();

    expect(call).toHaveBeenCalledTimes(2);
    expect(call.mock.calls[1]![1].body.manager_approval).toEqual({ username: "gerente", pin: "1234" });
    // O motivo escolhido sobrevive à assinatura.
    expect(call.mock.calls[1]![1].body.reason_key).toBe("other");
    // Mesma tentativa, mesma chave: a primeira foi recusada antes de gravar.
    expect(call.mock.calls[1]![1].body.idempotency_key).toBe(call.mock.calls[0]![1].body.idempotency_key);
  });

  it("P1-6: o gerente assina VENDO O VALOR que volta ao cliente, e quem cancela também", async () => {
    detail.counter.cancel = { allowed: true, requires_approval: true, block_reason: "" };
    detail.cancel_money_effect = "R$ 36,00 em dinheiro ficam a devolver no caixa.";
    call.mockRejectedValueOnce({ status: 403, data: { detail: "Precisa de gerente.", error: { code: "manager_approval_required" } } });
    const wrapper = await mount(DetailPage);
    await wrapper.find("[data-preorder-cancel]").trigger("click");
    await settle();
    expect(body().textContent!.replace(/\s+/g, " ")).toContain("R$ 36,00 em dinheiro ficam a devolver no caixa.");
    pickCancelReason("O cliente pediu");
    await settle();
    body().querySelector<HTMLButtonElement>("[data-reason-confirm]")!.click();
    await settle();

    const auth = wrapper.findComponent({ name: "OperatorManagerAuth" });
    expect(auth.props("open")).toBe(true);
    expect(auth.props("action")).toBe("cancel_order");
    expect(auth.props("detail")).toBe("R$ 36,00 em dinheiro ficam a devolver no caixa.");
  });

  it("o diálogo é o do kit, o mesmo do Gestor: fechar com motivo digitado pergunta na própria tela", async () => {
    const wrapper = await mount(DetailPage);
    await wrapper.find("[data-preorder-cancel]").trigger("click");
    await settle();
    expect(wrapper.findComponent({ name: "OperatorReasonDialog" }).exists()).toBe(true);
    const reason = body().querySelector<HTMLTextAreaElement>("[data-reason-input]")!;
    reason.value = "Cliente desistiu";
    reason.dispatchEvent(new Event("input"));
    await settle();
    body().querySelector<HTMLButtonElement>("[data-reason-back]")!.click();
    await settle();
    expect(body().querySelector("[data-reason-discard]")).not.toBeNull();
    body().querySelector<HTMLButtonElement>("[data-reason-keep]")!.click();
    await settle();
    expect(body().querySelector<HTMLTextAreaElement>("[data-reason-input]")!.value).toBe("Cliente desistiu");
    expect(call).not.toHaveBeenCalled();
  });

  it("os motivos são a lista única do backend, a mesma do Gestor", async () => {
    const wrapper = await mount(DetailPage);
    await wrapper.find("[data-preorder-cancel]").trigger("click");
    await settle();
    expect(body().querySelectorAll('[data-reason-keyed] [role="radio"]')).toHaveLength(2);
    expect(body().querySelector("[data-reason-preset]")).toBeNull();
    expect(body().textContent).toContain("Observação interna (opcional)");
  });

  it("sem permissão para cancelar, não há botão", async () => {
    detail.counter.cancel = {
      allowed: false,
      requires_approval: false,
      block_reason: "Pedido do iFood: cancele pelo Gestor de pedidos.",
    };
    const wrapper = await mount(DetailPage);
    expect(wrapper.find("[data-preorder-cancel]").exists()).toBe(false);
  });
});

describe("Detalhe — o painel do Balcão (S5 do redesenho)", () => {
  it("P3: o saldo e os gestos moram num painel à parte do detalhe do kit, fixo à direita em tela larga", async () => {
    const wrapper = await mount(DetailPage);
    const layout = wrapper.find("[data-preorder-layout]");
    expect(layout.classes()).toEqual(expect.arrayContaining(["grid", "lg:grid-cols-[minmax(0,1fr)_23rem]"]));
    const panel = layout.find("[data-preorder-counter-panel]");
    expect(panel.attributes("aria-label")).toBe("Balcão");
    expect(panel.classes()).toEqual(expect.arrayContaining(["lg:sticky", "lg:col-start-2", "lg:row-start-1"]));
    // O número da encomenda é o título da tela (antes só se descobria pela URL).
    expect(wrapper.find("[data-preorders-shell] h1").text()).toContain("Encomenda NB-7");
    expect(panel.find("h2").text()).toBe("Ana Souza");
    expect(panel.find("[data-preorder-money]").text()).toBe("A receber R$ 36,00");
    expect(panel.find("[data-preorder-hand-over]").exists()).toBe(true);
    // O detalhe do kit fica sem o que é do balcão (o PDV não usa #summary nem #actions).
    // A coluna da esquerda leva o detalhe do kit (e, vindo do link do Gestor, a troca antes dele).
    const kit = layout.find("[data-order-detail]");
    expect(layout.find("[data-preorder-main]").classes()).toContain("lg:col-start-1");
    expect(layout.find("[data-preorder-main] [data-order-detail]").exists()).toBe(true);
    expect(kit.find("[data-preorder-money]").exists()).toBe(false);
    expect(kit.find("[data-preorder-hand-over]").exists()).toBe(false);
    // Tela estreita: uma árvore só, e o painel vem ANTES do detalhe.
    const children = [...layout.element.children];
    const main = layout.find("[data-preorder-main]").element;
    expect(children.indexOf(main)).toBeGreaterThan(-1);
    expect(children.indexOf(panel.element)).toBeLessThan(children.indexOf(main));
  });

  it("o nome no topo do painel não repete o número e o canal, que o resumo do kit já diz", async () => {
    const wrapper = await mount(DetailPage);
    expect(wrapper.find("[data-preorder-counter-panel]").text()).not.toContain("Loja online");
    expect(wrapper.find("[data-order-summary]").text()).toContain("Loja online");
  });

  it("hierarquia dos gestos: o principal na largura, os médios lado a lado, Cancelar separado no pé", async () => {
    const wrapper = await mount(DetailPage);
    const panel = wrapper.find("[data-preorder-counter-panel]");
    expect(panel.find("[data-preorder-hand-over]").classes()).toContain("w-full");
    const middle = panel.find("[data-preorder-actions]");
    expect(middle.classes()).toEqual(expect.arrayContaining(["flex", "flex-wrap"]));
    for (const gesture of ["reschedule", "print", "edit"]) {
      const button = middle.find(`[data-preorder-${gesture}]`);
      expect(button.classes()).toContain("flex-auto");
      expect(button.classes()).not.toContain("w-full");
    }
    // Cancelar não está entre os gestos do dia a dia: fica no pé, separado por um
    // traço, e sem borda nem fundo (ação perigosa não ganha destaque maior).
    expect(middle.find("[data-preorder-cancel]").exists()).toBe(false);
    const zone = panel.find("[data-preorder-cancel-zone]");
    expect(zone.classes()).toContain("border-t");
    expect(panel.element.lastElementChild).toBe(zone.element);
    const cancel = zone.find("[data-preorder-cancel]");
    expect(cancel.classes()).toContain("text-error");
    expect(cancel.classes()).not.toContain("ring");
  });

  it("Comentar no painel leva ao campo do histórico, que continua do kit", async () => {
    const wrapper = await mount(DetailPage);
    const shortcut = wrapper.find("[data-preorder-counter-panel] [data-preorder-comment-shortcut]");
    expect(shortcut.text()).toBe("Comentar no histórico");
    const field = wrapper.find("[data-order-comment] textarea").element as HTMLTextAreaElement;
    const focus = vi.spyOn(field, "focus");
    await shortcut.trigger("click");
    await settle();
    await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
    expect(focus).toHaveBeenCalled();
  });

  it("sem a ação de comentar, o painel não oferece o atalho", async () => {
    detail.actions = [];
    const wrapper = await mount(DetailPage);
    expect(wrapper.find("[data-preorder-comment-shortcut]").exists()).toBe(false);
  });

  it("P5: uma etiqueta de estado só, a do balcão; a do pedido (a do Gestor) não aparece no PDV", async () => {
    detail.counter.card = card({ status: "ready", situation: "ready", situation_label: "Pronto" });
    const wrapper = await mount(DetailPage);
    expect(wrapper.findAll("[data-preorder-situation]")).toHaveLength(1);
    expect(wrapper.find("[data-order-status]").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("Aceito");
  });

  it("sem permissão para cancelar, o pé do painel some junto com o botão", async () => {
    detail.counter.cancel = { allowed: false, requires_approval: false, block_reason: "" };
    const wrapper = await mount(DetailPage);
    expect(wrapper.find("[data-preorder-cancel-zone]").exists()).toBe(false);
  });
});

const refsIn = (wrapper: { findAll: (s: string) => { attributes: (n: string) => string | undefined }[] }) =>
  wrapper.findAll("[data-preorder]").map((c) => c.attributes("data-preorder"));

type Mounted = Awaited<ReturnType<typeof mount>>;
type HeaderAction = { label: string; disabled?: boolean; reason?: string; onSelect?: () => void };

/** O cabeçalho do kit, com as ações declaradas como dados (o ⋯ "Mais ações"). */
function header(wrapper: Mounted) {
  return wrapper.findComponent({ name: "OperatorPageHeader" });
}

/** A ação do ⋯ que começa com o rótulo (o lote das Vias Pedido, Atualizar). */
function headerAction(wrapper: Mounted, label: string | RegExp): HeaderAction | undefined {
  const actions = (header(wrapper).props("actions") ?? []) as HeaderAction[];
  return actions.find((action) => (typeof label === "string" ? action.label === label : label.test(action.label)));
}

/** O lote das Vias Pedido no ⋯ (o rótulo diz quantas). */
function printAction(wrapper: Mounted): HeaderAction | undefined {
  return headerAction(wrapper, /Via Pedido|vias impressas|via para imprimir/);
}

/** O painel de filtros único da suíte. */
/** O painel da mesa (o do celular, na linha do chão, leva os filtros rápidos). */
function panel(wrapper: Mounted) {
  return wrapper.findAllComponents({ name: "OperatorFilterPanel" }).find((item) => item.props("trigger") !== "icon")!;
}

/** O painel do celular: o ícone da linha do chão. */
function compactPanel(wrapper: Mounted) {
  return wrapper.findAllComponents({ name: "OperatorFilterPanel" }).find((item) => item.props("trigger") === "icon")!;
}

/** O painel devolve o recorte (o que um toque num filtro rápido ou completo faz). */
async function setPanel(wrapper: Mounted, filters: Record<string, string[]>) {
  panel(wrapper).vm.$emit("update:modelValue", filters);
  await flushPromises();
}

/** A faixa de filtros rápidos (os recortes de todo dia, num toque). */
function quick(wrapper: Mounted) {
  return wrapper.find("[data-page-header-filters] [data-preorders-quick]");
}

/** Os recortes ativos que o cabeçalho mostra como chips (no celular) e o painel (na mesa). */
function activeLabels(wrapper: Mounted): string[] {
  return ((header(wrapper).props("activeFilters") ?? []) as { label: string }[]).map((filter) => filter.label);
}

/** "Cliente veio buscar": o que se digita na busca da tela. */
async function typeSearch(wrapper: Mounted, value: string) {
  wrapper.findComponent({ name: "OperatorSuiteSearch" }).vm.$emit("update:modelValue", value);
  await new Promise((resolve) => setTimeout(resolve, 300));
  await flushPromises();
  await flushPromises();
}

describe("Encomendas — a semana no centro", () => {
  it("abre na semana: sete dias numa única árvore responsiva, com conta e vazio por extenso", async () => {
    const wrapper = await mount(PreordersPage);
    const columns = wrapper.find("[data-week-grid]").findAll("[data-week-day]");
    expect(columns).toHaveLength(7);
    expect(columns[0]!.find("[data-week-day-total]").text()).toBe("2 encomendas · R$ 60,00");
    expect(columns[0]!.find("[data-week-day-to-receive]").text()).toBe("A receber R$ 36,00");
    // O dia sem nada é a coluna estreita, e diz por extenso no nome acessível.
    expect(columns[1]!.attributes("data-week-day-narrow")).toBe("");
    expect(columns[1]!.find("[data-week-day-toggle]").attributes("aria-label")).toBe("Dom 27/09. Nenhuma encomenda.");
    expect(columns[1]!.find("[data-week-day-to-receive-sign]").exists()).toBe(false);
    // A mesma árvore responde a qualquer largura: não duplica cards escondidos.
    expect(wrapper.findAll("[data-week-board]")).toHaveLength(1);
    expect(wrapper.find("[data-week-grid]").findAll("[data-preorder]")).toHaveLength(2);
    expect(wrapper.find("[data-preorders-total]").text()).toBe("2 encomendas · R$ 60,00");
    expect(wrapper.find("[data-preorders-to-receive]").text()).toBe("A receber R$ 36,00");
  });

  it("D4: para quem não audita o caixa, a aba conta encomendas e não soma dinheiro", async () => {
    // O servidor manda as somas `null` para a Caixa e o Gerente (contagem cega).
    const hidden = { total_q: null, total_display: null, to_receive_q: null, to_receive_display: null };
    week = { ...week, ...hidden, days: week.days.map((d) => ({ ...d, ...hidden })) };
    const wrapper = await mount(PreordersPage);
    const columns = wrapper.find("[data-week-grid]").findAll("[data-week-day]");
    expect(columns[0]!.find("[data-week-day-total]").text()).toBe("2 encomendas");
    expect(columns[0]!.find("[data-week-day-to-receive]").text()).toBe("1 encomenda com pagamento pendente");
    expect(wrapper.find("[data-preorders-total]").text()).toBe("2 encomendas");
    expect(wrapper.find("[data-preorders-to-receive]").text()).toBe("1 encomenda com pagamento pendente");
    // O valor de CADA encomenda segue no cartão: é com ele que o balcão recebe.
    expect(wrapper.find('[data-week-grid] [data-preorder="NB-7"] [data-preorder-money]').text()).toBe("R$ 36,00");
    expect(wrapper.text()).not.toContain("R$ 60,00");
  });

  it("o card da grade: o valor e o selo semântico do estado (dono, 03/11), e o sinal da Via Pedido impressa", async () => {
    const wrapper = await mount(PreordersPage);
    const grid = wrapper.find("[data-week-grid]");
    expect(grid.find('[data-preorder="NB-7"] [data-preorder-money]').text()).toBe("R$ 36,00");
    expect(grid.find('[data-preorder="NB-7"] [data-preorder-money-badge]').text()).toBe("A receber");
    // Pendência financeira: o selo vem ANTES do valor; o "Pago" segue depois (teste do dono, #2597).
    const order = (ref: string) => grid.find(`[data-preorder="${ref}"] [data-preorder-money-badge]`).element
      .compareDocumentPosition(grid.find(`[data-preorder="${ref}"] [data-preorder-money]`).element);
    expect(order("NB-7") & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(order("NB-8") & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
    expect(grid.find('[data-preorder="NB-8"] [data-preorder-money]').text()).toBe("R$ 24,00");
    expect(grid.find('[data-preorder="NB-8"] [data-preorder-money-badge]').text()).toBe("Pago");
    expect(grid.find('[data-preorder="NB-8"] [data-preorder-printed]').exists()).toBe(true);
    expect(grid.find('[data-preorder="NB-7"] [data-preorder-printed]').exists()).toBe(false);
    expect(grid.find('[data-preorder="NB-7"]').attributes("href")).toBe("/preorders/NB-7");
  });

  it("o nome de quem encomendou nunca se corta: quebra linha na coluna estreita", async () => {
    const wrapper = await mount(PreordersPage);
    const names = wrapper.find("[data-week-grid]").findAll("[data-preorder-name]");
    expect(names.length).toBeGreaterThan(0);
    for (const name of names) {
      expect(name.classes()).not.toContain("truncate");
      // `break-words` não encolhe o conteúdo mínimo: no Linux, "Restaurante" passava da
      // coluna (#5489, sonda viva de texto cortado). `wrap-anywhere` quebra dentro da palavra.
      expect(name.classes()).toContain("wrap-anywhere");
    }
  });

  it("hoje tem destaque e diz o dia da semana, com 'Hoje' uma vez só", async () => {
    const wrapper = await mount(PreordersPage);
    const opens = wrapper.find("[data-week-grid]").findAll("[data-week-day-toggle]");
    const today = opens[0]!;
    expect(today.attributes("aria-current")).toBe("date");
    expect(today.find("[data-week-day-title]").text()).toMatch(/^Hoje, \S+ 26\/09$/);
    expect(today.text().match(/Hoje/g)).toHaveLength(1);
    expect(opens[1]!.attributes("aria-current")).toBeUndefined();
    expect(opens[1]!.attributes("aria-label")).not.toContain("Hoje");
  });

  it("'Ver só este dia' abre o modo Dia naquela data", async () => {
    const wrapper = await mount(PreordersPage);
    await wrapper.find("[data-week-grid]").findAll("[data-week-day-only]")[0]!.trigger("click");
    expect(route.query).toEqual({ mode: "day", date: "2026-09-26" });
  });

  it("a semana começa HOJE e só hoje vem aberto; os outros dias abrem e recolhem no toque (dono, 03/11)", async () => {
    // Um pedido amanhã também: o dia recolhido diz a conta, e o card só aparece ao abrir.
    week.days[1] = {
      ...week.days[1]!, orders_count: 1, total_q: 1000, total_display: "R$ 10,00",
      orders: [card({ ref: "NB-9", commitment_date: "2026-09-27", customer_name: "Caio" })],
    };
    const wrapper = await mount(PreordersPage);
    const days = () => wrapper.find("[data-week-grid]").findAll("[data-week-day]");
    expect(days()[0]!.attributes("data-week-day")).toBe("2026-09-26");
    expect(days()[0]!.find("[data-week-day-expanded]").exists()).toBe(true);
    // Recolhido, o dia é uma coluna estreita (a semana cabe numa linha: dono, 03/11):
    // a contagem à vista e a conta inteira no nome acessível.
    expect(days()[1]!.attributes("data-week-day-narrow")).toBe("");
    expect(days()[1]!.find("[data-week-day-count]").text()).toBe("1");
    expect(days()[1]!.find("[data-week-day-toggle]").attributes("aria-label"))
      .toBe("Dom 27/09. 1 encomenda, R$ 10,00. Abrir o dia.");
    expect(wrapper.find('[data-preorder="NB-9"]').exists()).toBe(false);
    await days()[1]!.find("[data-week-day-toggle]").trigger("click");
    expect(wrapper.find('[data-preorder="NB-9"]').exists()).toBe(true);
    expect(days()[1]!.attributes("data-week-day-narrow")).toBeUndefined();
    expect(days()[1]!.find("[data-week-day-toggle]").attributes("aria-expanded")).toBe("true");
    // Recolher hoje também vale: vira coluna estreita.
    await days()[0]!.find("[data-week-day-toggle]").trigger("click");
    expect(wrapper.find('[data-preorder="NB-7"]').exists()).toBe(false);
    expect(days()[0]!.attributes("data-week-day-narrow")).toBe("");
  });

  it("‹ › anda de 7 em 7 dias, e a volta para hoje aparece fora dos 7 dias de hoje", async () => {
    const wrapper = await mount(PreordersPage);
    expect(wrapper.find("[data-period-today]").exists()).toBe(false);
    await wrapper.find("[data-period-next]").trigger("click");
    await flushPromises();
    expect(route.query.date).toBeTruthy();
    expect(wrapper.find("[data-period-today]").exists()).toBe(true);
    expect(wrapper.find("[data-period-next]").attributes("aria-label")).toBe("Próximo período");
  });

  it("semana sem nada diz por extenso — zero não é código", async () => {
    week = { ...week, count: 0, days: week.days.map((d) => ({ ...d, orders: [], orders_count: 0 })) };
    const wrapper = await mount(PreordersPage);
    expect(wrapper.find("[data-preorders-empty]").text()).toContain("Nenhuma encomenda nos próximos 7 dias.");
    expect(wrapper.find("[data-preorders-print]").exists()).toBe(false);
  });
});

describe("Encomendas — um controle por estado, uma porta por destino", () => {
  it("R1: Dia | Semana mora só no Período; o cabeçalho do topo não tem abas", async () => {
    const wrapper = await mount(PreordersPage);
    const bar = wrapper.find("[data-operator-page-header]");
    expect(bar.exists()).toBe(true);
    expect(bar.find("nav").exists()).toBe(false);
    expect(bar.findAll("[data-section]")).toHaveLength(0);
    expect(wrapper.find("[data-period-next]").exists()).toBe(true);
  });

  it("R2: o cabeçalho diz 'Encomendas' sem ser segundo link para a seção (a porta é o rail)", async () => {
    const wrapper = await mount(PreordersPage);
    const bar = wrapper.find("[data-operator-page-header]");
    expect(bar.find("h1").text()).toBe("Encomendas");
    // O único link possível ali é o selo do app no celular, que volta à Central.
    expect(bar.findAll("a").filter((a) => a.attributes("data-page-header-app") === undefined)).toHaveLength(0);
    expect(bar.find('a[href="/preorders"]').exists()).toBe(false);
  });

  it("R3: o 'A receber' tem a mesma frase e o mesmo peso no período e no dia; na linha da semana é o selo", async () => {
    const wrapper = await mount(PreordersPage);
    const period = wrapper.find("[data-preorders-to-receive]");
    const day = wrapper.find("[data-week-day-to-receive]");
    for (const node of [period, day]) {
      expect(node.text()).toBe("A receber R$ 36,00");
      expect(node.classes()).toEqual(expect.arrayContaining(TO_RECEIVE_CLASS.split(" ")));
    }
    // Na linha da semana o estado do dinheiro é um selo semântico (dono, 03/11/2026).
    expect(wrapper.find('[data-preorder="NB-7"] [data-preorder-money-badge]').text()).toBe("A receber");
  });

  it("R4: o selo de situação é a peça do kit, na linha e no detalhe", async () => {
    // Na linha, o selo só aparece quando diz o que o dinheiro não diz ("Pronto").
    week.days[0]!.orders[0] = card({ situation: "ready", situation_label: "Pronto" });
    const list = await mount(PreordersPage);
    // Na linha da semana o selo é o NuxtBadge do kit, na cor do tom, com iniciais maiúsculas.
    expect(list.find('[data-preorder="NB-7"] [data-preorder-situation]').text()).toBe("Pronto");
    detail.counter.card = card({ status: "ready", situation: "ready", situation_label: "Pronto" });
    const page = await mount(DetailPage);
    expect(page.find("[data-preorder-situation]").classes())
      .toEqual(expect.arrayContaining(toneBadge("success").split(" ")));
  });

  it("R5: no detalhe, a etiqueta de dinheiro não repete a linha do saldo (a régua da linha da lista)", async () => {
    const money = [
      card(),
      card({ situation: "paid", situation_label: "Pago", payment_state: "paid", balance_q: 0, balance_display: "R$ 0,00" }),
      card({ situation: "on_account", situation_label: "Na conta da casa", payment_state: "on_account", balance_q: 0, balance_display: "R$ 0,00" }),
      card({ situation: "check_payment", situation_label: "Conferir pagamento", payment_state: "check", balance_q: null, balance_display: "" }),
    ];
    const lines = ["A receber R$ 36,00", "R$ 36,00 pago", "R$ 36,00 na conta da casa", "R$ 36,00 · pagamento a conferir"];
    for (const [i, situation] of money.entries()) {
      detail.counter.card = situation;
      const page = await mount(DetailPage);
      expect(page.find("[data-preorder-situation]").exists()).toBe(false);
      expect(page.find("[data-preorder-money]").text()).toBe(lines[i]);
    }
    for (const [situation, label] of [["ready", "Pronto"], ["out_for_delivery", "Saiu para entrega"], ["delivered", "Entregue"]] as const) {
      detail.counter.card = card({ situation, situation_label: label });
      const page = await mount(DetailPage);
      expect(page.find("[data-preorder-situation]").text()).toBe(label);
    }
    // Sete detalhes montados em sequência: o teto padrão (5 s) é curto com a suíte inteira rodando.
  }, 20_000);
});

describe("Encomendas — o dia", () => {
  it("o modo Dia agrupa pela janela, com a linha inteira", async () => {
    const wrapper = await mount(PreordersPage);
    await wrapper.find("[data-week-grid]").findAll("[data-week-day-only]")[0]!.trigger("click");
    await flushPromises();
    const windows = wrapper.find("[data-preorders-day]").findAll("[data-preorders-window]");
    expect(windows.map((w) => w.find("h3").text())).toEqual(["9h às 10h", "14h às 15h"]);
    expect(wrapper.find("[data-period-next]").attributes("aria-label")).toBe("Próximo dia");
  });
});

describe("Encomendas — filtros e o lote das vias que faltam", () => {
  it("os recortes de todo dia: UM toque, com a contagem, na faixa de filtros rápidos (P1 de 02/10)", async () => {
    const wrapper = await mount(PreordersPage);
    const items = quick(wrapper).findAll("[data-quick-filter-item]");
    expect(items.map((item) => item.attributes("data-quick-filter-item"))).toEqual(["to_receive", "unprinted", "pickup", "delivery"]);
    expect(items.map((item) => [item.text().replace(/\d+$/, ""), item.find("[data-count-chip]").exists() ? item.find("[data-count-chip]").text() : ""]))
      .toEqual([["A receber", "1"], ["Sem Via Pedido", "1"], ["Retiradas", "1"], ["Entregas", "1"]]);
    // Um toque: o recorte vai para a URL, a grade filtra e o chip removível aparece.
    await quick(wrapper).find("[data-quick-filter-item=delivery]").trigger("click");
    await flushPromises();
    expect(route.query).toEqual({ fulfillment: "delivery" });
    expect(refsIn(wrapper.find("[data-week-grid]"))).toEqual(["NB-8"]);
    expect(activeLabels(wrapper)).toEqual(["Recebimento: Entregas"]);
    expect(quick(wrapper).find("[data-quick-filter-item=delivery]").attributes("aria-pressed")).toBe("true");
    // O card leva o recorte ao detalhe: a volta cai na semana filtrada, não na casa.
    expect(wrapper.find('[data-week-grid] [data-preorder="NB-8"]').attributes("href"))
      .toBe("/preorders/NB-8?back=%2Fpreorders%3Ffulfillment%3Ddelivery");
    // Na mesa o recorte não se esconde no painel: ele não declara filtro rápido próprio.
    expect(panel(wrapper).props("quick")).toEqual([]);
    // No celular (filtro único da suíte, 04/11/2026) a faixa não existe: os recortes são
    // os filtros rápidos do painel, aberto pelo ícone da linha do chão.
    expect(wrapper.find("[data-compact-quick]").exists()).toBe(false);
    expect((compactPanel(wrapper).props("quick") as { label: string }[]).map((quick) => quick.label))
      .toEqual(["A receber", "Sem Via Pedido", "Retiradas", "Entregas"]);
  });

  it("os recortes somam; Retiradas e Entregas se excluem (o tocado vence), e tocar de novo desliga", async () => {
    const wrapper = await mount(PreordersPage);
    // A rota entra depois de montar: a montagem do teste passa por `replace("/")`.
    route.query = { fulfillment: "pickup" };
    await flushPromises();
    expect(quick(wrapper).find("[data-quick-filter-item=pickup]").attributes("aria-pressed")).toBe("true");
    await quick(wrapper).find("[data-quick-filter-item=to_receive]").trigger("click");
    await flushPromises();
    expect(route.query).toEqual({ fulfillment: "pickup", pay: "to_receive" });
    await quick(wrapper).find("[data-quick-filter-item=delivery]").trigger("click");
    await flushPromises();
    expect(route.query).toEqual({ fulfillment: "delivery", pay: "to_receive" });
    await quick(wrapper).find("[data-quick-filter-item=delivery]").trigger("click");
    await quick(wrapper).find("[data-quick-filter-item=to_receive]").trigger("click");
    await flushPromises();
    expect(route.query).toEqual({});
  });

  it("o painel guarda o resto, com a contagem, e os favoritos são do balcão (fixado no fim da faixa)", async () => {
    const wrapper = await mount(PreordersPage);
    expect(panel(wrapper).props("surface")).toBe("pos");
    expect(panel(wrapper).props("screen")).toBe("preorders");
    const dimensions = panel(wrapper).props("dimensions") as { id: string; options: { label: string; count: number }[] }[];
    expect(dimensions.map((dimension) => dimension.id)).toEqual(["fulfillment", "pay", "print"]);
    expect(dimensions.find((dimension) => dimension.id === "pay")!.options.map((option) => [option.label, option.count]))
      .toEqual([["A receber", 1], ["Pagas", 1]]);
    await setPanel(wrapper, { print: ["pending"] });
    expect(route.query).toEqual({ print: "pending" });
    // O favorito fixado entra no fim da faixa e aplica o recorte inteiro dele.
    await vi.waitFor(() => expect(quick(wrapper).find("[data-quick-filter-favorite]").exists()).toBe(true));
    await quick(wrapper).find("[data-quick-filter-favorite]").trigger("click");
    await flushPromises();
    expect(route.query).toEqual({ fulfillment: "delivery", pay: "to_receive" });
  });

  it("P2: o lote imprime só a via que ainda não saiu, mesmo com a impressa na tela", async () => {
    const wrapper = await mount(PreordersPage);
    // Sem recorte, as duas estão na grade: NB-8 já tem a Via Pedido, NB-7 não.
    expect(refsIn(wrapper.find("[data-week-grid]"))).toEqual(["NB-7", "NB-8"]);
    const print = printAction(wrapper)!;
    expect(print.label).toBe("Imprimir a Via Pedido de 1 encomenda");
    expect(print.disabled).toBe(false);
    print.onSelect!();
    await flushPromises();
    expect(printBatch).toHaveBeenCalledWith({ date_from: "2026-09-26", date_to: "2026-10-02", refs: ["NB-7"] });
  });

  it("'Sem Via Pedido' mostra só o que não saiu, e o lote leva as mesmas", async () => {
    const wrapper = await mount(PreordersPage);
    await setPanel(wrapper, { print: ["pending"] });
    expect(route.query).toEqual({ print: "pending" });
    expect(refsIn(wrapper.find("[data-week-grid]"))).toEqual(["NB-7"]);
    const print = printAction(wrapper)!;
    expect(print.label).toBe("Imprimir a Via Pedido de 1 encomenda");
    print.onSelect!();
    await flushPromises();
    expect(printBatch).toHaveBeenCalledWith({ date_from: "2026-09-26", date_to: "2026-10-02", refs: ["NB-7"] });
  });

  it("P2: com todas as vias impressas o lote não reimprime, e a ação desligada diz o que há", async () => {
    week.days[0]!.orders[0] = card({ ticket_printed: true });
    const wrapper = await mount(PreordersPage);
    const print = printAction(wrapper)!;
    expect(print.label).toBe("Todas as vias impressas");
    expect(print.disabled).toBe(true);
  });

  it("filtro que esvazia a semana diz o que não há; limpar é gesto do painel, e só dele", async () => {
    const wrapper = await mount(PreordersPage);
    route.query.pay = "on_account";
    await flushPromises();
    const empty = wrapper.find("[data-preorders-filter-empty]");
    expect(empty.text()).toContain("Nenhuma encomenda com estes filtros nos próximos 7 dias.");
    // R5: o vazio não repete o "limpar" do painel (antes: um "Mostrar todas" aqui).
    expect(empty.find("button").exists()).toBe(false);
    expect(activeLabels(wrapper)).toEqual(["Pagamento: Na conta da casa"]);
    expect(printAction(wrapper)!.label).toBe("Nenhuma via para imprimir");
  });

  it("pagamento a conferir ganha aviso da tela, com o gesto de ver só elas", async () => {
    week.days[0]!.orders.push(card({ ref: "NB-9", payment_state: "check", balance_q: null, situation: "check_payment" }));
    const wrapper = await mount(PreordersPage);
    const alerts = header(wrapper).props("alerts") as { title: string; color: string; action?: { label: string } }[];
    expect(alerts).toHaveLength(1);
    expect(alerts[0]!.title).toContain("1 encomenda está com o pagamento a conferir");
    expect(alerts[0]!.color).toBe("warning");
    expect(alerts[0]!.action?.label).toBe("Mostrar só essas");
    expect(wrapper.find("[data-page-header-alert]").text()).toContain("pagamento a conferir");
  });

  it("'Mostrar só essas' liga o recorte, e a volta é o X do chip: o aviso não vira segundo 'limpar'", async () => {
    week.days[0]!.orders.push(card({ ref: "NB-9", payment_state: "check", balance_q: null, situation: "check_payment" }));
    const wrapper = await mount(PreordersPage);
    const [alert] = header(wrapper).props("alerts") as { action: { onSelect: () => void } }[];
    alert!.action.onSelect();
    await flushPromises();
    expect(route.query).toEqual({ pay: "check" });
    expect(header(wrapper).props("alerts")).toEqual([]);
    expect(activeLabels(wrapper)).toEqual(["Pagamento: A conferir"]);
    expect(wrapper.text()).not.toContain("Mostrar todas");
  });
});

describe("Encomendas: a tela da seção (S3 do redesenho)", () => {
  it("o Período mora na toolbar da seção (e, no celular, na faixa abaixo da linha), e sai durante a busca", async () => {
    const wrapper = await mount(PreordersPage);
    expect(wrapper.findAll("[data-period-picker]")).toHaveLength(2);
    expect(wrapper.find("[data-page-header-filters] [data-period-picker]").exists()).toBe(true);
    expect(wrapper.find("[data-compact-primary] [data-period-picker]").exists()).toBe(true);
    await typeSearch(wrapper, "Ana");
    expect(wrapper.find("[data-period-picker]").exists()).toBe(false);
    expect(wrapper.findAllComponents({ name: "OperatorFilterPanel" })).toHaveLength(0);
  });

  it("o total de hoje declara o alcance com filtros, mesmo sem resumo de período", async () => {
    const wrapper = await mount(PreordersPage);
    route.query = { mode: "day", pay: "to_receive" };
    await flushPromises();
    expect(wrapper.find("[data-preorders-summary]").exists()).toBe(false);
    expect(wrapper.find("[data-preorders-today-label]").text()).toBe("Hoje, sem filtros");
    expect(wrapper.find("[data-compact-today]").attributes("aria-label")).toBe("Hoje, sem filtros");
    const facts = wrapper.findAll("[data-preorders-today-fact]").map((fact) => fact.text());
    route.query = { mode: "day" };
    await flushPromises();
    expect(wrapper.find("[data-preorders-today-label]").text()).toBe("Hoje");
    expect(wrapper.find("[data-compact-today]").attributes("aria-label")).toBe("Hoje");
    expect(wrapper.findAll("[data-preorders-today-fact]").map((fact) => fact.text())).toEqual(facts);
  });

  it("a linha 'Hoje': para entregar, a receber e as vias que faltam, com o peso do 'A receber'", async () => {
    const wrapper = await mount(PreordersPage);
    const today = wrapper.find("[data-preorders-today]");
    expect(today.findAll("[data-preorders-today-fact]").map((f) => f.text()))
      .toEqual(["2 para entregar", "A receber R$ 36,00", "1 sem Via Pedido"]);
    expect(today.find('[data-preorders-today-fact="to_receive"]').classes()).toEqual(expect.arrayContaining(TO_RECEIVE_CLASS.split(" ")));
  });

  it("o que falta receber é atalho: o toque liga o filtro 'A receber' (dono, prévia do #2597)", async () => {
    const wrapper = await mount(PreordersPage);
    expect(wrapper.find("[data-preorders-to-receive]").attributes("aria-label")).toBe("A receber R$ 36,00. Mostrar só essas.");
    await wrapper.find("[data-preorders-to-receive]").trigger("click");
    await flushPromises();
    expect(route.query.pay).toBe("to_receive");

    route.query = {};
    await flushPromises();
    await wrapper.find("[data-week-day-to-receive]").trigger("click");
    await flushPromises();
    expect(route.query).toMatchObject({ pay: "to_receive", date: "2026-09-26" });

    route.query = {};
    await flushPromises();
    await wrapper.find('[data-preorders-today] [data-preorders-today-fact="to_receive"]').trigger("click");
    await flushPromises();
    expect(route.query.pay).toBe("to_receive");
  });

  it("o atalho conta o período sem filtro e mostra exatamente essas: limpa os outros filtros (prévia do #2597)", async () => {
    // Para a Caixa a frase é contagem: "1 encomenda com pagamento pendente" (NB-7, retirada).
    const hidden = { total_q: null, total_display: null, to_receive_q: null, to_receive_display: null };
    week = { ...week, ...hidden, days: week.days.map((d) => ({ ...d, ...hidden })) };
    const wrapper = await mount(PreordersPage);
    const shown = () => wrapper.findAll("[data-preorder]").map((row) => row.attributes("data-preorder"));
    const pending = wrapper.find("[data-preorders-to-receive]").text();
    expect(pending).toBe("1 encomenda com pagamento pendente");

    for (const shortcut of ["[data-preorders-to-receive]", "[data-week-day-to-receive]"]) {
      // Outro filtro ligado: "Entregas" esconde a NB-7, que é retirada; a frase segue contando 1.
      route.query = { fulfillment: "delivery" };
      await flushPromises();
      expect(shown()).toEqual(["NB-8"]);
      expect(wrapper.find("[data-preorders-to-receive]").text()).toBe(pending);

      await wrapper.find(shortcut).trigger("click");
      await flushPromises();
      expect(route.query.pay).toBe("to_receive");
      expect(route.query.fulfillment).toBeUndefined();
      expect(route.query.q).toBeUndefined();
      // A lista mostra exatamente a 1 que a frase contou.
      expect(shown()).toEqual(["NB-7"]);
    }
  });

  it("'Hoje' é sempre de hoje: fora da semana de hoje, vem da leitura do selo, sem pergunta nova", async () => {
    week = { ...week, days: week.days.map((d) => ({ ...d, is_today: false })) };
    clearNuxtData();
    useNuxtData<PreorderListResponse>("pos-preorders-ahead").data.value = {
      ...week,
      days: [{ ...week.days[0]!, is_today: true, orders: [card({ ref: "HOJE-1", ticket_printed: true })] }],
    };
    const wrapper = await mountSuspended(PreordersPage as never, {
      global: { stubs: { PosFunctionRail: true, RailToggle: true, MoreBelow: true } },
    });
    mounted.push(wrapper as unknown as VueWrapper);
    await flushPromises();
    await flushPromises();
    expect(wrapper.findAll("[data-preorders-today-fact]").map((f) => f.text()))
      .toEqual(["1 para entregar", "A receber R$ 36,00", "Todas as vias impressas"]);
    // Uma leitura só: a do período. A linha "Hoje" não pergunta nada ao servidor.
    expect(listed).toHaveBeenCalledTimes(1);
  });

  it("o resumo do período diz de que período fala, e some quando o período é só hoje", async () => {
    const wrapper = await mount(PreordersPage);
    expect(wrapper.find("[data-preorders-summary]").text()).toContain("Nos 7 dias");
    // Um dia que não é hoje (a data do teste é fixa; o relógio, não).
    await wrapper.find("[data-week-grid]").findAll("[data-week-day-only]")[0]!.trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-preorders-summary]").text()).toContain("No dia");
    // O dia de hoje (sem `date` na URL): a linha "Hoje" já diz, o resumo sai.
    route.query = { mode: "day" };
    await flushPromises();
    expect(wrapper.find("[data-preorders-summary]").exists()).toBe(false);
    expect(wrapper.find("[data-preorders-today]").exists()).toBe(true);
  });

  it("a linha da semana: a janela, quem com o recebimento e o canal em selos, e embaixo o pedido e o número (dono, 03/11)", async () => {
    const wrapper = await mount(PreordersPage);
    const ana = wrapper.find('[data-week-grid] [data-preorder="NB-7"]');
    expect(ana.find("[data-preorder-window]").text()).toBe("09:00");
    expect(ana.find("[data-preorder-fulfillment]").text()).toBe("Retirada");
    expect(ana.find("[data-preorder-channel]").text()).toBe("Loja online");
    expect(ana.text()).toContain("2x Pão · NB-7");
    // "A pagar" já está no dinheiro: o selo não repete.
    expect(ana.find("[data-preorder-situation]").exists()).toBe(false);
    expect(wrapper.find('[data-week-grid] [data-preorder="NB-8"] [data-preorder-printed]').text()).toBe("Via impressa");
  });

  it("R7: o dia vazio diz uma vez só, no cabeçalho", async () => {
    const wrapper = await mount(PreordersPage);
    const empty = wrapper.find("[data-week-grid]").findAll("[data-week-day]")[1]!;
    // Coluna estreita: o vazio é dito uma vez, no nome acessível, sem botão de abrir.
    expect(empty.find("[data-week-day-toggle]").attributes("aria-label")!.match(/encomenda/gi)).toHaveLength(1);
    expect(empty.find("button").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("Dia livre");
  });

  it("a nota de escopo é legenda: vem depois da grade, não na linha do período", async () => {
    const wrapper = await mount(PreordersPage);
    const html = wrapper.html();
    expect(html.indexOf("data-preorders-scope")).toBeGreaterThan(html.indexOf("data-week-board"));
    expect(wrapper.find("[data-preorders-scope]").text()).toBe("Retiradas e entregas de todos os canais, pela data combinada.");
  });
});

describe("Encomendas — Cliente veio buscar", () => {
  it("é a busca da tela no cabeçalho, com a frase que diz o que se pode procurar", async () => {
    const wrapper = await mount(PreordersPage);
    const search = wrapper.findComponent({ name: "OperatorSuiteSearch" });
    // A busca da suíte com o alcance "Esta tela" (`v-model`): uma busca só no cabeçalho.
    expect(wrapper.findAllComponents({ name: "OperatorSuiteSearch" })).toHaveLength(1);
    expect(search.props("modelValue")).toBe("");
    expect(search.props("placeholder")).toBe("Nome, telefone, CPF ou CNPJ, endereço ou número do pedido");
    expect(search.props("ariaLabel")).toBe("Procurar encomenda por nome, telefone, CPF ou CNPJ, endereço ou número do pedido");
    expect(wrapper.find("[data-page-header-search] [data-suite-search]").exists()).toBe(true);
    // "Incluir concluídas" só vale para a busca: sem busca digitada, não aparece.
    expect(wrapper.find("[data-preorders-include-completed]").exists()).toBe(false);
    await typeSearch(wrapper, "Ana");
    expect(wrapper.find("[data-preorders-include-completed]").exists()).toBe(true);
    // O alcance "Esta tela" diz quantas a tela achou.
    expect(wrapper.findComponent({ name: "OperatorSuiteSearch" }).props("screenCount")).toBe(1);
  });

  it("digitar troca o período pelo resultado em aberto, e a busca vai para a URL", async () => {
    const wrapper = await mount(PreordersPage);
    await typeSearch(wrapper, "Ana");
    expect(route.query).toEqual({ q: "Ana" });
    expect(wrapper.find("[data-week-grid]").exists()).toBe(false);
    expect(refsIn(wrapper.find('[data-preorders-results="open"]'))).toEqual(["NB-7"]);
    expect(wrapper.find('[data-preorders-results="completed"]').exists()).toBe(false);
  });

  it("nada em aberto: a tela oferece as concluídas, e um toque liga o filtro", async () => {
    found = { ...found, open_count: 0, open: [] };
    const wrapper = await mount(PreordersPage);
    await typeSearch(wrapper, "Ana");
    const empty = wrapper.find("[data-preorders-open-empty]");
    expect(empty.text()).toContain("Nenhuma encomenda em aberto para “Ana”.");
    await empty.find("[data-preorders-offer-completed]").trigger("click");
    expect(route.query).toEqual({ q: "Ana", completed: "1" });
  });

  it("com as concluídas, elas vêm numa seção SEPARADA, abaixo das em aberto", async () => {
    found = {
      ...found, include_completed: true, completed_count: 1,
      completed: [card({ ref: "NB-1", situation: "delivered", situation_label: "Entregue" })],
    };
    const wrapper = await mount(PreordersPage);
    await typeSearch(wrapper, "Ana");
    const toggle = wrapper.find("[data-preorders-include-completed]");
    await (toggle.element.matches("button") ? toggle : toggle.find("button")).trigger("click");
    await flushPromises();
    expect(route.query).toEqual({ q: "Ana", completed: "1" });
    expect(refsIn(wrapper.find('[data-preorders-results="open"]'))).toEqual(["NB-7"]);
    const completed = wrapper.find('[data-preorders-results="completed"]');
    expect(completed.find("h2").text()).toBe("1 concluída nos últimos 30 dias");
    expect(refsIn(completed)).toEqual(["NB-1"]);
  });

  it("um resultado só: Enter abre o detalhe, e a volta cai de novo na busca", async () => {
    const wrapper = await mount(PreordersPage);
    await typeSearch(wrapper, "Ana");
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(navigate).toHaveBeenCalledWith("/preorders/NB-7?back=%2Fpreorders%3Fq%3DAna");
  });

  it("leitor de código com o foco fora de campo: a leitura vira a busca da tela", async () => {
    const wrapper = await mount(PreordersPage);
    for (const key of "NB-7") document.body.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 300));
    await flushPromises();
    expect(wrapper.findComponent({ name: "OperatorSuiteSearch" }).props("modelValue")).toBe("NB-7");
    expect(route.query).toEqual({ q: "NB-7" });
  });
});

describe("Encomendas — Nova encomenda (S9, P6 do dono)", () => {
  it("a seção tem a porta: leva à venda já no modo Encomendas", async () => {
    const wrapper = await mount(PreordersPage);
    const button = wrapper.find("[data-preorders-new]");
    expect(button.exists()).toBe(true);
    expect(button.text()).toBe("Nova encomenda");
    await button.trigger("click");
    expect(navigate).toHaveBeenCalledWith({ path: "/", query: { new: "order" } });
  });

  it("a porta é a ação primária do cabeçalho e não sai durante a busca: quem não achou a encomenda anota uma nova", async () => {
    const wrapper = await mount(PreordersPage);
    expect(wrapper.find("[data-page-header-actions] [data-preorders-new]").exists()).toBe(true);
    await typeSearch(wrapper, "Ana");
    expect(wrapper.find("[data-preorders-new]").exists()).toBe(true);
  });
});

describe("Encomendas: a arrumação do balcão (OBS0310-D)", () => {
  afterEach(() => {
    try { localStorage.clear(); } catch { /* sem armazenamento no ambiente */ }
    answerConfirm(false);
  });

  it("de cima para baixo: o cabeçalho (busca, Nova encomenda, ⋯), a toolbar (recortes, período, filtros, grade/lista, Hoje) e os cards", async () => {
    const wrapper = await mount(PreordersPage);
    const toolbar = wrapper.find("[data-page-header-filters]");
    expect(toolbar.find("[data-period-picker]").exists()).toBe(true);
    expect(toolbar.find("[data-operator-filter-panel-root]").exists()).toBe(true);
    expect(toolbar.findAll("[data-preorders-layout-option]").map((b) => b.attributes("aria-label"))).toEqual(["Ver em grade", "Ver em lista"]);
    expect(toolbar.find("[data-preorders-today]").exists()).toBe(true);
    // O lote e Atualizar moram no ⋯ (agem sobre a tela inteira).
    expect(printAction(wrapper)).toBeDefined();
    expect(headerAction(wrapper, "Atualizar")).toBeDefined();
    // A ordem da mesa, a partir do cabeçalho: a linha do chão do celular vem antes dele
    // no DOM (o kit a esconde do `md` para cima) e não entra na conta.
    const html = wrapper.html();
    const start = html.indexOf("data-page-header-search");
    const order = ["data-page-header-search", "data-preorders-new", "data-preorders-quick", "data-period-picker", "data-operator-filter-panel-root", "data-preorders-today", "data-week-board"]
      .map((marker) => html.indexOf(marker, start));
    expect(order).toEqual([...order].sort((a, b) => a - b));
  });

  it("no celular, 'Ler código da encomenda' é a ação na base (a peça do kit)", async () => {
    const wrapper = await mount(PreordersPage);
    const bar = wrapper.find("[data-operator-action-bar]");
    expect(bar.exists()).toBe(true);
    expect(bar.text()).toContain("Ler código da encomenda");
    expect(bar.classes()).toContain("lg:hidden");
  });

  it("grade ou lista: a semana vira um dia embaixo do outro, e a escolha fica no dispositivo", async () => {
    const wrapper = await mount(PreordersPage);
    const grid = wrapper.find('[data-preorders-layout-option="grid"]');
    expect(grid.attributes("aria-pressed")).toBe("true");
    expect(wrapper.find("[data-week-grid]").exists()).toBe(true);
    await wrapper.find('[data-preorders-layout-option="list"]').trigger("click");
    expect(wrapper.find('[data-preorders-layout-option="list"]').attributes("aria-pressed")).toBe("true");
    expect(wrapper.find("[data-week-grid]").exists()).toBe(false);
    expect(wrapper.find("[data-week-list]").findAll("[data-week-day]")).toHaveLength(7);
    // Arrumação não é recorte: a URL não muda.
    expect(route.query).toEqual({});
    expect(localStorage.getItem("pos.preordersLayout")).toBe("list");
    const again = await mount(PreordersPage);
    expect(again.find("[data-week-list]").exists()).toBe(true);
  });

  it("arrastar o card para outro dia pergunta no diálogo da casa e reagenda pela rota do Reagendar", async () => {
    const wrapper = await mount(PreordersPage);
    const ana = wrapper.find('[data-preorder-card="NB-7"]');
    expect(ana.attributes("draggable")).toBe("true");
    // O link não se arrasta (senão o navegador levaria o endereço, e não o card).
    expect(ana.find('[data-preorder="NB-7"]').attributes("draggable")).toBe("false");
    await ana.trigger("dragstart");
    const monday = wrapper.find('[data-week-day="2026-09-28"]');
    await monday.trigger("dragover");
    expect(monday.attributes("data-drop-target")).toBe("over");
    await monday.trigger("drop");
    await flushPromises();
    const asked = useConfirmState().pending.value;
    expect(asked?.title).toBe("Mudar a encomenda de Ana Souza para seg, 28/09?");
    expect(asked?.description).toBe("O cliente será avisado da nova data. O horário combinado continua: 9h às 10h.");
    expect(asked?.confirmLabel).toBe("Mudar para seg, 28/09");
    // Mudar de dia é ato normal: o botão na cor da casa, não o vermelho de descartar.
    expect(asked?.tone).toBe("primary");
    expect(call).not.toHaveBeenCalled();
    answerConfirm(true);
    await flushPromises();
    expect(call).toHaveBeenCalledWith("/api/v1/backstage/orders/NB-7/reschedule/", {
      body: expect.objectContaining({ date: "2026-09-28", slot: "slot-09", reason: "", base_revision: "rev-schedule", expected_actor_id: 7 }),
    });
  });

  it("desistir na pergunta não muda nada", async () => {
    const wrapper = await mount(PreordersPage);
    await wrapper.find('[data-preorder-card="NB-7"]').trigger("dragstart");
    const monday = wrapper.find('[data-week-day="2026-09-28"]');
    await monday.trigger("dragover");
    await monday.trigger("drop");
    await flushPromises();
    expect(useConfirmState().pending.value).not.toBeNull();
    answerConfirm(false);
    await flushPromises();
    expect(call).not.toHaveBeenCalled();
  });

  it("soltar no próprio dia (ou num dia que passou) não pergunta nada", async () => {
    const wrapper = await mount(PreordersPage);
    await wrapper.find('[data-preorder-card="NB-7"]').trigger("dragstart");
    const same = wrapper.find('[data-week-day="2026-09-26"]');
    await same.trigger("dragover");
    expect(same.attributes("data-drop-target")).toBeUndefined();
    await same.trigger("drop");
    await flushPromises();
    expect(useConfirmState().pending.value).toBeNull();
  });

  it("teclado e toque: o menu 'Mudar de dia' do card oferece os mesmos dias e faz o mesmo gesto", async () => {
    const wrapper = await mount(PreordersPage);
    const trigger = wrapper.find('[data-preorder-card="NB-7"] [data-preorder-move-menu]');
    expect(trigger.attributes("aria-label")).toBe("Mudar de dia a encomenda de Ana Souza");
    await trigger.trigger("click");
    await flushPromises();
    const options = [...document.querySelectorAll<HTMLButtonElement>("[data-preorder-move-to]")];
    // Os outros dias da semana na tela, de hoje em diante (o próprio dia fica de fora).
    expect(options.map((o) => o.dataset.preorderMoveTo)).toEqual(week.days.slice(1).map((d) => d.date));
    expect(document.querySelector("[data-preorder-move-other]")?.textContent).toContain("Outra data ou horário");
    options[2]!.click();
    await vi.waitFor(() => expect(useConfirmState().pending.value?.title).toBe("Mudar a encomenda de Ana Souza para ter, 29/09?"));
    answerConfirm(true);
    await flushPromises();
    expect(call).toHaveBeenCalledWith("/api/v1/backstage/orders/NB-7/reschedule/", {
      body: expect.objectContaining({ date: "2026-09-29" }),
    });
  });

  it("o que já está pronto não se arrasta nem tem o menu: a régua do Reagendar recusaria", async () => {
    week.days[0]!.orders[0] = card({ situation: "ready", situation_label: "Pronto" });
    const wrapper = await mount(PreordersPage);
    const ana = wrapper.find('[data-preorder-card="NB-7"]');
    expect(ana.attributes("draggable")).toBeUndefined();
    expect(ana.find("[data-preorder-move-menu]").exists()).toBe(false);
  });

  it("o servidor diz que não pode: o motivo aparece e nada é perguntado", async () => {
    detail.counter.reschedule = { ...detail.counter.reschedule, allowed: false, block_reason: "A encomenda já entrou no preparo." };
    const wrapper = await mount(PreordersPage);
    await wrapper.find('[data-preorder-card="NB-7"]').trigger("dragstart");
    const monday = wrapper.find('[data-week-day="2026-09-28"]');
    await monday.trigger("dragover");
    await monday.trigger("drop");
    await flushPromises();
    expect(useConfirmState().pending.value).toBeNull();
    expect(call).not.toHaveBeenCalled();
  });
});

describe("Detalhe — a linha do chão no celular (modelo de navegação)", () => {
  it("o voltar e a encomenda aberta na linha; os gestos de uso médio no ⋮, Cancelar no fim", async () => {
    const wrapper = await mount(DetailPage);
    expect(wrapper.find("[data-compact-back]").exists()).toBe(true);
    expect(wrapper.find("[data-compact-identity-preorder]").text()).toContain("NB-7");
    const bar = wrapper.findComponent({ name: "OperatorCompactBar" });
    const flat = (bar.props("options") as unknown[]).flat() as { label: string }[];
    const labels = flat.map((item) => item.label);
    expect(labels).toContain("Imprimir Via Pedido");
    expect(labels.at(-1)).toBe("Atualizar");
    expect(labels.indexOf("Cancelar encomenda")).toBe(labels.length - 2);
    // Na mesa e no tablet o painel segue com os gestos à vista; no celular eles saem.
    expect(wrapper.find("[data-preorder-actions]").classes()).toContain("max-md:hidden");
  });
});

describe("Semana: a hora 'A combinar' não invade o nome (dono, 03/11/2026)", () => {
  it("sem janela, a hora fica numa linha só e a coluna se ajusta a ela", async () => {
    week.days[0]!.orders[0] = card({ window_start: "", window_label: "" });
    const wrapper = await mount(PreordersPage);
    const time = wrapper.find('[data-week-grid] [data-preorder="NB-7"] [data-preorder-window]');
    expect(time.text()).toBe("A combinar");
    expect(time.classes()).toContain("whitespace-nowrap");
    expect(wrapper.find('[data-week-grid] [data-preorder="NB-7"]').classes().join(" ")).toContain("minmax(4.5rem,auto)");
  });
});

describe("identificação pendente nas encomendas", () => {
  it.each([
    ["lista", PreordersPage],
    ["detalhe", DetailPage],
  ] as const)("%s orienta PIN sem culpar a conexão", async (_name, page) => {
    readFailure = {
      detail: "Estação travada. Identifique-se com PIN ou crachá.",
      error: { code: "station_locked" },
    };
    const wrapper = await mount(page);
    await vi.waitFor(() =>
      expect(wrapper.text()).toContain("Identifique-se com PIN ou crachá"),
    );
    expect(wrapper.text()).not.toContain("Confira a conexão");
  });
});
