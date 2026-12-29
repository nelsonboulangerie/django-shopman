// A conta dividida é uma lista de partes. A cada toque: as partes somam o total, e ninguém paga a parte de outro.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { expect, it } from "vitest";
import { reactive } from "vue";
import PosPaymentWorkspace from "~/components/PosPaymentWorkspace.vue";
import { usePosTenders } from "~/composables/usePosTenders";
import type { POSPaymentTenderDraft } from "~/types/pos";
import { formatBRL } from "~/utils/posIntent";
import { workspaceProps } from "../support/paymentWorkspaceProps";
function bill(totalQ: number, people: number) {
  const state = reactive({ totalQ, status: "confirmed" as "confirmed" | "calculating", lines: [] as POSPaymentTenderDraft[] });
  const pay = usePosTenders({ tenders: () => state.lines, totalQ: () => state.totalQ, totalStatus: () => state.status, totalPendingMessage: () => "", collection: () => "terminal" });
  pay.setSplitCount(people);
  return { state, pay };
}
type Bill = ReturnType<typeof bill>;
const read = ({ pay }: Bill, key: "owedQ" | "digitalQ" | "missingQ" | "changeQ" | "excessQ") => (pay.splitParts?.value ?? []).map((part) => part[key]); // `?.`: a árvore de antes reprova na conta
const sum = (values: number[]) => values.reduce((all, value) => all + value, 0);
const note = ({ pay }: Bill, ...bills: number[]) => { pay.addTender("cash"); bills.forEach(pay.tenderAdd); };
const leaveAndReturn = ({ state, pay }: Bill, totalQ = state.totalQ) => { state.status = "calculating"; pay.clearSelection(); Object.assign(state, { totalQ, status: "confirmed" }); };
/** O que vale sempre. O recebido sai das linhas lançadas, e não da lista. */
function check(now: Bill, at: string) {
  const [missing, change, excess, received] = [sum(read(now, "missingQ")), sum(read(now, "changeQ")), sum(read(now, "excessQ")), sum(now.state.lines.map((line) => line.amount_q))];
  expect([at, sum(read(now, "owedQ")), Math.min(0, ...read(now, "owedQ")), received - change - excess + missing]).toEqual([at, now.state.totalQ, 0, now.state.totalQ]);
  expect([at, now.pay.paymentRemainingQ.value, now.pay.paymentChangeQ.value, now.pay.paymentCovered.value]).toEqual([at, missing, change, missing === 0 && now.state.lines.length > 0]);
}
it.each([[1000, [333, 333, 334]], [3601, [1800, 1801]], [9945, [2486, 2486, 2486, 2487]], [1001, [200, 200, 200, 200, 201]]])("%i em %j: os centavos fecham, e nota maior é troco de quem deu", (totalQ, owed) => {
  const now = bill(totalQ, owed.length);
  for (const [person, shareQ] of owed.entries()) {
    expect(now.pay.splitNote.value).toBe(`Peça ${formatBRL(shareQ)} · pessoa ${person + 1} de ${owed.length}`);
    note(now, 5000);
  }
  check(now, "todos");
  expect([read(now, "owedQ"), read(now, "changeQ")]).toEqual([owed, owed.map((shareQ) => 5000 - shareQ)]);
});
it.each<[string, (now: Bill) => void, number[], number[], number]>([ // o que cada um ainda deve, o troco, e quantos já pagaram
  ["R$ 10 e R$ 2 no Pix completam a primeira", (now) => { note(now, 1000); now.pay.addTender("pix"); now.pay.tenderDigit("2"); now.pay.addTender("credit"); }, [0, 0, 1200], [0, 0, 0], 2],
  ["R$ 20 da primeira não ajudam a segunda", (now) => { note(now, 2000); note(now, 1000); }, [0, 200, 1200], [800, 0, 0], 1],
  ["R$ 50 e a divisão refeita", (now) => { note(now, 5000); now.pay.resetSplit(); now.pay.setSplitCount(3); }, [0, 1200, 1200], [3800, 0, 0], 1],
  ["quatro linhas, três pessoas", (now) => { note(now, 1000); ["credit", "credit", "credit"].forEach(now.pay.addTender); }, [0, 0, 0], [0, 0, 0], 3],
  ["sai e volta: a nota ainda troca o valor preenchido sozinho", (now) => { note(now); leaveAndReturn(now); now.pay.selectTender(0); now.pay.tenderAdd(2000); }, [0, 1200, 1200], [800, 0, 0], 1],
  ["no cartão não há troco: quem passa R$ 20 paga R$ 20 (digitou 200 e apagou um zero)", (now) => { now.pay.addTender("credit"); ["2", "0", "0"].forEach(now.pay.tenderDigit); now.pay.tenderBackspace(); now.pay.addTender("pix"); }, [0, 0, 800], [0, 0, 0], 2],
  ["a conta sobe: quem falta reparte", (now) => { note(now, 2000); leaveAndReturn(now, 4800); }, [0, 1800, 1800], [800, 0, 0], 1],
  ["a conta sobe com todos pagos: a tela diz quanto falta", (now) => { note(now, 2000); note(now); note(now); leaveAndReturn(now, 3800); }, [0, 0, 200], [800, 0, 0], 2],
  ["não cabe mais: encolhe da última para a primeira", (now) => { note(now, 2000); note(now); note(now); leaveAndReturn(now, 1500); }, [0, 0, 0], [800, 900, 1200], 3],
  ["cortesia integral: ninguém deve, e o dinheiro volta inteiro", (now) => { note(now, 2000); leaveAndReturn(now, 0); }, [0, 0, 0], [2000, 0, 0], 3],
  ["e a cortesia desfeita: cada um volta à sua parte", (now) => { note(now, 2000); leaveAndReturn(now, 0); leaveAndReturn(now, 3600); }, [0, 1200, 1200], [800, 0, 0], 1],
  ["a conta sobe, e o Exato cobra da primeira a parte dela", (now) => { note(now, 2000); leaveAndReturn(now, 4800); now.pay.selectTender(0); now.pay.tenderExact(); }, [0, 1800, 1800], [0, 0, 0], 1],
  ["e a primeira, redigitada, também não paga o item novo", (now) => { note(now, 2000); leaveAndReturn(now, 4800); now.pay.selectTender(0); ["5", "0"].forEach(now.pay.tenderDigit); }, [0, 1800, 1800], [3800, 0, 0], 1],
])("R$ 36 em 3: %s", (at, act, missing, change, people) => {
  const now = bill(3600, 3);
  act(now);
  check(now, at);
  expect([read(now, "missingQ"), read(now, "changeQ"), now.pay.splitPaidCount.value]).toEqual([missing, change, people]);
});
const facts = (lines: POSPaymentTenderDraft[]) => new Map(lines.flatMap((line) => (line._shareQ === undefined ? [] : [[line._part!, line._shareQ] as const])));
it("500 atendimentos sorteados, 30 toques cada", () => {
  let seed = 20261229;
  const pick = <T>(from: readonly T[]) => from[(seed = (seed * 48271) % 2147483647) % from.length]!;
  for (let round = 0; round < 500; round += 1) {
    const now = bill(pick([3600, 1000, 9945, 1001, 60]), pick([2, 3, 4, 5]));
    const { state: { lines }, pay } = now;
    const acts: Record<string, () => void> = {
      forma: () => pay.addTender(pick(["cash", "pix", "credit"])), nota: () => pay.tenderAdd(pick([200, 500, 1000, 2000, 5000])), digita: () => pay.tenderDigit(pick(["1", "2", "5", "0"])),
      apaga: pay.tenderBackspace, exato: pay.tenderExact, escolhe: () => pay.selectTender(pick([-1, ...lines.keys()])), desfaz: () => { if (lines[pay.selectedTenderIndex.value]) pay.removeTender(pay.selectedTenderIndex.value); },
      sai: () => leaveAndReturn(now), soma: () => leaveAndReturn(now, now.state.totalQ + pick([350, 1201])), tira: () => leaveAndReturn(now, Math.ceil(now.state.totalQ * 0.8)), cortesia: () => { const [totalQ, owed] = [now.state.totalQ, read(now, "owedQ")]; leaveAndReturn(now, 0); check(now, "cortesia"); leaveAndReturn(now, totalQ); expect(read(now, "owedQ")).toEqual(owed); },
      pessoas: () => pay.setSplitCount(pick([2, 3, 4, 5].filter((count) => count !== pay.splitCount.value))),
    };
    for (let step = 0; step < 30; step += 1) {
      const [act, own, before] = [pick([...Object.keys(acts), "forma", "nota"]), lines[pay.selectedTenderIndex.value]?._part, facts(lines)];
      acts[act]!();
      const [at, after, last] = [`sorteio ${round}, toque ${step}: ${act}`, facts(lines), pay.splitCount.value - 1];
      check(now, at);
      // Quem pagou fica com a parte de quando pagou, enquanto couberem todas. Com todos pagos, o que a conta subiu é da última.
      for (const [person, shareQ] of act === "pessoas" ? [] : before) if (person !== own && person !== last && read(now, "digitalQ")[person]! <= shareQ)
        expect([at, person, after.get(person), sum([...after.values()]) > now.state.totalQ ? shareQ : read(now, "owedQ")[person]]).toEqual([at, person, shareQ, shareQ]);
    }
    for (let guard = 0; guard < 6; guard += 1) pay.addTender("debit");
    expect([round, pay.paymentCovered.value, pay.splitPaidCount.value]).toEqual([round, true, pay.splitCount.value]);
  }
});

it("na tela: enquanto se cobra, o troco e o pedido são da pessoa da vez; coberta a conta, o troco é só o da última", async () => {
  const now = bill(3600, 3);
  const screen = async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: workspaceProps({ ...reactive({ ...now.pay }), review: { total_q: 3600, total_display: formatBRL(3600), subtotal_q: 3600 }, paymentTenders: [...now.state.lines] }) });
    return [wrapper.find("[data-pos-total]").text(), wrapper.find('[aria-label="Avisos"] li').text()];
  };
  note(now, 2000);
  expect(await screen()).toEqual([expect.stringContaining(formatBRL(800)), expect.stringContaining(`Peça ${formatBRL(1200)} · pessoa 2 de 3`)]);
  note(now, 1000);
  expect(await screen()).toEqual([expect.not.stringContaining("Troco"), expect.stringContaining(`Peça mais ${formatBRL(200)} · pessoa 2 de 3`)]);
  now.pay.tenderAdd(1000);
  note(now, 2000);
  expect((await screen())[0]).toContain(`pessoa 3 de 3${formatBRL(800)}`);
});
