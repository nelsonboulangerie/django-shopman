// A Produção (aba "Sobrou ou faltou" e aba "Lotes no período", `?view=lots`): a parte pura. A página só desenha o que sai
// daqui. A série diária vira os pontos do gráfico de leitura do kit
// (`OperatorReadingChart`) e as linhas do quadro "Dia a dia", que é onde o previsto,
// a perda e o mix de preço ficam à vista de quem toca, usa o teclado ou lê com leitor
// de tela (antes só apareciam no `:hover` da barra; laudo F01).
import type { BILossPart, BIOvenTimeRow, BIProductionBatchMargin, BIProductionReport, BIStockLoss } from "~/types/bi";
import type {
  ReadingChartPoint,
  ReadingChartSeries,
  ReadingCsv,
} from "../../../operator-kit/app/presentation/readingChart";
import { BUCKET_SPAN_LABELS, bucketLabel, bucketRows, formatInt, formatMinutes, formatMoney, shortDate } from "./bi";

/** As duas abas da Produção: o dia (padrão, fora da URL) e os lotes no período. */
export const PRODUCTION_VIEWS = [
  { value: "day", label: "Sobrou ou faltou", icon: "i-lucide-scale" },
  { value: "lots", label: "Lotes no período", icon: "i-lucide-layers" },
  { value: "preorders", label: "Encomendas na Cozinha", icon: "i-lucide-calendar-clock" },
] as const;

export type ProductionView = (typeof PRODUCTION_VIEWS)[number]["value"];

/** A aba da URL (`?view=lots`, `?view=preorders`); qualquer outro valor é o dia. */
export function productionView(raw: unknown): ProductionView {
  return raw === "lots" || raw === "preorders" ? raw : "day";
}

const sum = (values: readonly (string | number)[]) => values.reduce((total: number, v) => total + Number(v), 0);

/** Realizado ÷ previsto em %, ou `null` quando nada foi previsto (sem dado, nunca zero). */
export function yieldPercent(finished: number, started: number): number | null {
  return started ? Math.round((finished * 100) / started) : null;
}

export interface ProductionLossCause {
  kind: string;
  label: string;
  cause: string;
  quantity: number;
  countsAsLoss: boolean;
}

export interface ProductionBucket {
  /** O rótulo do eixo ("14/08", "ago/25"). */
  label: string;
  /** "semana"/"mês" quando a série foi agrupada; vazio no grão diário. */
  span: string;
  started: number;
  finished: number;
  previous: number;
  loss: number;
  /** A perda aberta por parte e causa; "Rendeu mais" vem com countsAsLoss falso. */
  lossCauses: ProductionLossCause[];
  fullPrice: number;
  discounted: number;
  yield: number | null;
}

/** A ordem das partes na tela: declarada, rendeu menos, rendeu mais. */
const LOSS_KIND_ORDER: Record<string, number> = { declared: 0, yield_shortfall: 1, yield_overshoot: 2 };

/** As partes do balde somadas por (tipo, causa); duas causas não se juntam. */
export function sumLossParts(days: readonly { loss_parts?: readonly BILossPart[] }[]): ProductionLossCause[] {
  const byCause = new Map<string, ProductionLossCause>();
  for (const day of days) {
    for (const part of day.loss_parts ?? []) {
      const key = `${part.kind}\u0000${part.cause}`;
      const current = byCause.get(key);
      if (current) {
        current.quantity += Number(part.quantity);
      } else {
        byCause.set(key, {
          kind: part.kind,
          label: part.kind_label,
          cause: part.cause,
          quantity: Number(part.quantity),
          countsAsLoss: part.counts_as_loss,
        });
      }
    }
  }
  return [...byCause.values()].sort(
    (a, b) => (LOSS_KIND_ORDER[a.kind] ?? 9) - (LOSS_KIND_ORDER[b.kind] ?? 9) || a.cause.localeCompare(b.cause),
  );
}

/** A perda do dia em uma frase: cada parte com a quantidade e a causa. */
export function lossCausesText(causes: readonly ProductionLossCause[]): string {
  return causes
    .map(
      (cause) =>
        `${cause.label}: ${formatInt(cause.quantity)} (${cause.cause})${cause.countsAsLoss ? "" : ", não abate a perda"}`,
    )
    .join(" · ");
}

/** A série do período, agrupada como o gráfico a desenha (dia, semana ou mês). */
export function productionBuckets(report: BIProductionReport): ProductionBucket[] {
  const previous = report.previous.finished_by_day;
  const days = report.days.map((day, index) => ({ ...day, prev_finished: Number(previous[index] ?? 0) }));
  return bucketRows(days).map((bucket) => {
    const started = sum(bucket.rows.map((d) => d.started));
    const finished = sum(bucket.rows.map((d) => d.finished));
    return {
      label: bucketLabel(bucket.date, bucket.span),
      span: BUCKET_SPAN_LABELS[bucket.span],
      started,
      finished,
      previous: sum(bucket.rows.map((d) => d.prev_finished)),
      loss: sum(bucket.rows.map((d) => d.loss)),
      lossCauses: sumLossParts(bucket.rows),
      fullPrice: sum(bucket.rows.map((d) => d.full_price)),
      discounted: sum(bucket.rows.map((d) => d.discounted)),
      yield: yieldPercent(finished, started),
    };
  });
}

/** O nome do eixo: "Dia", ou "Semana"/"Mês" quando a série longa foi agrupada. */
export function bucketAxisLabel(buckets: readonly ProductionBucket[]): string {
  const span = buckets[0]?.span;
  return span === "semana" ? "Semana" : span === "mês" ? "Mês" : "Dia";
}

export const FINISHED_SERIES: ReadingChartSeries[] = [
  { key: "finished", label: "Ficaram prontas" },
  { key: "previous", label: "Período anterior", tone: "neutral" },
];

export const YIELD_SERIES: ReadingChartSeries[] = [{ key: "yield", label: "Aproveitamento" }];

export function finishedPoints(buckets: readonly ProductionBucket[]): ReadingChartPoint[] {
  return buckets.map((b) => ({ label: b.label, values: { finished: b.finished, previous: b.previous } }));
}

export function yieldPoints(buckets: readonly ProductionBucket[]): ReadingChartPoint[] {
  return buckets.map((b) => ({ label: b.label, values: { yield: b.yield } }));
}

export const formatPercentValue = (value: number) => `${value}%`;

/** Uma linha do quadro "Dia a dia", já escrita como a tela a diz. */
export interface ProductionDayRow {
  label: string;
  started: string;
  finished: string;
  loss: string;
  /** A causa de cada parte, sob o número da perda. */
  lossCauses: string;
  yield: string;
  fullPrice: string;
  discounted: string;
}

export function productionDayRows(buckets: readonly ProductionBucket[]): ProductionDayRow[] {
  return buckets.map((b) => ({
    label: b.label,
    started: formatInt(b.started),
    finished: formatInt(b.finished),
    loss: formatInt(b.loss),
    lossCauses: lossCausesText(b.lossCauses),
    yield: b.yield === null ? "sem produção" : `${b.yield}%`,
    fullPrice: formatInt(b.fullPrice),
    discounted: formatInt(b.discounted),
  }));
}

/** O CSV do "Dia a dia": número cru, para quem abre fazer conta. */
export function productionDaysCsv(buckets: readonly ProductionBucket[]): ReadingCsv {
  return {
    header: [bucketAxisLabel(buckets), "Previsto", "Ficaram prontas", "Período anterior", "Perda", "Causas da perda", "Aproveitamento (%)", "A preço cheio", "Com desconto"],
    rows: buckets.map((b) => [
      b.label,
      b.started,
      b.finished,
      b.previous,
      b.loss,
      lossCausesText(b.lossCauses),
      b.yield ?? "",
      b.fullPrice,
      b.discounted,
    ]),
  };
}

// ── Tempo de forno ───────────────────────────────────────────────────────────

/** Linhas antes do "Ver todas" (o padrão "+N" do Gestor; laudo F20). */
export const OVEN_FOCUS_ROWS = 8;

export interface OvenRow {
  ref: string;
  label: string;
  /** A média em minutos, crua, para a barra da célula. */
  minutes: number;
  average: string;
  p90: string;
  planned: string;
  runs: string;
}

export function ovenRows(rows: readonly BIOvenTimeRow[]): OvenRow[] {
  return rows.map((row) => ({
    ref: row.ref,
    label: row.label,
    minutes: Number(row.avg_minutes),
    average: formatMinutes(row.avg_minutes),
    p90: formatMinutes(row.p90_minutes),
    planned: formatMinutes(row.avg_planned_minutes),
    runs: formatInt(row.runs),
  }));
}

/** O teto da barra de média: a maior média da lista (nunca zero, para a barra não dividir por zero). */
export function ovenScale(rows: readonly OvenRow[]): number {
  return Math.max(1, ...rows.map((row) => row.minutes));
}

export function ovenCsv(first: string, rows: readonly BIOvenTimeRow[]): ReadingCsv {
  return {
    header: [first, "Média (min)", "p90 (min)", "Armado (min)", "Medições"],
    rows: rows.map((row) => [row.label, row.avg_minutes, row.p90_minutes, row.avg_planned_minutes, row.runs]),
  };
}

/** O botão que abre o resto da lista: diz quantas faltam. */
export function showAllLabel(total: number, noun: { one: string; many: string }): string {
  return `Ver ${total === 1 ? `a ${noun.one}` : `as ${formatInt(total)} ${noun.many}`}`;
}

// Custo e margem por lote. A margem é a do lote inteiro (receita rastreada
// até o lote encerrar menos o custo congelado total) e só sai quando o lote
// vence ou esgota; antes disso, a célula diz até quando ele vende.
export function batchMarginLabel(row: BIProductionBatchMargin): string {
  if (row.lot_status === "material") return "Insumo da casa, sem venda";
  if (row.margin_q !== null) return formatMoney(row.margin_q);
  if (row.cost_status !== "complete") return "Sem custo completo";
  if (row.lot_status === "untraceable") return "Lote sem rastreio";
  return row.sells_until ? `Em venda até ${shortDate(row.sells_until)}` : "Em venda";
}

// O insumo feito aqui que a contagem tirou do estoque. Custo ausente não vira zero.
export function stockLossCost(row: BIStockLoss): string {
  if (row.kind === "surplus") return "Não abate a perda";
  return row.cost_q === null ? "Sem custo" : formatMoney(row.cost_q);
}

export function batchTracedLabel(row: BIProductionBatchMargin): string {
  return `${formatInt(Number(row.traced_quantity))} de ${formatInt(Number(row.output_quantity))}`;
}
