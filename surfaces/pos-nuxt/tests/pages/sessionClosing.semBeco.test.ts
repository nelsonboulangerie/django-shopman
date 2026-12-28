import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { flushPromises } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { computed, ref } from "vue";
import { toast } from "vue-sonner";

import ClosingPage from "~/pages/session/closing.vue";
import type { DayClosingProjection } from "~/types/closing";
import type { POSProjection } from "~/types/pos";

import { makeProjection } from "../composables/_posSaleHarness";

// O Fim do dia segue sozinho quando o caixa fecha fora dele, e o dia que o servidor gravou sem a resposta chegar
// aparece como fechado, sem a frase de que a contagem se perdeu.

const { call, confirm } = vi.hoisted(() => ({ call: vi.fn(), confirm: vi.fn(async () => true) }));
vi.mock("vue-sonner", async (importOriginal) => ({
  ...(await importOriginal<typeof import("vue-sonner")>()),
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() },
}));
const terminal = ref<POSProjection>();
mockNuxtImport("usePosTerminal", () => async () => ({
  pos: computed(() => terminal.value),
  shift: ref({ count: 0 }),
  actions: computed(() => []),
  station: ref({ ready: true }),
  pending: ref(false),
  refresh: vi.fn().mockResolvedValue(undefined),
}));
mockNuxtImport("usePosAction", () => () => ({ call }));
mockNuxtImport("useConfirm", () => () => confirm);

let served: DayClosingProjection;
registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: served }));

function till(open: boolean): POSProjection {
  return makeProjection({
    has_open_cash_session: open,
    can_close_day: true,
    cash_runtime: {
      has_open_shift: open, shift_id: open ? 1 : null, terminal_ref: "T1", terminal_label: "Caixa 1", can_audit_cash: false,
    } as unknown as POSProjection["cash_runtime"],
  });
}

function day(overrides: Partial<DayClosingProjection> = {}): DayClosingProjection {
  return {
    today: "2026-12-28", today_display: "28/12", items: [{ sku: "BAG", name: "Baguete", classification: "keep" }], has_items: true,
    already_closed: false, existing_closing_display: "", reconciliation_errors: [], pending_production: [], has_pending_production: false,
    upcoming_preorders: [], has_upcoming_preorders: false, ...overrides,
  };
}

async function open() {
  clearNuxtData("day-closing");
  return mountSuspended(ClosingPage, { attachTo: document.body });
}

beforeEach(() => {
  vi.clearAllMocks();
  clearNuxtState((key) => key.startsWith("pos-closing:"));
  served = day();
});

describe("Fim do dia quando o caixa fecha por outro caminho", () => {
  it("saiu, fechou o caixa na Sessão de caixa e voltou: a contagem está na tela", async () => {
    terminal.value = till(true);
    const before = await open();
    expect(before.find("[data-closing-cash-confirm]").exists(), "começa no passo do caixa").toBe(true);
    before.unmount();

    terminal.value = till(false);
    const page = await open();
    expect(page.find("[data-closing-count]").exists(), "o corredor ficou sem nenhum passo").toBe(true);
    expect(page.findAll("input[data-count-input]")).toHaveLength(1);
    page.unmount();
  });

  it("fechou em outro dispositivo com o passo aberto: a tela segue para a contagem", async () => {
    terminal.value = till(true);
    const page = await open();
    terminal.value = till(false);
    await flushPromises();
    expect(page.find("[data-closing-count]").exists(), "o corredor ficou sem nenhum passo").toBe(true);
    page.unmount();
  });
});

describe("Fim do dia gravado sem a resposta chegar", () => {
  async function seal(answer: () => never) {
    terminal.value = till(false);
    call.mockImplementationOnce(async () => answer());
    const page = await open();
    await page.find("input[data-count-input]").setValue("2");
    await page.find("[data-closing-review]").trigger("click");
    await page.find("[data-closing-seal]").trigger("click");
    await vi.waitFor(() => expect(vi.mocked(toast.error).mock.calls.length + vi.mocked(toast.success).mock.calls.length).toBe(1));
    page.unmount();
  }

  it("o dia está fechado na releitura: a tela não diz que a contagem se perdeu", async () => {
    await seal(() => {
      served = day({ already_closed: true });
      throw new Error("The operation was aborted due to timeout");
    });
    expect(toast.error).not.toHaveBeenCalled();
    expect(String(vi.mocked(toast.success).mock.calls[0]?.[0])).toContain("O dia está fechado");
  });

  it("o dia segue aberto: a falha continua dita, com os números na tela", async () => {
    await seal(() => { throw new Error("Failed to fetch"); });
    expect(String(vi.mocked(toast.error).mock.calls[0]?.[0])).toContain("Os números seguem na tela");
  });
});
