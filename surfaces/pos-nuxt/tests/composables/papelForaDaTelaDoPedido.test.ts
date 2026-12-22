import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed } from "vue";
import { toast } from "vue-sonner";

import type { Action, POSProjection } from "~/types/pos";
import { usePosCashSession } from "~/composables/usePosCashSession";
import { usePosOrderTickets } from "~/composables/usePosOrderTickets";
import { LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE } from "../../../operator-kit/app/utils/localDeviceAgent";

import { makeProjection } from "./_posSaleHarness";

// DEV-2026-1503 (#5644): fora da tela do pedido, caminhos que liam o papel entregue sem
// confirmação como sucesso (o agente responde `paper: unconfirmed` desde #5631): a Via
// Pedido (uma e o lote) e o comprovante de caixa (calado; a segunda via, verde). Aqui
// cada um monta o gesto da tela do pedido: atenção, "Confira se o papel saiu…" e
// Imprimir de novo, que manda de novo ao agente; e a falha diz o motivo com Imprimir de
// novo. As Últimas vendas são da DEV-2026-1505 (o aviso mora na linha do painel).

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
mockNuxtImport("useRuntimeConfig", () => () => ({ app: { baseURL: "/" }, public: { djangoBaseUrl: "" } }));
vi.mock("vue-sonner", async (importOriginal) => ({
  ...(await importOriginal<typeof import("vue-sonner")>()),
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn(), dismiss: vi.fn() },
}));

const GESTO = "sem confirmação de papel. Confira se o papel saiu; se não saiu, toque em Imprimir de novo.";
const AGENT = { can_print: true, agent_url: "http://127.0.0.1:47811", token: "token-do-balcao" };
const POS = makeProjection({ device_agent: AGENT } as Partial<POSProjection>);

/** O agente do balcão na loopback: entrega sem confirmar o papel, ou não atende. */
let agentPrints = 0;
function agent(answer: "confirmed" | "unconfirmed" | "down") {
  agentPrints = 0;
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (String(url).endsWith("/print")) agentPrints += 1;
    if (answer === "down" && (String(url).endsWith("/print") || init?.mode === "no-cors")) {
      return Promise.reject(new TypeError("Failed to fetch"));
    }
    const body = { ok: true, paper: answer === "confirmed" ? "confirmed" : "unconfirmed", paper_reason: "a impressora não informa o estado nesta estação" };
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
  }));
}

/** O servidor: compõe os bytes de toda via e aceita o relato do papel. */
function server(sales: Record<string, unknown>[] = []) {
  fetchMock.mockImplementation((url: string) => {
    if (String(url).includes("/recent-sales/")) return Promise.resolve({ sales });
    if (String(url).includes("/tickets/escpos/")) return Promise.resolve({ payload_b64: "QQ==", title: "vias", count: 3 });
    return Promise.resolve({ ok: true, payload_b64: "QQ==", title: "papel" });
  });
}

type Options = { id?: string; duration?: number; description?: string; action?: { label: string; onClick: () => void } };
function lastCall(fn: unknown): [string, Options] {
  const calls = vi.mocked(fn as (...args: unknown[]) => unknown).mock.calls;
  return calls[calls.length - 1] as [string, Options];
}

/** O gesto de verdade: tocar Imprimir de novo manda a via outra vez ao agente. */
async function reprintFrom(options: Options) {
  expect(options.action?.label).toBe("Imprimir de novo");
  const before = agentPrints;
  options.action!.onClick();
  await vi.waitFor(() => expect(agentPrints).toBe(before + 1));
}

/** Nenhum aviso verde de papel (o do movimento de caixa aceito é outro fato). */
function noPaperSuccess() {
  const said = vi.mocked(toast.success).mock.calls.map(([text]) => String(text));
  expect(said.filter((text) => /impress|bobina|via/i.test(text))).toEqual([]);
}

function expectCheck(text: string) {
  noPaperSuccess();
  const [said, options] = lastCall(toast.warning);
  expect(said).toBe(`${text}, ${GESTO}`);
  return options;
}

function expectFailed(text: string) {
  noPaperSuccess();
  const [said, options] = lastCall(toast.error);
  expect(said).toBe(`${text}: ${LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE}`);
  return options;
}

beforeEach(() => {
  fetchMock.mockReset();
  for (const fn of [toast.error, toast.success, toast.warning, toast.dismiss]) vi.mocked(fn).mockReset();
});
afterEach(() => vi.unstubAllGlobals());

describe("Via Pedido: uma e o lote falam como a tela do pedido", () => {
  const tickets = () => usePosOrderTickets(computed(() => POS));
  const PLAN = { date_from: "2026-12-21", date_to: "2026-12-27", refs: ["E-1", "E-2", "E-3"] };

  it("uma via sem confirmação: atenção com o gesto e Imprimir de novo", async () => {
    agent("unconfirmed");
    server();
    expect(await tickets().printOne("E-1")).toBe(true);
    await reprintFrom(expectCheck("Via Pedido de E-1 enviada à impressora"));
  });

  it("uma via que não saiu: o motivo e Imprimir de novo", async () => {
    agent("down");
    server();
    expect(await tickets().printOne("E-1")).toBe(false);
    await reprintFrom(expectFailed("A Via Pedido de E-1 não saiu na impressora"));
  });

  it("o lote sem confirmação: atenção com o gesto e Imprimir de novo", async () => {
    agent("unconfirmed");
    server();
    expect(await tickets().printBatch(PLAN)).toBe(true);
    await reprintFrom(expectCheck("3 vias enviadas à impressora"));
  });

  it("confirmado: impresso, no mesmo aviso da via; a próxima sem confirmação o troca", async () => {
    agent("confirmed");
    server();
    await tickets().printOne("E-1");
    await tickets().printBatch(PLAN);
    expect(vi.mocked(toast.success).mock.calls).toEqual([
      ["Via Pedido de E-1 impressa.", { id: expect.stringMatching(/^pos-paper-ticket-E-1#/) }],
      ["3 vias impressas.", { id: expect.stringMatching(/^pos-paper-ticket-batch#/) }],
    ]);
    agent("unconfirmed");
    await tickets().printOne("E-1");
    expect(toast.dismiss).toHaveBeenCalledWith(vi.mocked(toast.success).mock.calls[0]![1]!.id);
    expect(lastCall(toast.warning)[1].id).toMatch(/^pos-paper-ticket-E-1#/);
  });

  it("o lote que não saiu: o motivo e Imprimir de novo", async () => {
    agent("down");
    server();
    expect(await tickets().printBatch(PLAN)).toBe(false);
    await reprintFrom(expectFailed("As vias não saíram na impressora"));
  });
});

describe("Comprovante de caixa: o papel sem confirmação deixa de ser calado", () => {
  function cash() {
    const actionCall = vi.fn((path: string, opts?: { method?: string }) =>
      Promise.resolve(path.includes("/receipt/") && opts?.method === "GET" ? { payload_b64: "QQ==", title: "comprovante" } : { ok: true, entry_id: 77 }),
    );
    return usePosCashSession({
      pos: computed(() => POS),
      actions: computed(() => [] as Action[]),
      refresh: vi.fn().mockResolvedValue(undefined),
      action: { call: actionCall },
    });
  }

  it("a saída de caixa sem confirmação: atenção com o gesto, e Imprimir de novo sai como segunda via", async () => {
    agent("unconfirmed");
    await cash().registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    await vi.waitFor(() => expect(toast.warning).toHaveBeenCalled());
    await reprintFrom(expectCheck("Comprovante enviado à impressora"));
    await vi.waitFor(() => expect(lastCall(toast.warning)[0]).toBe(`Segunda via do comprovante enviada à impressora, ${GESTO}`));
  });

  it("a segunda via sem confirmação: atenção, nunca o verde de enviada", async () => {
    agent("unconfirmed");
    expect(await cash().reprintMovementReceipt(77)).toBe(true);
    await reprintFrom(expectCheck("Segunda via do comprovante enviada à impressora"));
  });

  it("confirmado: comprovante e segunda via impressos, no aviso do movimento", async () => {
    agent("confirmed");
    await cash().registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    await vi.waitFor(() => expect(toast.success).toHaveBeenCalledWith("Comprovante impresso.", { id: expect.stringMatching(/^pos-paper-cash-77#/) }));
    await cash().reprintMovementReceipt(77);
    expect(lastCall(toast.success)).toEqual(["Segunda via do comprovante impressa.", { id: expect.stringMatching(/^pos-paper-cash-77#/) }]);
    expect(toast.warning).not.toHaveBeenCalled();
  });

  it("balcão sem impressora (skipped): o que falta, sem Tentar de novo (repetir não resolve)", async () => {
    agent("confirmed");
    const pos = makeProjection({ device_agent: { ...AGENT, can_print: false, reason: "Impressora não configurada neste balcão. Chame o gerente." } } as Partial<POSProjection>);
    const session = usePosCashSession({ pos: computed(() => pos), actions: computed(() => [] as Action[]), refresh: vi.fn(), action: { call: vi.fn().mockResolvedValue({ payload_b64: "QQ==", title: "c" }) } });
    expect(await session.reprintMovementReceipt(77)).toBe(true);
    expect(lastCall(toast.warning)).toEqual(["O comprovante não saiu: Impressora não configurada neste balcão. Chame o gerente.", { id: expect.stringMatching(/^pos-paper-cash-77#/), description: "O movimento está registrado no livro-caixa." }]);
  });

  it("a segunda via que não saiu: o motivo e a saída de sempre", async () => {
    agent("down");
    expect(await cash().reprintMovementReceipt(77)).toBe(false);
    const [said, options] = lastCall(toast.error);
    expect(said).toBe(`O comprovante não saiu: ${LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE}`);
    expect(options.action?.label).toBe("Tentar de novo");
    noPaperSuccess();
  });
});
