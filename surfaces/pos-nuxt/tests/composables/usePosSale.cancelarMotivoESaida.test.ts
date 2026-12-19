// Cancelar a venda na tela de resultado: a recusa do servidor traz o motivo
// (`message`) e a saída (`recovery`), e a tela mostrava só a saída. Na venda pronta
// de um canal cujo ciclo deixa o gestor cancelar, o operador lia "Cancele pelo
// gestor de pedidos." sem saber por quê. A tela diz os dois; a recusa do gerente
// segue com a saída sozinha (o diálogo do PIN continua aberto).
import { describe, expect, it, vi } from "vitest";

import { makeProjection, makeSale } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

function cancelarRecusado(error: { code: string; message: string; recovery?: string }) {
  const actionCall = vi.fn().mockImplementation(async (path: string) => {
    if (String(path).includes("/recent/cancel/")) throw { status: 422, data: { detail: error.message, error } };
    return {};
  });
  const h = makeSale({
    projection: makeProjection({
      checkout: {
        intent_version: 1,
        capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
      } as ReturnType<typeof makeProjection>["checkout"],
    }),
    actionCall,
  });
  h.sale.result.value = { orderRef: "PDV-261218-N10", nextUrl: "", payment: null, receipt: {} as never, fiscalExpected: false, changeQ: 0 };
  h.sale.cancelSaleDialogOpen.value = true;
  return h;
}

describe("usePosSale — a recusa de cancelar diz o motivo e a saída", () => {
  it("a venda pronta que só o gestor cancela: o porquê e onde cancelar", async () => {
    const h = cancelarRecusado({
      code: "pos_refused",
      message: "Pedido PDV-261218-N10 já está pronto.",
      recovery: "Cancele pelo gestor de pedidos.",
    });

    await h.sale.cancelRecentSale("gerente", "4321");

    expect(h.sale.cancelSaleDialogOpen.value).toBe(true);
    expect(h.sale.cancelSaleError.value).toBe("Pedido PDV-261218-N10 já está pronto. Cancele pelo gestor de pedidos.");
    h.handles.dispose();
  });

  it("a gaveta que não se sabe: o que não aconteceu e onde devolver", async () => {
    const h = cancelarRecusado({
      code: "pos_refund_terminal_ambiguous",
      message: "A venda PDV-261218-N10 não foi cancelada: o caixa dela foi desativado.",
      recovery: "Cancele pelo Gestor de pedidos e devolva na Sessão de caixa deste balcão, em Devolvi em dinheiro.",
    });

    await h.sale.cancelRecentSale("gerente", "4321");

    expect(h.sale.cancelSaleError.value).toBe(
      "A venda PDV-261218-N10 não foi cancelada: o caixa dela foi desativado. "
      + "Cancele pelo Gestor de pedidos e devolva na Sessão de caixa deste balcão, em Devolvi em dinheiro.",
    );
    h.handles.dispose();
  });

  it("o PIN recusado segue com a saída sozinha, no diálogo aberto", async () => {
    const h = cancelarRecusado({
      code: "manager_approval_invalid",
      message: "O PIN não confere com o gerente escolhido. Digite de novo.",
      recovery: "Confira o gerente e digite o PIN de novo.",
    });

    await h.sale.cancelRecentSale("gerente", "0000");

    expect(h.sale.cancelSaleDialogOpen.value).toBe(true);
    expect(h.sale.cancelSaleError.value).toBe("Confira o gerente e digite o PIN de novo.");
    h.handles.dispose();
  });
});
