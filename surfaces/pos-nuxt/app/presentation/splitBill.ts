// A CONTA DIVIDIDA se calcula a cada leitura, de três fatos: quantas pessoas, o que cada uma lançou (`_part`) e a parte
// dela quando pagou (`_shareQ`, na linha). As partes não ficam guardadas em lugar nenhum: somam sempre o total de agora.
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
export const sumQ = (values: number[]) => values.reduce((sum, value) => sum + value, 0);
export const splitTurn = (parts: SplitPart[]) => parts.findIndex((part) => part.missingQ > 0); // a primeira que ainda deve (-1 = ninguém)
/** QUANTO CADA UM DEVE. Quem já pagou fica com a parte que tinha quando pagou; o que mudou na conta se divide entre quem
 *  falta, com os centavos nas últimas. Não cabe mais no total: encolhe da última pessoa para a primeira, antes o que não foi
 *  pago, depois o que volta em dinheiro. Cartão e Pix não têm troco: quem passou mais que a parte paga o que passou. */
export function shareOut(totalQ: number, people: number, tenders: POSPaymentTenderDraft[]): number[] {
  const own = Array.from({ length: people }, (_, index) => tenders.filter((tender) => tender._part === index));
  const closed = own.map((lines) => lines.find((line) => line._shareQ !== undefined)?._shareQ);
  const digital = own.map((lines) => tenderSumQ(lines) - cashTenderSumQ(lines));
  const owed = closed.map((shareQ) => shareQ ?? 0);
  const leftQ = () => totalQ - sumQ(owed);
  for (const floor of [own.map(tenderSumQ), digital, own.map(() => 0)]) for (const index of [...owed.keys()].reverse())
    owed[index]! -= Math.max(0, Math.min(-leftQ(), owed[index]! - floor[index]!));
  for (const index of owed.keys()) if (closed[index] !== undefined) owed[index]! += Math.max(0, Math.min(leftQ(), digital[index]! - owed[index]!));
  const open = [...owed.keys()].filter((index) => closed[index] === undefined);
  const above = () => open.findIndex((index) => digital[index]! > Math.floor(leftQ() / open.length));
  for (let at = above(); at >= 0; at = above()) { const index = open.splice(at, 1)[0]!; owed[index] = Math.min(leftQ(), digital[index]!); }
  open.forEach((index, at) => { owed[index] = Math.floor(leftQ() / (open.length - at)); });
  owed[people - 1]! += leftQ(); // todos já pagaram e a conta subiu: o que falta é da última
  return owed;
}
/** A parte de uma pessoa como se tudo dela fosse dinheiro, que não puxa a parte para cima: é o que o "Exato" cobra. */
export const dueQ = (totalQ: number, people: number, tenders: POSPaymentTenderDraft[], person: number) =>
  shareOut(totalQ, people, tenders.map((tender) => (tender._part === person ? { ...tender, method: "cash" } : tender)))[person] ?? 0;
/** O fato que cada linha guarda: quanto era a parte da pessoa quando ela pagou. Quem não cobriu ainda fica como está. */
export function paidShares(totalQ: number, people: number, tenders: POSPaymentTenderDraft[]): (number | undefined)[] {
  const parts = splitParts(shareOut(totalQ, people, tenders), tenders);
  return tenders.map(({ _part = -1 }) => {
    const before = tenders.find((tender) => tender._part === _part && tender._shareQ !== undefined)?._shareQ;
    return parts[_part] && !parts[_part].missingQ ? Math.max(before ?? 0, parts[_part].owedQ) || undefined : before;
  });
}
/** A conta em `count` pessoas a partir do que já foi lançado (linha sem dono é da primeira). A forma que o sistema
 *  lançou com o total inteiro, e ninguém tocou, é rascunho: vira a parte da primeira. `null` = já pagaram mais de `count`. */
export function divideInto(count: number, tenders: POSPaymentTenderDraft[], totalQ: number) {
  const payers = [...new Set(tenders.map((tender) => tender._part ?? 0))].sort((a, b) => a - b);
  const draft = tenders.length === 1 && Boolean(tenders[0]!._virgin) && tenders[0]!.amount_q === totalQ;
  const lines = tenders.map((tender) => ({ ...tender, _part: payers.indexOf(tender._part ?? 0), _shareQ: undefined }));
  const shares = paidShares(totalQ, count, lines);
  const owed = shareOut(totalQ, count, draft ? [] : lines.map((line, index) => ({ ...line, _shareQ: shares[index] })));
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
/** De quem é cada linha; a parte e o troco da pessoa vão na última linha dela ("" = conta sem divisão). */
export const ownerByLine = (parts: SplitPart[], tenders: POSPaymentTenderDraft[]): string[] => tenders.map(({ _part = -1 }, line) => {
  const part = parts[_part];
  if (!part) return "";
  const last = tenders.map((tender) => tender._part).lastIndexOf(_part) === line;
  return ` · pessoa ${_part + 1}${last ? ` · parte ${formatBRL(part.owedQ)}${part.changeQ ? ` · troco ${formatBRL(part.changeQ)}` : ""}` : ""}`;
});
/** O troco que se entrega AGORA é só o de quem pagou por último. O dos outros já saiu quando eles pagaram: somar tudo no
 *  número grande faz a gaveta pagar duas vezes. A soma (`changeQ` da venda) é o que se grava e o que o papel diz. */
export interface SplitChange { nowQ: number; who: string; given: string }
export function splitChange(parts: SplitPart[], tenders: POSPaymentTenderDraft[]): SplitChange | undefined {
  const person = tenders.at(-1)?._part ?? -1;
  if (!parts[person]) return undefined;
  const given = parts.flatMap((part, index) => (index !== person && part.changeQ > 0 ? [`Pessoa ${index + 1} já levou ${formatBRL(part.changeQ)} de troco`] : []));
  return { nowQ: parts[person].changeQ, who: `pessoa ${person + 1} de ${parts.length}`, given: given.join(". ") };
}
