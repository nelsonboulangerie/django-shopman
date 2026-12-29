// "Últimas vendas" cumpre as 24 horas: as mais antigas chegam ao rolar, sem repetir nem pular.
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import PosRecentSales from "~/components/PosRecentSales.vue";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);

/** O servidor: as vendas da mais nova para a mais antiga, em páginas de 20. */
let ledger: Array<{ order_ref: string; position: string; fiscal_label: string }> = [];
const add = (from: number, to: number) => {
  for (let index = from; index <= to; index += 1) {
    ledger.unshift({ order_ref: `V-${index}`, position: String(index).padStart(6, "0"), fiscal_label: "em emissão" });
  }
};
const refs = () => ledger.map((sale) => sale.order_ref);

let ends: Array<{ el: Element; reach: () => void }> = [];
class Observer {
  constructor(private seen: (entries: unknown[]) => void) {}
  observe(el: Element) { ends.push({ el, reach: () => this.seen([{ isIntersecting: true, target: el, time: 0 }]) }); }
  unobserve() {}
  disconnect() {}
  takeRecords() { return []; }
}
const settle = () => vi.advanceTimersByTimeAsync(50);
/** Rola até o fim do que está carregado. */
async function reachEnd() {
  ends.filter(({ el }) => el.isConnected && el.matches("[data-recent-sales-end]")).at(-1)?.reach();
  await settle();
}
const shown = () => [...document.body.querySelectorAll("li .font-mono")].map((el) => el.textContent?.trim());
const asked = () => fetchMock.mock.calls.map(([, options]) => options?.query?.before ?? "topo");

let wrapper: Awaited<ReturnType<typeof mountSuspended>>;
beforeEach(async () => {
  ends = [];
  ledger = [];
  add(1, 45);
  fetchMock.mockReset().mockImplementation(async (_path: string, options?: { query?: { before?: string } }) => {
    const older = ledger.filter((sale) => !options?.query?.before || sale.position < options.query.before);
    return { sales: older.slice(0, 20).map((sale) => ({ ...sale, fiscal_links: [] })), has_more: older.length > 20 };
  });
  vi.stubGlobal("IntersectionObserver", Observer);
  vi.useFakeTimers();
  wrapper = await mountSuspended(PosRecentSales, { props: { open: false, pos: null } });
});
afterEach(() => { wrapper.unmount(); vi.useRealTimers(); vi.unstubAllGlobals(); });
const open = async () => { await wrapper.setProps({ open: true }); await settle(); };

describe("PosRecentSales: as 24 horas inteiras", () => {
  it("rolar até o fim traz todas, da mais nova para a mais antiga, e fechada nada se pede", async () => {
    await vi.advanceTimersByTimeAsync(11_000);
    expect(asked()).toEqual([]);
    await open();
    expect(shown()).toEqual(refs().slice(0, 20));
    await reachEnd();
    await reachEnd();
    expect(shown()).toEqual(refs());
    expect(asked()).toEqual(["topo", "000026", "000006"]);
    await wrapper.setProps({ open: false });
    fetchMock.mockClear();
    await vi.advanceTimersByTimeAsync(11_000);
    expect(asked()).toEqual([]);
  });

  it("com venda entrando, a lista segue inteira, e a nota autoriza também na venda lá de baixo", async () => {
    await open();
    await reachEnd();
    await reachEnd();
    add(46, 48);
    ledger.at(-1)!.fiscal_label = "autorizada";
    fetchMock.mockClear();
    await vi.advanceTimersByTimeAsync(5000);
    expect(shown()).toEqual(refs());
    expect(asked()).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(15_000);
    expect([...document.body.querySelectorAll("[data-fiscal-chip]")].at(-1)!.textContent).toContain("autorizada");
    expect(shown()).toEqual(refs());
  });

  it("mais vendas novas do que cabe numa página: a lista recomeça do topo, sem buraco", async () => {
    await open();
    await reachEnd();
    add(46, 80);
    await vi.advanceTimersByTimeAsync(5000);
    for (let page = 0; page < 5; page += 1) await reachEnd();
    expect(shown()).toEqual(refs());
  });
});
