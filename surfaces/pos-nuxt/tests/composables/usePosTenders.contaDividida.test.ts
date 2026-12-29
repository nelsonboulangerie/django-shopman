// A conta dividida é uma lista de partes: o que cada pessoa deve, o que ela deu e o troco dela.
// A cada toque a tabela confere: as partes somam o total, o dinheiro fecha, nada fica negativo.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { describe, expect, it, vi } from "vitest";
import { reactive } from "vue";
import { toast } from "vue-sonner";
import PosPaymentWorkspace from "~/components/PosPaymentWorkspace.vue";
import { usePosTenders } from "~/composables/usePosTenders";
import type { POSSplitBill } from "~/types/pos";
import { formatBRL } from "~/utils/posIntent";
import { workspaceProps } from "../support/paymentWorkspaceProps";

vi.mock("vue-sonner", async (original) => ({ ...(await original<typeof import("vue-sonner")>()), toast: { info: vi.fn() } }));

// Pelo glob, a árvore de antes (sem o arquivo) reprova na conta, e não no import.
const [tab] = Object.values(import.meta.glob<typeof import("~/presentation/splitBill")>("../../app/presentation/splitBill.ts", { eager: true }));
function bill(totalQ: number, people = 0, saved?: POSSplitBill) {
  const from = tab?.splitFromTab(saved, "terminal");
  const state = reactive({ totalQ, lines: from?.paymentTenders ?? [], owed: from?.splitOwedQ ?? [] });
  const pay = usePosTenders({ tenders: () => state.lines, splitOwed: () => state.owed, totalQ: () => state.totalQ, totalStatus: () => "confirmed", totalPendingMessage: () => "", collection: () => "terminal" });
  if (people) pay.setSplitCount(people);
  if (!saved) expect(state.owed).toHaveLength(people);
  return { state, pay };
}
type Bill = ReturnType<typeof bill>;
const sum = (values: number[]) => values.reduce((all, value) => all + value, 0);
const owed = ({ state }: Bill) => [...state.owed];

/** O que vale sempre, a cada toque. As contas saem das linhas lançadas, não da tela. */
function check({ state, pay }: Bill, at: string) {
  const parts = pay.splitParts.value;
  const received = sum(state.lines.map((line) => line.amount_q));
  const [change, missing, excess] = (["changeQ", "missingQ", "excessQ"] as const).map((key) => sum(parts.map((part) => part[key]))) as [number, number, number];
  expect([at, sum(parts.map((part) => part.owedQ))]).toEqual([at, state.totalQ]);
  expect([at, sum(parts.map((part) => part.paidQ))]).toEqual([at, received]);
  expect([at, Math.min(...parts.flatMap((part) => [part.owedQ, part.missingQ, part.changeQ, part.excessQ]))]).toEqual([at, expect.toSatisfy((least: number) => least >= 0)]);
  expect([at, change + excess - missing]).toEqual([at, received - state.totalQ]);
  expect([at, pay.paymentRemainingQ.value, pay.paymentChangeQ.value, pay.paymentCovered.value]).toEqual([at, missing, change, missing === 0 && received > 0]);
  expect([at, pay.splitPaidCount.value <= parts.length]).toEqual([at, true]);
  if (missing) expect([at, pay.splitNote.value]).toEqual([at, expect.stringContaining(`pessoa ${parts.findIndex((part) => part.missingQ > 0) + 1} de ${parts.length}`)]);
}

/** Como a pessoa da vez paga a parte dela: o troco esperado, e se o último toque a completou. */
const WAYS: Record<string, { changeQ: number; pay: (pay: Bill["pay"], shareQ: number) => void }> = {
  exato: { changeQ: 0, pay: (pay) => pay.addTender("credit") },
  "nota maior": { changeQ: 800, pay: (pay, shareQ) => { pay.addTender("cash"); pay.tenderAdd(shareQ + 800); } },
  "nota menor": { changeQ: 400, pay: (pay, shareQ) => { pay.addTender("cash"); pay.tenderAdd(shareQ - 100); pay.addTender("cash"); pay.tenderAdd(500); } },
  misto: { changeQ: 0, pay: (pay, shareQ) => { pay.addTender("cash"); pay.tenderAdd(shareQ - 200); pay.addTender("pix"); pay.tenderDigit("2"); } },
};
const EVENTS: Record<string, (now: Bill) => Bill> = {
  "sai e volta à comanda": (now) => bill(now.state.totalQ, 0, JSON.parse(JSON.stringify(tab!.splitToTab(now.pay.splitParts.value)))),
  "desfaz um pagamento": (now) => { now.pay.removeTender(now.state.lines.length - 1); return now; },
  "põe um item": (now) => { now.state.totalQ += 1201; now.pay.settleSplitTotal(); return now; },
  "tira um item": (now) => { now.state.totalQ -= 200; now.pay.settleSplitTotal(); return now; },
};

describe.each([2, 3, 4])("%i pessoas", (people) => {
  describe.each(Object.keys(WAYS))("%s", (way) => {
    it.each(Object.keys(EVENTS))("%s, depois de cada pessoa", (event) => {
      for (const totalQ of [3600, 1000, 9945, 1001]) for (let after = 0; after < people; after += 1) {
        let now = bill(totalQ, people);
        const at = `${totalQ} em ${people}, ${way}, ${event} depois da pessoa ${after + 1}`;
        check(now, at);
        for (let person = 0; person <= after; person += 1) {
          const shareQ = owed(now)[person]!;
          expect([at, now.pay.splitNextShareQ.value]).toEqual([at, shareQ]);
          WAYS[way]!.pay(now.pay, shareQ);
          check(now, at);
          expect([at, now.pay.splitParts.value[person]!.changeQ, now.pay.splitPaidCount.value]).toEqual([at, WAYS[way]!.changeQ, person + 1]);
        }
        const lines = () => now.state.lines.map((line) => [line.method, line.amount_q, line._part]);
        const [before, linesBefore] = [owed(now), lines()];
        now = EVENTS[event]!(now);
        check(now, at);
        // Quem já pagou continua devendo o mesmo; só com todos pagos a diferença tem de ser de alguém.
        if (after < people - 1) expect([at, owed(now).slice(0, after)]).toEqual([at, before.slice(0, after)]);
        if (event === "sai e volta à comanda") expect([at, owed(now), lines()]).toEqual([at, before, linesBefore]);
        for (let guard = 0; !now.pay.paymentCovered.value && guard <= people; guard += 1) now.pay.addTender("debit");
        check(now, at);
        expect([at, now.pay.paymentCovered.value, now.pay.splitPaidCount.value]).toEqual([at, true, people]);
      }
    });
  });
});

describe("a parte de cada um", () => {
  it("os centavos que sobram ficam com as últimas pessoas, um para cada", () => {
    expect([bill(1000, 3), bill(1001, 3), bill(9945, 4)].map(owed)).toEqual([[333, 333, 334], [333, 334, 334], [2486, 2486, 2486, 2487]]);
  });

  it("nota menor completada em outra forma é a mesma pessoa, e a seguinte paga a parte inteira", () => {
    const now = bill(3600, 3);
    now.pay.tenderAdd(1000);
    expect(now.pay.splitNote.value).toBe(`Peça mais ${formatBRL(200)} · pessoa 1 de 3`);
    now.pay.addTender("pix");
    now.pay.tenderDigit("2");
    now.pay.addTender("credit");
    expect([now.state.lines[2]!.amount_q, now.pay.splitNote.value]).toEqual([1200, `Peça ${formatBRL(1200)} · pessoa 3 de 3`]);
  });

  it("digitar diz quanto a pessoa paga: o resto se divide, e a nota que vem depois dá troco disso", () => {
    const now = bill(3600, 3);
    now.pay.addTender("cash");
    now.pay.tenderDigit("6");
    expect(owed(now)).toEqual([600, 1500, 1500]);
    now.pay.tenderAdd(1000);
    expect([owed(now), now.pay.paymentChangeQ.value]).toEqual([[600, 1500, 1500], 400]);
    now.pay.tenderExact();
    expect([owed(now), now.pay.paymentChangeQ.value]).toEqual([[1200, 1200, 1200], 0]);
  });

  it("quem digita a menos sem mais ninguém a pagar continua devendo", () => {
    const now = bill(3600, 2);
    ["credit", "credit"].forEach(now.pay.addTender);
    now.pay.tenderDigit("5");
    expect([owed(now), now.pay.splitNote.value]).toEqual([[1800, 1800], `Peça mais ${formatBRL(1300)} · pessoa 2 de 2`]);
  });

  it("dividir depois de alguém ter pago: o que já entrou é da primeira pessoa", () => {
    const cash = bill(3600);
    cash.pay.tenderAdd(5000);
    cash.pay.setSplitCount(3);
    expect([owed(cash), cash.pay.paymentRemainingQ.value, cash.pay.paymentChangeQ.value]).toEqual([[1200, 1200, 1200], 2400, 3800]);
    const card = bill(3600);
    card.pay.addTender("credit");
    ["2", "0"].forEach(card.pay.tenderDigit);
    card.pay.setSplitCount(3);
    expect(owed(card)).toEqual([2000, 800, 800]); // no cartão não há troco: quem passou 20 pagou 20
    card.pay.addTender("credit");
    card.pay.setSplitCount(2);
    expect([owed(card).length, vi.mocked(toast.info).mock.lastCall?.[0]]).toEqual([3, expect.stringContaining("Para dividir em 2, remova um pagamento")]);
  });

  it("a conta muda com alguém já pago: a tela diz, e diz quanto pedir", () => {
    const now = bill(3600, 3);
    now.pay.addTender("credit");
    now.state.totalQ = 4800;
    now.pay.settleSplitTotal();
    expect(owed(now)).toEqual([1200, 1800, 1800]);
    expect(vi.mocked(toast.info).mock.lastCall).toEqual([expect.stringContaining(formatBRL(4800)), { description: `Quem já pagou fica como está. Peça ${formatBRL(1800)} · pessoa 2 de 3.` }]);
  });
});

describe("na tela", () => {
  async function screen({ state, pay }: Bill) {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: workspaceProps({ review: { total_q: state.totalQ, total_display: formatBRL(state.totalQ), subtotal_q: state.totalQ }, paymentTenders: [...state.lines], selectedTenderIndex: pay.selectedTenderIndex.value, paymentTotalQ: state.totalQ,
      paymentRemainingQ: pay.paymentRemainingQ.value, paymentChangeQ: pay.paymentChangeQ.value, paymentCovered: pay.paymentCovered.value, splitParts: pay.splitParts.value, splitCount: pay.splitCount.value, splitPaidCount: pay.splitPaidCount.value, splitNote: pay.splitNote.value }) });
    const hero = wrapper.find("[data-pos-total]");
    const seen = { label: hero.attributes("aria-label"), hero: hero.text(), first: wrapper.find('[aria-label="Avisos"] li').text(), remaining: wrapper.text().includes("Restante") };
    wrapper.unmount();
    return seen;
  }
  it("mostra a pessoa da vez: o troco dela, e quanto pedir à próxima no topo da coluna", async () => {
    const now = bill(3600, 3);
    expect((await screen(now)).first).toContain(`Peça ${formatBRL(1200)} · pessoa 1 de 3`);
    now.pay.tenderAdd(2000);
    expect(await screen(now)).toEqual({ label: "Troco", hero: expect.stringContaining(formatBRL(800)), first: expect.stringContaining(`Peça ${formatBRL(1200)} · pessoa 2 de 3`), remaining: true });
    now.pay.addTender("cash");
    now.pay.tenderAdd(1000);
    const second = await screen(now); // o troco da primeira não volta na vez da segunda
    expect([second.label, second.hero.includes(formatBRL(800)), second.first]).toEqual([expect.not.stringContaining("Troco"), false, expect.stringContaining(`Peça mais ${formatBRL(200)} · pessoa 2 de 3`)]);
    ["pix", "credit"].forEach(now.pay.addTender);
    expect(await screen(now)).toMatchObject({ label: "Troco", hero: expect.stringContaining(formatBRL(800)), remaining: false }); // a tela aprovada
  });

  it("cartão acima da parte trava e diz: não há troco para ele", async () => {
    const now = bill(2400, 2);
    ["credit", "credit"].forEach(now.pay.addTender);
    now.state.totalQ = 2000;
    now.pay.settleSplitTotal();
    expect((await screen(now)).first).toContain(`${formatBRL(400)} acima da parte`);
  });
});
