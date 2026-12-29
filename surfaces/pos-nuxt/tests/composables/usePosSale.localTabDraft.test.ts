// A comanda local sem conexão em montagem sobrevive ao recarregar (#3319).
//
// A venda VALIDADA sem conexão já vai para a fila do IndexedDB; a que ainda está
// sendo montada na comanda local (aberta só na tela, sem sessão no servidor)
// vivia só na memória da página. Um recarregar antes de validar perdia os itens.
// Agora o rascunho da comanda local fica no dispositivo e volta, ainda sem
// conexão, sem passar pela fila de vendas.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick, ref } from "vue";
import { toast } from "vue-sonner";

import { readTabDraft } from "~/utils/tabDraft";
import { usePosOfflineSales } from "~/composables/usePosOfflineSales";
import { makeProjection, makeSale } from "./_posSaleHarness";

const { operatorId } = vi.hoisted(() => ({ operatorId: { value: 7 as number | string } }));
mockNuxtImport("useNuxtData", () => () => ({ data: ref({ operator: { id: operatorId.value } }) }));

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

let online = true;
const instances: Array<ReturnType<typeof makeSale>> = [];

function freeCartProjection() {
  return makeProjection({
    offline_sale_enabled: true,
    checkout: {
      intent_version: 1,
      capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
    } as ReturnType<typeof makeProjection>["checkout"],
  });
}

function offlineSale() {
  const h = makeSale({ projection: freeCartProjection(), actionCall: vi.fn().mockRejectedValue({ status: 0 }) });
  instances.push(h);
  h.handles.tabsValue.value = [
    { ref: "15", display_ref: "15", session_key: "", state: "empty" } as never,
  ];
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
  online = false;
  operatorId.value = 7;
  vi.mocked(toast.warning).mockClear();
  Object.defineProperty(globalThis.navigator, "onLine", { configurable: true, get: () => online });
});

afterEach(() => {
  for (const h of instances.splice(0)) h.handles.dispose();
  window.localStorage.clear();
  vi.useRealTimers();
  online = true;
});

describe("usePosSale: a comanda local sem conexão no dispositivo", () => {
  it("recarregar devolve a venda em montagem, ainda sem conexão e sem passar pela fila", async () => {
    const first = offlineSale();
    await first.sale.openTab("15");
    expect(first.sale.cart.localTab).toBe(true);

    first.sale.addProduct(first.handles.posValue.value!.products[0]!);
    await settle(50);

    const draft = readTabDraft("7");
    expect(draft).not.toBeNull();
    expect(draft?.localTab).toBe(true);
    expect(draft?.tabRef).toBe("15");
    expect(draft?.fields.items.map((item) => item.sku)).toEqual(["PAO"]);
    expect(usePosOfflineSales().sales.value).toHaveLength(0);
    first.handles.dispose();

    // O recarregar da página: outra instância, o mesmo localStorage, a rede
    // ainda fora. Nada de servidor e nada na fila de vendas validadas.
    const reloaded = offlineSale();
    await settle(20);

    expect(reloaded.sale.cart.localTab).toBe(true);
    expect(reloaded.sale.cart.tabDisplay).toBe("15");
    expect(reloaded.sale.cart.items.map((item) => item.sku)).toEqual(["PAO"]);
    expect(reloaded.sale.inSaleView.value).toBe(true);
    expect(
      reloaded.handles.actionCall.mock.calls.filter((call) => String(call[0]).includes("/tabs/")),
    ).toHaveLength(0);
  });

  it("tocar em outra comanda não larga os itens: a tela pergunta em qual eles entram", async () => {
    const h = offlineSale();
    h.handles.tabsValue.value = ["15", "16"].map((ref) => ({ ref, display_ref: ref, session_key: "", state: "empty" }) as never);
    await h.sale.openTab("15", { drawerChecked: true });
    h.sale.addProduct(h.handles.posValue.value!.products[0]!);
    await h.sale.openTab("16", { drawerChecked: true });
    expect(h.sale.cart.items).toHaveLength(1);
    expect(h.sale.tabDialogOpen.value).toBe(true);
  });

  it("sem storage, a comanda local avisa que não está salva no dispositivo", async () => {
    const h = offlineSale();
    await h.sale.openTab("15");
    const realStorage = globalThis.localStorage;
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      value: {
        getItem: () => null,
        setItem: () => { throw new Error("storage cheio"); },
        removeItem: () => {},
      },
    });

    try {
      h.sale.addProduct(h.handles.posValue.value!.products[0]!);
      await settle(50);

      expect(vi.mocked(toast.warning)).toHaveBeenCalledWith(
        "A comanda sem conexão não está salva neste dispositivo. Confira o armazenamento "
          + "e não recarregue a página antes de validar: os itens podem se perder.",
        expect.objectContaining({ id: "pos-local-draft-storage", duration: Infinity }),
      );
    } finally {
      Object.defineProperty(globalThis, "localStorage", { configurable: true, value: realStorage });
    }
  });
});
