// O atalho das Entregas no PDV (DEV-2026-2018): o item do menu, a saída que não perde a
// venda e o endereço que abre a tela do Gestor.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, nextTick, ref } from "vue";
import { toast } from "vue-sonner";

import { quickBarLayout, quickBarProblems } from "../../../operator-kit/app/presentation/suiteChrome";
import { usePosShell } from "../../app/composables/usePosShell";
import { posSections, posSwitcherSections } from "../../app/presentation/sections";
import { readTabDraft } from "../../app/utils/tabDraft";
import { makeProjection, makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({
  toast: Object.assign(vi.fn(), { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn(), dismiss: vi.fn() }),
}));

const h = vi.hoisted(() => ({
  navigate: vi.fn(),
  path: { value: "/" },
  count: { data: null as unknown, error: null as unknown, refresh: vi.fn() },
  onEvent: null as null | (() => void),
  online: null as unknown as { value: boolean },
}));

mockNuxtImport("navigateTo", () => h.navigate);
mockNuxtImport("useRoute", () => () => ({ get path() { return h.path.value; }, query: {} }));
mockNuxtImport("useConnectivity", () => () => ({ isOnline: h.online, onReconnect: vi.fn(), reachability: { reachable: h.online } }));
mockNuxtImport("useAgentHealth", () => () => ({ probe: ref(null) }));
mockNuxtImport("useCustomerDisplayWindow", () => () => ({ open: () => true }));
mockNuxtImport("usePosEvents", () => (onPush: () => void) => { h.onEvent = onPush; return { realtime: ref("live") }; });
mockNuxtImport("useFetch", () => (url: string | (() => string)) => {
  const path = typeof url === "function" ? url() : url;
  if (path.includes("/deliveries/count/")) return { data: ref(h.count.data), error: ref(h.count.error), refresh: h.count.refresh };
  const data = path.includes("/pos/preorders/") ? { days: [] } : { authorized: false };
  return { data: ref(data), error: ref(null), refresh: vi.fn() };
});

const line = { line_id: "L1", sku: "CAP", name: "Cappuccino", qty: 1, unit_price_q: 1200, fired: false };
const tab = makeTabPayload({ tab_ref: "1009", tab_display: "1009", session_key: "s9", tab_session_key: "s9", revision: "r1", items: [line] });
const pao = { sku: "PAO", name: "Pão", price_q: 500 } as never;

const disposers: Array<() => void> = [];
beforeEach(() => {
  h.navigate.mockClear();
  h.count.refresh.mockClear();
  h.count.data = { waiting: 3, call_refs: [] };
  h.count.error = null;
  h.path.value = "/";
  h.online = ref(true);
  useState<boolean>("pos-deliveries-allowed").value = false;
  useState<boolean>("pos-payment-hold").value = false;
  localStorage.clear();
  for (const say of [toast.error, toast.info]) vi.mocked(say).mockClear();
});
afterEach(() => { disposers.splice(0).forEach((dispose) => dispose()); });

function shell() {
  const scope = effectScope();
  disposers.push(() => scope.stop());
  return scope.run(() => usePosShell(ref(makeProjection()) as never))!;
}
const deliveriesOf = (s: ReturnType<typeof shell>) => s.sections.value.find((section) => section.key === "deliveries");

type Exit = { usePosDeliveriesExit: (options: object) => void };
/** O PDV com a venda na tela: o shell e a venda, ligados como em `pages/index.vue`. */
async function saleOnScreen(actionCall = vi.fn().mockResolvedValue({ revision: "r2" }), editing = false) {
  const sale = makeSale({ actionCall });
  disposers.push(sale.handles.dispose);
  expect(sale.sale, "a venda não sabe sair para as Entregas").toHaveProperty("leaveForDeliveries");
  await sale.sale.loadPreparedTab(tab as never);
  const { usePosDeliveriesExit } = Object.values(import.meta.glob<Exit>("../../app/composables/usePosDeliveries.ts", { eager: true }))[0]!;
  const scope = effectScope();
  disposers.push(() => scope.stop());
  scope.run(() => usePosDeliveriesExit({ editing: ref(editing), leaveSale: sale.sale.leaveForDeliveries }));
  return { ...sale, s: shell(), actionCall };
}
const saves = (call: ReturnType<typeof vi.fn>) => call.mock.calls.filter((c) => String(c[0]).includes("/tabs/save/"));
const DELIVERY = /\/delivery\?from=pos/;

describe("Entregas no menu do PDV", () => {
  it("fica logo abaixo de Encomendas, com o número das que esperam entregador", () => {
    const s = shell();
    expect(s.sections.value.map((section) => section.key).slice(0, 4)).toEqual(["board", "preorders", "deliveries", "cash"]);
    expect(deliveriesOf(s)).toMatchObject({ label: "Entregas", icon: "lucide:bike", badge: "3" });
  });

  it("na barra de baixo do celular cabem as cinco, com Entregas no meio", () => {
    const access = { preorders: { allowed: true }, deliveries: { allowed: true } };
    const sections = posSwitcherSections(posSections({ tabs: [], hasOpenCashSession: true, canCloseDay: true, ...access }));
    expect(quickBarProblems(sections)).toEqual([]);
    expect(quickBarLayout(sections.filter((s) => s.form === "floor")).items.map((s) => s.key))
      .toEqual(["board", "preorders", "deliveries", "cash", "closing"]);
  });

  it("zero não tem selo, a conta que falhou é '?', e nos dois o item fica", () => {
    h.count.data = { waiting: 0 };
    const zero = deliveriesOf(shell());
    expect(zero?.label).toBe("Entregas");
    expect(zero?.badge).toBeUndefined();
    h.count.data = { waiting: null };
    expect(deliveriesOf(shell())?.badge).toBe("?");
  });

  it("quem não tem permissão não vê o item, nem com a resposta boa de antes lembrada", () => {
    expect(deliveriesOf(shell())).toBeDefined();
    h.count.data = null;
    h.count.error = { statusCode: 403 };
    expect(deliveriesOf(shell())).toBeUndefined();
    h.onEvent!();
    expect(h.count.refresh, "a recusa não se pergunta de novo a cada pedido").not.toHaveBeenCalled();
  });

  it("o aviso de pedidos que o PDV já escuta relê o número", () => {
    expect(deliveriesOf(shell())).toBeDefined();
    h.onEvent!();
    expect(h.count.refresh).toHaveBeenCalledTimes(1);
  });
});

describe("abrir as Entregas sem perder a venda", () => {
  it("grava o que falta e só então sai, levando a referência da comanda", async () => {
    let release!: (value: unknown) => void;
    const answer = new Promise((resolve) => { release = resolve; });
    const call = vi.fn().mockImplementation((path: string) => (String(path).includes("/tabs/save/") ? answer : Promise.resolve({})));
    const { sale, s } = await saleOnScreen(call);
    sale.addProduct(pao);
    s.select("deliveries");
    await vi.waitFor(() => expect(saves(call)).toHaveLength(1));
    expect(saves(call)[0]![1].body.items.map((item: { sku: string }) => item.sku)).toEqual(["CAP", "PAO"]);
    expect(h.navigate, "saiu antes de a comanda gravar").not.toHaveBeenCalled();

    release({ revision: "r2" });
    await vi.waitFor(() => expect(h.navigate).toHaveBeenCalledTimes(1));
    const [url, options] = h.navigate.mock.calls[0]!;
    expect(url).toMatch(DELIVERY);
    expect(new URL(url).searchParams.get("tab")).toBe("1009");
    expect(options).toEqual({ external: true });
  });

  it("não gravou: não sai, diz qual comanda, e insistir não passa por cima", async () => {
    const call = vi.fn().mockImplementation((path: string) => (String(path).includes("/tabs/save/") ? Promise.reject(new Error("caiu")) : Promise.resolve({})));
    const { sale, s } = await saleOnScreen(call);
    sale.addProduct(pao);
    s.select("deliveries");
    await vi.waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    const [, options] = vi.mocked(toast.error).mock.calls[0]! as [string, { action: { label: string; onClick: () => void } }];
    expect(options.action.label).toBe("Tentar de novo");
    options.action.onClick();
    await vi.waitFor(() => expect(toast.error).toHaveBeenCalledTimes(2));
    expect(String(vi.mocked(toast.error).mock.calls[0]?.[0])).toContain("comanda 1009 não foi salvo");
    expect(h.navigate).not.toHaveBeenCalled();
    expect(sale.cart.items.map((item) => item.sku)).toEqual(["CAP", "PAO"]);
    expect(sale.inSaleView.value).toBe(true);
  });

  it("no quadro, ou de outra tela do PDV, abre sem comanda no endereço", async () => {
    const { sale, s } = await saleOnScreen();
    sale.goToTabs();
    s.select("deliveries");
    await vi.waitFor(() => expect(h.navigate).toHaveBeenCalledTimes(1));
    h.path.value = "/preorders";
    s.select("deliveries");
    expect(h.navigate).toHaveBeenCalledTimes(2);
    for (const [url] of h.navigate.mock.calls) {
      expect(url).toMatch(DELIVERY);
      expect(new URL(url).searchParams.has("tab")).toBe(false);
    }
  });

  it("comanda aberta sem conexão: a cópia do dispositivo é a venda; sem ela, não sai", async () => {
    const { sale, s } = await saleOnScreen();
    Object.assign(sale.cart, { localTab: true, tabRef: "1020", tabDisplay: "1020", tabSessionKey: "" });
    const store = vi.spyOn(localStorage, "setItem").mockImplementation(() => { throw new Error("cheio"); });
    s.select("deliveries");
    await vi.waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(h.navigate).not.toHaveBeenCalled();
    store.mockRestore();
    s.select("deliveries");
    await vi.waitFor(() => expect(h.navigate).toHaveBeenCalledTimes(1));
    expect(readTabDraft()).toMatchObject({ localTab: true, tabRef: "1020" });
  });

  it("sem conexão, com o pagamento aberto ou editando encomenda: fica e diz o que fazer", async () => {
    const { s } = await saleOnScreen(undefined, true);
    s.select("deliveries");
    await nextTick();
    expect(vi.mocked(toast.info).mock.calls.at(-1)?.[0]).toContain("Salve ou descarte as alterações da encomenda");

    useState<boolean>("pos-payment-hold").value = true;
    s.select("deliveries");
    expect(vi.mocked(toast.info).mock.calls.at(-1)?.[0]).toContain("Termine o pagamento");

    h.online.value = false;
    await nextTick();
    expect(deliveriesOf(s)).toBeDefined();
    expect(deliveriesOf(s)?.badge, "número velho sem conexão").toBeUndefined();
    s.select("deliveries");
    expect(toast.info).toHaveBeenLastCalledWith("As Entregas precisam de internet.", {
      description: "Sua venda continua aqui. Abra de novo quando a conexão voltar.",
    });
    await nextTick();
    expect(h.navigate).not.toHaveBeenCalled();
  });
});
