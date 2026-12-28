// A venda troca de cliente, por varredura de todas as ordens de quatro passos. O modelo é a regra
// do contrato (o endereço é do par venda e cliente), e se confere a cada passo.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";

import type { SavedAddressProjection } from "~/types/pos";
import { makeSale, makeTabPayload } from "./_posSaleHarness";

const { dollarFetch } = vi.hoisted(() => ({ dollarFetch: vi.fn() }));
mockNuxtImport("$fetch", () => dollarFetch);

const address = (id: number) => ({ id, route: `Rua ${id}`, street_number: `${id}00`, complement: `casa ${id}` }) as SavedAddressProjection;
/** De quem é cada endereço (Ana, Bia e Caio, que não tem nenhum); o primeiro é o padrão do cadastro. */
const BOOK: Record<string, SavedAddressProjection[]> = { "CUST-A": [address(1), address(2)], "CUST-B": [address(7)], "CUST-C": [] };
const record = (ref: string) => ({ ref, name: ref, default_address: BOOK[ref]![0], saved_addresses: BOOK[ref]! });

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); });

/** A encomenda da Ana para entrega, na Rua 1, e o que a regra diz dela. */
async function anasOrder() {
  globalThis.localStorage?.clear(); // o rascunho da venda anterior reabriria a comanda dela
  dollarFetch.mockReset().mockImplementation((_path: string, { body }: { body: { ref: string } }) => Promise.resolve({ customer: record(body.ref) }));
  const actionCall = vi.fn(async (path: string) => {
    const ref = /tabs\/([^/]+)\/open/.exec(path)?.[1];
    return ref ? makeTabPayload({ session_key: `s-${ref}`, tab_session_key: `s-${ref}`, tab_ref: ref, tab_display: ref }) : {};
  });
  const { sale, handles } = makeSale({ actionCall: actionCall as never });
  const order = {
    sale, dispose: handles.dispose, who: "", chosen: {} as Record<string, number>, removed: "",
    home: (ref: string) => (ref ? order.chosen[ref] ?? BOOK[ref]![0]?.id ?? 0 : 0),
    start() {
      sale.setSalesMode("order");
      sale.chooseFulfillment("delivery");
      Object.assign(order, { who: "", chosen: {}, removed: "" });
    },
    /** Quem sai leva o endereço, e o Desfazer é de quem saiu por último com um. */
    pass(ref: string) {
      if (ref === order.who) return;
      if (order.who) order.removed = order.home(order.who) ? order.who : "";
      if (order.home(ref)) order.removed = "";
      order.who = ref;
    },
  };
  order.start();
  await STEPS.Ana!(order);
  return order;
}
type Order = Awaited<ReturnType<typeof anasOrder>>;
/** Um caminho de troca para cada cliente: a lista de donos do contato, a busca e o painel. */
const STEPS: Record<string, (order: Order) => Promise<unknown>> = {
  Ana: ({ sale, pass }) => { pass("CUST-A"); return sale.pickConflictCandidate({ ref: "CUST-A", name: "Ana" } as never); },
  Bia: ({ sale, pass }) => { pass("CUST-B"); return sale.selectCustomerResult({ ref: "CUST-B", name: "Bia" } as never); },
  Caio: ({ sale, pass }) => {
    pass("CUST-C");
    sale.customerDecision.value = { kind: "contact_conflict", field: "phone", typed: "", current: null, other: { ref: "CUST-C", name: "Caio", value: "" } };
    return sale.confirmCustomerDecision();
  },
  remover: async ({ sale, pass }) => { pass(""); sale.clearCustomer(); },
  desfazer: async (order) => {
    expect(order.sale.canRestoreDeliveryAddress.value).toBe(Boolean(order.removed));
    if (order.removed) order.pass(order.removed);
    await order.sale.restoreDeliveryAddress();
  },
  "outro endereço": async ({ sale, who, chosen }) => {
    const other = BOOK[who]?.[1];
    if (other) { sale.applySavedAddress(other); chosen[who] = other.id; }
  },
  "nova venda": async ({ sale, start }) => { await sale.clearCurrentTab(); start(); },
  "outra comanda": async ({ sale, start }) => {
    const other = sale.cart.tabRef === "M2" ? "M3" : "M2";
    for (let tap = 0; tap < 2 && sale.cart.tabRef !== other; tap += 1) await sale.openTab(other, { drawerChecked: true });
    expect(sale.cart.tabRef).toBe(other);
    start();
  },
};

/** Anda pelos passos e devolve a entrega em que a venda parou. */
async function walk(steps: string[]) {
  const order = await anasOrder();
  const { cart } = order.sale;
  for (const step of steps) {
    await STEPS[step]!(order);
    await nextTick();
    const id = order.home(order.who);
    expect([cart.customerRef, cart.deliveryAddress, cart.deliveryStreetNumber, cart.deliveryComplement], steps.join(" > "))
      .toEqual([order.who, ...(id ? [`Rua ${id}`, `${id}00`, `casa ${id}`] : ["", "", ""])]);
  }
  order.dispose();
  return cart.deliveryAddress;
}

describe("usePosSale: a venda troca de cliente", () => {
  it.each([
    ["a venda nova não herda o endereço da anterior", ["outro endereço", "remover", "nova venda", "Ana"], "Rua 1"],
    ["remover, desfazer e escolher a Bia leva à casa da Bia", ["remover", "desfazer", "Bia"], "Rua 7"],
    ["passar por quem não tem endereço e voltar traz o que a Ana escolheu", ["outro endereço", "Caio", "Ana"], "Rua 2"],
  ])("%s", async (_finding, steps, route) => expect(await walk(steps)).toBe(route));

  const orders = (length: number): string[][] => (length ? orders(length - 1).flatMap((rest) => Object.keys(STEPS).map((step) => [step, ...rest])) : [[]]);
  it.each(Object.keys(STEPS))("em qualquer ordem, começando por %s, nada de um cliente fica com outro", async (first) => {
    for (const rest of orders(3)) await walk([first, ...rest]);
  }, 60_000);

  it("sem cadastro: o endereço ditado antes do nome fica, e o do rascunho removido volta com ele no Desfazer", async () => {
    const { sale, dispose } = await anasOrder();
    sale.clearCustomer();
    sale.cart.deliveryAddress = "Rua Nova";
    await sale.selectCustomerResult({ ref: "CUST-B", name: "Bia" } as never);
    expect(sale.cart.deliveryAddress).toBe("Rua Nova");
    const draft = { customerRef: "", customerName: "Duda", customerPhone: "43999990009" };
    Object.assign(sale.cart, draft);
    sale.clearCustomer();
    expect(sale.cart.deliveryAddress).toBe("");
    await sale.restoreDeliveryAddress();
    expect(sale.cart).toMatchObject({ ...draft, deliveryAddress: "Rua Nova" });
    // Tirado de propósito, não volta sozinho com o cliente.
    sale.clearDeliveryAddress();
    await sale.selectCustomerResult({ ref: "CUST-C", name: "Caio" } as never);
    expect(sale.cart.deliveryAddress).toBe("");
    dispose();
  });
});
