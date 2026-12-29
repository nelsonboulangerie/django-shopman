// Com gravação a caminho, a comanda não está salva (DEV-2026-2057). Sequências sorteadas de mudar, desfazer,
// gravar devagar, falhar, recarregar e sair (outra comanda ou Entregas) contra um servidor de mentira com revisão: na
// saída, o que está no servidor é o que estava na tela, ou a tela avisou.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";

import { makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({
  toast: Object.assign(vi.fn(), { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn(), dismiss: vi.fn() }),
}));

type Doc = { qty: number; notes: string; customer: string; delivery: string; discount: number };
const VALUES = { qty: [1, 3, 2], notes: ["", "sem cebola", "bem passado"], customer: ["C1", "C2"], delivery: ["portão azul", "interfone 2", ""], discount: [0, 10] };
const FIELDS = Object.keys(VALUES) as Array<keyof Doc>;
const START: Doc = { qty: 2, notes: "", customer: "C1", delivery: "portão azul", discount: 0 };
const LINE = { line_id: "L1", sku: "PAO", name: "Pão", price_q: 500, notes: "", fired: false };
const line = (doc: Doc) => ({ ...LINE, qty: doc.qty, ...(doc.discount ? { discount: { type: "percent", value: doc.discount, reason: "cortesia" } } : {}) });
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);

/** A comanda M1 no servidor. Cada gravação leva `slow` ms: chega na metade e responde no fim. */
function fakeServer() {
  const server = { doc: { ...START }, rev: 1, slow: 0, fate: "aceita" as "aceita" | "não chega" | "resposta perdida", calls: 0 };
  const reply = (doc: Doc) => makeTabPayload({
    revision: `r${server.rev}`, sales_mode: "order", items: [line(doc)], order_notes: doc.notes,
    customer_ref: doc.customer, customer_name: `Cliente ${doc.customer}`, delivery_date: "2099-01-01", fulfillment_type: "delivery",
    delivery_address: "Rua A", delivery_address_structured: { route: "Rua A", delivery_instructions: doc.delivery },
  });
  const call = vi.fn(async (path: string, options?: { body?: Record<string, never> }) => {
    if (path.includes("/tabs/M1/open/")) { server.rev += 1; return reply(server.doc); } // abrir muda a revisão
    if (path.includes("/tabs/M2/open/")) return makeTabPayload({ tab_ref: "M2", tab_display: "M2", session_key: "s2", tab_session_key: "s2" });
    if (!path.includes("/tabs/save/")) return {};
    server.calls += 1;
    const { slow, fate } = server;
    const body = JSON.parse(JSON.stringify(options!.body));
    if (slow) await new Promise((done) => { setTimeout(done, slow / 2); });
    if (fate === "não chega") throw new Error("rede");
    if (body.expected_revision !== `r${server.rev}`) throw { status: 409, data: { detail: "A comanda mudou." } };
    server.rev += 1;
    server.doc = {
      qty: body.items[0].qty, notes: body.order_notes || "", customer: body.customer_ref,
      delivery: body.delivery_address_structured.delivery_instructions, discount: body.items[0].discount?.value || 0,
    };
    const revision = `r${server.rev}`;
    if (slow) await new Promise((done) => { setTimeout(done, slow / 2); });
    if (fate === "resposta perdida") throw new Error("rede");
    return { revision };
  });
  return { server, call };
}

const opened: Array<{ handles: { dispose: () => void } }> = [];
async function openTabOnScreen() {
  const { server, call } = fakeServer();
  let page = 0;
  /** A página: a resposta de uma gravação só chega à página que a mandou. */
  const load = () => {
    const mine = (page += 1);
    const here = <T>(next: () => T) => (mine === page ? next() : new Promise<never>(() => undefined));
    const actionCall = (...args: Parameters<typeof call>) => here(() => call(...args)
      .then((value) => here(() => value), (error) => here(() => Promise.reject(error))));
    return makeSale({ actionCall: actionCall as never });
  };
  const finish = async <T>(gesture: Promise<T>): Promise<T> => {
    let done = false;
    void gesture.finally(() => { done = true; });
    while (!done) await wait(200);
    await nextTick();
    return gesture;
  };
  const h = {
    ...load(), server,
    open: (ref: string): Promise<unknown> => finish(h.sale.openTab(ref, { drawerChecked: true })),
    deliveries: () => finish(h.sale.leaveForDeliveries(() => undefined)),
    /** Recarrega a página: a comanda volta como estava na tela. */
    async reload(story: string[]) {
      story.push("recarrega");
      const before = h.screen();
      h.handles.dispose();
      Object.assign(h, load());
      await wait(300);
      if (h.sale.cart.tabRef !== "M1") await h.open("M1");
      expect(h.screen(), `a página voltou diferente: ${story.join(" | ")}`).toEqual(before);
    },
    put(field: keyof Doc, value: string | number) {
      const { cart } = h.sale;
      if (field === "qty") cart.items[0]!.qty = value as number;
      else if (field === "notes") cart.orderNotes = value as string;
      else if (field === "customer") Object.assign(cart, { customerRef: value, customerName: `Cliente ${value}` });
      else if (field === "delivery") cart.deliveryInstructions = value as string;
      else cart.items[0]!.discount = value ? { type: "percent", value: value as number, reason: "cortesia" } : undefined;
    },
    screen: (): Doc => {
      const { cart, cart: { items: [item] } } = h.sale;
      return { qty: item!.qty, notes: cart.orderNotes, customer: cart.customerRef, delivery: cart.deliveryInstructions, discount: item!.discount?.value || 0 };
    },
  };
  opened.push(h);
  await h.open("M1");
  expect(h.screen()).toEqual(START);
  return h;
}

const DOORS = ["trocar de comanda", "Entregas"] as const;
/** Sai pela porta: o servidor fica com a tela, ou a saída parou, avisou e a tela está inteira. */
async function leave(h: Awaited<ReturnType<typeof openTabOnScreen>>, story: string, door: typeof DOORS[number] = "trocar de comanda") {
  const before = h.screen();
  vi.mocked(toast.error).mockClear();
  if (door !== "Entregas") await h.open("M2");
  const left = door === "Entregas" ? (await h.deliveries()) !== null : h.sale.cart.tabRef === "M2";
  if (left) await wait(10_000); // o que ainda estava a caminho chega
  if (left) expect(h.server.doc, `saiu calado: ${story}`).toEqual(before);
  else {
    expect(h.screen(), `a tela mudou: ${story}`).toEqual(before);
    expect(vi.mocked(toast.error).mock.calls.map((c) => String(c[0])).join(), `não saiu e não avisou: ${story}`).toContain("na comanda M1 não foi salvo");
  }
  return left;
}

beforeEach(() => { vi.useFakeTimers(); localStorage.clear(); });
afterEach(() => { opened.splice(0).forEach((h) => h.handles.dispose()); vi.clearAllTimers(); vi.useRealTimers(); });

/** Grava um valor, põe outro devagar e, com ele a caminho, corrige: para `last`, ou de volta ao gravado. */
async function correctInFlight(field: keyof Doc, last: string | number = VALUES[field][1]!, slow = 2000) {
  const h = await openTabOnScreen();
  h.put(field, VALUES[field][1]!);
  await wait(1300);
  h.server.slow = slow;
  h.put(field, VALUES[field][0]!);
  await wait(1300);
  h.put(field, last);
  await nextTick();
  return h;
}

describe("trocar de comanda com gravação a caminho", () => {
  const CORRECTIONS = [...FIELDS.map((field) => [field, VALUES[field][1]!] as const), ["delivery", ""] as const];
  it.each(CORRECTIONS)("revisor: %s corrigido para '%s' com outro valor a caminho, e a Caixa troca", async (field, last) => {
    expect(await leave(await correctInFlight(field, last), field)).toBe(true);
  });

  it("revisor: recarregada depois da nossa gravação e antes da próxima, a correção volta", async () => {
    const h = await correctInFlight("qty");
    await wait(1000);
    expect(h.server.doc.qty).toBe(1);
    await h.reload(["volta a 3"]);
  });

  it("parada na comanda, a volta ao valor de antes também chega ao servidor", async () => {
    const h = await correctInFlight("qty", 3, 6000);
    await wait(20_000);
    expect(h.server.doc).toEqual(h.screen());
  });

  it.each(DOORS)("150 sequências sorteadas, saída: %s", async (door) => {
    const seen = { left: 0, stayed: 0, inFlight: 0 };
    for (let seed = 1; seed <= 150; seed += 1) {
      let state = seed * 7919;
      const pick = <T>(options: readonly T[]): T => {
        state = (state * 48_271) % 2_147_483_647;
        return options[(state >>> 9) % options.length]!;
      };
      const h = await openTabOnScreen();
      const story = [`semente ${seed}`];
      for (let visit = 0; visit < 3; visit += 1) {
        for (let step = 0; step < 6; step += 1) {
          h.server.slow = pick([0, 400, 2000, 7000]);
          h.server.fate = pick(["aceita", "aceita", "aceita", "não chega", "resposta perdida"]);
          const field = pick(FIELDS);
          const value = pick<string | number>(VALUES[field]);
          const pause = pick([0, 0, 300, 1300, 3000]);
          story.push(`${field}=${value} (${h.server.fate}, ${h.server.slow} ms), espera ${pause}`);
          h.put(field, value);
          await (pause ? wait(pause) : nextTick());
          if (pick([true, false, false, false, false])) await h.reload(story);
        }
        const [sent, rev] = [h.server.calls, h.server.rev];
        const left = await leave(h, story.join(" | "), door);
        seen[left ? "left" : "stayed"] += 1;
        if (left && h.server.rev > rev && h.server.calls === sent) seen.inFlight += 1;
        if (!left) break;
        // Outra estação mexe na M1 enquanto a Caixa está fora dela.
        h.server.doc = { ...h.server.doc, qty: pick(VALUES.qty), notes: pick(VALUES.notes) };
        h.server.rev += 1;
        await h.open("M1");
        story.push("reabriu");
      }
      vi.clearAllTimers();
      localStorage.clear();
    }
    expect(Math.min(seen.left, seen.stayed, seen.inFlight), JSON.stringify(seen)).toBeGreaterThan(10);
  }, 60_000);
});
