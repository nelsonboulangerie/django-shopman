import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed } from "vue";
import { toast } from "vue-sonner";

import { LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE } from "../../../operator-kit/app/utils/localDeviceAgent";
import { useCounterAgent } from "~/composables/useCounterAgent";
import { makeProjection, makeSale } from "./_posSaleHarness";

// DEV-2026-1488: a nota pedida em papel no fechamento chega à impressão UMA vez,
// em qualquer fechamento. Antes só a tela de resultado no estado `queued` puxava
// a DANFE: a nota que já voltava autorizada e o Pix confirmado com a tela fechada
// ficavam sem papel e sem aviso.

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

beforeEach(() => {
  const values = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  });
  fetchMock.mockReset();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const PIX = { method: "pix", status: "pending", amount_q: 1000, amount_display: "R$ 10,00", qr_code_base64: "abc", copy_paste: "000201", expires_at: "" };

type Scenario = {
  name: string;
  channels: string[];
  tender: "cash" | "card" | "pix";
  fiscal: string;
  /** O que acontece depois do fechamento. */
  after?: "pix_paid_on_screen" | "pix_paid_off_screen";
  due: string[];
};

const MATRIX: Scenario[] = [
  { name: "dinheiro, nota em papel, NFC-e na fila", channels: ["print"], tender: "cash", fiscal: "queued", due: ["PED-1"] },
  { name: "cartão, papel e e-mail, NFC-e já autorizada no fechamento", channels: ["print", "email"], tender: "card", fiscal: "authorized", due: ["PED-1"] },
  { name: "Pix confirmado com a tela aberta", channels: ["print"], tender: "pix", fiscal: "awaiting_payment", after: "pix_paid_on_screen", due: ["PED-1"] },
  { name: "Pix confirmado com a tela já fechada (Nova venda)", channels: ["print"], tender: "pix", fiscal: "awaiting_payment", after: "pix_paid_off_screen", due: ["PED-1"] },
  { name: "Pix ainda aberto: nada a imprimir ainda", channels: ["print"], tender: "pix", fiscal: "awaiting_payment", due: [] },
  { name: "só e-mail: papel nenhum", channels: ["email"], tender: "cash", fiscal: "queued", due: [] },
  { name: "NFC-e recusada: a tela diz a recusa, papel nenhum", channels: ["print"], tender: "cash", fiscal: "failed", due: [] },
  { name: "venda sem nota esperada", channels: ["print"], tender: "cash", fiscal: "not_expected", due: [] },
  { name: "encomenda: a nota sai na retirada", channels: ["print"], tender: "cash", fiscal: "awaiting_pickup", due: [] },
];

describe("usePosSale: o papel da nota devido, um caminho só para todo fechamento", () => {
  it.each(MATRIX)("$name", async ({ channels, tender, fiscal, after, due }) => {
    vi.useFakeTimers();
    fetchMock.mockResolvedValue({ is_paid: true });
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
      if (String(path).includes("/sale/close/")) {
        return { ok: true, order_ref: "PED-1", fiscal_expected: fiscal !== "not_expected", fiscal_state: fiscal, payment: tender === "pix" ? PIX : null };
      }
      return {};
    });
    const projection = makeProjection({
      checkout: {
        intent_version: 1,
        capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
      } as ReturnType<typeof makeProjection>["checkout"],
    });
    const h = makeSale({ projection, actionCall });
    h.sale.addProduct(h.handles.posValue.value!.products[0]!);
    h.sale.cart.receiptChannels = channels;
    await h.sale.submitSale();
    h.sale.addTender(tender);
    if (tender === "cash") h.sale.tenderAdd(1000);
    await h.sale.submitSale();
    expect(h.sale.result.value?.orderRef).toBe("PED-1");

    if (after === "pix_paid_off_screen") h.sale.dismissResult();
    if (after) await vi.advanceTimersByTimeAsync(2600);
    // A promoção a `authorized` (a própria espera da DANFE) não pede o papel de novo.
    if (due.length) h.sale.markFiscalState("PED-1", "authorized");

    expect(h.sale.invoicePapersDue?.value ?? []).toEqual(due);
    h.handles.dispose();
  });
});

// DEV-2026-1496: as linhas da GAVETA na mesma matriz. O fechamento que põe dinheiro
// na gaveta a abre (uma vez, com a abertura no livro); cartão e Pix não abrem; e a
// falha do agente na abertura aparece na tela, nunca calada.
// DEV-2026-1498: o Balcão com o programa da impressora desligado fala como Balcão
// (#5637), e o pagamento misto abre uma vez e registra uma abertura.
type DrawerScenario = {
  name: string;
  tender: "cash" | "card" | "pix" | "cash_and_card";
  /**
   * Como o agente responde: de pé, recusando o pulso, fora do ar num dispositivo onde
   * ele nunca respondeu (o tablet), ou fora do ar no Balcão (respondeu ao começar a
   * venda e caiu antes do fechamento; ou respondeu antes de o computador reiniciar).
   */
  agent: "up" | "kick_refused" | "down" | "down_at_counter" | "down_after_restart";
  kicks: number;
  /** O que a tela mostra: nada, o aviso de que a gaveta não abriu (pulso recusado ou programa desligado), ou o cartão com o gesto. */
  screen: "nothing" | "drawer_failed_notice" | "agent_not_running_notice" | "open_drawer_card";
};

const DRAWER_MATRIX: DrawerScenario[] = [
  { name: "dinheiro com o agente de pé: a gaveta abre uma vez e a abertura entra no livro", tender: "cash", agent: "up", kicks: 1, screen: "nothing" },
  { name: "cartão: a gaveta não abre", tender: "card", agent: "up", kicks: 0, screen: "nothing" },
  { name: "Pix: a gaveta não abre", tender: "pix", agent: "up", kicks: 0, screen: "nothing" },
  { name: "dinheiro com o pulso recusado: a tela diz que a gaveta não abriu e por quê", tender: "cash", agent: "kick_refused", kicks: 1, screen: "drawer_failed_notice" },
  { name: "dinheiro no tablet (o agente nunca respondeu aqui): o cartão Abrir gaveta fica na tela", tender: "cash", agent: "down", kicks: 0, screen: "open_drawer_card" },
  { name: "dinheiro no Balcão com o programa caído no meio da venda: a frase do programa desligado, nunca o cartão do tablet", tender: "cash", agent: "down_at_counter", kicks: 1, screen: "agent_not_running_notice" },
  { name: "dinheiro no Balcão reiniciado com o programa desligado: a frase do programa desligado, nunca o cartão do tablet", tender: "cash", agent: "down_after_restart", kicks: 1, screen: "agent_not_running_notice" },
  { name: "dinheiro e cartão no mesmo fechamento: a gaveta abre uma vez e a abertura entra no livro uma vez", tender: "cash_and_card", agent: "up", kicks: 1, screen: "nothing" },
];

const AGENT_DRAWER = {
  adapter: "agent", can_kick: true, open_on_cash_sale: true,
  agent_url: "http://127.0.0.1:47811", token: "token-do-balcao",
};

function stubAgent(agent: DrawerScenario["agent"], answering: { now: boolean }) {
  const agentFetch = vi.fn((url: string) => {
    if (!answering.now) return Promise.reject(new TypeError("Failed to fetch"));
    const path = new URL(url).pathname;
    if (path === "/kick" && agent === "kick_refused") {
      return Promise.resolve({ ok: false, status: 502, json: () => Promise.resolve({ ok: false, error: "Impressora sem papel. Troque a bobina e imprima de novo." }) });
    }
    const body = path === "/drawer" ? { known: true, open: false, raw: "0x16" } : { ok: true, queue: "TM-T20" };
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
  });
  vi.stubGlobal("fetch", agentFetch);
  return agentFetch;
}

describe("usePosSale: a gaveta no fechamento, na mesma matriz", () => {
  it.each(DRAWER_MATRIX)("$name", async ({ tender, agent, kicks, screen }) => {
    vi.useFakeTimers();
    vi.mocked(toast.error).mockReset();
    fetchMock.mockResolvedValue({ is_paid: false });
    // O agente atende no começo da venda só no Balcão de pé ou caindo no meio dela.
    const answering = { now: !["down", "down_after_restart"].includes(agent) };
    const agentFetch = stubAgent(agent, answering);
    if (agent === "down_after_restart") {
      // Antes de reiniciar, o agente respondeu neste computador (a sonda de saúde de sempre).
      const before = makeProjection({ cash_drawer: AGENT_DRAWER as ReturnType<typeof makeProjection>["cash_drawer"] });
      answering.now = true;
      expect((await useCounterAgent(computed(() => before)).probe()).ok).toBe(true);
      answering.now = false;
    }
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
      if (String(path).includes("/sale/close/")) {
        return { ok: true, order_ref: "PED-1", fiscal_expected: false, fiscal_state: "not_expected", payment: tender === "pix" ? PIX : null };
      }
      return { ok: true };
    });
    const projection = makeProjection({
      checkout: {
        intent_version: 1,
        capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
      } as ReturnType<typeof makeProjection>["checkout"],
      cash_drawer: AGENT_DRAWER as ReturnType<typeof makeProjection>["cash_drawer"],
    });
    const h = makeSale({ projection, actionCall });
    h.sale.addProduct(h.handles.posValue.value!.products[0]!);
    // A trava da gaveta lê o estado antes de a primeira linha entrar.
    await vi.advanceTimersByTimeAsync(0);
    await h.sale.submitSale();
    if (tender === "cash_and_card") {
      h.sale.setSplitCount(2);
      h.sale.addTender("cash");
      h.sale.addTender("card");
    } else {
      h.sale.addTender(tender);
      if (tender === "cash") h.sale.tenderAdd(1000);
    }
    if (agent === "down_at_counter") answering.now = false;
    await h.sale.submitSale();
    expect(h.sale.result.value?.orderRef).toBe("PED-1");
    await vi.advanceTimersByTimeAsync(10);

    const kicked = agentFetch.mock.calls.filter(([url]) => new URL(String(url)).pathname === "/kick");
    expect(kicked).toHaveLength(kicks);
    const registered = actionCall.mock.calls.filter(([path]) => String(path).includes("/cash/drawer-open/"));
    expect(registered.map(([, init]) => (init as { body: Record<string, unknown> }).body)).toEqual(
      // Só a gaveta que abriu entra no livro: o pulso recusado não registra abertura.
      agent === "up" && kicks ? [{ purpose: "sale", order_ref: "PED-1", via: "local" }] : [],
    );

    const failedNotice = vi.mocked(toast.error).mock.calls.map(([text]) => String(text)).filter((text) => text.startsWith("A gaveta não abriu"));
    const card = h.sale.drawerOpening.pendingCash.value.map((item) => item.orderRef);
    expect({
      notice: failedNotice,
      card,
    }).toEqual({
      notice:
        screen === "drawer_failed_notice" ? ["A gaveta não abriu: Impressora sem papel. Troque a bobina e imprima de novo."]
        : screen === "agent_not_running_notice" ? [`A gaveta não abriu: ${LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE}`]
        : [],
      card: screen === "open_drawer_card" ? ["PED-1"] : [],
    });
    h.handles.dispose();
  });
});
