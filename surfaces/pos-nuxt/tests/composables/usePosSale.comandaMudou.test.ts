// A comanda mudou em outro dispositivo (ensaio de 27/12/2026, dois terminais no mesmo
// caixa): Pagamento e Enviar à cozinha recusam até a pessoa atualizar. A tela mandava
// "Tente de novo", que nunca dava certo, e o botão que resolve ficava atrás do aviso da
// trava da gaveta, em "e mais 1 aviso".
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";

import { makeProjection, makeSale } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));

const REFUSAL = {
  status: 409,
  data: {
    detail: "Esta comanda mudou em outro dispositivo. Seus dados continuam na tela; confira a versão atual antes de salvar.",
    error: { code: "tab_revision_conflict" },
  },
};

function saleWithChangedTab() {
  const h = makeSale({ projection: makeProjection(), actionCall: vi.fn().mockRejectedValue(REFUSAL) });
  h.sale.cart.tabRef = "00001008";
  h.sale.cart.tabDisplay = "1008";
  h.sale.cart.tabSessionKey = "sess-1";
  h.sale.cart.expectedRevision = "v1:velha";
  h.sale.addProduct(h.handles.posValue.value!.products[0]!);
  return h;
}

describe("a comanda mudou em outro dispositivo", () => {
  beforeEach(() => { vi.mocked(toast.error).mockClear(); });

  it.each([
    ["Pagamento", (sale: ReturnType<typeof makeSale>["sale"]) => sale.prepareCheckout()],
    ["Enviar à cozinha", (sale: ReturnType<typeof makeSale>["sale"]) => sale.fireTab()],
  ])("%s aponta o botão que resolve, e não manda tentar de novo", async (_gesture, tap) => {
    const h = saleWithChangedTab();
    await tap(h.sale);
    await nextTick();
    expect(h.sale.tabConflict.value).toBe(true);
    const said = vi.mocked(toast.error).mock.calls.map(([message]) => String(message)).join(" | ");
    expect(said).toContain("toque em Descartar minhas alterações e atualizar");
    expect(said).not.toContain("Tente de novo");
    expect(h.sale.cart.items).toHaveLength(1);
    h.handles.dispose();
  });

  it("o aviso com o botão vem antes dos que não prendem a venda", () => {
    // Nenhum teste monta `pages/index.vue` inteira; o cabeçalho mostra só o primeiro da lista.
    const page = readFileSync(resolve(process.cwd(), "app/pages/index.vue"), "utf8");
    const at = (needle: string) => {
      const index = page.indexOf(needle);
      expect(index, needle).toBeGreaterThan(-1);
      return index;
    };
    expect(at('id: "close-guard"')).toBeLessThan(at('id: "tab-conflict"'));
    expect(at('id: "tab-conflict"')).toBeLessThan(at("list.push(drawerOff)"));
    expect(at('label: "Descartar minhas alterações e atualizar"')).toBeLessThan(at("list.push(drawerOff)"));
  });
});
