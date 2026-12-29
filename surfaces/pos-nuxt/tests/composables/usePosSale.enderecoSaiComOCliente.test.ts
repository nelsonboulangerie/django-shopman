// Toda ordem de quatro passos: nada de um cliente fica com outro, e o Desfazer é só do mesmo.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { nextTick, toRaw } from "vue";
import type { SavedAddressProjection } from "~/types/pos";
import { makeSale } from "./_posSaleHarness";
const { dollarFetch } = vi.hoisted(() => ({ dollarFetch: vi.fn() }));
mockNuxtImport("$fetch", () => dollarFetch);
const address = (id: number) => ({ id, route: `Rua ${id}`, complement: `casa ${id}` }) as SavedAddressProjection;
/** Os endereços de cada um; o primeiro é o padrão do cadastro. */
const BOOK: Record<string, number[]> = { Ana: [1, 2], Bia: [7], Caio: [] };
const record = (ref: string) => ({ ref, name: ref, tax_id: `cpf ${ref}`, email: `${ref}@x`, default_address: BOOK[ref]?.[0] ? address(BOOK[ref]![0]!) : null });
beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); });

function delivery() {
  globalThis.localStorage?.clear();
  dollarFetch.mockReset().mockImplementation((_path: string, { body }: { body: { ref: string } }) => Promise.resolve({ customer: record(body.ref) }));
  /** O cadastro salvo só responde quando a caminhada acaba. */
  const late: Array<() => void> = [];
  const actionCall = vi.fn((_path: string, { body }: { body: Record<string, string> }) => new Promise((yes) => {
    late.push(() => yes({ customer: record(body.customer_ref || body.customer_name!), created: true }));
  }));
  const { sale, handles } = makeSale({ actionCall: actionCall as never });
  sale.setSalesMode("order");
  sale.chooseFulfillment("delivery");
  /** O que a regra diz: de quem é a venda, onde se entrega e o que o Desfazer devolve. */
  const rule = { who: "", at: 0, undo: 0, draft: "", turn: 0 };
  const saving: Array<{ turn: number; ref: string }> = [];
  const pass = (who: string) => {
    if (who && who === rule.who) return;
    Object.assign(rule, { who, at: BOOK[who]?.[0] ?? 0, undo: 0, draft: "", turn: rule.turn + 1 });
  };
  const steps: Record<string, () => unknown> = {
    Ana: () => { pass("Ana"); return sale.pickConflictCandidate({ ref: "Ana", name: "Ana" } as never); },
    Bia: () => { pass("Bia"); return sale.selectCustomerResult({ ref: "Bia", name: "Bia" } as never); },
    Caio: () => { pass("Caio"); return sale.selectCustomerResult({ ref: "Caio", name: "Caio" } as never); },
    "remover o cliente": () => { pass(""); sale.clearCustomer(); },
    "tirar o endereço": () => { if (rule.at) Object.assign(rule, { undo: rule.at, at: 0 }); sale.clearDeliveryAddress(); },
    desfazer: () => { if (rule.undo) Object.assign(rule, { at: rule.undo, undo: 0 }); sale.restoreDeliveryAddress(); },
    "outro endereço": () => { const id = BOOK[rule.who]?.[1]; if (id) { Object.assign(rule, { at: id, undo: 0 }); sale.applySavedAddress(address(id)); } },
    "salvar cadastro": () => {
      if (!rule.who && !rule.draft) { rule.draft = `RASCUNHO-${saving.length}`; sale.cart.customerName = rule.draft; }
      saving.push({ turn: rule.turn, ref: rule.who || rule.draft });
      void sale.resolveCustomer();
    },
  };
  /** Quem está na venda, com o endereço e os dados dele, e de mais ninguém. */
  async function check(label: string) {
    await nextTick();
    const { cart } = sale;
    const { who } = rule;
    expect([cart.customerRef, cart.customerName, cart.deliveryAddress, cart.deliveryComplement, sale.canRestoreDeliveryAddress.value], label)
      .toEqual([who, who || rule.draft, ...(rule.at ? [`Rua ${rule.at}`, `casa ${rule.at}`] : ["", ""]), Boolean(rule.undo)]);
    expect([cart.customerTaxId, cart.invoiceTaxId, cart.customerEmail], label).toEqual(who ? [`cpf ${who}`, `cpf ${who}`, `${who}@x`] : ["", "", ""]);
  }
  /** As respostas do cadastro, na ordem dos pedidos: só entra a de quem ainda está na venda. */
  async function answers(label: string) {
    for (const { turn, ref } of saving) {
      late.shift()!();
      await vi.advanceTimersByTimeAsync(0);
      if (turn === rule.turn && !rule.who) pass(ref);
      await check(`${label} > a resposta de ${ref}`);
    }
  }
  return { sale, steps, check, answers, dispose: handles.dispose };
}
const STEPS = ["Ana", "Bia", "Caio", "remover o cliente", "tirar o endereço", "desfazer", "outro endereço", "salvar cadastro"];
const orders = (length: number): string[][] => (length ? orders(length - 1).flatMap((rest) => STEPS.map((step) => [step, ...rest])) : [[]]);

it.each(STEPS)("em qualquer ordem, começando por %s, tudo na venda é de quem está nela", async (first) => {
  for (const rest of orders(3)) {
    const { steps, check, answers, dispose } = delivery();
    const label = [first, ...rest].join(" > ");
    for (const step of ["Ana", first, ...rest]) {
      await steps[step]!();
      await check(label);
    }
    await answers(label);
    dispose();
  }
}, 60_000);

it("sem conexão, a troca deixa o endereço vazio; ditado antes do nome, ele fica; do rascunho removido, sai", async () => {
  const { sale, steps, dispose } = delivery();
  await steps.Ana!();
  dollarFetch.mockRejectedValue(new Error("offline"));
  await steps.Bia!();
  sale.chooseFulfillment("delivery");
  expect(sale.cart.deliveryAddress).toBe("");
  sale.clearCustomer();
  sale.cart.deliveryAddress = "Rua Nova";
  await steps.Bia!();
  expect(sale.cart.deliveryAddress).toBe("Rua Nova");
  Object.assign(sale.cart, { customerRef: "", customerName: "Duda" });
  sale.clearCustomer();
  expect(sale.cart.deliveryAddress).toBe("");
  dispose();
});

it.each(["Caio", "remover o cliente"])("qualquer campo do destino, sozinho, sai com o cliente: %s", async (leave) => {
  // Lido da venda nova, e não de uma lista: campo novo nasce coberto. O dia e a janela são do pedido.
  const place = (cart: object) => Object.fromEntries(Object.entries(cart).filter(([key]) => /^delivery(?!Date|TimeSlot)/.test(key)).map(([key, value]) => [key, structuredClone(toRaw(value))]));
  const { sale, steps, dispose } = delivery();
  const initial = place(sale.cart);
  for (const [key, value] of Object.entries(initial)) {
    await steps.Ana!();
    Object.assign(sale.cart, initial, { [key]: typeof value === "boolean" ? !value : typeof value === "string" ? "Centro" : { postal_code: "86010-000" } });
    expect(place(sale.cart), key).not.toEqual(initial);
    await steps[leave]!();
    expect(place(sale.cart), key).toEqual(initial);
  }
  dispose();
});
