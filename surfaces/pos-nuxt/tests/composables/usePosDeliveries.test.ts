// O atalho das Entregas no PDV (DEV-2026-2018): o item do menu e a saída que não perde a venda.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, nextTick, ref } from "vue";
import { toast } from "vue-sonner";

import { quickBarLayout, quickBarProblems } from "../../../operator-kit/app/presentation/suiteChrome";
import { usePosShell } from "../../app/composables/usePosShell";
import { posSections, posSwitcherSections } from "../../app/presentation/sections";
import { pickTabDraftFields } from "../../app/utils/tabDraft";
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
const pao = { ...line, line_id: "L2", sku: "PAO", name: "Pão" } as never;
const tabWith = (items: object[]) => makeTabPayload(
  { tab_ref: "1009", tab_display: "1009", session_key: "s9", tab_session_key: "s9", revision: "r1", items } as never);

const disposers: Array<() => void> = [];
beforeEach(() => {
  vi.useFakeTimers(); // a gravação agendada por um caso não pode acordar no seguinte
  for (const mock of [h.navigate, h.count.refresh, vi.mocked(toast.error), vi.mocked(toast.info)]) mock.mockClear();
  Object.assign(h.count, { data: { waiting: 3, call_refs: [] }, error: null });
  h.path.value = "/";
  h.online = ref(true);
  useState<boolean>("pos-deliveries-allowed").value = false;
  useState<boolean>("pos-payment-hold").value = false;
  localStorage.clear();
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.restoreAllMocks(); disposers.splice(0).forEach((dispose) => dispose()); });

function inScope<T>(run: () => T): T {
  const scope = effectScope();
  disposers.push(() => scope.stop());
  return scope.run(run)!;
}
const shell = () => inScope(() => usePosShell(ref(makeProjection()) as never));
const deliveriesOf = (s: ReturnType<typeof shell>) => s.sections.value.find((section) => section.key === "deliveries");

type Exit = { usePosDeliveriesExit: (options: object) => void };
/** O PDV com a venda na tela: o shell e a venda, ligados como em `pages/index.vue`. */
async function saleOnScreen(actionCall = vi.fn().mockResolvedValue({ revision: "r2" }), editing = ref(false), items: object[] = [line]) {
  const sale = makeSale({ actionCall });
  disposers.push(sale.handles.dispose);
  expect(sale.sale, "a venda não sabe sair para as Entregas").toHaveProperty("leaveForDeliveries");
  await sale.sale.loadPreparedTab(tabWith(items) as never);
  const { usePosDeliveriesExit } = Object.values(import.meta.glob<Exit>("../../app/composables/usePosDeliveries.ts", { eager: true }))[0]!;
  inScope(() => usePosDeliveriesExit({ editing, leaveSale: sale.sale.leaveForDeliveries }));
  return { ...sale, s: shell(), actionCall };
}
const saves = (call: ReturnType<typeof vi.fn>) => call.mock.calls.filter((c) => String(c[0]).includes("/tabs/save/"));
const told = (items: Array<Record<string, unknown>>) => items.map((item) => [item.line_id, item.sku, item.qty, item.notes || ""]);
const ALONE = /\/delivery\?from=pos$/;

describe("Entregas no menu do PDV", () => {
  it("fica logo abaixo de Encomendas, com o número das que esperam entregador, relido a cada aviso de pedido", () => {
    const s = shell();
    expect(s.sections.value.map((section) => section.key).slice(0, 4)).toEqual(["board", "preorders", "deliveries", "cash"]);
    expect(deliveriesOf(s)).toMatchObject({ label: "Entregas", icon: "lucide:bike", badge: "3" });
    h.onEvent!();
    expect(h.count.refresh).toHaveBeenCalledTimes(1);
  });

  it("na barra de baixo do celular cabem as cinco, com Entregas no meio", () => {
    const access = { preorders: { allowed: true }, deliveries: { allowed: true } };
    const sections = posSwitcherSections(posSections({ tabs: [], hasOpenCashSession: true, canCloseDay: true, ...access }));
    expect(quickBarProblems(sections)).toEqual([]);
    expect(quickBarLayout(sections.filter((s) => s.form === "floor")).items.map((s) => s.key))
      .toEqual(["board", "preorders", "deliveries", "cash", "closing"]);
  });

  it("zero e sem conexão não têm número, a conta que falhou é '?', e nos três o item fica", () => {
    const item = (waiting: number | null, online = true) => {
      h.count.data = { waiting };
      h.online.value = online;
      return [deliveriesOf(shell())?.label, deliveriesOf(shell())?.badge];
    };
    expect([item(0), item(null), item(3, false)]).toEqual([["Entregas", undefined], ["Entregas", "?"], ["Entregas", undefined]]);
  });

  it("quem não tem permissão não vê o item, nem com a resposta boa de antes lembrada", () => {
    expect(deliveriesOf(shell())).toBeDefined();
    h.count.data = null;
    h.count.error = { statusCode: 403 };
    expect(deliveriesOf(shell())).toBeUndefined();
    h.onEvent!();
    expect(h.count.refresh, "a recusa não se pergunta de novo a cada pedido").not.toHaveBeenCalled();
  });
});

const settled = () => vi.advanceTimersByTimeAsync(10);
const said = () => [toast.info, toast.error].flatMap((say) => vi.mocked(say).mock.calls.map((c) => String(c[0])));

const TABLE = ["menu", "tentar de novo"].flatMap((door) =>
  ["pagamento aberto", "sem conexão", "armazenamento cheio", "servidor recusa", "tudo certo"].flatMap((world) =>
    ["comanda local", "comanda do servidor"].flatMap((where) =>
      ["1 item", "2 itens", "item mudado"].map((change) => [door, world, where, change] as const))));

/** Uma linha da tabela: o que o operador lançou por último ainda não está guardado quando ele pede as Entregas. */
async function tryToLeave(door: string, world: string, where: string, change: string) {
  const local = where === "comanda local";
  let refuses = false;
  const call = vi.fn().mockImplementation((path: string) =>
    (refuses && String(path).includes("/tabs/save/") ? Promise.reject(new Error("caiu")) : Promise.resolve({ revision: "r2" })));
  const { sale, s } = await saleOnScreen(call, ref(false), change === "1 item" ? [] : [line]);
  if (local) Object.assign(sale.cart, { localTab: true, tabRef: "1020", tabDisplay: "1020", tabSessionKey: "", orderNotes: "sem açúcar" });
  await nextTick(); // a comanda como estava guardada antes do último lançamento

  let full = false;
  const write = localStorage.setItem.bind(localStorage);
  vi.spyOn(localStorage, "setItem").mockImplementation((key, value) => { if (full) throw new Error("cheio"); write(key, value); });
  const set = (now: string) => {
    full = now === "armazenamento cheio";
    refuses = now === "servidor recusa";
    h.online.value = now !== "sem conexão";
    useState<boolean>("pos-payment-hold").value = now === "pagamento aberto";
  };
  set(door === "menu" ? world : local ? "armazenamento cheio" : "servidor recusa");
  if (change === "item mudado") sale.cart.items[0]!.qty = 3;
  else sale.cart.items.push(pao);
  const screen = pickTabDraftFields(sale.cart);
  expect(screen.items).toHaveLength(change === "2 itens" ? 2 : 1);

  s.select("deliveries");
  await settled();
  if (door === "tentar de novo") {
    const [text, options] = vi.mocked(toast.error).mock.calls[0]! as [string, { action: { label: string; onClick: () => void } }];
    expect([text, options.action.label]).toEqual([expect.stringContaining(local ? "1020" : "1009"), "Tentar de novo"]);
    expect(h.navigate).not.toHaveBeenCalled();
    vi.mocked(toast.error).mockClear();
    set(world);
    options.action.onClick();
    await settled();
  }

  expect(pickTabDraftFields(sale.cart), "a venda na tela mudou").toEqual(screen);
  const why = {
    "pagamento aberto": "Termine o pagamento", "sem conexão": "As Entregas precisam de internet",
    [local ? "armazenamento cheio" : "servidor recusa"]: local ? "não conseguiu guardar a comanda 1020" : "comanda 1009 não foi salvo",
  }[world];
  if (why) {
    expect(h.navigate).not.toHaveBeenCalled();
    expect(said().join()).toContain(why);
    return;
  }
  expect(h.navigate.mock.calls).toEqual([[expect.stringMatching(local ? ALONE : /\/delivery\?from=pos&tab=1009$/), { external: true }]]);
  if (!local) {
    expect(told(saves(call).at(-1)![1].body.items), "o servidor não tem a comanda da tela").toEqual(told(screen.items as never));
    return;
  }
  const back = makeSale(); // a página que recarrega na volta
  await settled();
  expect(back.sale.cart).toMatchObject({ localTab: true, tabRef: "1020" });
  expect(pickTabDraftFields(back.sale.cart), "a comanda voltou diferente").toEqual(screen);
  back.handles.dispose();
}

describe("abrir as Entregas sem perder a venda", () => {
  it.each(TABLE)("%s, %s, %s, %s", tryToLeave);

  it("revisor: rascunho antigo de mesmo número não vale", () => tryToLeave("menu", "armazenamento cheio", "comanda local", "2 itens"));
  it("revisor: 'Tentar de novo' com pagamento aberto", () => tryToLeave("tentar de novo", "pagamento aberto", "comanda do servidor", "2 itens"));

  it("revisor gravação pendente", async () => {
    let release!: (value: unknown) => void;
    const call = vi.fn().mockResolvedValue({ revision: "r2" });
    const { sale, s } = await saleOnScreen(call);
    sale.cart.items[0]!.qty = 2;
    await vi.advanceTimersByTimeAsync(1300);
    expect(saves(call)).toHaveLength(1);
    call.mockImplementation((path) => (String(path).includes("/tabs/save/") ? new Promise((resolve) => { release = resolve; }) : Promise.resolve({})));
    sale.cart.items[0]!.qty = 3;
    await vi.advanceTimersByTimeAsync(1300);
    expect(saves(call)).toHaveLength(2);
    expect(saves(call)[1]![1].body.items[0].qty).toBe(3);
    sale.cart.items[0]!.qty = 2;
    await settled();
    s.select("deliveries");
    await settled();
    const left = h.navigate.mock.calls.length;
    release({ revision: "r3" });
    await settled();
    expect(left, "saiu antes da resposta que sobrescreve a quantidade").toBe(0);
  });

  it.each([false, true])("só sai depois de gravar; dois toques valem um; pagamento aberto no meio: %s", async (paying) => {
    let release!: (value: unknown) => void;
    const { sale, s, actionCall } = await saleOnScreen(vi.fn(() => new Promise((resolve) => { release = resolve; })));
    sale.cart.items.push(pao);
    s.select("deliveries");
    s.select("deliveries");
    await settled();
    expect(saves(actionCall)).toHaveLength(1);
    expect(h.navigate, "saiu antes de a comanda gravar").not.toHaveBeenCalled();
    useState<boolean>("pos-payment-hold").value = paying;
    release({ revision: "r2" });
    await settled();
    expect(h.navigate).toHaveBeenCalledTimes(paying ? 0 : 1);
  });

  it("no quadro, ou de outra tela do PDV, abre sem comanda no endereço", async () => {
    const { sale, s } = await saleOnScreen();
    sale.goToTabs();
    s.select("deliveries");
    await settled();
    disposers.splice(0).forEach((dispose) => dispose()); // a página da venda saiu da tela
    shell().select("deliveries");
    await settled();
    expect(h.navigate.mock.calls.map(([url]) => url)).toEqual([expect.stringMatching(ALONE), expect.stringMatching(ALONE)]);
  });

  it.each([
    ["editando encomenda", true, {}, "Salve ou descarte as alterações da encomenda"],
    ["campo mudado com a encomenda pela metade", false, { salesMode: "order", orderNotes: "sem glúten" }, "comanda 1009 não foi salvo"],
  ])("%s: fica e diz o que fazer", async (_, editing, fields, why) => {
    const { sale, s } = await saleOnScreen(undefined, ref(editing));
    Object.assign(sale.cart, fields);
    await settled();
    s.select("deliveries");
    await settled();
    expect(said().join()).toContain(why);
    expect(h.navigate).not.toHaveBeenCalled();
  });
});
