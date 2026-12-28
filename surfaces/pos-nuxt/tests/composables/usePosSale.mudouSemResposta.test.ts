import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";
import { nextTick } from "vue";

import PosOfflineSalesDialog from "~/components/PosOfflineSalesDialog.vue";

import { makeProjection, makeSale } from "./_posSaleHarness";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
vi.mock("vue-sonner", async (original) => ({ ...(await original<object>()), toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

beforeEach(() => {
  const values = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  });
  vi.mocked(toast.warning).mockClear();
});
afterEach(() => vi.unstubAllGlobals());

type Aviso = { action?: { label: string; onClick: () => void } };
/** O aviso de que a mudança não entrou: um só, e o botão que ele oferece. */
function botaoDoAviso() {
  expect(vi.mocked(toast.warning)).toHaveBeenCalledTimes(1);
  return (vi.mocked(toast.warning).mock.calls[0]![1] as Aviso | undefined)?.action;
}

/** Uma venda de 2 pães no Pix enviada: sem resposta, ou (`tardia`) com a resposta ainda a caminho. */
async function semResposta({ tardia = false, method = "pix", offline = false, recebido = 0 } = {}) {
  let answer: "lost" | "ok" = "lost";
  let release: (value: unknown) => void = () => {};
  let fail: (error: Error) => void = () => {};
  const bodies: Record<string, unknown>[] = [];
  const actionCall = vi.fn().mockImplementation(async (path: string, options?: { body: Record<string, unknown> }) => {
    if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
    if (String(path).includes("/sale/close/")) {
      bodies.push(options!.body);
      if (tardia) return new Promise((resolve, reject) => { release = resolve; fail = reject; });
      if (answer === "lost") throw new Error("network disconnected");
      return { ok: true, order_ref: "PED-77", payment: null };
    }
    return {};
  });
  const h = makeSale({
    projection: makeProjection({
      offline_sale_enabled: offline,
      checkout: {
        intent_version: 1,
        capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
      } as ReturnType<typeof makeProjection>["checkout"],
    }),
    actionCall,
  });
  const pao = h.handles.posValue.value!.products[0]!;
  h.sale.addProduct(pao);
  h.sale.addProduct(pao);
  await h.sale.submitSale();
  h.sale.addTender(method);
  if (recebido) h.sale.cart.paymentTenders[0]!.amount_q = recebido;
  const closing = h.sale.submitSale();
  if (tardia) await vi.waitFor(() => expect(bodies).toHaveLength(1));
  else {
    await closing;
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
  }
  return {
    h, pao, bodies, closing,
    chega: () => { answer = "ok"; release({ ok: true, order_ref: "PED-77", payment: null }); },
    cai: () => fail(new Error("network disconnected")),
  };
}

describe("a tela mudou enquanto a venda estava sem resposta (DEV-2026-1744)", () => {
  it("o resultado é o da venda enviada, com o pagamento e os itens dela, e a tela diz que a mudança não entrou", async () => {
    const { h, pao, bodies, chega } = await semResposta();
    h.sale.cart.paymentTenders.splice(0);
    h.sale.addTender("cash");
    h.sale.addProduct(pao);

    chega();
    await expect(h.sale.recheckUncertainClose()).resolves.toBe("resolved");

    expect(bodies[1]).toEqual(bodies[0]);
    const receipt = h.sale.result.value?.receipt;
    expect(receipt?.payments.map((line) => line.method)).toEqual(["pix"]);
    expect(receipt?.items.map((line) => line.qty)).toEqual([2]);
    expect(h.sale.cart.items).toHaveLength(0);
    const open = vi.fn();
    vi.stubGlobal("open", open);
    const botao = botaoDoAviso();
    expect(botao?.label).toBe("Abrir o pedido no Gestor");
    botao!.onClick();
    expect(String(open.mock.calls[0]![0])).toContain("PED-77");
    h.handles.dispose();
  });

  it("a resposta que só demorou também confirma a venda enviada, e não a tela", async () => {
    const { h, pao, closing, chega } = await semResposta({ tardia: true });
    h.sale.cart.paymentTenders.splice(0);
    h.sale.addTender("cash");
    h.sale.addProduct(pao);
    chega();
    await closing;
    const receipt = h.sale.result.value?.receipt;
    expect(receipt?.payments.map((line) => line.method)).toEqual(["pix"]);
    expect(receipt?.items.map((line) => line.qty)).toEqual([2]);
    expect(botaoDoAviso()?.label).toBe("Abrir o pedido no Gestor");
    h.handles.dispose();
  });

  // Todo desfecho da venda cuja resposta caiu no meio, com a tela já mudada. Na loja que vende sem conexão, quem
  // decide é o pagamento ENVIADO: dinheiro e maquininha vão para a fila, e o aviso abre a lista das guardadas.
  it.each([
    { caso: "dinheiro sem troco", method: "cash", recebido: 0, troco: 0 },
    { caso: "dinheiro com troco", method: "cash", recebido: 5000, troco: 4000 },
    { caso: "crédito", method: "credit", recebido: 0, troco: 0 },
    { caso: "débito", method: "debit", recebido: 0, troco: 0 },
  ])("queda no meio, $caso: a venda enviada vai para a fila e o aviso abre a lista", async ({ method, recebido, troco }) => {
    const { h, pao, bodies, closing, cai } = await semResposta({ tardia: true, method, offline: true, recebido });
    h.sale.cart.paymentTenders.splice(0);
    h.sale.addTender("pix");
    h.sale.addProduct(pao);
    cai();
    await closing;
    expect(h.sale.result.value?.offline?.id).toBe(bodies[0]!.client_request_id);
    const receipt = h.sale.result.value!.receipt;
    expect(receipt.items.map((line) => line.qty)).toEqual([2]);
    expect(receipt.payments.map((line) => line.method)).toEqual([method]);
    expect(receipt.changeQ ?? 0).toBe(troco);

    const botao = botaoDoAviso();
    expect(botao?.label).toBe("Ver vendas guardadas");
    expect(h.sale.offlineSalesOpen.value).toBe(false);
    botao!.onClick();
    expect(h.sale.offlineSalesOpen.value).toBe(true);
    h.handles.dispose();
  });

  it("queda no meio, Pix: não vai para a fila nem com a tela já em dinheiro, e o aviso só vem com o pedido", async () => {
    const { h, closing, cai } = await semResposta({ tardia: true, method: "pix", offline: true });
    h.sale.cart.paymentTenders.splice(0);
    h.sale.addTender("cash");
    cai();
    await closing;
    expect(h.sale.result.value).toBeNull();
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    expect(vi.mocked(toast.warning)).not.toHaveBeenCalled();
    h.handles.dispose();
  });

  it("queda no meio sem nada mudado: vai para a fila sem aviso", async () => {
    const { h, closing, cai } = await semResposta({ tardia: true, method: "cash", offline: true });
    cai();
    await closing;
    expect(h.sale.result.value?.offline).toBeTruthy();
    expect(vi.mocked(toast.warning)).not.toHaveBeenCalled();
    h.handles.dispose();
  });

  it("a lista que o botão abre é a da tela de venda", async () => {
    const tela = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), "../../app/pages/index.vue"), "utf8");
    expect(tela).toMatch(/<PosOfflineSalesDialog\s+v-model:open="offlineSalesOpen"/);
    expect(tela).not.toContain("const offlineSalesOpen");
    const lista = await mountSuspended(PosOfflineSalesDialog, {
      props: { open: true, online: false, sales: [], sending: false, durable: true, saleEnabled: true },
    });
    expect(document.body.textContent).toContain("Vendas sem conexão");
    lista.unmount();
  });

  it("a tela que mudou e voltou ao que era também sobe o resultado", async () => {
    const { h, chega } = await semResposta();
    h.sale.cart.fulfillmentType = "delivery";
    await nextTick();
    h.sale.cart.fulfillmentType = "pickup";
    await nextTick();
    expect(h.sale.review.value).toBeNull();
    chega();
    await expect(h.sale.recheckUncertainClose()).resolves.toBe("resolved");
    expect(h.sale.result.value?.orderRef).toBe("PED-77");
    expect(vi.mocked(toast.warning)).not.toHaveBeenCalled();
    h.handles.dispose();
  });

  it("sem mudança nenhuma, o resultado sobe sem aviso", async () => {
    const { h, chega } = await semResposta();
    chega();
    await expect(h.sale.recheckUncertainClose()).resolves.toBe("resolved");
    expect(h.sale.result.value?.orderRef).toBe("PED-77");
    expect(vi.mocked(toast.warning)).not.toHaveBeenCalled();
    h.handles.dispose();
  });
});
