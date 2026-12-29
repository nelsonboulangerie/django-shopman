// A CONTA DIVIDIDA é uma lista de partes: o que cada pessoa deve, o que já deu e o troco dela. O que a
// tela mostra é leitura desta lista, e as partes sempre somam o total. Guardado há só o que não se
// calcula: quanto cada um deve (`owed`) e de quem é cada linha (`_part`). Mora com a comanda (`split_bill`).

import type { POSPaymentTenderDraft, POSSplitBill } from "~/types/pos";
import { cashTenderSumQ, tenderSumQ } from "~/presentation/payment";
import { formatBRL } from "~/utils/posIntent";

/** Quantas pessoas a tela oferece com um toque. Acima disso é caso raro. */
export const SPLIT_PRESETS = [2, 3, 4, 5, 6];

export interface SplitPart {
  owedQ: number;
  payments: POSPaymentTenderDraft[];
  paidQ: number;
  missingQ: number;
  /** O que volta em dinheiro para esta pessoa. */
  changeQ: number;
  /** Cartão ou Pix acima da parte: não há troco para isso, a linha se corrige. */
  excessQ: number;
}

export function splitParts(owed: number[], tenders: POSPaymentTenderDraft[]): SplitPart[] {
  return owed.map((owedQ, index) => {
    const payments = tenders.filter((tender) => tender._part === index);
    const paidQ = tenderSumQ(payments);
    const overQ = Math.max(0, paidQ - owedQ);
    const changeQ = Math.min(overQ, cashTenderSumQ(payments));
    return { owedQ, payments, paidQ, missingQ: Math.max(0, owedQ - paidQ), changeQ, excessQ: overQ - changeQ };
  });
}

export const hasPaid = (part: SplitPart) => part.paidQ > 0 && part.missingQ === 0;

export const sumQ = (values: number[]) => values.reduce((sum, value) => sum + value, 0);

/** Quanto cada um deve. Quem está em `keeps` fica como está; os outros dividem o que sobra por igual, e os
 *  centavos que não dividem ficam com as últimas pessoas, um para cada (R$ 10,00 em três: 3,33, 3,33 e
 *  3,34). Cartão e Pix não têm troco: quem já passou mais do que a parte igual fica com o que passou. */
export function shareOut(totalQ: number, parts: SplitPart[], keeps: (part: SplitPart, index: number) => boolean): number[] {
  const kept = new Map(parts.flatMap((part, index) => (keeps(part, index) ? [[index, part.owedQ] as const] : [])));
  for (;;) {
    const open = parts.map((_, index) => index).filter((index) => !kept.has(index));
    const leftQ = Math.max(0, totalQ - sumQ([...kept.values()]));
    const eachQ = Math.floor(leftQ / (open.length || 1));
    const above = open.find((index) => digitalQ(parts[index]!) > eachQ);
    if (above !== undefined && leftQ > 0) {
      kept.set(above, Math.min(leftQ, digitalQ(parts[above]!)));
      continue;
    }
    const firstWithCent = open.length - (leftQ - eachQ * open.length);
    open.forEach((index, place) => kept.set(index, eachQ + (place >= firstWithCent ? 1 : 0)));
    break;
  }
  const owed = parts.map((_, index) => kept.get(index)!);
  // Todos já pagaram e a conta mudou: o que aumentou é da última pessoa; o que diminuiu volta
  // primeiro para quem pagou em dinheiro, da última para a primeira.
  let diffQ = totalQ - sumQ(owed);
  if (diffQ > 0) owed[owed.length - 1]! += diffQ;
  for (const floorQ of [digitalQ, () => 0]) {
    for (let index = owed.length - 1; index >= 0 && diffQ < 0; index -= 1) {
      const cutQ = Math.max(0, Math.min(owed[index]! - floorQ(parts[index]!), -diffQ));
      owed[index]! -= cutQ;
      diffQ += cutQ;
    }
  }
  return owed;
}
const digitalQ = (part: SplitPart) => part.paidQ - cashTenderSumQ(part.payments);

/** A conta em `count` pessoas, a partir do que já foi lançado: quanto cada uma deve e de quem é cada linha.
 *  Sem divisão antes, o que já foi pago é da primeira pessoa. `null` = já pagaram tantas pessoas quanto o
 *  número pedido, e a diferença ficaria sem dono. */
export function divideInto(count: number, owed: number[], tenders: POSPaymentTenderDraft[], totalQ: number) {
  const payers = [...new Set(tenders.map((tender) => tender._part ?? 0))].sort((a, b) => a - b);
  if (payers.length >= count) return null;
  const partOf = tenders.map((tender) => payers.indexOf(tender._part ?? 0));
  // A forma que o sistema lançou com o total inteiro, e ninguém tocou, é rascunho: vira a parte
  // da primeira pessoa, em vez de cobrir a conta toda (beta test de 05/11/2026).
  const draft = !owed.length && tenders.length === 1 && Boolean(tenders[0]!._virgin) && tenders[0]!.amount_q === totalQ;
  const lines = draft ? [] : tenders.map((tender, index) => ({ ...tender, _part: partOf[index] }));
  return { owed: shareOut(totalQ, splitParts(Array(count).fill(0), lines), () => false), partOf, draft };
}

/** De quem é a vez: a primeira pessoa que ainda deve (-1 = todos pagaram). */
export const splitTurn = (parts: SplitPart[]) => parts.findIndex((part) => part.missingQ > 0);

/** O que o operador diz a quem está na frente: quanto pedir e de quem é a vez. */
export function splitHint(parts: SplitPart[]): string {
  if (!parts.length) return "";
  const turn = splitTurn(parts);
  if (turn < 0) return `Dividido em ${parts.length}. Total coberto.`;
  const { missingQ, paidQ } = parts[turn]!;
  const person = `pessoa ${turn + 1} de ${parts.length}`;
  return paidQ > 0 ? `Peça mais ${formatBRL(missingQ)} · ${person}` : `Peça ${formatBRL(missingQ)} · ${person}`;
}

/** A lista como a comanda a guarda, e de volta. */
export function splitToTab(parts: SplitPart[]): POSSplitBill {
  const line = ({ method, amount_q, pix_confirmed }: POSPaymentTenderDraft) => ({ method, amount_q, ...(pix_confirmed ? { pix_confirmed } : {}) });
  return { total_q: sumQ(parts.map((part) => part.owedQ)), parts: parts.map((part) => ({ owed_q: part.owedQ, payments: part.payments.map(line) })) };
}
export function splitFromTab(bill: POSSplitBill | null | undefined, collection: POSPaymentTenderDraft["collection"]) {
  const parts = bill?.parts ?? [];
  const paymentTenders = parts.flatMap((part, index): POSPaymentTenderDraft[] => part.payments.map((line) => ({ ...line, collection, _virgin: false, _part: index })));
  return { splitOwedQ: parts.map((part) => part.owed_q), paymentTenders };
}
