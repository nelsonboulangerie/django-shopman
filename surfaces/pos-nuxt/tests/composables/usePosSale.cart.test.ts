import { afterEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";

import { makeProjection, makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

function freeCartProjection() {
  return makeProjection({
    checkout: {
      intent_version: 1,
      capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
    } as ReturnType<typeof makeProjection>["checkout"],
  });
}

describe("usePosSale — mutações de carrinho", () => {
  it("addProduct agrega na linha ainda NÃO enviada e incrementa a quantidade", () => {
    const h = makeSale({ projection: freeCartProjection() });
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);
    h.sale.addProduct(pao);
    expect(h.sale.cart.items).toHaveLength(1);
    expect(h.sale.productQty("PAO")).toBe(2);
    expect(h.sale.itemCount.value).toBe(2);
    // A linha nasce com identidade própria — nada mais é chaveado por sku.
    expect(h.sale.cart.items[0]!.line_id).toMatch(/^L-.{8}$/);
    h.handles.dispose();
  });

  it("depois de ir à cozinha, mais um do mesmo item cria uma SEGUNDA linha", () => {
    // ⚠️ O defeito que este WP apaga: com uma linha por sku, "mais um chá"
    // virava qty 2 numa linha já disparada — o servidor deduplica por `line_id`
    // e a cozinha nunca via o segundo. A linha enviada não agrega mais nada.
    const h = makeSale({ projection: freeCartProjection() });
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);
    h.sale.cart.items[0]!.fired = true;

    h.sale.addProduct(pao);

    expect(h.sale.cart.items).toHaveLength(2);
    expect(h.sale.cart.items[1]!.qty).toBe(1);
    expect(h.sale.cart.items[1]!.fired).toBeUndefined();
    expect(h.sale.cart.items[1]!.line_id).not.toBe(h.sale.cart.items[0]!.line_id);
    // E o card do grid soma as duas: a pergunta dele é de produto, não de linha.
    expect(h.sale.productQty("PAO")).toBe(2);
    h.handles.dispose();
  });

  it("qty, desconto e observação acertam a linha certa com sku repetido", () => {
    const h = makeSale({ projection: freeCartProjection() });
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);
    h.sale.cart.items[0]!.fired = true;
    h.sale.addProduct(pao);
    const [primeira, segunda] = [h.sale.cart.items[0]!, h.sale.cart.items[1]!];

    h.sale.setQty(segunda.line_id, 3);
    h.sale.setLineDiscount(segunda.line_id, 10, "cortesia");
    h.sale.setLineNotes(segunda.line_id, "sem lactose");

    expect(segunda.qty).toBe(3);
    expect(segunda.discount).toEqual({ value: 10, reason: "cortesia", type: "percent" });
    expect(segunda.notes).toBe("sem lactose");
    // A primeira linha não viu nada disso — era exatamente o vazamento do sku.
    expect(primeira.qty).toBe(1);
    expect(primeira.discount).toBeUndefined();
    expect(primeira.notes).toBe("");
    // O contador do grid soma as duas linhas.
    expect(h.sale.productQty("PAO")).toBe(4);
    expect(h.sale.lineQty(segunda.line_id)).toBe(3);
    h.handles.dispose();
  });

  it("setQty(0) remove a linha; >0 ajusta", () => {
    const h = makeSale({ projection: freeCartProjection() });
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);
    const lineId = h.sale.cart.items[0]!.line_id;
    h.sale.setQty(lineId, 5);
    expect(h.sale.productQty("PAO")).toBe(5);
    h.sale.setQty(lineId, 0);
    expect(h.sale.cart.items).toHaveLength(0);
    h.handles.dispose();
  });

  it("setLineDiscount adiciona e remove o desconto da linha", () => {
    const h = makeSale({ projection: freeCartProjection() });
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);
    const lineId = h.sale.cart.items[0]!.line_id;
    h.sale.setLineDiscount(lineId, 10, "cortesia");
    // O formato viaja com o desconto: sem ele, R$ 2,00 subia como 2%.
    expect(h.sale.cart.items[0]!.discount).toEqual({ value: 10, reason: "cortesia", type: "percent" });
    h.sale.setLineDiscount(lineId, 0, "");
    expect(h.sale.cart.items[0]!.discount).toBeUndefined();
    h.handles.dispose();
  });

  it("setLineDiscount guarda o desconto em REAIS como reais", () => {
    const h = makeSale({ projection: freeCartProjection() });
    h.sale.addProduct(h.handles.posValue.value!.products[0]!);
    h.sale.setLineDiscount(h.sale.cart.items[0]!.line_id, 2.5, "qualidade", "fixed");
    expect(h.sale.cart.items[0]!.discount).toEqual({ value: 2.5, reason: "qualidade", type: "fixed" });
    h.handles.dispose();
  });

  it("clearCustomer solta TODOS os campos do cliente (não só o nome)", () => {
    const h = makeSale({ projection: freeCartProjection() });
    Object.assign(h.sale.cart, { customerRef: "C1", customerName: "Ana", customerPhone: "43999", customerEmail: "a@b.c", customerTaxId: "123" });
    h.sale.clearCustomer();
    expect(h.sale.cart.customerRef).toBe("");
    expect(h.sale.cart.customerName).toBe("");
    expect(h.sale.cart.customerPhone).toBe("");
    expect(h.sale.cart.customerEmail).toBe("");
    expect(h.sale.cart.customerTaxId).toBe("");
    h.handles.dispose();
  });
});

describe("usePosSale — o esgotado da grade não entra pelo atalho (P2-10)", () => {
  function soldOutProjection() {
    const projection = freeCartProjection();
    projection.products = projection.products.map((product) =>
      product.sku === "PAO" ? { ...product, sold_out: true, sold_out_reason: "" } : product,
    );
    return projection;
  }

  it("addProduct com o produto esgotado hoje não lança e diz por quê", () => {
    const h = makeSale({ projection: soldOutProjection() });
    // O "repetir último pedido" e o favorito chegam com o produto do catálogo.
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);
    h.sale.addProduct(pao);
    expect(h.sale.cart.items).toHaveLength(0);
    expect(toast.info).toHaveBeenCalledWith("Pão: Esgotado.", { id: "pos-blocked-PAO" });
    h.handles.dispose();
  });

  it("vale a grade que o operador vê, não o produto que chegou: o atalho com selo velho também não lança", () => {
    const h = makeSale({ projection: soldOutProjection() });
    const paoVelho = { ...h.handles.posValue.value!.products[0]!, sold_out: false };
    const cafe = h.handles.posValue.value!.products[1]!;
    h.sale.addProduct(paoVelho);
    h.sale.addProduct(cafe);
    expect(h.sale.cart.items.map((item) => item.sku)).toEqual(["CAFE"]);
    h.handles.dispose();
  });
});

describe("usePosSale — gate de comanda para usar o carrinho", () => {
  it("com comanda obrigatória, addProduct pede associação em vez de lançar", () => {
    const h = makeSale(); // projeção default → requires_open_tab_for_cart
    const pao = h.handles.posValue.value!.products[0]!;
    expect(h.sale.canUseCart.value).toBe(false);
    h.sale.addProduct(pao);
    expect(h.sale.cart.items).toHaveLength(0);
    expect(h.sale.tabDialogOpen.value).toBe(true);
    expect(h.sale.tabDialogReason.value).toBe("cart");
    h.handles.dispose();
  });
});

describe("usePosSale — a trava da gaveta morde ao INICIAR a venda", () => {
  const AGENT_DRAWER = {
    adapter: "agent", can_kick: true, open_on_cash_sale: true,
    agent_url: "http://127.0.0.1:47811", token: "token-do-balcao",
  };
  function drawerProjection() {
    return makeProjection({
      checkout: {
        intent_version: 1,
        capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
      } as ReturnType<typeof makeProjection>["checkout"],
      cash_drawer: AGENT_DRAWER as ReturnType<typeof makeProjection>["cash_drawer"],
    });
  }
  function stubDrawer(body: Record<string, unknown>) {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) })));
  }
  afterEach(() => vi.unstubAllGlobals());

  it("gaveta sabidamente aberta: NÃO abre a comanda, sobe a trava", async () => {
    stubDrawer({ known: true, open: true, raw: "0x12" });
    const actionCall = vi.fn().mockResolvedValue(makeTabPayload());
    const h = makeSale({ projection: drawerProjection(), actionCall });

    await h.sale.openTab("M1");

    expect(actionCall).not.toHaveBeenCalled();
    expect(h.sale.drawerLock.open.value).toBe(true);
    expect(h.sale.hasOpenTab.value).toBe(false);
    h.handles.dispose();
  });

  it("gaveta fechada: a comanda abre normalmente", async () => {
    stubDrawer({ known: true, open: false, raw: "0x16" });
    const actionCall = vi.fn().mockResolvedValue(makeTabPayload());
    const h = makeSale({ projection: drawerProjection(), actionCall });

    await h.sale.openTab("M1");
    await nextTick();

    expect(actionCall).toHaveBeenCalledTimes(1);
    expect(h.sale.hasOpenTab.value).toBe(true);
    h.handles.dispose();
  });

  it("estado desconhecido NUNCA trava", async () => {
    stubDrawer({ known: false, reason: "esta estacao nunca mediu a gaveta." });
    const actionCall = vi.fn().mockResolvedValue(makeTabPayload());
    const h = makeSale({ projection: drawerProjection(), actionCall });

    await h.sale.openTab("M1");
    await nextTick();

    expect(actionCall).toHaveBeenCalledTimes(1);
    expect(h.sale.drawerLock.open.value).toBe(false);
    h.handles.dispose();
  });

  it("venda já começada escolhendo comanda (preserveDraft) não vira refém", async () => {
    // A venda começa com a gaveta fechada (o primeiro item passa pela trava e entra);
    // a gaveta abre depois, e escolher a comanda não prende a venda que já existe.
    stubDrawer({ known: true, open: false, raw: "0x16" });
    const actionCall = vi.fn().mockResolvedValue(makeTabPayload());
    const h = makeSale({ projection: drawerProjection(), actionCall });
    h.sale.addProduct(h.handles.posValue.value!.products[0]!);
    await vi.waitFor(() => expect(h.sale.cart.items.length).toBe(1));
    stubDrawer({ known: true, open: true, raw: "0x12" });

    await h.sale.openTab("M1", { preserveDraft: true });

    expect(actionCall).toHaveBeenCalledTimes(1);
    expect(h.sale.drawerLock.open.value).toBe(false);
    h.handles.dispose();
  });

  it("fechar a gaveta abre a comanda que esperava — sozinho, sem clique nem PIN", async () => {
    // ⚠️ A saída normal da trava não é botão: a tela sonda o sensor e sai
    // quando a gaveta fecha. Era aqui que morava o "Já fechei", removido por
    // ser auto-declaração — a mentira que o sensor existe para desmentir.
    vi.useFakeTimers();
    try {
      stubDrawer({ known: true, open: true, raw: "0x12" });
      const actionCall = vi.fn().mockResolvedValue(makeTabPayload());
      const h = makeSale({ projection: drawerProjection(), actionCall });
      await h.sale.openTab("M1");
      expect(actionCall).not.toHaveBeenCalled();

      stubDrawer({ known: true, open: false, raw: "0x16" });
      await vi.advanceTimersByTimeAsync(400);
      await nextTick();

      expect(h.sale.hasOpenTab.value).toBe(true);
      expect(h.sale.drawerLock.open.value).toBe(false);
      h.handles.dispose();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("usePosSale — openTab / preserveDraft", () => {
  it("rascunho sem comanda → openTab pede associação (não abre direto)", async () => {
    const actionCall = vi.fn().mockResolvedValue(makeTabPayload());
    const h = makeSale({ projection: freeCartProjection(), actionCall });
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao); // rascunho sem comanda

    await h.sale.openTab("M1");

    expect(actionCall).not.toHaveBeenCalled(); // não abriu; abriu o diálogo
    expect(h.sale.tabDialogOpen.value).toBe(true);
    expect(h.sale.tabInput.value).toBe("M1");
    h.handles.dispose();
  });

  it("preserveDraft numa comanda já ocupada acusa erro (não sobrescreve)", async () => {
    const actionCall = vi.fn().mockResolvedValue(makeTabPayload({
      items: [{ line_id: "L-cafe-1", sku: "CAFE", name: "Café", price_q: 300, qty: 1, notes: "" }],
    }));
    const h = makeSale({ projection: freeCartProjection(), actionCall });
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);

    await h.sale.openTab("M1", { preserveDraft: true });

    // A comanda tinha pedido → recusa, mantém o rascunho intacto, sem sessão.
    expect(h.sale.cart.tabSessionKey).toBe("");
    expect(h.sale.cart.items[0]!.sku).toBe("PAO");
    h.handles.dispose();
  });

  it("openTab de comanda livre carrega o payload no carrinho", async () => {
    const actionCall = vi.fn().mockResolvedValue(makeTabPayload({
      session_key: "sess-9",
      tab_session_key: "sess-9",
      tab_ref: "M9",
      tab_display: "M9",
      customer_name: "Bruno",
      items: [{ line_id: "L-cafe-2", sku: "CAFE", name: "Café", price_q: 300, qty: 2, notes: "" }],
    }));
    const h = makeSale({ projection: freeCartProjection(), actionCall });

    await h.sale.openTab("M9");
    await nextTick();

    expect(h.sale.cart.tabSessionKey).toBe("sess-9");
    expect(h.sale.hasOpenTab.value).toBe(true);
    expect(h.sale.cart.customerName).toBe("Bruno");
    expect(h.sale.cart.items).toHaveLength(1);
    expect(h.sale.showTabs.value).toBe(false); // move p/ o workspace da venda
    h.handles.dispose();
  });
});

describe("usePosSale — intent (currentIntentState via saveTab)", () => {
  it("monta o intent com entrega e desconto manual, sem a assinatura do gerente", async () => {
    const actionCall = vi.fn().mockResolvedValue({});
    const h = makeSale({ projection: freeCartProjection(), actionCall });
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);
    Object.assign(h.sale.cart, {
      tabRef: "M1",
      tabSessionKey: "sess-1",
      fulfillmentType: "delivery",
      deliveryAddress: "Rua A",
      deliveryStreetNumber: "100",
      deliveryFeeOverride: true,
      deliveryFeeOverrideInput: "5,00",
      discountType: "fixed",
      discountValue: "2,50",
      discountReason: "cliente fiel",
      customerName: "Ana",
      customerPhone: "(43) 99999-0000",
    });

    await h.sale.saveTab();

    const saveCall = actionCall.mock.calls.find((c) => String(c[0]).includes("/tabs/save/"))!;
    const body = saveCall[1]!.body as Record<string, any>;
    expect(body.fulfillment_type).toBe("delivery");
    // A taxa é resolvida no servidor; o que sobe é a EXCEÇÃO declarada.
    expect(body.delivery_fee_q).toBeUndefined();
    expect(body.delivery_fee_override_q).toBe(500);
    expect(body.manual_discount).toEqual({ type: "fixed", value: 2.5, reason: "cliente fiel" });
    // O autosave nunca leva o PIN (P1-4, WP-E1): só o POST do fechamento leva.
    expect(body).not.toHaveProperty("manager_approval");
    expect(body.customer_name).toBe("Ana");
    expect(body.customer_phone).toBe("43999990000"); // só dígitos
    expect(typeof body.client_request_id).toBe("string");
    h.handles.dispose();
  });
});

describe("usePosSale — comandos de sessão (path + body + flags)", () => {
  let actionCall: ReturnType<typeof vi.fn>;

  function openTabSale() {
    actionCall = vi.fn().mockResolvedValue({ tab: null, source: null, source_closed: false });
    const h = makeSale({ projection: freeCartProjection(), actionCall });
    Object.assign(h.sale.cart, { tabRef: "M1", tabDisplay: "M1", tabSessionKey: "sess-1" });
    return h;
  }

  it("renameTab chama rename com session_key + new_tab_ref e liga renamingTab→false", async () => {
    const h = openTabSale();
    await h.sale.renameTab("M2");
    const call = actionCall.mock.calls.find((c) => String(c[0]).includes("/tabs/rename/"))!;
    expect(call[1]!.body).toMatchObject({ session_key: "sess-1", new_tab_ref: "M2" });
    expect(h.sale.renamingTab.value).toBe(false);
    h.handles.dispose();
  });

  it("submitMove(split) envia line_ids e reindexa a fonte", async () => {
    const h = openTabSale();
    await h.sale.submitMove({ mode: "split", lineIds: ["L1", "L2"], toTabRef: "M2", closeSource: true });
    const call = actionCall.mock.calls.find((c) => String(c[0]).includes("/tabs/move-lines/"))!;
    expect(call[1]!.body).toMatchObject({
      from_session_key: "sess-1",
      line_ids: ["L1", "L2"],
      to_tab_ref: "M2",
      close_source_when_empty: true,
    });
    expect(h.sale.moveDialogOpen.value).toBe(false);
    h.handles.dispose();
  });

  it("submitMove leva a mesa livre escolhida no Transferir (dono, M=1)", async () => {
    const h = openTabSale();
    await h.sale.submitMove({ mode: "split", lineIds: ["L1"], toTabRef: "M1-2", seatingSpotRef: "M5" });
    const call = actionCall.mock.calls.find((c) => String(c[0]).includes("/tabs/move-lines/"))!;
    expect(call[1]!.body).toMatchObject({ to_tab_ref: "M1-2", seating_spot_ref: "M5" });
    h.handles.dispose();
  });

  it("a origem que ficou vazia é liberada sozinha: a frase diz isso e o Desfazer reabre a comanda", async () => {
    const h = openTabSale();
    actionCall.mockResolvedValueOnce({ source_closed: true, source: null });
    await h.sale.submitMove({ mode: "transfer", lineIds: ["L1"], toSessionKey: "sess-2", closeSource: true });
    const call = actionCall.mock.calls.find((c) => String(c[0]).includes("/tabs/move-lines/"))!;
    expect(call[1]!.body).toMatchObject({ close_source_when_empty: true });
    const info = vi.mocked(toast.info).mock.calls.at(-1)!;
    expect(info[0]).toBe("Comanda M1 ficou vazia e foi liberada.");
    const undo = (info[1] as { action: { label: string; onClick: () => void } }).action;
    expect(undo.label).toBe("Desfazer");
    expect(h.sale.cart.tabSessionKey).toBe("");
    undo.onClick();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(actionCall.mock.calls.some((c) => String(c[0]).includes("/tabs/M1/open/"))).toBe(true);
    h.handles.dispose();
  });

  /** O fluxo inteiro: Transferir salva e RECARREGA a comanda antes de mover. */
  async function opensMoveWithDiscount(discount: string, response: Record<string, unknown>) {
    const h = openTabSale();
    const line = { line_id: "L1", sku: "PAO", name: "Pão", qty: 1, price_q: 1000 };
    const tab = { tab_ref: "M1", tab_display: "M1", tab_session_key: "sess-1", session_key: "sess-1", revision: 1, items: [line] };
    h.sale.cart.items = [line] as never;
    h.sale.cart.discountValue = discount;
    // A comanda gravada volta com o preço de antes do desconto da venda; o da promoção do servidor já vem nele.
    const reloaded = { ...tab, items: [{ ...line, price_q: discount === "10" ? 1000 : 900, charged_price_q: 900 }] };
    actionCall.mockImplementation(async (path: string) => (String(path).includes("/tabs/move-lines/") ? response : reloaded));
    await h.sale.openMoveDialog();
    expect(actionCall.mock.calls.some((c) => String(c[0]).includes("/tabs/M1/open/"))).toBe(true);
    return { h, tab };
  }

  it("abrir o Transferir recarrega a comanda e não tira o desconto lançado", async () => {
    const { h } = await opensMoveWithDiscount("10", {});
    expect(h.sale.moveDialogOpen.value).toBe(true);
    expect(h.sale.cart.discountValue).toBe("10");
    // E o preço fica o de antes do desconto: 10% de novo sobre R$ 9,00 gravaria R$ 9,10.
    expect(h.sale.cart.items[0]!.price_q).toBe(1000);
    h.handles.dispose();
  });

  it("renomear a comanda não tira o desconto lançado", async () => {
    const { h, tab } = await opensMoveWithDiscount("10", {});
    actionCall.mockResolvedValue({ tab: { ...tab, tab_ref: "MESA4", tab_display: "Mesa 4", items: [{ ...tab.items[0], charged_price_q: 900 }] } });
    await h.sale.renameTab("MESA4");
    expect(h.sale.cart.tabRef).toBe("MESA4");
    expect(h.sale.cart.discountValue).toBe("10");
    expect(h.sale.cart.items[0]!.price_q).toBe(1000);
    h.handles.dispose();
  });

  it("desconto zerado não é desconto: vale o preço do servidor, e a frase não fala dele", async () => {
    const { h } = await opensMoveWithDiscount("0,00", { source_closed: true, source: null });
    expect(h.sale.cart.items[0]!.price_q).toBe(900);
    await h.sale.submitMove({ mode: "transfer", lineIds: ["L1"], toSessionKey: "sess-2", closeSource: true });
    expect(vi.mocked(toast.info).mock.calls.at(-1)![0]).toBe("Comanda M1 ficou vazia e foi liberada.");
    h.handles.dispose();
  });

  it("a recusa do servidor chega com a saída que ele escreveu", async () => {
    const { h } = await opensMoveWithDiscount("", {});
    actionCall.mockRejectedValue({ status: 422, data: {
      detail: "As observações das duas comandas somam mais de 500 caracteres.",
      error: { code: "order_notes_too_long", message: "As observações das duas comandas somam mais de 500 caracteres.",
        recovery: "Encurte a observação de uma delas e junte de novo." },
    } });
    await h.sale.submitMove({ mode: "split", lineIds: ["L1"], toTabRef: "", closeSource: true });
    expect(vi.mocked(toast.error).mock.calls.at(-1)![0]).toBe(
      "As observações das duas comandas somam mais de 500 caracteres. Encurte a observação de uma delas e junte de novo.",
    );
    h.handles.dispose();
  });

  it("a comanda liberada tinha desconto na venda: a frase diz que ele não foi junto", async () => {
    const { h } = await opensMoveWithDiscount("10", { source_closed: true, source: null });
    await h.sale.submitMove({ mode: "transfer", lineIds: ["L1"], toSessionKey: "sess-2", closeSource: true });
    expect(vi.mocked(toast.info).mock.calls.at(-1)![0]).toBe(
      "Comanda M1 ficou vazia e foi liberada. O desconto dela não foi junto: se ainda vale, lance na outra comanda.",
    );
    h.handles.dispose();
  });

  it("item lançado durante a transferência: a comanda reabre com ele e com o desconto que tinha", async () => {
    const { h, tab } = await opensMoveWithDiscount("10", {});
    actionCall.mockImplementation(async (path: string) => {
      if (!String(path).includes("/tabs/move-lines/")) return { ...tab, items: [] };
      h.sale.cart.items.push({ line_id: "L2", sku: "CAFE", name: "Café", qty: 1, price_q: 500, notes: "" });
      return { source_closed: true, source: null };
    });
    await h.sale.submitMove({ mode: "transfer", lineIds: ["L1"], toSessionKey: "sess-2", closeSource: true });
    expect(h.sale.cart.items.map((item) => item.sku)).toEqual(["CAFE"]);
    expect(h.sale.cart.discountValue).toBe("10");
    h.handles.dispose();
  });

  it("cancelRecentSale só age quando há resultado e envia order_ref + reason + manager_approval", async () => {
    const h = openTabSale();
    // sem result → no-op
    await h.sale.cancelRecentSale("gerente", "4321");
    expect(actionCall.mock.calls.some((c) => String(c[0]).includes("/recent/cancel/"))).toBe(false);

    h.sale.result.value = { orderRef: "PED-7", nextUrl: "", payment: null, receipt: {} as never, fiscalExpected: false, changeQ: 0 };
    h.sale.cancelSaleReason.value = "cliente desistiu";
    h.sale.cancelSaleDialogOpen.value = true;
    await h.sale.cancelRecentSale("gerente", "4321");
    const call = actionCall.mock.calls.find((c) => String(c[0]).includes("/recent/cancel/"))!;
    expect(call[1]!.body).toEqual({
      order_ref: "PED-7",
      reason: "cliente desistiu",
      manager_approval: { username: "gerente", pin: "4321" },
      client_request_id: expect.stringMatching(/^pos:/),
    });
    // O banner fixo morreu: a confirmação é um toast padrão de sucesso.
    expect(vi.mocked(toast.success)).toHaveBeenCalledWith("Venda cancelada", expect.anything());
    expect(h.sale.result.value).toBeNull();
    expect(h.sale.cancelSaleDialogOpen.value).toBe(false);
    h.handles.dispose();
  });

  it("cancelRecentSale com PIN recusado mantém o diálogo aberto com o motivo", async () => {
    const rejectingCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/recent/cancel/")) {
        throw {
          data: {
            detail: "Aprovação gerencial inválida.",
            error: { code: "manager_approval_invalid", message: "Aprovação gerencial inválida.", recovery: "Revise o gerente e o PIN." },
          },
        };
      }
      return {};
    });
    const h = makeSale({ projection: freeCartProjection(), actionCall: rejectingCall });
    h.sale.result.value = { orderRef: "PED-8", nextUrl: "", payment: null, receipt: {} as never, fiscalExpected: false, changeQ: 0 };
    h.sale.cancelSaleDialogOpen.value = true;
    vi.mocked(toast.success).mockClear();

    await h.sale.cancelRecentSale("gerente", "0000");

    expect(h.sale.cancelSaleDialogOpen.value).toBe(true);
    expect(h.sale.cancelSaleError.value).toBe("Revise o gerente e o PIN.");
    expect(vi.mocked(toast.success)).not.toHaveBeenCalled();
    expect(h.sale.result.value?.orderRef).toBe("PED-8"); // venda continua de pé
    h.handles.dispose();
  });

  it("cancelRecentSale repetido depois de falha reusa o client_request_id da tentativa", async () => {
    // A resposta perdida no 4G e o toque de novo: a MESMA tentativa (mesmo
    // pedido, mesmo motivo) leva a MESMA chave, e o servidor devolve a resposta
    // da primeira vez em vez de cancelar de novo. Motivo diferente é outra tentativa.
    const calls: Array<Record<string, unknown>> = [];
    const flakyCall = vi.fn().mockImplementation(async (path: string, opts?: { body?: Record<string, unknown> }) => {
      if (String(path).includes("/recent/cancel/")) {
        calls.push(opts!.body!);
        if (calls.length < 3) throw { status: 0, data: null };
      }
      return {};
    });
    const h = makeSale({ projection: freeCartProjection(), actionCall: flakyCall });
    h.sale.result.value = { orderRef: "PED-10", nextUrl: "", payment: null, receipt: {} as never, fiscalExpected: false, changeQ: 0 };
    h.sale.cancelSaleDialogOpen.value = true;
    h.sale.cancelSaleReason.value = "erro de lançamento";

    await h.sale.cancelRecentSale("gerente", "4321");
    await h.sale.cancelRecentSale("gerente", "4321");
    h.sale.cancelSaleReason.value = "cliente desistiu";
    await h.sale.cancelRecentSale("gerente", "4321");

    expect(calls).toHaveLength(3);
    expect(calls[1]!.client_request_id).toBe(calls[0]!.client_request_id);
    expect(calls[2]!.client_request_id).not.toBe(calls[0]!.client_request_id);
    h.handles.dispose();
  });

  it("cancelRecentSale com erro de negócio também fica inline (diálogo aberto ≠ sucesso)", async () => {
    const rejectingCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/recent/cancel/")) {
        throw { data: { detail: "Pedido pronto não pode ser cancelado." } };
      }
      return {};
    });
    const h = makeSale({ projection: freeCartProjection(), actionCall: rejectingCall });
    h.sale.result.value = { orderRef: "PED-9", nextUrl: "", payment: null, receipt: {} as never, fiscalExpected: false, changeQ: 0 };
    h.sale.cancelSaleDialogOpen.value = true;
    vi.mocked(toast.success).mockClear();

    await h.sale.cancelRecentSale("gerente", "4321");

    expect(h.sale.cancelSaleDialogOpen.value).toBe(true); // não fecha fingindo sucesso
    expect(h.sale.cancelSaleError.value).toContain("não pode ser cancelado");
    expect(vi.mocked(toast.success)).not.toHaveBeenCalled();
    h.handles.dispose();
  });

  it("clearCurrentTab sem sessão apenas reseta; com sessão chama clear", async () => {
    const noTabCall = vi.fn().mockResolvedValue({});
    const noTab = makeSale({ projection: freeCartProjection(), actionCall: noTabCall });
    const pao = noTab.handles.posValue.value!.products[0]!;
    noTab.sale.cart.items.push({ ...pao, line_id: "L-pao-1", qty: 1, notes: "" });
    await noTab.sale.clearCurrentTab();
    expect(noTabCall).not.toHaveBeenCalled(); // sem sessão → só reset local
    expect(noTab.sale.cart.items).toHaveLength(0);
    noTab.handles.dispose();

    const h = openTabSale();
    await h.sale.clearCurrentTab();
    const call = actionCall.mock.calls.find((c) => String(c[0]).includes("/clear/"))!;
    expect(call[1]).toMatchObject({ method: "DELETE" });
    expect(h.sale.cart.tabSessionKey).toBe("");
    h.handles.dispose();
  });
});

describe("usePosSale — autorização do gerente presa ao que ele viu (#2558)", () => {
  it("o diálogo manda o desconto e a comanda; o carimbo fica na memória da aba, fora do carrinho", async () => {
    const actionCall = vi.fn().mockResolvedValue({ approved_by: "joyce", token: "carimbo-6" });
    const h = makeSale({ projection: freeCartProjection(), actionCall });
    h.sale.cart.tabRef = "M1";
    h.sale.review.value = {
      approval_reasons: ["discount_over_threshold"],
      line_discount_q: 100,
      order_discount_q: 500,
      house_account_limit: null,
    } as never;

    const ok = await h.sale.checkManagerApproval({ username: "joyce", pin: "4321" });

    expect(ok).toBe(true);
    const [path, opts] = actionCall.mock.calls.find((c) => String(c[0]).includes("manager-approval/check"))!;
    expect(String(path)).toContain("manager-approval/check");
    expect((opts as { body: Record<string, unknown> }).body.scope).toEqual({
      tab_ref: "M1", discount_q: 600, account_over_q: 0, over_plan: [],
    });
    // O carimbo vale para o retrato desta tela (WP-E1) e não entra no carrinho.
    expect(h.sale.managerApproved.value).toBe(true);
    expect(JSON.stringify(h.sale.cart)).not.toContain("4321");
    expect(JSON.stringify(h.sale.cart)).not.toContain("carimbo-6");
    h.handles.dispose();
  });
});

// A mesma pergunta para todo gesto que relê ou troca a comanda: o que é da venda continua nela?
describe("usePosSale: desconto, observação e cliente atravessam cada gesto da comanda", () => {
  type Sale = ReturnType<typeof makeSale>["sale"];
  const other = makeTabPayload({ tab_ref: "M2", tab_display: "M2", session_key: "sess-2", tab_session_key: "sess-2" });

  /** Um servidor pequeno: guarda o que se grava e devolve o preço de antes do desconto da venda (`build_open_tab`). */
  async function saleOnServer() {
    vi.mocked(toast.info).mockClear();
    let ref = "M1";
    let saved: Record<string, unknown> = {};
    let items = ["PAO", "CAFE"].map((sku, i) => ({ line_id: `L${i + 1}`, sku, name: sku, qty: 1, price_q: 1000, notes: "" }));
    const read = () => {
      const discount = saved.manual_discount as { type: string; value: number; reason: string } | undefined;
      return makeTabPayload({
        tab_ref: ref, tab_display: ref, customer_name: saved.customer_name || "", customer_ref: saved.customer_ref || "",
        order_notes: saved.order_notes || "", coupon_code: saved.coupon_code || "",
        discount_type: discount?.type || "percent", discount_value: String(discount?.value || ""), discount_reason: discount?.reason || "",
        items: items.map((item) => ({ ...item, charged_price_q: discount ? 900 : 1000 })),
      });
    };
    const actionCall = vi.fn(async (path: string, options?: { body?: Record<string, unknown> }) => {
      const url = String(path);
      if (url.includes("/tabs/save/")) { saved = options!.body!; return { revision: "r" }; }
      if (url.includes("/tabs/M2/open/")) return other;
      if (url.includes("/tabs/rename/")) { ref = "MESA4"; return { tab: read() }; }
      if (url.includes("/tabs/fire/")) return { tab: read() };
      if (url.includes("/tabs/move-lines/")) { items = items.slice(1); return { source_closed: false, source: read() }; }
      return url.includes("/open/") ? read() : {};
    });
    const h = makeSale({ projection: freeCartProjection(), actionCall });
    await h.sale.loadPreparedTab(read() as never);
    Object.assign(h.sale.cart, { customerName: "Ana", customerRef: "CUS-1", orderNotes: "alergia a castanha", discountValue: "10", discountReason: "cortesia" });
    await nextTick();
    return h;
  }

  it.each<[string, (sale: Sale) => Promise<unknown>]>([
    ["renomear", (sale) => sale.renameTab("MESA4")],
    ["enviar à cozinha", (sale) => sale.fireTab()],
    ["abrir o Transferir e desistir", (sale) => sale.openMoveDialog()],
    ["transferir ou juntar parte dos itens", async (sale) => {
      await sale.openMoveDialog();
      await sale.submitMove({ mode: "transfer", lineIds: ["L1"], toSessionKey: "sess-2", closeSource: false });
    }],
    ["ir ao quadro e reabrir a mesma", async (sale) => {
      sale.goToTabs();
      await sale.openTab("M1", { drawerChecked: true });
    }],
    ["salvar e reabrir a mesma", async (sale) => {
      await sale.saveTab();
      sale.goToTabs();
      await sale.openTab("M1", { drawerChecked: true });
    }],
  ])("%s: os três ficam, e o preço não desconta duas vezes", async (_name, gesture) => {
    const h = await saleOnServer();
    await gesture(h.sale);
    const { discountValue, orderNotes, customerName, customerRef, items } = h.sale.cart;
    expect({ discountValue, orderNotes, customerName, customerRef }).toEqual({
      discountValue: "10", orderNotes: "alergia a castanha", customerName: "Ana", customerRef: "CUS-1",
    });
    expect(items.length).toBeGreaterThan(0);
    expect(items.every((item) => item.price_q === 1000)).toBe(true);
    h.handles.dispose();
  });

  it("abrir outra e voltar: o desconto e o cupom voltam com a observação e o cliente", async () => {
    const h = await saleOnServer();
    h.sale.cart.couponCode = "NELSON5";
    await h.sale.openTab("M2", { drawerChecked: true });
    expect([h.sale.cart.tabRef, h.sale.cart.discountValue, h.sale.cart.couponCode, h.sale.cart.orderNotes]).toEqual(["M2", "", "", ""]);
    await h.sale.openTab("M1", { drawerChecked: true });
    const { discountType, discountValue, discountReason, couponCode, orderNotes, customerName, items } = h.sale.cart;
    expect({ discountType, discountValue, discountReason, couponCode, orderNotes, customerName }).toEqual({
      discountType: "percent", discountValue: "10", discountReason: "cortesia", couponCode: "NELSON5",
      orderNotes: "alergia a castanha", customerName: "Ana",
    });
    expect(items.every((item) => item.price_q === 1000)).toBe(true);
    // Voltou inteira: não há o que pedir ao operador.
    expect(toast.info).not.toHaveBeenCalled();
    h.handles.dispose();
  });

  it("o desconto em reais volta como se digita, e a comanda sem desconto limpa o campo", async () => {
    const h = await saleOnServer();
    await h.sale.loadPreparedTab(makeTabPayload({
      tab_ref: "M3", session_key: "sess-3", tab_session_key: "sess-3",
      discount_type: "fixed", discount_value: "5.5", discount_reason: "avaria", coupon_code: "",
    }) as never);
    expect([h.sale.cart.discountType, h.sale.cart.discountValue, h.sale.cart.discountReason]).toEqual(["fixed", "5,50", "avaria"]);
    await h.sale.loadPreparedTab(other as never);
    expect([h.sale.cart.discountType, h.sale.cart.discountValue, h.sale.cart.discountReason, h.sale.cart.couponCode])
      .toEqual(["percent", "", "", ""]);
    h.handles.dispose();
  });
});
