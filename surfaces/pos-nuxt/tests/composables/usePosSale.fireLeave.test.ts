import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";

import { makeSale, makeTabPayload } from "./_posSaleHarness";

const { lookup } = vi.hoisted(() => ({ lookup: vi.fn() })); // a leitura do cadastro do cliente
mockNuxtImport("$fetch", () => lookup);
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

// "Enviar à cozinha" e sair (DEV-2026-1396, achado na J4 ao vivo da Cozinha): a Caixa
// manda a comanda à cozinha e volta ao quadro para atender o próximo. A resposta do
// envio chega depois; ela atualiza a comanda que ainda está na tela e nunca tira a
// pessoa de onde ela foi: nem do quadro de volta para a venda, nem da comanda que
// ela abriu no caminho para a que ela já tinha mandado.

const line = { line_id: "L1", sku: "CAP", name: "Cappuccino", qty: 1, unit_price_q: 1200, price_q: 1200, fired: false };
// Nome e referência diferentes: o aviso chama pelo nome, o botão abre pela referência.
const tabA = makeTabPayload({ tab_ref: "1015", tab_display: "Mesa Varanda", session_key: "sess-a", tab_session_key: "sess-a", revision: "r1", items: [line] });
const tabAFired = { ...tabA, revision: "r2", items: [{ ...line, fired: true }] };
const tabB = makeTabPayload({ tab_ref: "1016", tab_display: "1016", session_key: "sess-b", tab_session_key: "sess-b", revision: "b1", items: [] });

let instances: Array<ReturnType<typeof makeSale>> = [];
afterEach(() => {
  instances.forEach((h) => h.handles.dispose());
  instances = [];
  lookup.mockReset();
});

/** A venda na comanda A, com o envio à cozinha preso até o teste soltar. */
async function saleWithFireInFlight() {
  let release!: (value: unknown) => void;
  const fireAnswer = new Promise((resolve) => { release = resolve; });
  const actionCall = vi.fn().mockImplementation(async (path: string) => {
    if (String(path).includes("/tabs/fire/")) return fireAnswer;
    return { revision: "r1" };
  });
  const h = makeSale({ actionCall });
  instances.push(h);
  await h.sale.loadPreparedTab(tabA as never);
  expect(h.sale.inSaleView.value).toBe(true);
  const firing = h.sale.fireTab();
  await vi.waitFor(() => expect(actionCall.mock.calls.some((call) => String(call[0]).includes("/tabs/fire/"))).toBe(true));
  return { h, firing, answer: (extra = {}) => release({ tab: { ...tabAFired, ...extra } }) };
}

describe("usePosSale.fireTab: a resposta não tira a Caixa de onde ela foi", () => {
  it("na tela, a comanda enviada se atualiza e a venda segue", async () => {
    const { h, firing, answer } = await saleWithFireInFlight();
    answer();
    expect(await firing).toBe(true);

    expect(h.sale.inSaleView.value).toBe(true);
    expect(h.sale.cart.tabRef).toBe("1015");
    expect(h.sale.cart.items[0]?.fired).toBe(true);
  });

  it("voltou ao quadro durante o envio: o quadro fica, a venda não reabre sozinha", async () => {
    const { h, firing, answer } = await saleWithFireInFlight();
    h.sale.goToTabs();
    expect(h.sale.showTabs.value).toBe(true);

    answer();
    expect(await firing).toBe(true);

    expect(h.sale.showTabs.value, "a resposta do envio reabriu a venda por cima do quadro").toBe(true);
    expect(h.sale.inSaleView.value).toBe(false);
  });

  it.each([
    ["a mesma conta, e a cozinha andou: o total segue valendo", { items: [{ ...line, fired: true, kitchen_status: "done", notes: "sem açúcar" }] }, "confirmed", ""],
    ["a conta mudou no caminho: o total se refaz", { items: [{ ...line, qty: 2, fired: true }] }, "calculating", ""],
    ["o preço mudou", { items: [{ ...line, price_q: 1500, fired: true }] }, "calculating", ""],
    ["a linha ganhou desconto", { items: [{ ...line, discount: { value: 10, reason: "cortesia" }, fired: true }] }, "calculating", ""],
    ["o cliente é outro", { customer_ref: "CLI-9" }, "calculating", ""],
    ["com desconto na venda, o preço novo não aparece na linha: refaz sempre", { items: [{ ...line, price_q: 1500, fired: true }] }, "calculating", "10"],
  ])("abriu o Pagamento durante o envio: ele fica aberto, com o que já foi lançado. %s", async (_name, extra, total, discount) => {
    const { h, firing, answer } = await saleWithFireInFlight();
    Object.assign(h.sale.cart, { discountValue: discount, discountReason: discount && "cortesia" });
    h.sale.checkoutMode.value = true;
    await nextTick();
    h.sale.review.value = { total_q: 1200, total_display: "R$ 12,00" } as never;
    h.sale.addTender("cash");
    answer(extra);
    expect(await firing).toBe(true);
    await nextTick();

    expect(h.sale.checkoutMode.value, "a resposta do envio fechou o Pagamento").toBe(true);
    expect(h.sale.cart.paymentTenders.map((tender) => tender.amount_q)).toEqual([1200]);
    expect([h.sale.cart.items[0]?.fired, h.sale.totalStatus.value]).toEqual([true, total]);
  });

  it.each([true, false])("o cadastro do cliente carrega no meio da resposta (Pagamento já aberto: %s): ele fica aberto, sem total confirmado", async (open) => {
    const { h, firing, answer } = await saleWithFireInFlight();
    let loaded: ((value: unknown) => void) | undefined;
    lookup.mockImplementation(async (path: string) => (path.includes("/customer/lookup/") ? new Promise((resolve) => { loaded = resolve; }) : {}));
    h.sale.checkoutMode.value = open;
    await nextTick();
    if (open) h.sale.review.value = { total_q: 1200 } as never;
    answer({ customer_ref: "CLI-9", customer_phone: "43999990009" });
    await vi.waitFor(() => expect(loaded).toBeDefined());
    h.sale.checkoutMode.value = true;
    expect(h.sale.totalStatus.value).toBe("calculating");
    loaded!({ customer: null });
    expect(await firing).toBe(true);
    expect(h.sale.checkoutMode.value, "a resposta do envio fechou o Pagamento").toBe(true);
  });

  it("abriu outra comanda durante o envio: a tela fica na comanda nova", async () => {
    const { h, firing, answer } = await saleWithFireInFlight();
    h.sale.goToTabs();
    await h.sale.loadPreparedTab(tabB as never);
    expect(h.sale.cart.tabRef).toBe("1016");

    answer();
    expect(await firing).toBe(true);

    expect(h.sale.cart.tabRef, "a resposta do envio trocou a comanda aberta pela enviada").toBe("1016");
    expect(h.sale.cart.tabSessionKey).toBe("sess-b");
    expect(h.sale.cart.items).toHaveLength(0);
    expect(h.sale.inSaleView.value).toBe(true);
  });

  it("abriu outra comanda enquanto a conta gravava: nada vai à cozinha e o aviso diz qual comanda não foi", async () => {
    let releaseSave!: (value: unknown) => void;
    const saveAnswer = new Promise((resolve) => { releaseSave = resolve; });
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/tabs/save/")) return saveAnswer;
      if (String(path).includes("/tabs/fire/")) return { tab: tabAFired };
      if (String(path).includes("/tabs/1015/open/")) return tabA;
      return {};
    });
    const h = makeSale({ actionCall });
    instances.push(h);
    await h.sale.loadPreparedTab(tabA as never);
    vi.mocked(toast.warning).mockClear();

    const firing = h.sale.fireTab();
    await vi.waitFor(() => expect(actionCall.mock.calls.some((call) => String(call[0]).includes("/tabs/save/"))).toBe(true));
    h.sale.goToTabs();
    await h.sale.loadPreparedTab(tabB as never);
    releaseSave({ revision: "r2" });

    expect(await firing).toBe(false);
    const fires = actionCall.mock.calls.filter((call) => String(call[0]).includes("/tabs/fire/"));
    expect(fires, "o envio saiu depois de a Caixa trocar de comanda").toHaveLength(0);
    expect(h.sale.cart.tabRef).toBe("1016");
    expect(h.sale.cart.expectedRevision, "a gravação da comanda antiga trocou a versão da nova").toBe("b1");
    expect(vi.mocked(toast.warning)).toHaveBeenCalledWith("A comanda Mesa Varanda não foi para a cozinha", expect.objectContaining({
      description: expect.stringContaining("toque em Enviar à cozinha de novo"),
      action: expect.objectContaining({ label: "Abrir a comanda Mesa Varanda" }),
    }));
    // O botão do aviso abre a comanda do toque pela referência, nunca pelo nome.
    const [, options] = vi.mocked(toast.warning).mock.calls[0]!;
    (options as { action: { onClick: () => void } }).action.onClick();
    await vi.waitFor(() => expect(h.sale.cart.tabRef).toBe("1015"));
    expect(actionCall.mock.calls.some((call) => String(call[0]).includes("/tabs/1015/open/"))).toBe(true);
  });
});

describe("usePosSale: o que a Caixa lança durante o envio não some quando a resposta chega", () => {
  const pao = { sku: "PAO", name: "Pão", price_q: 500 } as never;
  const cap = { sku: "CAP", name: "Cappuccino", price_q: 1200 } as never;
  const lines = (h: ReturnType<typeof makeSale>) => h.sale.cart.items.map((item) => [item.sku, item.qty, Boolean(item.fired)]);

  it("um produto novo fica na comanda, a enviar", async () => {
    const { h, firing, answer } = await saleWithFireInFlight();
    h.sale.addProduct(pao);
    answer();
    expect(await firing).toBe(true);
    expect(lines(h)).toEqual([["CAP", 1, true], ["PAO", 1, false]]);
  });

  it("mais um do que está indo vira linha a enviar, sem mexer na enviada", async () => {
    const { h, firing, answer } = await saleWithFireInFlight();
    h.sale.addProduct(cap);
    answer();
    expect(await firing).toBe(true);
    expect(lines(h)).toEqual([["CAP", 1, true], ["CAP", 1, false]]);
  });

  it("removido durante o envio, o item que já foi à cozinha volta à comanda e a tela diz", async () => {
    const { h, firing, answer } = await saleWithFireInFlight();
    vi.mocked(toast.info).mockClear();
    h.sale.setQty("L1", 0);
    answer();
    expect(await firing).toBe(true);
    expect(lines(h)).toEqual([["CAP", 1, true]]);
    expect(String(vi.mocked(toast.info).mock.calls.at(-1)?.[0])).toContain("já tinha ido para a cozinha");
  });

  it("lançou mais um e foi ao quadro durante o envio: o quadro fica, e a gravação leva a versão nova", async () => {
    const { h, firing, answer } = await saleWithFireInFlight();
    h.sale.addProduct(pao);
    h.sale.goToTabs();
    answer();
    expect(await firing).toBe(true);
    expect(h.sale.showTabs.value).toBe(true);
    await h.sale.openTab("1016", { drawerChecked: true });
    const saves = h.handles.actionCall.mock.calls.filter((c: unknown[]) => String(c[0]).includes("/tabs/save/"));
    const last = saves.at(-1)![1].body as { expected_revision: string; items: Array<{ sku: string }> };
    expect(last.expected_revision, "a gravação saiu com a versão de antes do envio e seria recusada").toBe("r2");
    expect(last.items.map((item) => item.sku)).toEqual(["CAP", "PAO"]);
  });

  it("a gravação automática espera o envio à cozinha, em vez de disputar a versão com ele", async () => {
    const { h, firing, answer } = await saleWithFireInFlight();
    const saves = () => h.handles.actionCall.mock.calls.filter((c: unknown[]) => String(c[0]).includes("/tabs/save/"));
    const before = saves().length;
    h.sale.addProduct(pao);
    await new Promise((resolve) => { setTimeout(resolve, 1500); });
    expect(saves(), "gravou com a versão velha no meio do envio").toHaveLength(before);
    answer();
    await firing;
    await vi.waitFor(() => expect(saves()).toHaveLength(before + 1), { timeout: 3000 });
    expect(saves().at(-1)![1].body.expected_revision).toBe("r2");
  });

  it("renomeada com item por gravar, a comanda volta com o nome novo e o item", async () => {
    const h = makeSale({ actionCall: vi.fn().mockImplementation(async (path: string) =>
      (String(path).includes("/tabs/rename/") ? { tab: { ...tabA, tab_ref: "MESA4", tab_display: "Mesa 4", revision: "r2" } } : {})) });
    instances.push(h);
    await h.sale.loadPreparedTab(tabA as never);
    h.sale.addProduct(pao);
    await h.sale.renameTab("MESA4");
    expect(h.sale.cart.tabRef).toBe("MESA4");
    expect(lines(h)).toEqual([["CAP", 1, false], ["PAO", 1, false]]);
  });

  it("a transferência libera a comanda com um item lançado no meio: ela reabre com ele e o grava", async () => {
    let release!: (value: unknown) => void;
    const moved = new Promise((resolve) => { release = resolve; });
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/tabs/move-lines/")) return moved;
      return String(path).includes("/tabs/1015/open/") ? { ...tabA, session_key: "sess-c", tab_session_key: "sess-c", items: [] } : {};
    });
    const h = makeSale({ actionCall });
    instances.push(h);
    await h.sale.loadPreparedTab(tabA as never);
    const moving = h.sale.submitMove({ mode: "transfer", lineIds: ["L1"], closeSource: true } as never);
    await vi.waitFor(() => expect(actionCall.mock.calls.some((call) => String(call[0]).includes("/tabs/move-lines/"))).toBe(true));
    h.sale.addProduct(pao);
    release({ source_closed: true, source: null });
    await moving;
    expect(lines(h)).toEqual([["PAO", 1, false]]);
    expect(h.sale.cart.tabRef).toBe("1015");
    const saved = () => actionCall.mock.calls.filter((call) => String(call[0]).includes("/tabs/save/")).at(-1)?.[1].body;
    await vi.waitFor(() => expect(saved()?.items.map((item: { sku: string }) => item.sku)).toEqual(["PAO"]), { timeout: 3000 });
  });

  it("a observação digitada durante o envio fica na tela e é gravada; o que não mudou vem da resposta", async () => {
    const { h, firing, answer } = await saleWithFireInFlight();
    h.sale.cart.orderNotes = "alergia a castanha";
    answer({ customer_name: "Ana", customer_ref: "", order_notes: "" });
    expect(await firing).toBe(true);
    expect(h.sale.cart.orderNotes).toBe("alergia a castanha");
    expect(h.sale.cart.customerName).toBe("Ana");
    expect(h.sale.unsaved.value).toBe(true);
  });

  it("o cliente escolhido durante o envio não é trocado pelo da resposta", async () => {
    const { h, firing, answer } = await saleWithFireInFlight();
    Object.assign(h.sale.cart, { customerName: "Bruno", customerRef: "CUS-2", customerPhone: "43999990000" });
    answer();
    expect(await firing).toBe(true);
    expect([h.sale.cart.customerName, h.sale.cart.customerRef, h.sale.cart.customerPhone]).toEqual(["Bruno", "CUS-2", "43999990000"]);
  });
});
