// Uma regra para a comanda (DEV-2026-2076): o servidor diz a revisão; a tela e o rascunho guardam sobre qual estão.
// Trocar de comanda, sair às Entregas ou recarregar, em qualquer ponto e com outra estação no meio: o que a Caixa lançou está
// no servidor, está na tela, ou a tela disse o que ficou de fora. E nada passa por cima da outra estação.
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
const off = (value: number) => (value ? { type: "percent", value, reason: "cortesia" } : undefined);
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);
const later = (ms: number) => (ms ? new Promise((done) => { setTimeout(done, ms); }) : undefined);
const DOORS = ["trocar de comanda", "Entregas"] as const;
const finish = async <T>(gesture: Promise<T>): Promise<T> => {
  let done = false;
  void gesture.finally(() => { done = true; });
  while (!done) await wait(200);
  await nextTick();
  return gesture;
};
const said = (kind: "warning" | "error") => vi.mocked(toast[kind]).mock.calls.map((args) => String(args[0])).join();

/** A comanda M1 no servidor. Cada gravação leva `slow` ms: chega na metade e responde no fim. */
function fakeServer() {
  const server = { doc: START, rev: 1, before: "", slow: 0, fate: "aceita" as "aceita" | "não chega" | "resposta perdida", calls: 0 };
  const history: Record<string, Doc> = {};
  const sent: Partial<Record<keyof Doc, string>> = {}; // o campo que uma gravação levou mudado, e de que revisão ela partiu
  const commit = (doc: Partial<Doc>) => {
    server.doc = { ...server.doc, ...doc };
    server.rev += 1;
    history[`r${server.rev}`] = server.doc;
  };
  const call = async (path: string, options?: { body?: Record<string, never> }) => {
    if (path.includes("/tabs/M1/open/")) {
      server.before = `r${server.rev}`;
      commit({}); // abrir também grava
      const { doc } = server;
      return makeTabPayload({
        revision: `r${server.rev}`, revision_before: server.before, sales_mode: "order", order_notes: doc.notes,
        items: [{ line_id: "L1", sku: "PAO", name: "Pão", price_q: 500, notes: "", fired: false, qty: doc.qty, discount: off(doc.discount) }],
        customer_ref: doc.customer, customer_name: `Cliente ${doc.customer}`, delivery_date: "2099-01-01", fulfillment_type: "delivery",
        delivery_address: "Rua A", delivery_address_structured: { route: "Rua A", delivery_instructions: doc.delivery },
      });
    }
    if (path.includes("/tabs/M2/open/")) return makeTabPayload({ tab_ref: "M2", tab_display: "M2", session_key: "s2", tab_session_key: "s2" });
    if (!path.includes("/tabs/save/")) return {};
    server.calls += 1;
    const { slow, fate } = server;
    const body = JSON.parse(JSON.stringify(options!.body));
    const doc: Doc = {
      qty: body.items[0].qty, notes: body.order_notes || "", customer: body.customer_ref,
      delivery: body.delivery_address_structured.delivery_instructions, discount: body.items[0].discount?.value || 0,
    };
    for (const field of FIELDS) if (doc[field] !== history[body.expected_revision]![field]) sent[field] = body.expected_revision;
    await later(slow / 2);
    if (fate === "não chega") throw new Error("rede");
    if (body.expected_revision !== `r${server.rev}`) throw { status: 409, data: { detail: "A comanda mudou." } };
    commit(doc);
    const accepted = { revision: `r${server.rev}` };
    await later(slow / 2);
    if (fate === "resposta perdida") throw new Error("rede");
    return accepted;
  };
  return { server, history, sent, commit, call };
}

const opened: Array<{ handles: { dispose: () => void } }> = [];
async function openTabOnScreen() {
  const { server, history, sent, commit, call } = fakeServer();
  let page = 0;
  /** A página: a resposta de uma gravação só chega à página que a mandou. */
  const load = () => {
    const mine = (page += 1);
    const here = <T>(next: () => T) => (mine === page ? next() : new Promise<never>(() => undefined));
    const actionCall = (...args: Parameters<typeof call>) => here(() => call(...args)
      .then((value) => here(() => value), (error) => here(() => Promise.reject(error))));
    return makeSale({ actionCall: actionCall as never });
  };
  /** A tela de agora e os campos que a Caixa mexeu nela desde a revisão em que está. */
  const typed = () => {
    const [before, known] = [h.screen(), h.sale.cart.expectedRevision];
    return { before, known, mine: FIELDS.filter((field) => before[field] !== history[known]![field] || sent[field] === known) };
  };
  const h = {
    ...load(), server, commit,
    open: (ref: string): Promise<unknown> => finish(h.sale.openTab(ref, { drawerChecked: true })),
    async put(field: keyof Doc, value: string | number) {
      const { cart } = h.sale;
      if (field === "qty") cart.items[0]!.qty = value as number;
      else if (field === "notes") cart.orderNotes = value as string;
      else if (field === "customer") Object.assign(cart, { customerRef: value, customerName: `Cliente ${value}` });
      else if (field === "delivery") cart.deliveryInstructions = value as string;
      else cart.items[0]!.discount = off(value as number);
      await nextTick();
    },
    screen: (): Doc => {
      const { cart, cart: { items: [item] } } = h.sale;
      return { qty: item!.qty, notes: cart.orderNotes, customer: cart.customerRef, delivery: cart.deliveryInstructions, discount: item!.discount?.value || 0 };
    },
    /** Sai pela porta: o servidor fica com o que se lançou, ou a saída parou, avisou e a tela está inteira. */
    async leave(story = "", door: typeof DOORS[number] = "trocar de comanda"): Promise<boolean> {
      const { before, mine } = typed();
      vi.mocked(toast.error).mockClear();
      const away = door === "Entregas" && await finish(h.sale.leaveForDeliveries(() => undefined)) !== null;
      if (away) { // a janela dá lugar ao Gestor: a página acaba aqui, e só o que já foi enviado chega
        h.handles.dispose();
        Object.assign(h, load());
      } else if (door !== "Entregas") await h.open("M2");
      if (!away && h.sale.cart.tabRef !== "M2") {
        expect(h.screen(), `a tela mudou: ${story}`).toEqual(before);
        expect(said("error"), `não saiu e não avisou: ${story}`).toContain("na comanda M1 não foi salvo");
        return false;
      }
      await wait(10_000); // o que ainda estava a caminho chega
      for (const field of mine) expect(server.doc[field], `saiu calado, ${field}: ${story}`).toBe(before[field]);
      return true;
    },
    /** Recarrega a página: na mesma revisão a tela volta; em outra vale o servidor, e a tela diz o que faltou. */
    async reload(story = ""): Promise<boolean> {
      const { before, known, mine } = typed();
      h.handles.dispose();
      vi.mocked(toast.warning).mockClear();
      Object.assign(h, load());
      await wait(300);
      if (h.sale.cart.tabRef !== "M1") await h.open("M1");
      const theirs = history[server.before]!;
      const same = server.before === known;
      expect(h.screen(), `${same ? "mesma revisão, a tela volta" : "outra revisão, vale o servidor"}: ${story}`).toEqual(same ? before : theirs);
      if (same) return true;
      const words: Record<keyof Doc, string> = {
        qty: `${before.qty} Pão`, discount: `${before.qty} Pão`, notes: before.notes || "observação: nenhuma",
        customer: `cliente Cliente ${before.customer}`, delivery: before.delivery || "entrega",
      };
      for (const field of mine) if (before[field] !== theirs[field]) expect(said("warning"), `perdeu ${field} calado: ${story}`).toContain(words[field]);
      return false;
    },
  };
  opened.push(h);
  await h.open("M1");
  expect(h.screen()).toEqual(START);
  return h;
}

beforeEach(() => { vi.useFakeTimers(); localStorage.clear(); vi.clearAllMocks(); });
afterEach(() => { opened.splice(0).forEach((h) => h.handles.dispose()); vi.clearAllTimers(); vi.useRealTimers(); });

/** Grava um valor, põe outro devagar e, com ele a caminho, corrige: para `last`, ou de volta ao gravado. */
async function correctInFlight(field: keyof Doc, last: string | number = VALUES[field][1]!, slow = 2000) {
  const h = await openTabOnScreen();
  await h.put(field, VALUES[field][1]!);
  await wait(1300);
  h.server.slow = slow;
  await h.put(field, VALUES[field][0]!);
  await wait(1300);
  await h.put(field, last);
  return h;
}

describe("trocar de comanda com gravação a caminho", () => {
  const CORRECTIONS = [...FIELDS.map((field) => [field, VALUES[field][1]!] as const), ["delivery", ""] as const];
  it.each(CORRECTIONS)("revisor: %s corrigido para '%s' com outro valor a caminho, e a Caixa troca", async (field, last) => {
    expect(await (await correctInFlight(field, last)).leave(field)).toBe(true);
  });

  it("parada na comanda, a volta ao valor de antes também chega ao servidor", async () => {
    const h = await correctInFlight("qty", 3, 6000);
    await wait(20_000);
    expect(h.server.doc).toEqual(h.screen());
  });
});

describe("recarregar a página com algo por gravar", () => {
  it("revisor: voltou a 3 com o 1 a caminho, a resposta chegou, e a tela volta com 3", async () => {
    const h = await correctInFlight("qty", 3);
    await wait(2000);
    expect(h.server.doc.qty).toBe(1);
    expect(await h.reload()).toBe(true);
    expect(h.screen().qty).toBe(3);
  });

  it("revisor: corrigiu para 3 durante a gravação do 1, o servidor confirmou o 1, e a tela volta com 3", async () => {
    const h = await openTabOnScreen();
    h.server.slow = 2000;
    await h.put("qty", 1);
    await wait(1300);
    await h.put("qty", 3);
    await wait(2000);
    expect(h.server.doc.qty).toBe(1);
    expect(await h.reload()).toBe(true);
    expect(h.screen().qty).toBe(3);
  });

  it("revisor: só a observação mudou, e ela volta", async () => {
    const h = await openTabOnScreen();
    await h.put("notes", "sem cebola");
    expect(await h.reload()).toBe(true);
    await wait(5000);
    expect(h.server.doc.notes).toBe("sem cebola");
  });

  it("revisor: recusada a nossa gravação, a observação da outra estação fica, e a tela diz o que faltou", async () => {
    const h = await openTabOnScreen();
    h.server.slow = 3000;
    await h.put("qty", 1);
    await wait(1300);
    await h.put("qty", 3);
    h.commit({ qty: 1, notes: "sem cebola" });
    await wait(2100);
    expect(await h.reload()).toBe(false);
    await wait(5000);
    expect(h.server.doc).toEqual({ ...START, qty: 1, notes: "sem cebola" });
  });

  it("revisor: o desconto que a outra estação deu na mesma quantidade não some", async () => {
    const h = await openTabOnScreen();
    await h.put("qty", 3);
    h.commit({ qty: 3, discount: 10 });
    expect(await h.reload()).toBe(false);
    await wait(5000);
    expect(h.server.doc).toEqual({ ...START, qty: 3, discount: 10 });
  });
});

it.each(DOORS)("150 sequências de duas estações: %s e recarga em qualquer ponto", async (door) => {
  const seen = { left: 0, stayed: 0, inFlight: 0, back: 0, theirs: 0 };
  for (let seed = 1; seed <= 150; seed += 1) {
    let state = seed * 7919;
    const pick = <T>(options: readonly T[]): T => {
      state = (state * 48_271) % 2_147_483_647;
      return options[(state >>> 9) % options.length]!;
    };
    const h = await openTabOnScreen();
    const story = [`semente ${seed}`];
    for (let step = 0; step < 18; step += 1) {
      h.server.slow = pick([0, 400, 2000, 7000]);
      h.server.fate = pick(["aceita", "aceita", "aceita", "não chega", "resposta perdida"]);
      const [who, field] = [pick(["Caixa", "Caixa", "Caixa", "Caixa", "outra"]), pick(FIELDS)];
      const [value, pause] = [pick<string | number>(VALUES[field]), pick([0, 0, 300, 1300, 3000])];
      story.push(`${who} ${field}=${value} (${h.server.fate}, ${h.server.slow} ms), espera ${pause}`);
      if (who === "outra") h.commit({ [field]: value });
      else await h.put(field, value);
      if (pause) await wait(pause);
      const next = pick(["segue", "segue", "segue", "recarrega", "troca"]);
      if (next === "segue") continue;
      story.push(next);
      if (next === "recarrega") {
        seen[await h.reload(story.join(" | ")) ? "back" : "theirs"] += 1;
        continue;
      }
      const [sent, rev] = [h.server.calls, h.server.rev];
      const left = await h.leave(story.join(" | "), door);
      seen[left ? "left" : "stayed"] += 1;
      if (left && h.server.rev > rev && h.server.calls === sent) seen.inFlight += 1;
      if (!left) break;
      await h.open("M1");
    }
    vi.clearAllTimers();
    localStorage.clear();
  }
  expect(Math.min(...Object.values(seen)), JSON.stringify(seen)).toBeGreaterThan(10);
}, 60_000);
