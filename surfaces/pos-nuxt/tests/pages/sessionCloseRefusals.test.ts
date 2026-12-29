import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { flushPromises, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, nextTick, ref } from "vue";

import OperatorManagerAuth from "../../../operator-kit/app/components/OperatorManagerAuth.vue";
import { answerConfirm } from "../../../operator-kit/app/composables/useConfirm";
import type { CashFailure } from "~/composables/usePosCashSession";
import ClosingPage from "~/pages/session/closing.vue";
import SessionPage from "~/pages/session/index.vue";
import type { DayClosingProjection } from "~/types/closing";
import type { POSOfflineReviewSaleProjection, POSProjection } from "~/types/pos";

import { makeProjection } from "../composables/_posSaleHarness";

// #2952 e #2953: a fila sem conexão barra o Fechar caixa dentro do diálogo (com
// o botão que envia), e a venda a conferir abre Quem autoriza no passo 1 do Fim
// do dia, reenviando a MESMA contagem.

function makeCashSession() {
  return {
    busy: ref(false),
    movementKinds: computed(() => []),
    managerChallenge: ref<{ code: string; message: string } | null>(null),
    cashFailure: ref<CashFailure | null>(null),
    cashFailures: ref<CashFailure[]>([]),
    dismissCashFailure: vi.fn(),
    receiptLedgerAlerts: ref([]),
    openCashShift: vi.fn().mockResolvedValue(true),
    closeCashShift: vi.fn().mockResolvedValue(false),
    closePendencies: ref([]),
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
    registerCashMovement: vi.fn().mockResolvedValue(true),
    canOpenDrawer: ref(true),
    drawerUnavailableReason: ref(""),
    drawerProbing: ref(false),
    openDrawerWithoutSale: vi.fn().mockResolvedValue(true),
    probeDrawer: vi.fn().mockResolvedValue({ ok: true, message: "" }),
    pendingChangeRequests: ref([]),
    pendingCashRefunds: ref([]),
    refundCash: vi.fn().mockResolvedValue(true),
    pendingCardMachineRefunds: ref([]),
    recordCardMachineRefund: vi.fn().mockResolvedValue(true),
    accountBalances: ref([]),
    settleAccount: vi.fn().mockResolvedValue(true),
    requestChange: vi.fn().mockResolvedValue(true),
    serveChangeRequest: vi.fn().mockResolvedValue(true),
    cancelChangeRequest: vi.fn().mockResolvedValue(true),
  };
}

let cash: ReturnType<typeof makeCashSession>;
let projection: POSProjection;
let servedClosing: DayClosingProjection | null;

mockNuxtImport("usePosCashSession", () => () => cash);
mockNuxtImport("usePosTerminal", () => async () => ({
  pos: computed(() => projection),
  shift: ref({ count: 0 }),
  actions: computed(() => []),
  station: ref({ ready: true }),
  pending: ref(false),
  refresh: vi.fn().mockResolvedValue(undefined),
}));
mockNuxtImport("useOperatorLock", () => () => ({ operator: ref({ name: "Ana" }), lock: vi.fn() }));
mockNuxtImport("usePosAction", () => () => ({ call: vi.fn() }));

registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: servedClosing }));

function openShiftProjection(): POSProjection {
  return makeProjection({
    has_open_cash_session: true,
    can_close_day: true,
    cash_runtime: {
      has_open_shift: true,
      shift_id: 1,
      terminal_ref: "T1",
      terminal_label: "Caixa 1",
      operator_username: "ana",
      opened_at: "2026-12-12T08:00:00-03:00",
      can_audit_cash: false,
    } as POSProjection["cash_runtime"],
  });
}

function closingProjection(overrides: Partial<DayClosingProjection> = {}): DayClosingProjection {
  return {
    today: "2026-12-12",
    today_display: "12/12",
    items: [{ sku: "BAG", name: "Baguete", classification: "keep" }],
    has_items: true,
    already_closed: false,
    existing_closing_display: "",
    reconciliation_errors: [],
    pending_production: [],
    has_pending_production: false,
    upcoming_preorders: [],
    has_upcoming_preorders: false,
    ...overrides,
  };
}

const REVIEW_SALE: POSOfflineReviewSaleProjection = {
  order_ref: "ORD-1",
  sku: "PAO",
  name: "Pão",
  qty_display: "1",
  catalog_price_display: "R$ 12,00",
  charged_price_display: "R$ 0,01",
  operator: "marina",
  captured_at_display: "14:32",
};

const mounted: VueWrapper[] = [];
async function openSession() {
  clearNuxtData("day-closing-entry");
  const wrapper = await mountSuspended(SessionPage, {
    global: { stubs: { PosFunctionRail: true, RailToggle: true } },
  });
  mounted.push(wrapper as unknown as VueWrapper);
  await flushPromises();
  await flushPromises();
  return wrapper;
}

async function openClosing() {
  clearNuxtData("day-closing");
  clearNuxtState((key) => key.startsWith("pos-closing:"));
  const wrapper = await mountSuspended(ClosingPage, { attachTo: document.body });
  mounted.push(wrapper as unknown as VueWrapper);
  await flushPromises();
  await flushPromises();
  return wrapper;
}

const dialog = (key: string) => document.body.querySelector<HTMLElement>(`[data-session-dialog="${key}"]`);

describe("a fila sem conexão dentro do Fechar caixa (#2952)", () => {
  beforeEach(() => {
    cash = makeCashSession();
    projection = openShiftProjection();
    servedClosing = null;
  });
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) wrapper.unmount();
    document.body.innerHTML = "";
  });

  it("o aviso oferece enviar a fila ou abrir a lista, sem toast", async () => {
    const page = await openSession();
    await page.find('[data-session-tile="close_shift"]').trigger("click");
    await flushPromises();
    const close = dialog("close_shift")!;
    const falha = (resolution: "send_offline_sales" | "review_offline_sales", message: string) => {
      cash.cashFailure.value = { gesture: "close_shift", message, resolution };
    };
    const button = (label: string) => [...(close.querySelectorAll<HTMLButtonElement>("button"))]
      .find((item) => item.textContent?.includes(label));

    falha("send_offline_sales", "1 venda feita sem conexão ainda não foi enviada. Envie antes de fechar o caixa.");
    await nextTick();
    await flushPromises();
    expect(close.querySelector('[data-cash-failure-gesture="close_shift"]')?.getAttribute("role")).toBe("alert");
    const send = button("Enviar as vendas");
    expect(send, "o aviso não oferece o envio da fila").toBeTruthy();
    send?.click();
    await flushPromises();
    expect(cash.offlineSales.flush).toHaveBeenCalledTimes(1);

    falha("review_offline_sales", "1 venda feita sem conexão ainda não foi enviada. Uma delas não entrou: abra a lista para ver por quê.");
    await nextTick();
    await flushPromises();
    const openList = button("Abrir vendas sem conexão");
    expect(openList, "o aviso não oferece abrir a lista").toBeTruthy();
    openList?.click();
    await flushPromises();
    expect(document.body.textContent).toContain("Vendas sem conexão");
  });
});

describe("o gerente no passo 1 do Fim do dia (#2953)", () => {
  beforeEach(() => {
    cash = makeCashSession();
    projection = openShiftProjection();
    servedClosing = closingProjection();
    cash.offlineReviewSales.value = [REVIEW_SALE];
  });
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) wrapper.unmount();
    document.body.innerHTML = "";
  });

  it("avisa antes, abre Quem autoriza com a contagem e as vendas, e reenvia a mesma contagem", async () => {
    const page = await openClosing();
    const warning = page.find("[data-closing-offline-review]");
    expect(warning.exists(), "o passo 1 não avisa que o gerente vai assinar").toBe(true);
    expect(warning.text()).toContain("O fechamento vai pedir a autorização de um gerente.");

    await page.find('[data-drawer-denom="10000"] input').setValue("1");
    await flushPromises();
    await page.find("[data-closing-cash-confirm]").trigger("click");
    await flushPromises();
    answerConfirm(true);
    await flushPromises();
    // O cartão e o Pix seguem junto, em branco (#5257).
    expect(cash.closeCashShift).toHaveBeenCalledWith({
      amount: "100,00",
      notes: "",
      managerApproval: null,
      noncash: { card: [""], pix: "" },
    });

    cash.managerChallenge.value = { code: "manager_approval_required", message: "Precisa do gerente." };
    await nextTick();
    await flushPromises();

    const auth = page.findAllComponents(OperatorManagerAuth)
      .find((component) => component.props("action") === "close_shift_review");
    expect(auth, "o Fim do dia não abriu Quem autoriza").toBeTruthy();
    expect(auth!.props("open")).toBe(true);
    const context = document.body.querySelector<HTMLElement>("[data-drawer-manager-auth]");
    expect(context?.textContent).toContain("Fechar o caixa com R$ 100,00 contados");
    expect(context?.textContent).toContain("Pão (PAO): cobrado R$ 0,01, catálogo R$ 12,00. marina, 14:32.");

    auth!.vm.$emit("authorize", "gerente", "1234");
    await flushPromises();
    expect(cash.closeCashShift).toHaveBeenLastCalledWith({
      amount: "100,00",
      notes: "",
      managerApproval: { username: "gerente", pin: "1234" },
      noncash: { card: [""], pix: "" },
    });

    cash.cashFailure.value = {
      gesture: "close_shift",
      message: "1 venda feita sem conexão ainda não foi enviada. Envie antes de fechar o caixa.",
      resolution: "send_offline_sales",
    };
    await nextTick();
    await flushPromises();
    const send = page.find('[data-cash-failure-gesture="close_shift"]').findAll("button")
      .find((button) => button.text().includes("Enviar as vendas"));
    expect(send, "o passo 1 não oferece o envio da fila").toBeTruthy();
    await send?.trigger("click");
    expect(cash.offlineSales.flush).toHaveBeenCalledTimes(1);
  });
});
