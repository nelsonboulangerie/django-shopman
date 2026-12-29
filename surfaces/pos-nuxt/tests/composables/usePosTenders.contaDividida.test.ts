// Conta dividida paga em cédula (tela aprovada em 29/12): a nota é o dinheiro entregue. A parte de cada um
// continua a mesma, o que passa é troco, e o que falta é de quem entregou.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { describe, expect, it } from "vitest";
import { reactive } from "vue";
import PosPaymentWorkspace from "~/components/PosPaymentWorkspace.vue";
import { usePosTenders } from "~/composables/usePosTenders";
import type { POSPaymentTenderDraft } from "~/types/pos";
import { formatBRL } from "~/utils/posIntent";
import { workspaceProps } from "../support/paymentWorkspaceProps";

function bill(totalQ: number, people: number) {
  const lines = reactive<POSPaymentTenderDraft[]>([]);
  const pay = usePosTenders({ tenders: () => lines, totalQ: () => totalQ, totalStatus: () => "confirmed", totalPendingMessage: () => "", collection: () => "terminal" as POSPaymentTenderDraft["collection"] });
  pay.setSplitCount(people);
  return { lines, pay };
}
const total = (values: number[]) => values.reduce((sum, value) => sum + value, 0);
/** A parte de cada um: a conta de sempre, sem nenhuma nota no meio. */
function shares(totalQ: number, people: number) {
  const { lines, pay } = bill(totalQ, people);
  for (let person = 0; person < people; person += 1) pay.addTender("card");
  return lines.map((line) => line.amount_q);
}
const PEOPLE = [2, 3, 4, 5];
const NOTES: Record<string, (share: number) => number> = { "igual à parte": (share) => share, "maior que a parte": (share) => share + 800, "maior que a conta": () => 20000, "menor que a parte": (share) => share - 100 };
/** Quem paga em dinheiro: cada posição sozinha, e todos. */
const payers = (people: number) => [...Array.from({ length: people }, (_, index) => [index]), Array.from({ length: people }, (_, index) => index)];

describe.each(PEOPLE)("conta dividida em %i", (people) => {
  it.each(Object.keys(NOTES))("cédula %s: cada um paga a sua parte, em qualquer posição", (kind) => {
    for (const totalQ of [3600, 1000, 9945, 1001]) for (const cash of payers(people)) for (const straight of cash.includes(0) ? [false, true] : [false]) {
      const parts = shares(totalQ, people);
      expect(total(parts)).toBe(totalQ);
      const { lines, pay } = bill(totalQ, people);
      const given = parts.map((part, index) => (cash.includes(index) ? NOTES[kind]!(part) : part));
      const at = `${totalQ} em ${people}, dinheiro de ${cash.join("+")}${straight ? ", direto na nota" : ""}`;
      parts.forEach((part, index) => {
        expect([at, index, pay.splitNextShareQ.value, pay.splitNote.value]).toEqual([at, index, part, `Peça ${formatBRL(part)} · pessoa ${index + 1} de ${people}`]);
        if (!(straight && index === 0)) pay.addTender(cash.includes(index) ? "cash" : "card");
        if (cash.includes(index)) pay.tenderAdd(given[index]!);
      });
      const missing = total(parts.map((part, index) => Math.max(0, part - given[index]!)));
      const change = total(parts.map((part, index) => Math.max(0, given[index]! - part)));
      expect([at, lines.map((line) => line.amount_q), pay.paymentChangeQ.value, pay.paymentRemainingQ.value, pay.paymentCovered.value]).toEqual([at, given, change, missing, missing === 0]);
      if (missing) {
        expect([at, pay.splitNote.value]).toEqual([at, ""]); // ninguém mais a chamar: a faixa diz quanto falta
        pay.addTender("pix"); // o que faltou, noutra forma
        expect([at, lines.at(-1)!.amount_q, pay.paymentCovered.value, pay.paymentChangeQ.value]).toEqual([at, missing, true, 0]);
      }
    }
  });
});

it("com a nota maior que a conta, a tela ainda cobra os outros e já diz o troco de quem pagou", () => {
  const { pay } = bill(3600, 3);
  pay.tenderAdd(5000);
  expect([pay.paymentCovered.value, pay.paymentChangeQ.value, pay.splitNote.value]).toEqual([false, 3800, `Peça ${formatBRL(1200)} · pessoa 2 de 3`]);
});

it("duas notas somam na mesma pessoa; remover a linha devolve a parte dela e a vez", () => {
  const { lines, pay } = bill(3600, 3);
  for (const note of [500, 1000]) pay.tenderAdd(note);
  pay.addTender("pix");
  expect([lines.map((line) => line.amount_q), pay.paymentChangeQ.value]).toEqual([[1500, 1200], 300]);
  pay.removeTender(0);
  pay.addTender("card");
  pay.addTender("card");
  expect([lines.map((line) => line.amount_q), pay.paymentCovered.value]).toEqual([[1200, 1200, 1200], true]);
});

it("digitar, Exato e Não dividir valem como hoje: a linha paga o que mostra", () => {
  const { lines, pay } = bill(3600, 3);
  pay.addTender("cash");
  pay.tenderAdd(2000);
  pay.tenderDigit("2");
  pay.tenderDigit("0");
  expect([pay.paymentChangeQ.value, pay.paymentRemainingQ.value]).toEqual([0, 1600]);
  pay.tenderExact();
  expect([lines[0]!.amount_q, pay.paymentCovered.value]).toEqual([3600, true]);
  pay.tenderAdd(5000);
  pay.setSplitCount(0);
  expect([pay.paymentChangeQ.value, pay.paymentCovered.value]).toEqual([1400, true]);
});

it("sair da tela ou dividir de novo no meio: vale o que já foi pago", () => {
  const { pay } = bill(3600, 3);
  pay.tenderAdd(1000); // faltam 2 da primeira pessoa
  pay.setSplitCount(2); // "o resto a gente divide em dois"
  expect(pay.splitNextShareQ.value).toBe(1800);
  pay.addTender("card");
  expect(pay.splitNextShareQ.value).toBe(800);
  const other = bill(3600, 3);
  other.pay.tenderAdd(2000);
  other.pay.resetSplit();
  expect([other.pay.paymentRemainingQ.value, other.pay.paymentChangeQ.value]).toEqual([1600, 0]);
});

it("na tela: o troco é o de quem está na frente; sem troco nesta linha, o da venda", async () => {
  const { lines, pay } = bill(3600, 3);
  const hero = async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: workspaceProps({ review: { total_q: 3600, total_display: formatBRL(3600), subtotal_q: 3600 }, paymentTenders: [...lines], selectedTenderIndex: pay.selectedTenderIndex.value,
      paymentTotalQ: 3600, paymentRemainingQ: pay.paymentRemainingQ.value, paymentChangeQ: pay.paymentChangeQ.value, paymentCovered: pay.paymentCovered.value, splitCount: 3, splitPaidCount: pay.splitPaidCount.value, splitNote: pay.splitNote.value }) });
    const total = wrapper.find("[data-pos-total]");
    const text = `${total.attributes("aria-label")}: ${total.text()} ${wrapper.text().includes("Restante") ? "Restante" : "quitada"}`;
    wrapper.unmount();
    return text;
  };
  pay.tenderAdd(2000);
  expect(await hero()).toMatch(new RegExp(`Troco: [\\s\\S]*${formatBRL(800).replace("$", "\\$")}[\\s\\S]*Restante`)); // o troco dele, e o que os outros ainda pagam
  pay.addTender("cash");
  pay.tenderAdd(5000);
  expect(await hero()).toContain(formatBRL(3800));
  pay.removeTender(1);
  pay.addTender("pix");
  pay.addTender("card");
  expect(await hero()).toMatch(new RegExp(`Troco: [\\s\\S]*${formatBRL(800).replace("$", "\\$")}[\\s\\S]*quitada`)); // a tela aprovada: 20 em dinheiro, 12 no Pix, 12 no crédito
});
