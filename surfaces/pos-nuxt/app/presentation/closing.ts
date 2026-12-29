// Presentation — fechamento do DIA (contagem cega de sobras/perdas).
//
// Transforms puras sobre a DayClosingProjection. As BADGES derivam de
// `classification` AQUI (a projection não carrega presentation — cada app
// decide a própria pele). Desde o C4 o LOTE decide o destino da sobra: o
// que tem validade FICA; o que vence hoje (ou está marcado) vira perda no
// fechamento — nada se move de posição.

import type {
  ClosingDayOption,
  ClosingNoncashReview,
  ClosingItemProjection,
  ClosingPendingProduction,
  ClosingProductionRow,
  ClosingShiftCashReview,
} from "~/types/closing";
import { amountToQ, formatAmountInput, noncashCountError, type NoncashCount } from "~/presentation/cash";
import { formatBRL } from "~/utils/posIntent";

export interface ClosingBadge {
  label: string;
  css: string;
}

export function closingBadge(classification: string): ClosingBadge {
  if (classification === "expired") {
    return { label: "Vira perda", css: "border-destructive/50 bg-destructive/10 text-destructive" };
  }
  if (classification === "mixed") {
    return { label: "Parte vence", css: "border-warning/50 bg-warning/10 text-warning" };
  }
  return { label: "Fica", css: "border-border bg-muted text-muted-foreground" };
}

/** Linhas da tabela "Produção do dia" (produto · planejado · feito · perda). */
export function productionRows(
  summary: Record<string, ClosingProductionRow> | null | undefined,
  names: Record<string, string> = {},
): Array<{ sku: string; name: string; planned: number; finished: number; loss: number }> {
  if (!summary) return [];
  return Object.entries(summary)
    .map(([recipeRef, row]) => ({
      sku: row.output_sku || recipeRef,
      name: names[row.output_sku] || row.output_sku || recipeRef,
      planned: row.planned ?? 0,
      finished: row.finished ?? 0,
      loss: row.loss ?? 0,
    }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** Status da produção pendente, marcando atraso como o Admin fazia. */
export function pendingStatusDisplay(row: ClosingPendingProduction): string {
  return row.is_overdue ? `${row.status_label} (atrasada)` : row.status_label;
}

/**
 * Contagem cega: limpa a entrada sem inverter o sinal de uma quantidade inválida.
 *
 * O que vem depois da vírgula ou do ponto cai fora, em vez de colar nos dígitos
 * de antes: "3,5" virava 35 em silêncio, dez vezes a sobra, e a contagem é cega,
 * então o erro só aparecia como diferença na retaguarda (beta 05/11, PDV-12).
 */
export function sanitizeQtyInput(raw: string): string {
  const text = String(raw ?? "");
  // Preserva o sinal inválido para a tela recusá-lo, sem transformar perda em sobra.
  if (/[-−]/.test(text)) return text;
  return text.split(/[.,]/)[0]!.replace(/\D/g, "");
}

/** O formulário só envia quando TODO item tem uma contagem explícita. */
export function allQuantitiesFilled(
  items: ClosingItemProjection[],
  inputs: Record<string, string>,
): boolean {
  if (!items.length) return false;
  return items.every((item) => /^\d+$/.test((inputs[item.sku] ?? "").trim()));
}

/**
 * O primeiro item cuja contagem ainda não vale — é ELE que a dica acusa.
 *
 * "Preencha todos os itens" com a tela toda aparentemente preenchida era uma
 * dica que mandava procurar sem dizer onde: um "1,5" colado deixava o campo
 * com texto e o CTA travado. A dica agora aponta o item, e o `@input`
 * sanitizado torna o caso raro — mas colar acontece, e a dica tem de saber
 * responder.
 */
export function firstUnfilledItemName(
  items: ClosingItemProjection[],
  inputs: Record<string, string>,
): string {
  const pendente = items.find((item) => !/^\d+$/.test((inputs[item.sku] ?? "").trim()));
  return pendente ? pendente.name || pendente.sku : "";
}

/** Payload do POST: { sku: "qty" } com tudo validado. */
export function buildQuantitiesPayload(
  items: ClosingItemProjection[],
  inputs: Record<string, string>,
): Record<string, string> {
  const payload: Record<string, string> = {};
  for (const item of items) {
    const typed = (inputs[item.sku] ?? "").trim();
    // Sem contagem não vai como zero: o servidor recusa e diz qual item falta.
    if (typed) payload[item.sku] = String(parseInt(typed, 10));
  }
  return payload;
}

/**
 * A ordem da contagem é a do NOME, não a do SKU: o operador anda pela vitrine
 * lendo etiquetas, e "BAG-01, CRO-02" não é o que está escrito nelas.
 */
export function closingCountOrder(items: ClosingItemProjection[]): ClosingItemProjection[] {
  return [...items].sort((a, b) => (a.name || a.sku).localeCompare(b.name || b.sku, "pt-BR"));
}

/** Quantos itens já têm contagem que vale — o "12 de 30" do progresso. */
export function countedItems(
  items: ClosingItemProjection[],
  inputs: Record<string, string>,
): number {
  return items.filter((item) => /^\d+$/.test((inputs[item.sku] ?? "").trim())).length;
}

// ── Fim do dia em corredor (V4-PDV, `fim-do-dia.jpg`) ──────────────────────────

/**
 * O resumo da vitrine no passo 3, em PEÇAS e só com o que o operador contou: quanto
 * fica para amanhã, quanto vira perda e quanto é de lote misto (parte vence; quanto
 * exatamente, só o servidor sabe, e ele não diz antes do registro). Nunca dinheiro.
 */
export interface ClosingCountSummary {
  keep: number;
  loss: number;
  mixed: number;
}

export function closingCountSummary(
  items: ClosingItemProjection[],
  inputs: Record<string, string>,
): ClosingCountSummary {
  const summary: ClosingCountSummary = { keep: 0, loss: 0, mixed: 0 };
  for (const item of items) {
    const raw = (inputs[item.sku] ?? "").trim();
    if (!/^\d+$/.test(raw)) continue;
    const qty = Number(raw);
    if (item.classification === "expired") summary.loss += qty;
    else if (item.classification === "mixed") summary.mixed += qty;
    else summary.keep += qty;
  }
  return summary;
}

/** "1 peça" / "22 peças". */
export function piecesLabel(count: number): string {
  return count === 1 ? "1 peça" : `${count} peças`;
}

/** Os três passos do corredor, com o estado de cada um (nunca valor). */
export interface ClosingStepView {
  key: "cash" | "count" | "day";
  label: string;
  detail: string;
  state: "done" | "current" | "todo";
}

export function closingSteps(input: {
  /** Turno da gaveta aberto? `null` quando a leitura do terminal não respondeu. */
  cashOpen: boolean | null;
  counted: number;
  total: number;
  /** "cash": o passo 1 é a contagem cega da gaveta, dentro do corredor (v4). */
  step: "cash" | "count" | "day";
  dayClosed: boolean;
}): ClosingStepView[] {
  const cash: ClosingStepView = input.cashOpen === false
    ? { key: "cash", label: "Fechar caixa", detail: "contado", state: "done" }
    : {
        key: "cash",
        label: "Fechar caixa",
        detail: input.step === "cash" ? "contagem cega" : input.cashOpen ? "caixa aberto" : "contagem cega",
        state: input.step === "cash" ? "current" : "todo",
      };
  const countDone = input.dayClosed || (input.step === "day" && input.counted === input.total);
  const count: ClosingStepView = {
    key: "count",
    label: "Contar a vitrine",
    detail: input.dayClosed && input.total ? "contado" : input.total ? `${input.counted} de ${input.total}` : "nada a contar",
    state: countDone ? "done" : input.step === "count" ? "current" : "todo",
  };
  const day: ClosingStepView = {
    key: "day",
    label: "Fechar o dia",
    detail: input.dayClosed ? "fechado" : "resumo e selo",
    state: input.dayClosed ? "done" : input.step === "day" ? "current" : "todo",
  };
  return [cash, count, day];
}

/**
 * O título de um turno fechado hoje no painel das causas (WP-E11): o balcão e
 * quem fechou ("PDV principal · Fechado às 19:02 por joyce"). Sem balcão, só o
 * fechamento.
 */
export function shiftReviewHeading(review: Pick<ClosingShiftCashReview, "terminal_label" | "closed_display">): string {
  return [review.terminal_label, review.closed_display].filter(Boolean).join(" · ");
}

/**
 * Uma linha da conferência de cartão ou Pix (#5257): "Cartão: contado R$ 1.230,00", e
 * para quem vê a diferença, "esperado R$ 1.250,00, diferença -R$ 20,00".
 */
export function noncashReviewLine(row: ClosingNoncashReview): string {
  const line = `${row.label}: contado ${row.counted_display}`;
  if (!row.expected_display) return line;
  return `${line}, esperado ${row.expected_display}, diferença ${row.difference_display}`;
}

/**
 * A correção da contagem de um caixa fechado (Fim do dia): quem fecha o dia diz quanto
 * havia DE FATO na gaveta, nunca a diferença (a contagem é cega). O gesto arma com um
 * valor legível, diferente do registrado, e o motivo; `detail` é o que o gerente assina.
 */
export function countCorrectionView(input: {
  countedQ: number | null | undefined;
  raw: string;
  reason: string;
}): { ready: boolean; error: string; detail: string } {
  const q = amountToQ(input.raw);
  const reason = input.reason.trim();
  const registered = typeof input.countedQ === "number" ? input.countedQ : null;
  let error = "";
  if (String(input.raw ?? "").trim() && q === null) error = "Valor ilegível. Use números, como 480,00.";
  else if (q !== null && registered !== null && q === registered) error = "É o mesmo valor da contagem registrada.";
  const ready = q !== null && registered !== null && q !== registered && Boolean(reason);
  const detail = ready
    ? `A contagem passa de ${formatBRL(registered!)} a ${formatBRL(q!)}. Motivo: ${reason.replace(/\.$/, "")}.`
    : "";
  return { ready, error, detail };
}

/**
 * A correção do cartão e do Pix de um caixa fechado (#5278) parte do que quem fechou
 * digitou: o total de cada maquininha e o Pix. Só se troca o que estava errado.
 */
export function noncashCountFromReview(rows: ClosingNoncashReview[]): NoncashCount {
  const card = rows.find((row) => row.method === "card");
  const pix = rows.find((row) => row.method === "pix");
  const reports = card?.reports_q?.length ? card.reports_q : card?.counted_q ? [card.counted_q] : [];
  return {
    card: reports.length ? reports.map(formatAmountInput) : [""],
    pix: pix?.counted_q ? formatAmountInput(pix.counted_q) : "",
  };
}

/**
 * O gesto arma com totais legíveis, ao menos um diferente do registrado, e o motivo.
 * `detail` é o que o gerente assina: de quanto a quanto, por meio, e por quê. Nunca
 * o esperado nem a diferença: a conferência segue cega para quem conta.
 */
export function noncashCorrectionView(input: {
  rows: ClosingNoncashReview[];
  count: NoncashCount;
  reason: string;
}): { ready: boolean; error: string; detail: string } {
  const reason = input.reason.trim();
  const unreadable = noncashCountError(input.count);
  const totals: Record<string, number> = {
    card: input.count.card.reduce((sum, raw) => sum + (String(raw ?? "").trim() ? amountToQ(raw) ?? 0 : 0), 0),
    pix: String(input.count.pix ?? "").trim() ? amountToQ(input.count.pix) ?? 0 : 0,
  };
  const changed = input.rows.filter((row) => totals[row.method] !== undefined && totals[row.method] !== (row.counted_q ?? 0));
  let error = unreadable;
  if (!error && input.rows.length && !changed.length) error = "São os mesmos totais da conferência registrada.";
  const ready = !error && changed.length > 0 && Boolean(reason);
  const detail = ready
    ? `${changed.map((row) => `${row.label}: de ${formatBRL(row.counted_q ?? 0)} a ${formatBRL(totals[row.method]!)}`).join("; ")}. Motivo: ${reason.replace(/\.$/, "")}.`
    : "";
  return { ready, error, detail };
}

// ── Qual dia fechar (#6091) ─────────────────────────────────────────────────
// O servidor manda os dias em que um caixa abriu e que ficaram sem fechamento, o mais
// antigo primeiro, e hoje por último.

export interface ClosingDayChoice {
  date: string;
  badge: string; // "Ontem", "Sem fechamento", "Hoje" ou "Hoje, já fechado"
  label: string; // "Domingo, 27/12"
  forgotten: boolean;
}

const noon = (iso: string) => new Date(`${iso}T12:00:00Z`);
const isYesterday = (iso: string, today: string) => noon(today).getTime() - noon(iso).getTime() === 86_400_000;

/** "27/12"; de outro ano que não o de `today`, "28/12/2025". Só para mostrar: quem decide compara a data ISO. */
export function closingDayShort(iso: string, today: string): string {
  const day = `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
  return iso.slice(0, 4) === today.slice(0, 4) ? day : `${day}/${iso.slice(0, 4)}`;
}

function weekdayLine(iso: string, today: string): string {
  const name = new Intl.DateTimeFormat("pt-BR", { weekday: "long", timeZone: "UTC" }).format(noon(iso)).replace("-feira", "");
  return `${name.charAt(0).toUpperCase()}${name.slice(1)}, ${closingDayShort(iso, today)}`;
}

export function closingDayChoices(options: ClosingDayOption[]): ClosingDayChoice[] {
  const today = options.at(-1)?.date ?? "";
  return options.map(({ date, closed }) => {
    const forgotten = date !== today;
    const past = isYesterday(date, today) ? "Ontem" : "Sem fechamento";
    return { date, forgotten, label: weekdayLine(date, today), badge: forgotten ? past : closed ? "Hoje, já fechado" : "Hoje" };
  });
}

/** A frase sob a pergunta: "Ontem ficou sem fechamento." */
export function closingDayQuestionLine(options: ClosingDayOption[]): string {
  const forgotten = options.slice(0, -1);
  if (forgotten.length > 1) return `${forgotten.length} dias ficaram sem fechamento. Comece pelo mais antigo.`;
  const [day] = forgotten;
  if (!day) return "";
  const today = options.at(-1)!.date;
  return `${isYesterday(day.date, today) ? "Ontem" : `${weekdayLine(day.date, today)},`} ficou sem fechamento.`;
}

/** "Ver a conferência de ontem, 28/12"; depois de folga, "de sábado, 26/12". */
export function closingReviewLabel(day: string, today: string): string {
  return `Ver a conferência de ${isYesterday(day, today) ? `ontem, ${closingDayShort(day, today)}` : weekdayLine(day, today).toLowerCase()}`;
}

/** O caixa aberto que não é do dia na tela: "O caixa aberto é de 27/12..." `day` e `today` em ISO. */
export function closingOtherDrawerNotice(day: string, today: string): string {
  return day ? `O caixa aberto é de ${closingDayShort(day, today)}: ele não é contado nem fechado aqui.` : "";
}

/** O aviso do dia na tela: antes de fechar, o que contar; depois, o que ainda falta. */
export function closingDayNotice(options: ClosingDayOption[], shown: string, closed: boolean): string {
  const today = options.at(-1);
  if (!today) return "";
  if (shown !== today.date && !closed) {
    return `Conte o que sobrou de ${isYesterday(shown, today.date) ? "ontem" : weekdayLine(shown, today.date).toLowerCase()}.`;
  }
  const forgotten = options.slice(0, -1);
  if (!forgotten.length) return shown === today.date || today.closed ? "" : `Falta fechar hoje, ${closingDayShort(today.date, today.date)}, no fim do dia.`;
  const day = forgotten[0]!.date;
  const still = forgotten.length > 1
    ? `${forgotten.length} dias continuam sem fechamento.`
    : `${isYesterday(day, today.date) ? `Ontem, ${closingDayShort(day, today.date)}` : weekdayLine(day, today.date)}, continua sem fechamento.`;
  return shown === today.date ? `${still} Dá para fechar até o fim de hoje.` : still;
}
