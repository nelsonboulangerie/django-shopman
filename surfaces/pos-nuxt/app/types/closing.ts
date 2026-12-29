// Contrato do fechamento do DIA (contagem cega de sobras/perdas), servido por
// GET/POST /api/v1/backstage/closing/ — serialização da DayClosingProjection
// (shopman/backstage/projections/closing.py). Só os campos que a superfície lê.
//
// CEGO ATÉ A CONTAGEM: antes do registro o servidor não manda as quantidades
// que a contagem deveria descobrir (disponível, vencendo, não conforme, total,
// produção do dia). Por isso são opcionais aqui. Dinheiro não vem nunca.

export interface ClosingItemProjection {
  sku: string;
  name: string;
  classification: "keep" | "expired" | "mixed" | string; // o LOTE decide (C4)
  qty_available?: number;
  qty_expiring?: number;
  qty_nonconforming?: number;
}

/** O insumo da casa vencido fora da vitrine: quem fecha diz quanto foi para o lixo. */
export interface ClosingExpiredMaterial {
  sku: string;
  name: string;
  /** "g": a unidade em que se digita. */
  unit: string;
  /** Com o dia fechado: "Baixou 700 g. Ficou no estoque 300 g."; antes, vazio. */
  outcome: string;
}

export interface ClosingProductionRow {
  recipe_ref: string;
  output_sku: string;
  planned: number;
  finished: number;
  loss?: number;
}

export interface ClosingReconciliationError {
  sku: string;
  sold_qty: number;
  available_qty: number;
  deficit_qty: number;
}

export interface ClosingPendingProduction {
  ref: string;
  output_sku: string;
  recipe_name: string;
  status: string;
  status_label: string;
  quantity: string;
  /** ISO "2026-04-16" — a data que o link para a Produção precisa. */
  target_date: string;
  target_date_display: string;
  is_overdue: boolean;
}

/**
 * Um pedido de retirada pronto que ninguém veio buscar (#2684). Nenhum segura o dia.
 * `resolve`: o "Não retirado" já pode ser feito (no Gestor ou no gesto em lote do
 * fechamento); `in_time`: ainda no prazo combinado; `owner`: o gesto não serve a
 * este pedido, fica com o Dono. O valor é o DESTE pedido, nunca somado.
 */
export interface ClosingPendingReadyOrder {
  ref: string;
  customer_name: string;
  /** "Combinado para 15h"; "" sem hora combinada. */
  promised_display: string;
  state: "resolve" | "in_time" | "owner";
  /** `in_time` e `owner`: o porquê, por extenso. */
  reason: string;
  /** `resolve`: o que acontece com o dinheiro. */
  money_sentence: string;
  /** `resolve`: a base que a tela leu, devolvida na assinatura. */
  revision: string;
}

/**
 * Um pedido aberto que não ficou pronto (#3169): novo, aceito, em preparo ou a
 * entrega. Aviso, com o caminho que o Gestor oferece; não segura o dia.
 */
export interface ClosingPendingOpenOrder {
  ref: string;
  customer_name: string;
  /** "Novo", "Aceito", "Em preparo", "Pronto", "Despachado". */
  status_label: string;
  /** "Combinado para 15h"; "" sem hora combinada. */
  promised_display: string;
  path: "cancel_or_reschedule" | "cancel" | "conclude_or_cancel" | "conclude" | "courier_back";
  /** "Cancele ou remarque no Gestor." */
  path_sentence: string;
}

export interface ClosingUpcomingPreorder {
  date: string;
  date_display: string;
  orders_count: number;
}

/** Um dia da pergunta "Qual dia você vai fechar?". */
export interface ClosingDayOption {
  date: string; // ISO "2026-12-27"
  closed: boolean;
}

export interface DayClosingProjection {
  today: string;
  today_display: string;
  items: ClosingItemProjection[];
  has_items: boolean;
  expired_materials?: ClosingExpiredMaterial[];
  /** O dia fechou sem nada para contar (vendeu tudo, feriado). */
  nothing_to_count?: boolean;
  already_closed: boolean;
  existing_closing_display: string;
  total_available?: number;
  production_summary?: Record<string, ClosingProductionRow>;
  /** A tabela "Produção do dia" pronta e em ordem, e quantas linhas gravadas o servidor não conseguiu ler. */
  production_lines?: { recipe_ref: string; sku: string; name: string; planned: number; finished: number; loss: number }[];
  production_unread?: number;
  reconciliation_errors: ClosingReconciliationError[];
  pending_production: ClosingPendingProduction[];
  has_pending_production: boolean;
  upcoming_preorders: ClosingUpcomingPreorder[];
  has_upcoming_preorders: boolean;
  /** "Explicar o dia estranho": vazio na maioria dos dias. */
  pending_episodes?: ClosingPendingEpisode[];
  episode_options?: ClosingEpisodeOption[];
  has_pending_episodes?: boolean;
  /** A forma do movimento por hora, hoje × o mesmo dia típico (0 a 1, sem valores). */
  hourly_shape?: ClosingHourlyShape | null;
  /** Quem fecha ("Admin · gerência"). */
  operator_display?: string;
  /** Pedidos prontos que ninguém veio buscar (#2684). Aviso: não seguram o dia. */
  pending_ready_orders?: ClosingPendingReadyOrder[];
  /** Pedidos abertos que não ficaram prontos (#3169). Aviso: não seguram o dia. */
  pending_open_orders?: ClosingPendingOpenOrder[];
  /** Os dias esquecidos, o mais antigo primeiro, e hoje por último. Vazio: nada a perguntar. */
  days_to_close?: ClosingDayOption[];
  /** O último dia fechado antes de hoje: só o dono recebe. */
  last_closed_day?: string;
  /** Os turnos de caixa fechados hoje, com as causas prováveis de diferença (WP-E11). */
  cash_review?: ClosingShiftCashReview[];
  /** Só o dono recebe: "empty" é nenhum turno a conferir; "unreadable", a leitura falhou. */
  cash_review_state?: "ready" | "empty" | "unreadable";
}

/** Um fato do livro do turno que costuma explicar diferença na gaveta: um registro, com o valor dele. */
export interface ClosingCashCause {
  kind: "high_change" | "cancelled_no_refund" | "cash_out_no_receipt" | "cash_out_receipt_unconfirmed" | "cash_out_receipt_late" | "drawer_no_sale" | "cash_out_above_ledger" | string;
  label: string;
  detail: string;
}

export interface ClosingShiftCashReview {
  shift_id: number;
  terminal_label: string;
  /** "Fechado às 19:02 por joyce" */
  closed_display: string;
  causes: ClosingCashCause[];
  /** O que a gaveta tinha de fato, já com as correções ("R$ 480,00"); nunca o esperado. "" sem contagem. */
  counted_display?: string;
  /** O mesmo número em centavos; null sem contagem. */
  counted_q?: number | null;
  /** A última correção, se houve: "Corrigida às 19:40 por ana: nota achada sob a gaveta." */
  correction_display?: string;
  /** Contado menos esperado, só para quem a loja deixa ver (padrão: o dono); "" para o resto. */
  difference_display?: string;
  expected_display?: string; // o esperado da gaveta: só com o dia fechado, e só o dono recebe
  /** O veredito da tolerância, junto da diferença: "within" · "outside" · "". */
  verdict?: "within" | "outside" | "" | string;
  /** "Dentro da tolerância de R$ 2,00" */
  verdict_display?: string;
  /** O cartão e o Pix da venda mista conferidos às cegas no fechamento (#5257); vazio se não houve. */
  noncash?: ClosingNoncashReview[];
  /** A última correção do cartão e do Pix, se houve: "Corrigida às 19:45 por ana: ..." */
  noncash_correction_display?: string;
  late_display?: string; // do turno aberto noutro dia: "Aberto em 28/12, contado em 29/12 às 7h."; só para quem confere o caixa
}

/** Um meio conferido às cegas: quem fecha lê o contado; esperado, diferença e veredito só quem vê a diferença. */
export interface ClosingNoncashReview {
  method: "card" | "pix" | string;
  /** "Cartão" · "Pix conferido no balcão" */
  label: string;
  /** O que quem fechou digitou: "R$ 1.230,00" */
  counted_display: string;
  /** O mesmo contado, em centavos: é dele que parte a correção (#5278). */
  counted_q?: number;
  /** Só no cartão: o total de cada maquininha, em centavos. */
  reports_q?: number[];
  /** "R$ 1.250,00"; "" para quem não vê a diferença. */
  expected_display?: string;
  /** "-R$ 20,00"; "" para quem não vê a diferença. */
  difference_display?: string;
  verdict?: "within" | "outside" | "" | string;
  /** "Fora da tolerância de R$ 6,25" */
  verdict_display?: string;
}

/** Algo estranho que o sistema notou no dia e ninguém explicou (`OperationEpisode`). */
export interface ClosingPendingEpisode {
  id: number;
  /** O que o sistema MEDIU, em português ("nenhuma venda entre 14h e 16h"). */
  signal: string;
  window_display: string;
}

/** Uma resposta possível, do catálogo (`OperationEpisodeKind`): escolher, nunca digitar. */
export interface ClosingEpisodeOption {
  ref: string;
  label: string;
  hint: string;
}

export interface DayClosingResponse {
  closing: DayClosingProjection;
}

export interface ClosingHourlyShape {
  hours: string[];
  /** `null` nas horas que ainda não chegaram. */
  today: Array<number | null>;
  typical: number[];
  typical_label: string;
  /** "14h" quando o movimento de hoje caiu abaixo da metade do típico dali em diante. */
  drop_after: string;
}
