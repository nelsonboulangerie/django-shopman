import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";

import { makeProjection, makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

// A rede cai depois do toque: o gesto pode ter valido no servidor. A tela dizia "Ela
// continua válida" de uma venda já cancelada, com o cliente esperando o dinheiro. Sem
// resposta ela diz o que pode ter acontecido; com recusa do servidor, diz a recusa.

const line = { line_id: "L1", sku: "PAO", name: "Pão", qty: 1, unit_price_q: 500, price_q: 500, fired: true };
const tab = makeTabPayload({ items: [line], revision: "r1" });

/** O que o PDV recebe quando a resposta não chega: nada (rede) ou o aviso do BFF. */
const LOST = {
  "a rede caiu": () => new TypeError("Failed to fetch"),
  "o servidor saiu do alcance": () => ({ status: 504, data: { detail: "O servidor demorou para responder.", error: { code: "upstream_timeout", message: "O servidor demorou para responder." } } }),
};
const REFUSED = () => ({ status: 422, data: { detail: "Recusado pela regra." } });

let h: ReturnType<typeof makeSale>;
let failure: () => unknown;
let calls: Array<{ path: string; body: Record<string, unknown> }>;

/** O `serverError` vira toast e se limpa: o que a Caixa leu é o toast. */
async function toastSaid(): Promise<string> {
  await nextTick();
  return String(vi.mocked(toast.error).mock.calls.at(-1)?.[0] ?? "");
}

beforeEach(async () => {
  vi.clearAllMocks();
  calls = [];
  const actionCall = vi.fn().mockImplementation(async (path: string, options: { body?: Record<string, unknown> } = {}) => {
    calls.push({ path: String(path), body: options.body || {} });
    if (/\/(recent\/cancel|move-lines|clear|unfire|rename)\//.test(String(path))) throw failure();
    return { revision: "r1" };
  });
  h = makeSale({ actionCall, projection: makeProjection() });
  await h.sale.loadPreparedTab(tab as never);
});
afterEach(() => h.handles.dispose());

const gestures = [
  {
    name: "cancelar a venda",
    run: async () => {
      h.sale.result.value = { orderRef: "PDV-1", nextUrl: "", payment: null, receipt: {} as never, fiscalExpected: false, changeQ: 0 };
      h.sale.cancelSaleDialogOpen.value = true;
      await h.sale.cancelRecentSale("gerente", "4321");
      return h.sale.cancelSaleError.value;
    },
    maybe: "A venda PDV-1 pode já estar cancelada",
    denies: "continua válida",
  },
  {
    name: "transferir itens",
    run: async () => {
      await h.sale.submitMove({ mode: "split", lineIds: ["L1"], seatingSpotRef: "mesa-2" });
      return toastSaid();
    },
    maybe: "Os itens podem já ter ido para a outra comanda",
    denies: "seguem na comanda de origem",
  },
  {
    name: "liberar a comanda",
    run: async () => {
      await h.sale.clearCurrentTab();
      return toastSaid();
    },
    maybe: "A comanda pode já estar livre",
    denies: "Ela segue aberta",
  },
  {
    name: "desfazer o envio à cozinha",
    run: async () => {
      await h.sale.unfireTab("L1");
      return toastSaid();
    },
    maybe: "A cozinha pode já ter recebido o cancelamento",
    denies: "A cozinha segue com o pedido",
  },
  {
    name: "renomear a comanda",
    run: async () => {
      await h.sale.renameTab("Mesa 4");
      return toastSaid();
    },
    maybe: "O nome da comanda pode já ter mudado",
    denies: "Ela segue com o nome anterior",
  },
];

describe.each(gestures)("usePosSale: $name sem resposta", ({ run, maybe, denies }) => {
  it.each(Object.entries(LOST))("%s: a tela não afirma que nada aconteceu", async (_name, error) => {
    failure = error;
    const says = await run();

    expect(says).toContain(maybe);
    expect(says).not.toContain(denies);
  });

  it("o servidor recusou: a tela diz a recusa, e que nada mudou", async () => {
    failure = REFUSED;
    const says = await run();

    expect(says).toContain("Recusado pela regra.");
    expect(says).toContain(denies);
    expect(says).not.toContain(maybe);
  });
});

it("autorizar de novo vai com a mesma chave: o servidor devolve a resposta da primeira vez", async () => {
  failure = LOST["a rede caiu"];
  await gestures[0]!.run();
  await h.sale.cancelRecentSale("gerente", "4321");

  const keys = calls.filter((call) => call.path.includes("/recent/cancel/")).map((call) => call.body.client_request_id);
  expect(keys).toHaveLength(2);
  expect(keys[1]).toBe(keys[0]);
});
