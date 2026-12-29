// O rascunho da comanda volta só sobre a revisão em que foi feito (DEV-2026-2072). Página recarregada com gravação a
// caminho e outra estação no meio: a tela volta como estava, ou vale o servidor e ela diz o que não foi gravado.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";

import { makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn(), dismiss: vi.fn() } }));

type Doc = { qty: number; discount: number; notes: string };
const VALUES = { qty: [1, 2, 3], discount: [0, 10], notes: ["", "sem cebola", "bem passado"] };
const FIELDS = Object.keys(VALUES) as Array<keyof Doc>;
const off = (value: number) => (value ? { type: "percent", value, reason: "cortesia" } : undefined);
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);
const later = (ms: number) => new Promise((done) => { setTimeout(done, ms); });
const opened: Array<{ handles: { dispose: () => void } }> = [];

async function openTab() {
  const server = { doc: { qty: 2, discount: 0, notes: "" } as Doc, rev: 1, slow: 0, lost: false, before: "" };
  const history: Record<string, Doc> = {};
  const sent: Partial<Record<keyof Doc, string>> = {}; // o campo que uma gravação levou mudado, e de que revisão ela partiu
  const commit = (doc: Partial<Doc>) => {
    server.doc = { ...server.doc, ...doc };
    server.rev += 1;
    history[`r${server.rev}`] = server.doc;
  };
  const call = async (path: string, options?: { body?: Record<string, never> }) => {
    if (path.includes("/open/")) {
      server.before = `r${server.rev}`;
      commit({}); // abrir também grava
      return makeTabPayload({
        revision: `r${server.rev}`, revision_before: server.before, order_notes: server.doc.notes,
        items: [{ line_id: "L1", sku: "PAO", name: "Pão Francês", price_q: 500, notes: "", fired: false, qty: server.doc.qty, discount: off(server.doc.discount) }],
      });
    }
    if (!path.includes("/tabs/save/")) return {};
    const { slow, lost } = server;
    const body = JSON.parse(JSON.stringify(options!.body));
    const doc: Doc = { qty: body.items[0].qty, discount: body.items[0].discount?.value || 0, notes: body.order_notes || "" };
    for (const field of FIELDS) if (doc[field] !== history[body.expected_revision]![field]) sent[field] = body.expected_revision;
    await later(slow / 2);
    if (body.expected_revision !== `r${server.rev}`) throw { status: 409, data: { detail: "A comanda mudou." } };
    commit(doc);
    const accepted = { revision: `r${server.rev}` };
    await later(slow / 2);
    if (lost) throw new Error("rede");
    return accepted;
  };
  let page = 0;
  /** A página: a resposta de uma gravação só chega à página que a mandou. */
  const load = () => {
    const mine = (page += 1);
    const here = <T>(next: () => T) => (mine === page ? next() : new Promise<never>(() => undefined));
    const actionCall = (...args: Parameters<typeof call>) => here(() => call(...args)
      .then((value) => here(() => value), (error) => here(() => Promise.reject(error))));
    return makeSale({ actionCall: actionCall as never });
  };
  const h = {
    ...load(), server, commit,
    async open() { void h.sale.openTab("M1", { drawerChecked: true }); await wait(300); },
    async put(field: keyof Doc, value: string | number) {
      const { cart } = h.sale;
      if (field === "notes") cart.orderNotes = value as string;
      else Object.assign(cart.items[0]!, { [field]: field === "qty" ? value : off(value as number) });
      await nextTick();
    },
    screen: (): Doc => {
      const { cart, cart: { items: [item] } } = h.sale;
      return { qty: item!.qty, discount: item!.discount?.value || 0, notes: cart.orderNotes };
    },
    async reload(story = ""): Promise<void> {
      const [before, known] = [h.screen(), h.sale.cart.expectedRevision];
      h.handles.dispose();
      vi.mocked(toast.warning).mockClear();
      Object.assign(h, load());
      await wait(300);
      if (h.sale.cart.tabRef !== "M1") await h.open();
      const told = vi.mocked(toast.warning).mock.calls.map((args) => String(args[0])).join();
      if (server.before === known) return expect(h.screen(), `mesma revisão, a tela volta: ${story}`).toEqual(before);
      const theirs = history[server.before]!;
      expect(h.screen(), `outra revisão, vale o servidor: ${story}`).toEqual(theirs);
      for (const field of FIELDS) {
        if (before[field] === theirs[field] || (before[field] === history[known]![field] && sent[field] !== known)) continue;
        expect(told, `perdeu ${field} calado: ${story}`).toContain(field === "notes" ? before.notes || "observação: nenhuma" : `${before.qty} Pão Francês`);
      }
    },
  };
  opened.push(h);
  await h.open();
  return h;
}

beforeEach(() => { vi.useFakeTimers(); localStorage.clear(); });
afterEach(() => { opened.splice(0).forEach((h) => h.handles.dispose()); vi.clearAllTimers(); vi.useRealTimers(); });

it("revisor: recusada a nossa gravação, a observação da outra estação fica, e a tela diz o que faltou", async () => {
  const h = await openTab();
  h.server.slow = 3000;
  await h.put("qty", 1);
  await wait(1300);
  await h.put("qty", 3);
  h.commit({ qty: 1, notes: "sem cebola" });
  await wait(2100);
  await h.reload();
  await wait(5000);
  expect(h.server.doc).toEqual({ qty: 1, discount: 0, notes: "sem cebola" });
});

it("revisor: o desconto que a outra estação deu na mesma quantidade não some", async () => {
  const h = await openTab();
  await h.put("qty", 3);
  h.commit({ qty: 3, discount: 10 });
  await h.reload();
  await wait(5000);
  expect(h.server.doc).toEqual({ qty: 3, discount: 10, notes: "" });
});

it("150 sequências de duas estações, com a página recarregada no meio", async () => {
  for (let seed = 1; seed <= 150; seed += 1) {
    let state = seed * 7919;
    const pick = <T>(options: readonly T[]): T => {
      state = (state * 48_271) % 2_147_483_647;
      return options[(state >>> 9) % options.length]!;
    };
    const h = await openTab();
    const story = [`semente ${seed}`];
    for (let step = 0; step < 12; step += 1) {
      Object.assign(h.server, { slow: pick([0, 400, 2000, 7000]), lost: pick([false, false, true]) });
      const [who, field] = [pick(["Caixa", "Caixa", "Caixa", "outra"]), pick(FIELDS)];
      const [value, pause] = [pick<string | number>(VALUES[field]), pick([0, 300, 1300, 3000])];
      story.push(`${who} ${field}=${value}, espera ${pause} (${h.server.slow} ms, perdida ${h.server.lost})`);
      if (who === "outra") h.commit({ [field]: value });
      else await h.put(field, value);
      if (pause) await wait(pause);
      if (pick([true, false, false])) await h.reload(story.join(" | "));
    }
    await h.reload(story.join(" | "));
    vi.clearAllTimers();
    localStorage.clear();
  }
}, 60_000);
