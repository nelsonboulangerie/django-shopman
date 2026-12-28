// "Voltou diferente": o que cada pedido pago na porta fez de fato, e o que deve estar
// na mão de quem recebe. O servidor confere tudo de novo; aqui só se pergunta e se soma.
import type { CourierReturnStopProjection } from "~/generated/ordersContract";
import { formatBRL } from "../../../operator-kit/app/utils/money";
import { splitRef } from "./board";

/** O endereço que abre a pergunta já no pedido (Fila e Entregas chegam por ele). */
export const COURIER_DIFFERENT_HASH = "#courier-different";

export interface StopAnswer {
  mode: "agreed" | "other" | "not_received";
  /** A forma, quando foi outra. */
  method: string;
  /** O motivo, quando não recebeu. */
  why: string;
}

export const NOT_RECEIVED_REASONS = ["Ninguém atendeu", "O cliente recusou"];
const METHODS: Record<string, string> = { cash: "Dinheiro", debit: "Débito", credit: "Crédito" };
const HOW: Record<string, string> = { cash: "em dinheiro", debit: "no débito", credit: "no crédito" };

export const agreedAnswer = (): StopAnswer => ({ mode: "agreed", method: "", why: "" });

export function modeOptions(stop: CourierReturnStopProjection) {
  const how = HOW[stop.method];
  return [
    { value: "agreed", label: how ? `Pagou ${how}, como combinado` : "Pagou como combinado" },
    { value: "other", label: "Pagou em outra forma" },
    {
      value: "not_received",
      label: "Não recebeu, a sacola voltou",
      disabled: Boolean(stop.not_received_block),
      description: stop.not_received_block || undefined,
    },
  ];
}

export function methodOptions(stop: CourierReturnStopProjection) {
  return Object.entries(METHODS)
    .filter(([value]) => value !== stop.method)
    .map(([value, label]) => ({ value, label }));
}

export const isAnswered = (answer: StopAnswer) =>
  answer.mode === "agreed" || Boolean(answer.mode === "other" ? answer.method : answer.why);

/** O que deve estar na mão, com as respostas dadas. */
export function handLines(
  stops: readonly CourierReturnStopProjection[],
  answers: Record<string, StopAnswer>,
  machine: string,
): string[] {
  const lines = machine ? [machine] : [];
  let cashQ = 0;
  let changeQ = 0;
  for (const stop of stops) {
    const answer = answers[stop.ref] ?? agreedAnswer();
    const code = splitRef(stop.ref).code;
    changeQ += stop.change_q;
    if (answer.mode === "not_received") {
      lines.push(`A sacola do pedido ${code}`);
      continue;
    }
    const method = answer.mode === "other" ? answer.method : stop.method;
    if (method === "cash") cashQ += stop.amount_q;
    else if (HOW[method]) lines.push(`${formatBRL(stop.amount_q)} ${HOW[method]} do pedido ${code}: confira o comprovante`);
    else lines.push(`${formatBRL(stop.amount_q)} do pedido ${code}, em dinheiro e no cartão`);
  }
  if (cashQ) lines.push(`${formatBRL(cashQ + changeQ)} em dinheiro${changeQ ? ", com o troco" : ""}`);
  else if (changeQ) lines.push(`${formatBRL(changeQ)} de troco`);
  return lines;
}

/** O corpo do "Entregador voltou": só o que foi diferente do combinado. */
export function differentBody(answers: Record<string, StopAnswer>) {
  const pick = (mode: StopAnswer["mode"], field: "method" | "why") =>
    Object.fromEntries(
      Object.entries(answers).filter(([, a]) => a.mode === mode).map(([ref, a]) => [ref, a[field]]),
    );
  const paidWith = pick("other", "method");
  const notReceived = pick("not_received", "why");
  return {
    ...(Object.keys(paidWith).length ? { paid_with: paidWith } : {}),
    ...(Object.keys(notReceived).length ? { not_received: notReceived } : {}),
  };
}
