import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { flushPromises, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, nextTick, ref } from "vue";

import SessionPage from "~/pages/session/index.vue";
import type { DayClosingProjection } from "~/types/closing";
import type {
  POSAccountBalanceProjection,
  POSChangeRequestProjection,
  POSClosePendencyProjection,
  POSOfflineReviewSaleProjection,
  POSPendingCardMachineRefundProjection,
  POSPendingCashRefundProjection,
  POSProjection,
} from "~/types/pos";

import type { OperatorScreenAlert } from "../../../operator-kit/app/presentation/screenState";
import { makeProjection } from "../composables/_posSaleHarness";

// A ORGANIZAÇÃO da antesala com o turno aberto — e só ela. O que cada botão
// faz na rede é prova do `usePosCashSession`; aqui a pergunta é onde as coisas
// moram: o que precisa de gente fica em cima e só aparece quando existe, as
// ações da gaveta são tiles que abrem um diálogo, e o fim do expediente só
// aparece para quem pode. E a regra que não muda: o PIN do gerente sobe por
// cima do diálogo aberto sem fechar o formulário digitado.

// ── Os composables de rede viram estado dirigido pelo teste ────────────────
// Declarados como função (hoisted) e lidos na hora da montagem: a fábrica do
// mock não toca em nada quando o módulo carrega.
function makeCashSession() {
  return {
    busy: ref(false),
    movementKinds: computed(() => ["sangria", "suprimento"]),
    managerChallenge: ref<{ code: string; message: string } | null>(null),
    openCashShift: vi.fn().mockResolvedValue(true),
    closeCashShift: vi.fn().mockResolvedValue(true),
    offlineReviewSales: ref<POSOfflineReviewSaleProjection[]>([]),
    offlineSales: {
      isOnline: ref(true),
      sales: ref([]),
      sending: ref(false),
      durable: ref(true),
      flush: vi.fn().mockResolvedValue({ sent: [], conflicts: 0, stopped: "" }),
      retry: vi.fn(),
      sendWithServerTotal: vi.fn(),
    },
    closePendencies: ref<POSClosePendencyProjection[]>([]),
    registerCashMovement: vi.fn().mockResolvedValue(true),
    canOpenDrawer: ref(true),
    drawerUnavailableReason: ref(""),
    drawerProbing: ref(false),
    openDrawerWithoutSale: vi.fn().mockResolvedValue(true),
    probeDrawer: vi.fn().mockResolvedValue({ ok: true, message: "" }),
    pendingChangeRequests: ref<POSChangeRequestProjection[]>([]),
    pendingCashRefunds: ref<POSPendingCashRefundProjection[]>([]),
    refundCash: vi.fn().mockResolvedValue(true),
    pendingCardMachineRefunds: ref<POSPendingCardMachineRefundProjection[]>([]),
    recordCardMachineRefund: vi.fn().mockResolvedValue(true),
    accountBalances: ref<POSAccountBalanceProjection[]>([]),
    settleAccount: vi.fn().mockResolvedValue(true),
    requestChange: vi.fn().mockResolvedValue(true),
    serveChangeRequest: vi.fn().mockResolvedValue(true),
    cancelChangeRequest: vi.fn().mockResolvedValue(true),
    cashFailure: ref<{ gesture: string; message: string; orderRef?: string; resolution?: string } | null>(null),
    dismissCashFailure: vi.fn(),
    receiptLedgerAlerts: ref<OperatorScreenAlert[]>([]),
  };
}
let cash: ReturnType<typeof makeCashSession>;
let projection: POSProjection | null;
let servedClosing: DayClosingProjection | null;

mockNuxtImport("usePosCashSession", () => () => cash);
mockNuxtImport("usePosTerminal", () => async () => ({
  pos: computed(() => projection),
  shift: ref({ count: 7 }),
  actions: computed(() => []),
  pending: ref(false),
  refresh: vi.fn().mockResolvedValue(undefined),
}));
mockNuxtImport("useOperatorLock", () => () => ({
  operator: ref({ name: "Ana" }),
  lock: vi.fn(),
}));
mockNuxtImport("usePosAction", () => () => ({ call: vi.fn() }));

registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: servedClosing }));

function openShiftProjection(overrides: Partial<POSProjection["cash_runtime"]> = {}): POSProjection {
  return makeProjection({
    has_open_cash_session: true,
    // Quem opera aqui fecha o caixa (gerência): sem a régua, o card "Fechar caixa"
    // nasce apagado com o motivo (beta 07/11).
    can_close_day: true,
    cash_runtime: {
      has_open_shift: true,
      shift_id: 1,
      terminal_ref: "T1",
      terminal_label: "Caixa 1",
      operator_username: "ana",
      opened_at: "2026-09-16T08:00:00-03:00",
      can_audit_cash: false,
      ...overrides,
    } as POSProjection["cash_runtime"],
  });
}

const mounted: VueWrapper[] = [];
async function openLobby() {
  clearNuxtData("day-closing-entry");
  const wrapper = await mountSuspended(SessionPage, {
    global: { stubs: { PosFunctionRail: true, RailToggle: true } },
  });
  mounted.push(wrapper as unknown as VueWrapper);
  await flushPromises();
  await flushPromises();
  return wrapper;
}

// Diálogos moram num portal (body), fora da árvore do wrapper.
const dialog = (key: string) => document.body.querySelector<HTMLElement>(`[data-session-dialog="${key}"]`);
const tile = (wrapper: VueWrapper, key: string) => wrapper.find(`[data-session-tile="${key}"]`);
const pickedKind = (key: string) =>
  dialog(key)?.querySelector('[aria-labelledby="movement-kind-label"] [aria-pressed="true"]')?.textContent?.trim();

describe("antesala — turno aberto, organização da tela", () => {
  beforeEach(() => {
    cash = makeCashSession();
    projection = openShiftProjection();
    servedClosing = null;
  });
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) wrapper.unmount();
    document.body.innerHTML = "";
  });

  it("(a) sem pendência: nada de 'Precisa de você', tiles no lugar e NENHUM formulário aberto", async () => {
    const wrapper = await openLobby();
    const text = wrapper.text();

    expect(text).toContain("Continuar vendendo");
    expect(text).not.toContain("Precisa de você");
    expect(wrapper.find("[data-needs-you]").exists()).toBe(false);

    expect(text).toContain("Gaveta");
    const labels = wrapper.findAll("[data-session-tile]").map((t) => t.text());
    expect(labels.some((l) => l.includes("Pedir troco"))).toBe(true);
    expect(labels.some((l) => l.includes("Saída de caixa"))).toBe(true);
    expect(labels.some((l) => l.includes("Entrada de caixa"))).toBe(true);
    expect(labels.some((l) => l.includes("Abrir gaveta"))).toBe(true);
    expect(labels.some((l) => l.includes("Fechar caixa"))).toBe(true);

    // Os dois formulários que ficavam abertos o turno inteiro agora só existem
    // a um toque: nenhum diálogo no body, nenhum CTA de formulário na tela.
    expect(document.body.querySelector("[data-session-dialog]")).toBeNull();
    expect(text).not.toContain("Registrar movimento");
    expect(text).not.toContain("Preciso de troco");
    expect(text).not.toContain("Valor contado");
  });

  it("(b) com pendências: o bloco aparece e CADA grupo carrega o seu número", async () => {
    cash.pendingChangeRequests.value = [
      { ref: "cr-1", amount_q: 10000, amount_display: "R$ 100,00", denominations: [], note: "", requested_by: "Ana", requested_at: "" },
    ];
    cash.pendingCashRefunds.value = [
      { order_ref: "o-9", amount_q: 2500, amount_display: "R$ 25,00", customer_name: "Bia", cancelled_at: "" },
    ];
    cash.accountBalances.value = [
      { customer_ref: "c-1", customer_name: "Carlos", balance_q: 4200, balance_display: "R$ 42,00", intents: 2, oldest_at: "" },
    ];
    const wrapper = await openLobby();
    const block = wrapper.find("[data-needs-you]");

    expect(block.exists()).toBe(true);
    expect(block.text()).toContain("Precisa de você");
    // ⚠️ SEM crachá único: devolução, pedido de troco e conta na casa são três
    // naturezas com três urgências, e "3 pendências" decidia se o operador
    // largava o balcão sem dizer para quê. Um CARD por natureza, cada um com
    // o seu selo.
    const badge = (key: string) => tile(wrapper, key).find("[data-session-tile-badge]").text();
    expect(badge("attention:refunds")).toBe("1");
    expect(badge("attention:change")).toBe("1");
    expect(badge("attention:accounts")).toBe("1");
    expect(block.text()).not.toContain("pendências");
    // As ações de cada pendência moram no diálogo do card — nenhuma na tela.
    expect(block.text()).not.toContain("Devolvi em dinheiro");
    await tile(wrapper, "attention:refunds").trigger("click");
    await flushPromises();
    expect(dialog("attention:refunds")?.textContent).toContain("Devolvi em dinheiro");
    await tile(wrapper, "attention:change").trigger("click");
    await flushPromises();
    expect(dialog("attention:change")?.textContent).toContain("Atender");
    expect(dialog("attention:change")?.textContent).toContain("Cancelar pedido");
    await tile(wrapper, "attention:accounts").trigger("click");
    await flushPromises();
    expect(dialog("attention:accounts")?.textContent).toContain("Receber acerto");
    expect(dialog("attention:accounts")?.querySelector("[data-house-accounts]")).not.toBeNull();
  });

  it("(b') encomenda mais barata paga na maquininha: card próprio, e o gesto é registrar o estorno", async () => {
    cash.pendingCardMachineRefunds.value = [
      { order_ref: "o-12", amount_q: 600, amount_display: "R$ 6,00", customer_name: "Ana", method_label: "Crédito" },
    ];
    cash.pendingCashRefunds.value = [
      { order_ref: "o-13", amount_q: 800, amount_display: "R$ 8,00", customer_name: "Bia", cancelled_at: "", reason: "reduced", reason_label: "Encomenda ficou mais barata" },
    ];
    const wrapper = await openLobby();

    expect(tile(wrapper, "attention:card_machine").find("[data-session-tile-badge]").text()).toBe("1");
    await tile(wrapper, "attention:card_machine").trigger("click");
    await flushPromises();
    const machine = dialog("attention:card_machine")!;
    expect(machine.textContent).toContain("R$ 6,00 no crédito");
    machine.querySelector<HTMLButtonElement>("[data-card-machine-refund]")!.click();
    await flushPromises();
    expect(cash.recordCardMachineRefund).toHaveBeenCalledWith({ orderRef: "o-12", amountQ: 600, managerApproval: null });

    await tile(wrapper, "attention:refunds").trigger("click");
    await flushPromises();
    expect(dialog("attention:refunds")?.textContent).toContain("Encomenda ficou mais barata");
    // O bloco vem ANTES da gaveta: pendência primeiro, ação rara depois.
    const html = wrapper.html();
    expect(html.indexOf("data-needs-you")).toBeLessThan(html.indexOf('data-session-tile="request_change"'));
  });

  it("(b'') pedido não retirado pago em dinheiro: a devolução diz o motivo, não 'Venda cancelada' (#2696)", async () => {
    cash.pendingCashRefunds.value = [
      { order_ref: "o-14", amount_q: 1870, amount_display: "R$ 18,70", customer_name: "Caio", cancelled_at: "", reason: "not_picked_up", reason_label: "Pedido não retirado" },
    ];
    const wrapper = await openLobby();

    await tile(wrapper, "attention:refunds").trigger("click");
    await flushPromises();
    const refunds = dialog("attention:refunds")!;
    expect(refunds.textContent).toContain("Pedido não retirado");
    expect(refunds.textContent).not.toContain("Venda cancelada");
  });

  it("(c) o tile de saída abre o diálogo de movimento com 'sangria' já escolhido", async () => {
    const wrapper = await openLobby();
    await tile(wrapper, "movement:sangria").trigger("click");
    await flushPromises();

    const dlg = dialog("movement");
    expect(dlg).not.toBeNull();
    expect(dlg!.textContent).toContain("Saída de caixa");
    expect(pickedKind("movement")).toBe("Saída de caixa");
    // O seletor continua dentro, para trocar; o aviso do PIN é o da saída.
    expect(dlg!.textContent).toContain("Entrada de caixa");
    expect(dlg!.textContent).toContain("Tirar dinheiro da gaveta precisa da autorização de um gerente.");
    expect(dlg!.textContent).toContain("Registrar movimento");
  });

  it("(c') o tile de entrada abre o MESMO diálogo com 'suprimento'; troco e fechar têm o seu", async () => {
    const wrapper = await openLobby();
    await tile(wrapper, "movement:suprimento").trigger("click");
    await flushPromises();
    expect(pickedKind("movement")).toBe("Entrada de caixa");

    await tile(wrapper, "request_change").trigger("click");
    await flushPromises();
    expect(dialog("request_change")?.textContent).toContain("Preciso de troco");

    await tile(wrapper, "close_shift").trigger("click");
    await flushPromises();
    expect(dialog("close_shift")?.textContent).toContain("Valor contado");
    expect(dialog("close_shift")?.textContent).toContain("Contagem cega");
  });

  it("(d) sem caminho de software, o tile da gaveta fica desabilitado e DIZ o motivo", async () => {
    cash.canOpenDrawer.value = false;
    cash.drawerUnavailableReason.value = "Gaveta na impressora, sem agente nesta estação.";
    const wrapper = await openLobby();
    const drawerTile = tile(wrapper, "open_drawer");

    expect(drawerTile.exists()).toBe(true);
    expect((drawerTile.element as HTMLButtonElement).disabled).toBe(true);
    expect(drawerTile.text()).toContain("Gaveta na impressora, sem agente nesta estação.");

    await drawerTile.trigger("click");
    await flushPromises();
    expect(dialog("open_drawer")).toBeNull();
  });

  it("(e) relatório só para quem audita; fechamento do dia só quando a API deixou", async () => {
    let wrapper = await openLobby();
    expect(tile(wrapper, "cash_report").exists()).toBe(false);
    expect(tile(wrapper, "day_closing").exists()).toBe(false);
    // Fechar caixa mora no fim do expediente, e é o único card ali.
    expect(wrapper.findAll("[data-session-tile]").filter((t) => ["close_shift", "day_closing", "cash_report"].includes(t.attributes("data-session-tile")!)).map((t) => t.attributes("data-session-tile"))).toEqual(["close_shift"]);
    wrapper.unmount();
    mounted.splice(0);

    projection = openShiftProjection({ can_audit_cash: true });
    servedClosing = {
      today: "2026-09-16", today_display: "16/09/2026", items: [], has_items: false,
      already_closed: false, existing_closing_display: "", total_available: 0,
      production_summary: {}, reconciliation_errors: [], pending_production: [],
      has_pending_production: false, upcoming_preorders: [], has_upcoming_preorders: false,
    };
    wrapper = await openLobby();
    await flushPromises();
    expect(wrapper.text()).toContain("Fim do expediente");
    expect(tile(wrapper, "cash_report").text()).toContain("Relatório de caixa");
    expect(tile(wrapper, "day_closing").text()).toContain("Fechamento do dia");
    expect(tile(wrapper, "day_closing").text()).toContain("16/09/2026");
  });

  it("vários dispositivos no balcão: o aviso mora no cabeçalho (alerts do kit), com X", async () => {
    projection = openShiftProjection({ station_devices: 2 } as Partial<POSProjection["cash_runtime"]>);
    const wrapper = await openLobby();
    const alerts = wrapper.find("[data-page-header-alerts]");
    expect(alerts.exists()).toBe(true);
    expect(alerts.text()).toContain("Há 2 dispositivos neste balcão, na mesma gaveta.");
    // Aviso solto no meio da tela era a versão antiga, sem fechar.
    expect(wrapper.find("[data-shared-station]").exists()).toBe(false);
  });

  it("o resultado do comprovante que não chegou ao livro: o aviso mora no cabeçalho, com Enviar de novo (#5652)", async () => {
    const enviar = vi.fn();
    cash.receiptLedgerAlerts.value = [{
      id: "cash-receipt-ledger:77:1",
      color: "warning",
      title: "O livro-caixa não recebeu o resultado do comprovante: o servidor não respondeu",
      action: { label: "Enviar de novo", onSelect: enviar },
    }];
    const wrapper = await openLobby();
    const alerts = wrapper.find("[data-page-header-alerts]");
    expect(alerts.exists()).toBe(true);
    expect(alerts.text()).toContain("O livro-caixa não recebeu o resultado do comprovante");
    const botao = alerts.findAll("button").find((b) => b.text().includes("Enviar de novo"));
    expect(botao?.exists()).toBe(true);
    await botao!.trigger("click");
    expect(enviar).toHaveBeenCalledTimes(1);
  });

  it("no polegar (abaixo de lg), a ação do caixa é a barra da base, com a linha do card", async () => {
    const wrapper = await openLobby();
    const bar = wrapper.find("[data-session-shift-bar]");
    expect(bar.exists()).toBe(true);
    expect(bar.text()).toContain("Continuar vendendo");
    expect(bar.text()).toContain("7 vendas hoje na loja");
  });

  it("'Continuar vendendo' é o card cheio do topo, e diz quando o turno abriu", async () => {
    const wrapper = await openLobby();
    const card = tile(wrapper, "continue_selling");
    expect(card.attributes("data-tone")).toBe("primary");
    expect(card.text()).toContain("Continuar vendendo");
    expect(card.text()).toContain("7 vendas hoje na loja");
  });

  it("venda sem conexão a conferir: o fechamento lista o item e pede o gerente", async () => {
    cash.offlineReviewSales.value = [{
      order_ref: "ORD-1", sku: "PAO", name: "Pão", qty_display: "1",
      catalog_price_display: "R$ 12,00", charged_price_display: "R$ 0,01", operator: "marina",
      captured_at_display: "14:32",
    }];
    const wrapper = await openLobby();
    await tile(wrapper, "close_shift").trigger("click");
    await flushPromises();

    const closing = dialog("close_shift")!;
    const notice = closing.querySelector<HTMLElement>("[data-close-shift-offline-review]")!;
    expect(notice.textContent).toContain("1 venda sem conexão a conferir");
    expect(closing.querySelector("[data-close-shift-offline-review-line]")!.textContent!.trim()).toBe(
      "Pão (PAO): cobrado R$ 0,01, catálogo R$ 12,00. marina, 14:32.",
    );

    const amountInput = closing.querySelector<HTMLInputElement>('input[inputmode="decimal"]')!;
    amountInput.value = "100,01";
    amountInput.dispatchEvent(new Event("input", { bubbles: true }));
    await nextTick();
    const button = (label: string) =>
      [...dialog("close_shift")!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.trim() === label)!;
    button("Conferir e fechar").click();
    await flushPromises();
    button("Fechar o caixa").click();
    await flushPromises();
    expect(cash.closeCashShift).toHaveBeenCalledWith({
      amount: "100,01",
      notes: "",
      managerApproval: null,
      noncash: { card: [""], pix: "" },
    });

    // O servidor recusou com `manager_approval_required`: o gerente sabe o que assina.
    cash.managerChallenge.value = { code: "manager_approval_required", message: "Precisa do gerente." };
    await nextTick();
    await flushPromises();
    const pinDialog = document.body.querySelector<HTMLElement>("[data-drawer-manager-auth]");
    expect(pinDialog?.textContent).toContain("Autorizar o fechamento");
  });

  it("o pendurado aparece pelo nome no fechamento; a devolução fica no aviso próprio (WP-E11)", async () => {
    cash.closePendencies.value = [
      { key: "tab:7", kind: "kitchen_tab", label: "Comanda 7", detail: "Foi à cozinha e não foi paga (R$ 23,00)." },
      { key: "change:9", kind: "change_request", label: "Troco de R$ 50,00", detail: "Pedido por fran e ainda não atendido." },
      { key: "refund:PDV-1", kind: "cash_refund", label: "Devolução da venda PDV-1", detail: "R$ 8,00 do cliente ainda estão na gaveta." },
    ];
    const wrapper = await openLobby();
    await tile(wrapper, "close_shift").trigger("click");
    await flushPromises();

    const closing = dialog("close_shift")!;
    const notice = closing.querySelector<HTMLElement>("[data-close-shift-pendencies]")!;
    expect(notice.textContent).toContain("2 pendências no caixa");
    const lines = [...closing.querySelectorAll<HTMLElement>("[data-close-shift-pendency]")].map((li) => li.textContent!.replace(/\s+/g, " ").trim());
    expect(lines).toEqual([
      "Comanda 7: Foi à cozinha e não foi paga (R$ 23,00). Abrir a comanda",
      "Troco de R$ 50,00: Pedido por fran e ainda não atendido.",
    ]);
  });

  it("o PIN do gerente sobe POR CIMA do diálogo aberto, e o formulário digitado fica", async () => {
    const wrapper = await openLobby();
    await tile(wrapper, "movement:sangria").trigger("click");
    await flushPromises();
    const amountInput = dialog("movement")!.querySelector<HTMLInputElement>('input[inputmode="decimal"]')!;
    amountInput.value = "50,00";
    amountInput.dispatchEvent(new Event("input", { bubbles: true }));
    await nextTick();

    // O servidor recusou com `manager_approval_required`: o desafio sobe.
    cash.managerChallenge.value = { code: "manager_approval_required", message: "Precisa do gerente." };
    await nextTick();
    await flushPromises();

    const pinDialog = document.body.querySelector<HTMLElement>("[data-drawer-manager-auth]");
    expect(pinDialog).not.toBeNull();
    expect(pinDialog!.getAttribute("data-state")).toBe("open");
    // O diálogo de movimento NÃO fechou, e o valor continua lá.
    const movementDialog = dialog("movement");
    expect(movementDialog).not.toBeNull();
    expect(movementDialog!.getAttribute("data-state")).toBe("open");
    expect(movementDialog!.querySelector<HTMLInputElement>('input[inputmode="decimal"]')!.value).toBe("50,00");
    // O PIN veio DEPOIS no body: é o que fica por cima.
    const stack = [...document.body.querySelectorAll("[data-session-dialog], [data-drawer-manager-auth]")];
    expect(stack.indexOf(movementDialog!)).toBeLessThan(stack.indexOf(pinDialog!));
  });
});

// ╔══════════════════════════════════════════════════════════════════════════╗
// ║  A falha do gesto mora DENTRO do diálogo dele (#2726)                    ║
// ╚══════════════════════════════════════════════════════════════════════════╝
//
// Pedir troco, atender ou cancelar o pedido, acertar a conta na casa e abrir a
// gaveta sem venda mostravam a falha num toast atrás do véu do diálogo aberto: o
// operador não via o erro. O WP-E6 (#2689) já tinha levado a saída de caixa, o
// fechamento, a devolução e o estorno para dentro; estes quatro ficaram de fora.
// Aqui: o aviso aparece DENTRO do diálogo, como alerta, com o botão que repete o
// gesto (regra do dono: o aviso traz a ação, nunca o caminho escrito).
describe("antesala — a falha aparece dentro do diálogo do gesto", () => {
  beforeEach(() => {
    cash = makeCashSession();
    projection = openShiftProjection();
    servedClosing = null;
  });
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) wrapper.unmount();
    document.body.innerHTML = "";
  });

  const FALHA = "Não deu certo. Tente de novo.";
  function noticeIn(key: string, gesture: string) {
    const notice = dialog(key)?.querySelector<HTMLElement>(`[data-cash-failure-gesture="${gesture}"]`) ?? null;
    return notice;
  }
  function retryIn(notice: HTMLElement) {
    return [...notice.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.includes("Tentar de novo"));
  }

  it("pedir troco: o aviso fica no diálogo e o botão dele repete o pedido", async () => {
    cash.requestChange.mockResolvedValue(false);
    const wrapper = await openLobby();
    await tile(wrapper, "request_change").trigger("click");
    await flushPromises();
    const amount = dialog("request_change")!.querySelector<HTMLInputElement>('input[inputmode="decimal"]')!;
    amount.value = "50,00";
    amount.dispatchEvent(new Event("input", { bubbles: true }));
    await nextTick();
    [...dialog("request_change")!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.includes("Preciso de troco"))!.click();
    await flushPromises();
    cash.cashFailure.value = { gesture: "request_change", message: FALHA };
    await nextTick();

    const notice = noticeIn("request_change", "request_change");
    expect(notice, "o aviso não está dentro do diálogo").not.toBeNull();
    expect(notice!.getAttribute("role")).toBe("alert");
    expect(notice!.textContent).toContain(FALHA);
    retryIn(notice!)!.click();
    await flushPromises();
    expect(cash.requestChange).toHaveBeenCalledTimes(2);
  });

  it("atender e cancelar o pedido de troco: o aviso mora na linha do pedido que falhou", async () => {
    cash.serveChangeRequest.mockResolvedValue(false);
    cash.cancelChangeRequest.mockResolvedValue(false);
    cash.pendingChangeRequests.value = [
      { ref: "cr-1", amount_q: 10000, amount_display: "R$ 100,00", denominations: [], note: "", requested_by: "Ana", requested_at: "" },
      { ref: "cr-2", amount_q: 5000, amount_display: "R$ 50,00", denominations: [], note: "", requested_by: "Bia", requested_at: "" },
    ];
    const wrapper = await openLobby();
    await tile(wrapper, "attention:change").trigger("click");
    await flushPromises();
    const rows = () => [...dialog("attention:change")!.querySelectorAll<HTMLElement>("li")];
    [...rows()[1]!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.includes("Atender"))!.click();
    await flushPromises();
    cash.cashFailure.value = { gesture: "serve_change", message: FALHA };
    await nextTick();

    expect(rows()[0]!.querySelector("[data-cash-failure]")).toBeNull();
    const served = rows()[1]!.querySelector<HTMLElement>('[data-cash-failure-gesture="serve_change"]');
    expect(served, "o aviso não está na linha do pedido que falhou").not.toBeNull();
    expect(served!.getAttribute("role")).toBe("alert");
    retryIn(served!)!.click();
    await flushPromises();
    expect(cash.serveChangeRequest).toHaveBeenLastCalledWith({ ref: "cr-2", managerApproval: null });

    // Cancelar: o aviso fica na confirmação do pedido, que segue aberta.
    [...rows()[0]!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.includes("Cancelar pedido"))!.click();
    await nextTick();
    [...rows()[0]!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.includes("Cancelar o pedido"))!.click();
    await flushPromises();
    cash.cashFailure.value = { gesture: "cancel_change", message: FALHA };
    await nextTick();
    const cancelled = rows()[0]!.querySelector<HTMLElement>('[data-cash-failure-gesture="cancel_change"]');
    expect(cancelled).not.toBeNull();
    retryIn(cancelled!)!.click();
    await flushPromises();
    expect(cash.cancelChangeRequest).toHaveBeenLastCalledWith("cr-1");
    expect(cash.cancelChangeRequest).toHaveBeenCalledTimes(2);
  });

  it("acerto de conta na casa: o aviso fica na conta que está sendo acertada", async () => {
    cash.settleAccount.mockResolvedValue(false);
    cash.accountBalances.value = [
      { customer_ref: "c-1", customer_name: "Carlos", balance_q: 4200, balance_display: "R$ 42,00", intents: 2, oldest_at: "" },
    ];
    const wrapper = await openLobby();
    await tile(wrapper, "attention:accounts").trigger("click");
    await flushPromises();
    [...dialog("attention:accounts")!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.includes("Receber acerto"))!.click();
    await nextTick();
    [...dialog("attention:accounts")!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.trim() === "Receber")!.click();
    await flushPromises();
    cash.cashFailure.value = { gesture: "settle_account", message: FALHA };
    await nextTick();

    const notice = noticeIn("attention:accounts", "settle_account");
    expect(notice).not.toBeNull();
    expect(notice!.getAttribute("role")).toBe("alert");
    retryIn(notice!)!.click();
    await flushPromises();
    expect(cash.settleAccount).toHaveBeenCalledTimes(2);
    expect(cash.settleAccount).toHaveBeenLastCalledWith({ customerRef: "c-1", amount: "42,00", method: "cash", managerApproval: null });
  });

  it("abrir gaveta sem venda: o aviso fica no diálogo e repete com o MESMO motivo", async () => {
    cash.openDrawerWithoutSale.mockResolvedValue(false);
    const wrapper = await openLobby();
    await tile(wrapper, "open_drawer").trigger("click");
    await flushPromises();
    [...dialog("open_drawer")!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.trim() === "Conferência")!.click();
    await flushPromises();
    cash.cashFailure.value = { gesture: "open_drawer", message: FALHA };
    await nextTick();

    const notice = noticeIn("open_drawer", "open_drawer");
    expect(notice).not.toBeNull();
    expect(notice!.getAttribute("role")).toBe("alert");
    retryIn(notice!)!.click();
    await flushPromises();
    expect(cash.openDrawerWithoutSale).toHaveBeenCalledTimes(2);
    expect(cash.openDrawerWithoutSale).toHaveBeenLastCalledWith("Conferência");
  });

  it("estorno na maquininha: a encomenda mudou, o aviso não repete o valor velho e o diálogo fica", async () => {
    const MUDOU = "A encomenda mudou e não tem mais estorno pendente na maquininha. Nada foi registrado. "
      + "Se o estorno de R$ 30,00 já saiu na maquininha, avise o gerente.";
    cash.recordCardMachineRefund.mockResolvedValue(false);
    cash.pendingCardMachineRefunds.value = [
      { order_ref: "o-12", amount_q: 3000, amount_display: "R$ 30,00", customer_name: "Ana", method_label: "Crédito" },
    ];
    const wrapper = await openLobby();
    await tile(wrapper, "attention:card_machine").trigger("click");
    await flushPromises();
    dialog("attention:card_machine")!.querySelector<HTMLButtonElement>("[data-card-machine-refund]")!.click();
    await flushPromises();
    expect(cash.recordCardMachineRefund).toHaveBeenCalledWith({ orderRef: "o-12", amountQ: 3000, managerApproval: null });
    // A recusa do servidor e a lista relida: nada mais falta estornar.
    cash.cashFailure.value = { gesture: "card_machine_refund", message: MUDOU, resolution: "review_amount" };
    cash.pendingCardMachineRefunds.value = [];
    await flushPromises();

    const notice = noticeIn("attention:card_machine", "card_machine_refund");
    expect(notice, "o diálogo fechou e levou o aviso junto").not.toBeNull();
    expect(notice!.textContent).toContain(MUDOU);
    expect(retryIn(notice!), "repetir mandaria o valor que já não vale").toBeUndefined();
  });

  it.each([
    ["refund_cash", "attention:refunds", "pendingCashRefunds"],
    ["card_machine_refund", "attention:card_machine", "pendingCardMachineRefunds"],
  ] as const)("%s recusado: diz o pedido, fica com a lista vazia e só sai quando a pessoa fecha", async (gesture, key, pending) => {
    const devido = (ref: string) => [{ order_ref: ref, amount_q: 1500, amount_display: "R$ 15,00", customer_name: "Ana", method_label: "Crédito" }];
    cash.dismissCashFailure.mockImplementation(() => { cash.cashFailure.value = null; });
    cash[pending].value = devido("RED-1");
    const wrapper = await openLobby();
    await tile(wrapper, key).trigger("click");
    // A lista relida zera (e fecha o diálogo) ANTES da recusa: o gerente digitava o PIN.
    cash[pending].value = [];
    await flushPromises();
    cash.cashFailure.value = { gesture, orderRef: "RED-1", message: "Outro dispositivo já devolveu.", resolution: "review_amount" };
    await flushPromises();
    expect(noticeIn(key, gesture)?.textContent).toContain("Pedido RED-1: Outro dispositivo já devolveu.");

    noticeIn(key, gesture)!.querySelector<HTMLButtonElement>("button[aria-label]")!.click();
    await flushPromises();
    cash[pending].value = devido("RED-2");
    await flushPromises();
    await tile(wrapper, key).trigger("click");
    await flushPromises();
    expect(dialog(key)?.textContent).toContain("RED-2");
    expect(noticeIn(key, gesture), "a recusa de um pedido apareceu no diálogo de outro").toBeNull();
  });

  it("a falha de um gesto não aparece no diálogo de outro", async () => {
    const wrapper = await openLobby();
    cash.cashFailure.value = { gesture: "open_drawer", message: FALHA };
    await tile(wrapper, "request_change").trigger("click");
    await flushPromises();
    expect(dialog("request_change")!.querySelector("[data-cash-failure]")).toBeNull();
  });
});

describe("antesala — caixa fechado, tudo é card", () => {
  beforeEach(() => {
    cash = makeCashSession();
    projection = makeProjection({ has_open_cash_session: false });
    servedClosing = null;
  });
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) wrapper.unmount();
    document.body.innerHTML = "";
  });

  it("'Abrir caixa' é card, não formulário; o formulário mora no diálogo", async () => {
    const wrapper = await openLobby();
    expect(tile(wrapper, "open_shift").exists()).toBe(true);
    expect(tile(wrapper, "open_shift").attributes("data-tone")).toBe("primary");
    // A busca da suíte do cabeçalho é campo, mas não é do formulário do caixa.
    expect(wrapper.find("input:not([data-suite-search-input])").exists()).toBe(false);
    expect(dialog("open_shift")).toBeNull();

    await tile(wrapper, "open_shift").trigger("click");
    await flushPromises();
    expect(dialog("open_shift")?.textContent).toContain("Abrir caixa e vender");
    expect(dialog("open_shift")?.querySelector('input[inputmode="decimal"]')).not.toBeNull();
  });

  it("sem turno, a gaveta e o 'Precisa de você' não existem", async () => {
    cash.pendingCashRefunds.value = [
      { order_ref: "o-9", amount_q: 2500, amount_display: "R$ 25,00", customer_name: "Bia", cancelled_at: "" },
    ];
    const wrapper = await openLobby();
    expect(tile(wrapper, "request_change").exists()).toBe(false);
    expect(wrapper.find("[data-needs-you]").exists()).toBe(false);
  });

  it("fechamento do dia e relatório também são cards", async () => {
    projection = makeProjection({
      has_open_cash_session: false,
      cash_runtime: { ...makeProjection().cash_runtime, can_audit_cash: true } as POSProjection["cash_runtime"],
    });
    servedClosing = {
      today: "2026-09-16", today_display: "16/09/2026", items: [], has_items: false,
      already_closed: false, existing_closing_display: "", total_available: 0,
      production_summary: {}, reconciliation_errors: [], pending_production: [],
      has_pending_production: false, upcoming_preorders: [], has_upcoming_preorders: false,
    };
    const wrapper = await openLobby();
    await flushPromises();
    expect(tile(wrapper, "day_closing").exists()).toBe(true);
    expect(tile(wrapper, "cash_report").exists()).toBe(true);
    expect(tile(wrapper, "close_shift").exists()).toBe(false);
  });
});
