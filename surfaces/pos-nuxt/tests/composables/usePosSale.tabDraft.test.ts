// A comanda não se perde quando a sessão cai (#3315). Medido na pilha viva: lançar,
// derrubar a sessão, entrar de novo, e o que foi lançado depois do último salvamento
// automático sumia (o `cart` é memória da página, e o login recarrega a página). Agora
// cada mudança ainda não salva fica no dispositivo e volta quando a comanda reabre.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick, ref } from "vue";
import { toast } from "vue-sonner";

import type { POSCartItem } from "~/types/pos";
import { readTabDraft, writeTabDraft, type TabDraft } from "~/utils/tabDraft";
import { makeSale, makeTabPayload } from "./_posSaleHarness";

const { operatorId } = vi.hoisted(() => ({ operatorId: { value: 7 as number | string } }));
mockNuxtImport("useNuxtData", () => () => ({ data: ref({ operator: { id: operatorId.value } }) }));

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

const GERGELIM: POSCartItem = { sku: "PAO", name: "Pão", qty: 1, unit_price_q: 500, line_id: "L1" } as POSCartItem;
const LANCHE: POSCartItem = { sku: "CAFE", name: "Café", qty: 2, unit_price_q: 300, line_id: "L2" } as POSCartItem;

type Harness = ReturnType<typeof makeSale>;
const instances: Harness[] = [];

function draftFor(items: POSCartItem[], overrides: Partial<TabDraft> = {}): TabDraft {
  return {
    tabRef: "1009",
    tabSessionKey: "sess-1",
    baseRevision: "rev-0", touched: ["L2"],
    operatorId: "7",
    savedAt: new Date().toISOString(),
    fields: {
      items, customerName: "", customerRef: "", customerPhone: "", customerTaxId: "", customerEmail: "",
      salesMode: "counter", fulfillmentConfirmed: true, fulfillmentType: "pickup",
      deliveryAddress: "", deliveryAddressStructured: {}, deliveryStreetNumber: "", deliveryNeighborhood: "",
      deliveryComplement: "", deliveryInstructions: "", deliveryDate: "", deliveryTimeSlot: "",
      deliveryFeeOverrideInput: "", deliveryFeeOverride: false, orderNotes: "",
    },
    ...overrides,
  };
}

/** O servidor da comanda: abrir devolve o que ele tem; salvar aceita. */
function serverWith(items: POSCartItem[], revision = "rev-1", revision_before = "rev-0") {
  return vi.fn(async (path: string) => {
    if (String(path).includes("/open/")) {
      return makeTabPayload({ tab_ref: "1009", tab_display: "1009", session_key: "sess-1", tab_session_key: "sess-1", items, revision, revision_before });
    }
    if (String(path).includes("/tabs/save/")) return { revision: "rev-2" };
    return {};
  });
}

function sale(actionCall: ReturnType<typeof vi.fn>) {
  const h = makeSale({ actionCall });
  instances.push(h);
  return h;
}

async function settle(ms = 0) {
  await nextTick();
  await vi.advanceTimersByTimeAsync(ms);
  await nextTick();
}

beforeEach(() => {
  vi.useFakeTimers();
  window.localStorage.clear();
  operatorId.value = 7;
  vi.mocked(toast.success).mockReset();
  vi.mocked(toast.warning).mockReset();
});

afterEach(() => {
  for (const h of instances.splice(0)) h.handles.dispose();
  window.localStorage.clear();
  vi.useRealTimers();
});

describe("usePosSale: o rascunho da comanda no dispositivo", () => {
  it("o que ainda não foi salvo fica no dispositivo; o salvar aceito apaga", async () => {
    const actionCall = serverWith([GERGELIM]);
    const { sale: s } = sale(actionCall);
    await s.openTab("1009", { drawerChecked: true });
    await settle(50);
    expect(readTabDraft("7")).toBeNull();

    s.cart.items = [...s.cart.items, { ...LANCHE }];
    await settle();
    const draft = readTabDraft("7");
    expect(draft?.tabSessionKey).toBe("sess-1");
    expect(draft).toMatchObject({ baseRevision: "rev-1", touched: ["L2"] });
    expect(draft?.fields.items.map((item) => item.sku)).toEqual(["PAO", "CAFE"]);

    await settle(1300); // o salvamento automático
    expect(actionCall.mock.calls.some((call) => String(call[0]).includes("/tabs/save/"))).toBe(true);
    expect(readTabDraft("7")).toBeNull();
  });

  // #5548: o servidor responde ao salvar com o preço de cada linha, e a etiqueta
  // (`list_price_q`) entra na linha. Medido na J10 ao vivo: a tela via nisso uma
  // mudança, gravava a comanda de novo 1,2 s depois e, até lá, deixava um rascunho
  // no dispositivo. A Gerente entrava, a segunda gravação corria (ou não) antes da
  // próxima página, e a Caixa, de volta, caía na comanda velha ou no quadro.
  it("o eco do preço que o servidor devolve ao salvar não é mudança: uma gravação, nenhum rascunho", async () => {
    const actionCall = vi.fn(async (path: string, options?: { body?: { items?: POSCartItem[] } }) => {
      if (String(path).includes("/open/")) {
        return makeTabPayload({ tab_ref: "1009", tab_display: "1009", session_key: "sess-1", tab_session_key: "sess-1", items: [GERGELIM], revision: "rev-1" });
      }
      if (String(path).includes("/tabs/save/")) {
        const label: Record<string, number> = { L1: 500, L2: 300 };
        const linePrices = Object.fromEntries((options?.body?.items ?? []).map((item) => [
          item.line_id, { charged_price_q: label[item.line_id], list_price_q: label[item.line_id], pricing_discount: null },
        ]));
        return { revision: "rev-2", line_prices: linePrices };
      }
      return {};
    });
    const { sale: s } = sale(actionCall);
    await s.openTab("1009", { drawerChecked: true });
    await settle(50);

    s.cart.items = [...s.cart.items, { ...LANCHE }];
    await settle(1300); // o salvamento automático, e o eco do preço na linha
    expect(s.cart.items.find((item) => item.line_id === "L2")?.list_price_q).toBe(300);
    expect(s.unsaved.value).toBe(false);
    expect(readTabDraft("7"), "o servidor tem a comanda: nada fica no dispositivo").toBeNull();

    await settle(5000);
    const saves = actionCall.mock.calls.filter((call) => String(call[0]).includes("/tabs/save/"));
    expect(saves.length, "o eco não pede outra gravação").toBe(1);
    expect(readTabDraft("7")).toBeNull();
  });

  // #5548, a segunda metade, medida na sonda da J10: enviada à cozinha, a comanda volta do
  // servidor e a chave de idempotência da tela se zera. Cada leitura do conteúdo inventava
  // uma chave nova, e o primeiro eco depois disso (a cozinha, a projection) virava rascunho
  // e outra gravação, que saía no meio do bloqueio e voltava 403 depois do desbloqueio.
  it("enviada à cozinha, a comanda que volta do servidor não é mudança: nada por gravar", async () => {
    const label: Record<string, number> = { L1: 500, L2: 300 };
    const actionCall = vi.fn(async (path: string, options?: { body?: { items?: POSCartItem[] } }) => {
      if (String(path).includes("/open/")) {
        return makeTabPayload({ tab_ref: "1009", tab_display: "1009", session_key: "sess-1", tab_session_key: "sess-1", items: [GERGELIM], revision: "rev-1" });
      }
      if (String(path).includes("/tabs/save/")) {
        const linePrices = Object.fromEntries((options?.body?.items ?? []).map((item) => [
          item.line_id, { charged_price_q: label[item.line_id], list_price_q: label[item.line_id], pricing_discount: null },
        ]));
        return { revision: "rev-2", line_prices: linePrices };
      }
      if (String(path).includes("/tabs/fire/")) {
        const items = [GERGELIM, LANCHE].map((item) => ({ ...item, list_price_q: label[item.line_id], fired: true, kitchen_status: "pending" }));
        return { tab: makeTabPayload({ tab_ref: "1009", tab_display: "1009", session_key: "sess-1", tab_session_key: "sess-1", items, revision: "rev-2" }) };
      }
      return {};
    });
    const { sale: s } = sale(actionCall);
    await s.openTab("1009", { drawerChecked: true });
    await settle(50);

    s.cart.items = [...s.cart.items, { ...LANCHE }];
    await settle();
    expect(await s.fireTab()).toBe(true);
    await settle(50);
    // O eco seguinte da cozinha: muda a linha, não a comanda.
    s.cart.items[0]!.kitchen_status = "ready";
    await settle(5000);

    const saves = actionCall.mock.calls.filter((call) => String(call[0]).includes("/tabs/save/"));
    expect(saves.length, "a comanda que voltou do servidor não pede outra gravação").toBe(1);
    expect(readTabDraft("7"), "nada fica no dispositivo").toBeNull();
  });

  it("a comanda reabre com o rascunho e o salva, quando o servidor não mudou", async () => {
    writeTabDraft(draftFor([GERGELIM, LANCHE]));
    const actionCall = serverWith([GERGELIM]);
    const { sale: s } = sale(actionCall);

    await s.openTab("1009", { drawerChecked: true });
    await settle();

    expect(s.cart.items.map((item) => item.sku)).toEqual(["PAO", "CAFE"]);
    expect(s.unsaved.value).toBe(true);
    expect(toast.success).toHaveBeenCalledWith("O que foi lançado antes de a sessão cair voltou para a comanda.");
    await settle(1300);
    const saves = actionCall.mock.calls.filter((call) => String(call[0]).includes("/tabs/save/"));
    expect(saves.length).toBeGreaterThan(0);
    const body = saves.at(-1)![1]!.body as { items: POSCartItem[] };
    expect(body.items.map((item) => item.sku)).toEqual(["PAO", "CAFE"]);
  });

  it("abrir a comanda muda a revisão; o rascunho volta mesmo assim (medido na pilha)", async () => {
    writeTabDraft(draftFor([GERGELIM, LANCHE]));
    const { sale: s } = sale(serverWith([GERGELIM], "v1:5:depois-de-abrir"));

    await s.openTab("1009", { drawerChecked: true });
    await settle();

    expect(s.cart.items.map((item) => item.sku)).toEqual(["PAO", "CAFE"]);
    expect(toast.warning).not.toHaveBeenCalled();
  });

  it("depois de entrar de novo, a venda reabre sozinha na comanda do rascunho", async () => {
    writeTabDraft(draftFor([GERGELIM, LANCHE]));
    const actionCall = serverWith([GERGELIM]);
    const { sale: s } = sale(actionCall);
    await settle(10);

    expect(actionCall.mock.calls.some((call) => String(call[0]).includes("/tabs/1009/open/"))).toBe(true);
    expect(s.cart.tabRef).toBe("1009");
    expect(s.cart.items.map((item) => item.sku)).toEqual(["PAO", "CAFE"]);
  });

  it("outra estação mexeu na comanda: não reaplica por cima, e diz", async () => {
    writeTabDraft(draftFor([GERGELIM, LANCHE]));
    const { sale: s } = sale(serverWith([GERGELIM, { ...GERGELIM, line_id: "L9" }], "rev-9", "rev-8"));

    await s.openTab("1009", { drawerChecked: true });
    await settle();

    expect(s.cart.items.map((item) => item.line_id)).toEqual(["L1", "L9"]);
    const [said, options] = vi.mocked(toast.warning).mock.calls[0]!;
    expect(said).toContain("Não foi gravado: 2 Café.");
    expect(readTabDraft("7"), "fica guardado até a pessoa dizer que viu").not.toBeNull();
    (options as { action: { onClick: () => void } }).action.onClick();
    expect(readTabDraft("7")).toBeNull();
  });

  it("outra estação fechou a comanda, e o número reabriu vazio: a tela diz o que não foi gravado", async () => {
    writeTabDraft(draftFor([GERGELIM, LANCHE], { tabSessionKey: "sess-0" }));
    const { sale: s } = sale(serverWith([], "rev-1", ""));

    await s.openTab("1009", { drawerChecked: true });
    await settle();

    expect(s.cart.items).toEqual([]);
    expect(vi.mocked(toast.warning).mock.calls[0]![0]).toContain("Não foi gravado: 2 Café.");
  });

  it("a gravação chegou e só a resposta se perdeu: nada a reaplicar", async () => {
    writeTabDraft(draftFor([GERGELIM, LANCHE]));
    const { sale: s } = sale(serverWith([GERGELIM, LANCHE], "rev-2", "rev-1"));

    await s.openTab("1009", { drawerChecked: true });
    await settle();

    expect(s.unsaved.value).toBe(false);
    expect(toast.warning).not.toHaveBeenCalled();
    expect(readTabDraft("7")).toBeNull();
  });

  it("quem entrou é outra pessoa: o rascunho espera por quem lançou", async () => {
    writeTabDraft(draftFor([GERGELIM, LANCHE], { operatorId: "3" }));
    const actionCall = serverWith([GERGELIM]);
    const { sale: s } = sale(actionCall);
    await settle(10);

    expect(actionCall.mock.calls.some((call) => String(call[0]).includes("/open/"))).toBe(false);
    await s.openTab("1009", { drawerChecked: true });
    await settle();
    expect(s.cart.items.map((item) => item.sku)).toEqual(["PAO"]);
    expect(readTabDraft("3")?.fields.items).toHaveLength(2);

    s.cart.items = [...s.cart.items, { ...LANCHE, line_id: "L3" }];
    await settle(1300);
    expect(s.unsaved.value).toBe(false);
    expect(readTabDraft("3")?.fields.items, "a gravação de uma não apaga o que a outra deixou").toHaveLength(2);
  });
});
