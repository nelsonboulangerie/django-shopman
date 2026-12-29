// A CONTA DIVIDIDA é uma lista de partes, que sempre somam o total; o que a tela mostra é leitura dela. Guardado há só o
// que não se calcula: quanto cada um deve (`owed`), de quem é a linha (`_part`), e se foi preenchida sozinha (`_virgin`).
import type { POSPaymentTenderDraft } from "~/types/pos";
import { cashTenderSumQ, nonCashExcessQ, paymentChangeQ, tenderSumQ } from "~/presentation/payment";
import { formatBRL } from "~/utils/posIntent";

/** `changeQ` volta em dinheiro a esta pessoa; `excessQ` é cartão ou Pix acima da parte (não tem troco). */
export interface SplitPart { owedQ: number; paidQ: number; digitalQ: number; missingQ: number; changeQ: number; excessQ: number }

export const splitParts = (owed: number[], tenders: POSPaymentTenderDraft[]): SplitPart[] => owed.map((owedQ, index) => {
  const own = tenders.filter((tender) => tender._part === index);
  const [paidQ, digitalQ] = [tenderSumQ(own), tenderSumQ(own) - cashTenderSumQ(own)];
  return { owedQ, paidQ, digitalQ, missingQ: Math.max(0, owedQ - paidQ), changeQ: paymentChangeQ(own, owedQ), excessQ: nonCashExcessQ(own, owedQ) };
});
export const hasPaid = (part: SplitPart) => part.paidQ > 0 && part.missingQ === 0;
export const sumQ = (values: number[]) => values.reduce((sum, value) => sum + value, 0);
export const splitTurn = (parts: SplitPart[]) => parts.findIndex((part) => part.missingQ > 0); // a primeira que ainda deve (-1 = ninguém)

/** Quanto cada um deve. Quem está em `keeps` fica como está; os outros dividem o resto por igual, com os centavos
 *  nas últimas pessoas. Cartão e Pix não têm troco: quem já passou mais do que a parte igual fica com o que passou. */
export function shareOut(totalQ: number, parts: SplitPart[], keeps: (part: SplitPart, index: number) => boolean): number[] {
  const owed = parts.map((part, index) => (keeps(part, index) ? part.owedQ : -1));
  const open = () => [...owed.keys()].filter((index) => owed[index]! < 0);
  const leftQ = () => Math.max(0, totalQ - sumQ(owed.filter((value) => value > 0)));
  const above = () => (leftQ() ? open().find((index) => parts[index]!.digitalQ > Math.floor(leftQ() / open().length)) : undefined);
  for (let index = above(); index !== undefined; index = above()) owed[index] = Math.min(leftQ(), parts[index]!.digitalQ);
  for (const index of open()) owed[index] = Math.floor(leftQ() / open().length);
  // Todos já pagaram e a conta mudou: o que falta é da última pessoa; o que sobra volta primeiro em dinheiro.
  owed[owed.length - 1]! += Math.max(0, totalQ - sumQ(owed));
  for (const floorQ of [(part: SplitPart) => part.digitalQ, () => 0]) for (const index of [...owed.keys()].reverse())
    owed[index] = Math.min(owed[index]!, Math.max(floorQ(parts[index]!), owed[index]! + totalQ - sumQ(owed)));
  return owed;
}

/** A conta em `count` pessoas a partir do que já foi lançado (linha sem dono é da primeira). A forma que o sistema
 *  lançou com o total inteiro, e ninguém tocou, é rascunho: vira a parte da primeira. `null` = já pagaram mais de `count`. */
export function divideInto(count: number, tenders: POSPaymentTenderDraft[], totalQ: number) {
  const payers = [...new Set(tenders.map((tender) => tender._part ?? 0))].sort((a, b) => a - b);
  const draft = tenders.length === 1 && Boolean(tenders[0]!._virgin) && tenders[0]!.amount_q === totalQ;
  const lines = tenders.map((tender) => ({ ...tender, _part: payers.indexOf(tender._part ?? 0) }));
  const owed = shareOut(totalQ, splitParts(Array(count).fill(0), draft ? [] : lines), () => false);
  return payers.length > count ? null : { owed, partOf: lines.map((line) => line._part), draft };
}

/** O que o operador diz a quem está na frente: quanto pedir e de quem é a vez. */
export function splitHint(parts: SplitPart[]): string {
  const turn = splitTurn(parts);
  if (turn < 0) return parts.length ? `Dividido em ${parts.length}. Total coberto.` : "";
  return `Peça ${parts[turn]!.paidQ > 0 ? "mais " : ""}${formatBRL(parts[turn]!.missingQ)} · pessoa ${turn + 1} de ${parts.length}`;
}
/** Quem já deu dinheiro nesta conta, e quanto ("" = ninguém): a pergunta antes de trocar de comanda. */
export const splitPayers = (parts: SplitPart[]) => parts.flatMap((part, index) => (part.paidQ > 0 ? [`Pessoa ${index + 1} pagou ${formatBRL(part.paidQ - part.changeQ)}`] : [])).join(". ");
/** O troco de cada linha: o da pessoa, escrito na última nota que ela deu (0 = nada a dizer). */
export const changeByLine = (parts: SplitPart[], tenders: POSPaymentTenderDraft[]): number[] => {
  const lastNote = parts.map((_, index) => tenders.map((tender) => tender.method === "cash" && tender._part === index).lastIndexOf(true));
  return tenders.map((_, line) => parts[lastNote.indexOf(line)]?.changeQ ?? 0);
};
/** O troco que se entrega AGORA é só o de quem pagou por último. O dos outros já saiu quando eles pagaram: somar tudo no
 *  número grande faz a gaveta pagar duas vezes. A soma (`changeQ` da venda) é o que se grava e o que o papel diz. */
export interface SplitChange { nowQ: number; who: string; given: string }
export function splitChange(parts: SplitPart[], tenders: POSPaymentTenderDraft[]): SplitChange | undefined {
  const person = tenders.at(-1)?._part ?? -1;
  if (!parts[person]) return undefined;
  const given = parts.flatMap((part, index) => (index !== person && part.changeQ > 0 ? [`Pessoa ${index + 1} já levou ${formatBRL(part.changeQ)} de troco`] : []));
  return { nowQ: parts[person].changeQ, who: `pessoa ${person + 1} de ${parts.length}`, given: given.join(". ") };
}
