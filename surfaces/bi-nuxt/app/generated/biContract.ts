// AUTO-GENERATED — do not edit by hand.
// Source of truth: shopman/backstage/projections/bi_*.py
// Regenerate with: python manage.py export_bi_schema

/** Uma parte da perda do dia, com a causa, quem fechou e a hora. */
export interface BILossPart {
  kind: string;
  kind_label: string;
  quantity: string;
  quantity_display: string;
  cause: string;
  who: string;
  at: string;
  counts_as_loss: boolean;
}

/** Tempo de forno agregado por receita ou por forno. */
export interface BIOvenTimeRow {
  ref: string;
  label: string;
  runs: number;
  avg_minutes: string;
  p50_minutes: string;
  p90_minutes: string;
  avg_planned_minutes: string;
}

/** Custo congelado e receita rastreada de um lote finalizado. */
export interface BIProductionBatchMargin {
  ref: string;
  recipe: string;
  date: string;
  revenue_q: number;
  total_q: number | null;
  margin_q: number | null;
  cost_status: string;
  gaps: string[];
  output_quantity: string;
  traced_quantity: string;
  lot_status: string;
  sells_until: string | null;
}

/** O insumo feito aqui que a Contagem do Compras ou o fechamento tirou do estoque, ou que se achou a mais. */
export interface BIStockLoss {
  date: string;
  at: string;
  name: string;
  lot: string;
  quantity_display: string;
  kind: string;
  kind_label: string;
  cause: string;
  who: string;
  cost_q: number | null;
}

/** Um dia da série: produção finalizada e o mix comercial da qualidade. */
export interface BIProductionDay {
  date: string;
  planned: string;
  started: string;
  finished: string;
  loss: string;
  yield_percent: number | null;
  full_price: string;
  discounted: string;
  loss_parts: BILossPart[];
}

/** O período de mesmo tamanho imediatamente anterior (F7 — comparação). */
export interface BIProductionPrevious {
  date_from: string;
  date_to: string;
  batches_finished: number;
  started_total: string;
  finished_total: string;
  loss_total: string;
  finished_by_day: string[];
}

/** BIProductionReport(date_from: 'str', date_to: 'str', days: 'tuple[BIProductionDay, ...]', oven_time_by_recipe: 'tuple[BIOvenTimeRow, ...]', oven_time_by_oven: 'tuple[BIOvenTimeRow, ...]', batches_finished: 'int', batches_started_assumed: 'int', batches_measured: 'int', oven_coverage_percent: 'int', previous: 'BIProductionPrevious', batch_margins: 'tuple[BIProductionBatchMargin, ...]', stock_losses: 'tuple[BIStockLoss, ...]') */
export interface BIProductionReport {
  date_from: string;
  date_to: string;
  days: BIProductionDay[];
  oven_time_by_recipe: BIOvenTimeRow[];
  oven_time_by_oven: BIOvenTimeRow[];
  batches_finished: number;
  batches_started_assumed: number;
  batches_measured: number;
  oven_coverage_percent: number;
  previous: BIProductionPrevious;
  batch_margins: BIProductionBatchMargin[];
  stock_losses: BIStockLoss[];
}

/** Um lote finalizado do produto no dia: o registro de onde o "fez" saiu. */
export interface BIOverShortLot {
  ref: string;
  finished_at: string;
  qty: string;
}

/** BIOverShortHour(hour: 'int', sold: 'str', estimated_lost: 'str') */
export interface BIOverShortHour {
  hour: number;
  sold: string;
  estimated_lost: string;
}

/** Quando os canais tiraram o produto do ar naquele dia (``ShelfOutage``). */
export interface BIOverShortUnavailable {
  at: string;
  channels: string[];
  automatic: boolean;
}

/** BIOverShortRow(sku: 'str', name: 'str', collection_ref: 'str', collection: 'str', verdict: 'str', made: 'str', sold: 'str', leftover: 'str', soldout_at: 'str', lost_estimate: 'str', typical_sold: 'str', typical_made: 'str', history: 'tuple[str, ...]', leftover_cost_q: 'int | None', lots: 'tuple[BIOverShortLot, ...]', sales_by_hour: 'tuple[BIOverShortHour, ...]', history_days: 'tuple[str, ...]', planned: 'str', planned_lots: 'int', orders: 'int', alert_requests: 'int', unavailable: 'tuple[BIOverShortUnavailable, ...]', shift: 'str') */
export interface BIOverShortRow {
  sku: string;
  name: string;
  collection_ref: string;
  collection: string;
  verdict: string;
  made: string;
  sold: string;
  leftover: string;
  soldout_at: string;
  lost_estimate: string;
  typical_sold: string;
  typical_made: string;
  history: string[];
  leftover_cost_q: number | null;
  lots: BIOverShortLot[];
  sales_by_hour: BIOverShortHour[];
  history_days: string[];
  planned: string;
  planned_lots: number;
  orders: number;
  alert_requests: number;
  unavailable: BIOverShortUnavailable[];
  shift: string;
}

/** Uma parte da frase da resposta: um grupo (coleção ou produto) e o turno. */
export interface BIOverShortAnswerGroup {
  label: string;
  kind: string;
  shift: string;
  count: number;
}

/** BIOverShortSummary(short: 'int', over: 'int', right: 'int', lost_estimate: 'str', leftover_units: 'str', leftover_cost_q: 'int', cost_complete: 'bool') */
export interface BIOverShortSummary {
  short: number;
  over: number;
  right: number;
  lost_estimate: string;
  leftover_units: string;
  leftover_cost_q: number;
  cost_complete: boolean;
}

/** O mesmo resumo, em média, nos dias de comparação. */
export interface BIOverShortTypical {
  days: number;
  short: string;
  over: string;
  leftover_units: string;
  leftover_cost_q: number;
}

/** BIOverShortReport(day: 'str', weekday_label: 'str', opens_at: 'str', closes_at: 'str', compare_days: 'tuple[str, ...]', previous_day: 'str', next_day: 'str', plan_day: 'str', rows: 'tuple[BIOverShortRow, ...]', summary: 'BIOverShortSummary', typical: 'BIOverShortTypical', compare: 'str', answer_short: 'tuple[BIOverShortAnswerGroup, ...]', answer_over: 'tuple[BIOverShortAnswerGroup, ...]') */
export interface BIOverShortReport {
  day: string;
  weekday_label: string;
  opens_at: string;
  closes_at: string;
  compare_days: string[];
  previous_day: string;
  next_day: string;
  plan_day: string;
  rows: BIOverShortRow[];
  summary: BIOverShortSummary;
  typical: BIOverShortTypical;
  compare: string;
  answer_short: BIOverShortAnswerGroup[];
  answer_over: BIOverShortAnswerGroup[];
}

/** BISalesDay(date: 'str', orders: 'int', revenue_q: 'int', average_ticket_q: 'int', source: 'str') */
export interface BISalesDay {
  date: string;
  orders: number;
  revenue_q: number;
  average_ticket_q: number;
  source: string;
}

/** BISalesChannelRow(channel_ref: 'str', name: 'str', kind: 'str', orders: 'int', revenue_q: 'int') */
export interface BISalesChannelRow {
  channel_ref: string;
  name: string;
  kind: string;
  orders: number;
  revenue_q: number;
}

/** Um chip de canal: todo canal com venda na janela, antes do recorte. */
export interface BISalesChannelOption {
  ref: string;
  name: string;
  kind: string;
}

/** BITopSkuRow(sku: 'str', name: 'str', qty: 'str', revenue_q: 'int') */
export interface BITopSkuRow {
  sku: string;
  name: string;
  qty: string;
  revenue_q: number;
}

/** O período de MESMO tamanho imediatamente anterior (F7 — comparação). */
export interface BISalesPrevious {
  date_from: string;
  date_to: string;
  orders_total: number;
  revenue_total_q: number;
  average_ticket_q: number;
  revenue_by_day: number[];
  partial_until: string;
}

/** Dia em que o nativo venceu e apagou histórico relevante — declarado, não mudo. */
export interface BISourceConflict {
  date: string;
  native_orders: number;
  historical_dropped: number;
  source: string;
}

/** Desconto de um TIPO de grupo (equipe, parceiro, ...) na janela. */
export interface BISalesDiscountKindRow {
  kind: string;
  amount_q: number;
}

/** Pedido de retirada que ficou pronto e o cliente não veio (#2698). */
export interface BISalesNoShow {
  orders: number;
  paid_q: number;
  refund_q: number;
  retained_q: number;
  loss_q: number;
}

/** BISalesReport(date_from: 'str', date_to: 'str', days: 'tuple[BISalesDay, ...]', by_channel: 'tuple[BISalesChannelRow, ...]', top_skus: 'tuple[BITopSkuRow, ...]', orders_by_hour: 'tuple[int, ...]', orders_by_weekday: 'tuple[int, ...]', orders_total: 'int', revenue_total_q: 'int', delivery_fee_total_q: 'int', average_ticket_q: 'int', cancelled_total: 'int', no_show: 'BISalesNoShow', historical_days: 'int', sources: 'tuple[str, ...]', source_conflicts: 'tuple[BISourceConflict, ...]', previous: 'BISalesPrevious', channel: 'str', channels: 'tuple[BISalesChannelOption, ...]', compare: 'str', closed_weekdays: 'tuple[int, ...]', discount_by_kind: 'tuple[BISalesDiscountKindRow, ...]', discount_kind_total_q: 'int') */
export interface BISalesReport {
  date_from: string;
  date_to: string;
  days: BISalesDay[];
  by_channel: BISalesChannelRow[];
  top_skus: BITopSkuRow[];
  orders_by_hour: number[];
  orders_by_weekday: number[];
  orders_total: number;
  revenue_total_q: number;
  delivery_fee_total_q: number;
  average_ticket_q: number;
  cancelled_total: number;
  no_show: BISalesNoShow;
  historical_days: number;
  sources: string[];
  source_conflicts: BISourceConflict[];
  previous: BISalesPrevious;
  channel: string;
  channels: BISalesChannelOption[];
  compare: string;
  closed_weekdays: number[];
  discount_by_kind: BISalesDiscountKindRow[];
  discount_kind_total_q: number;
}

/** BICashDay(date: 'str', shifts: 'int', difference_q: 'int', sangria_q: 'int', suprimento_q: 'int') */
export interface BICashDay {
  date: string;
  shifts: number;
  difference_q: number;
  sangria_q: number;
  suprimento_q: number;
}

/** O que cada pessoa fez, lido do LIVRO — onde cada linha tem dono. */
export interface BICashOperatorRow {
  operator: string;
  shifts: number;
  difference_q: number;
  drawer_openings: number;
  drawer_unlocks: number;
  change_requests: number;
  account_settled_q: number;
}

/** Uma hora do dia com atividade de gaveta. Só horas com algo aparecem. */
export interface BICashHourRow {
  hour: number;
  drawer_openings: number;
  drawer_unlocks: number;
  blocks: number;
  open_seconds: number;
}

/** BICashMethodRow(method: 'str', amount_q: 'int') */
export interface BICashMethodRow {
  method: string;
  amount_q: number;
}

/** O período de mesmo tamanho imediatamente anterior (F7 — comparação). */
export interface BICashPrevious {
  date_from: string;
  date_to: string;
  shifts_total: number;
  difference_total_q: number;
  difference_by_day: number[];
}

/** BICashAccountRow(customer_name: 'str', balance_q: 'int') */
export interface BICashAccountRow {
  customer_name: string;
  balance_q: number;
}

/** Conta do cliente na janela: o que virou dívida, o que foi acertado, o que está em aberto hoje. */
export interface BICashAccounts {
  sales_q: number;
  settled_q: number;
  settled_cash_q: number;
  open_q: number;
  open_customers: number;
  top_open: BICashAccountRow[];
}

/** O comportamento de gaveta de UMA pessoa — para reconhecer padrão, não só contar. */
export interface BICashDrawerRow {
  operator: string;
  blocks: number;
  open_seconds: number;
  longest_open_seconds: number;
  overrides: number;
  unlock_attempts: number;
  sensor_blind: number;
  left_open: number;
  dismissals: number;
}

/** Um padrão que pede explicação. Não é acusação: é onde olhar. */
export interface BICashDrawerAnomaly {
  code: string;
  operator: string;
  shift_key: number;
  detail: string;
}

/** BICashReport(date_from: 'str', date_to: 'str', days: 'tuple[BICashDay, ...]', by_operator: 'tuple[BICashOperatorRow, ...]', payment_methods: 'tuple[BICashMethodRow, ...]', shifts_total: 'int', difference_total_q: 'int', closings_missing: 'int', previous: 'BICashPrevious', drawer_by_hour: 'tuple[BICashHourRow, ...]', accounts: 'BICashAccounts' = BICashAccounts(sales_q=0, settled_q=0, settled_cash_q=0, open_q=0, open_customers=0, top_open=()), drawer_by_operator: 'tuple[BICashDrawerRow, ...]' = (), drawer_anomalies: 'tuple[BICashDrawerAnomaly, ...]' = ()) */
export interface BICashReport {
  date_from: string;
  date_to: string;
  days: BICashDay[];
  by_operator: BICashOperatorRow[];
  payment_methods: BICashMethodRow[];
  shifts_total: number;
  difference_total_q: number;
  closings_missing: number;
  previous: BICashPrevious;
  drawer_by_hour: BICashHourRow[];
  accounts: BICashAccounts;
  drawer_by_operator: BICashDrawerRow[];
  drawer_anomalies: BICashDrawerAnomaly[];
}

/** BICustomerSegmentRow(segment: 'str', customers: 'int') */
export interface BICustomerSegmentRow {
  segment: string;
  customers: number;
}

/** BICustomersWeekRow(week_start: 'str', new_customers: 'int') */
export interface BICustomersWeekRow {
  week_start: string;
  new_customers: number;
}

/** BICustomersReport(date_from: 'str', date_to: 'str', segments: 'tuple[BICustomerSegmentRow, ...]', new_by_week: 'tuple[BICustomersWeekRow, ...]', customers_total: 'int', with_insight: 'int', at_risk: 'int', average_ticket_q: 'int') */
export interface BICustomersReport {
  date_from: string;
  date_to: string;
  segments: BICustomerSegmentRow[];
  new_by_week: BICustomersWeekRow[];
  customers_total: number;
  with_insight: number;
  at_risk: number;
  average_ticket_q: number;
}

/** Um serviço de entrega no período: corridas, entregas, custo e frete cobrado. */
export interface BIDeliveryCostService {
  service: string;
  name: string;
  rides: number;
  deliveries: number;
  cost_q: number;
  fee_q: number;
  balance_q: number;
  cost_per_delivery_q: number;
}

/** Um dia: corridas, entregas, custo das corridas e frete cobrado. */
export interface BIDeliveryCostDay {
  date: string;
  rides: number;
  deliveries: number;
  cost_q: number;
  fee_q: number;
}

/** BIDeliveryCostReport(date_from: 'str', date_to: 'str', rides: 'int', deliveries: 'int', cost_q: 'int', estimated_rides: 'int', fee_q: 'int', balance_q: 'int', cost_per_delivery_q: 'int', days: 'tuple[BIDeliveryCostDay, ...]', services: 'tuple[BIDeliveryCostService, ...]' = ()) */
export interface BIDeliveryCostReport {
  date_from: string;
  date_to: string;
  rides: number;
  deliveries: number;
  cost_q: number;
  estimated_rides: number;
  fee_q: number;
  balance_q: number;
  cost_per_delivery_q: number;
  days: BIDeliveryCostDay[];
  services: BIDeliveryCostService[];
}

/** Uma linha do recorte: quantos casos e a mediana, em minutos. */
export interface BITimingRow {
  key: string;
  label: string;
  samples: number;
  median_minutes: number;
}

/** Os tempos das corridas de um serviço: quantas e a mediana de cada trecho, em minutos. */
export interface BIRideTimingService {
  service: string;
  name: string;
  rides: number;
  accept_minutes: number | null;
  pickup_minutes: number | null;
  street_minutes: number | null;
  total_minutes: number | null;
}

/** BIDeliveryTimingReport(date_from: 'str', date_to: 'str', prep_samples: 'int', prep_start_fallbacks: 'int', prep_by_sku: 'tuple[BITimingRow, ...]', prep_by_hour: 'tuple[BITimingRow, ...]', prep_by_weekday: 'tuple[BITimingRow, ...]', rides: 'int', courier_accept_by_hour: 'tuple[BITimingRow, ...]', courier_accept_by_weekday: 'tuple[BITimingRow, ...]', courier_pickup_by_hour: 'tuple[BITimingRow, ...]', courier_pickup_by_weekday: 'tuple[BITimingRow, ...]', services: 'tuple[BIRideTimingService, ...]' = ()) */
export interface BIDeliveryTimingReport {
  date_from: string;
  date_to: string;
  prep_samples: number;
  prep_start_fallbacks: number;
  prep_by_sku: BITimingRow[];
  prep_by_hour: BITimingRow[];
  prep_by_weekday: BITimingRow[];
  rides: number;
  courier_accept_by_hour: BITimingRow[];
  courier_accept_by_weekday: BITimingRow[];
  courier_pickup_by_hour: BITimingRow[];
  courier_pickup_by_weekday: BITimingRow[];
  services: BIRideTimingService[];
}

/** Um papel num modelo: chamadas e gasto no período. */
export interface BIAiSpendRow {
  purpose: string;
  purpose_label: string;
  model: string;
  calls: number;
  errors: number;
  denied: number;
  cost_usd_micros: number;
  cost_brl_micros: number | null;
  estimated: boolean;
}

/** Um dia: o gasto e a cotação usada para dizê-lo em reais. */
export interface BIAiSpendDay {
  date: string;
  cost_usd_micros: number;
  cost_brl_micros: number | null;
  rate: string | null;
  quoted_on: string | null;
  provisional: boolean;
}

/** BIAiReason(reason: 'str', label: 'str', count: 'int') */
export interface BIAiReason {
  reason: string;
  label: string;
  count: number;
}

/** Uma pergunta que a Concierge passou à equipe, agrupada pelo texto. */
export interface BIAiGap {
  question: string;
  count: number;
  last_at: string;
  admin_url: string;
}

/** Uma resposta reprovada pela conferência, com a fala do cliente redigida. */
export interface BIAiFallback {
  at: string;
  conversation_id: number;
  customer_text: string;
  reply_text: string;
  reasons: string[];
  admin_url: string;
}

/** BIAiReport(date_from: 'str', date_to: 'str', conference_mode: 'str', cost_usd_micros: 'int', cost_brl_micros: 'int | None', calls: 'int', errors: 'int', denied: 'int', estimated_calls: 'int', provisional_quotes: 'bool', rows: 'tuple[BIAiSpendRow, ...]', days: 'tuple[BIAiSpendDay, ...]', conferred: 'int', would_fall: 'int', reasons: 'tuple[BIAiReason, ...]', gaps: 'tuple[BIAiGap, ...]', fallbacks: 'tuple[BIAiFallback, ...]') */
export interface BIAiReport {
  date_from: string;
  date_to: string;
  conference_mode: string;
  cost_usd_micros: number;
  cost_brl_micros: number | null;
  calls: number;
  errors: number;
  denied: number;
  estimated_calls: number;
  provisional_quotes: boolean;
  rows: BIAiSpendRow[];
  days: BIAiSpendDay[];
  conferred: number;
  would_fall: number;
  reasons: BIAiReason[];
  gaps: BIAiGap[];
  fallbacks: BIAiFallback[];
}

/** Uma encomenda: quando chegou à Cozinha, quando começou, quando ficou pronta. */
export interface BIPreorderKitchenRow {
  ref: string;
  released_at: string;
  started_at: string | null;
  ready_at: string | null;
  wait_minutes: number | null;
  prep_minutes: number | null;
}

/** BIPreorderKitchenReport(date_from: 'str', date_to: 'str', orders: 'int', started: 'int', ready: 'int', wait_median_minutes: 'float | None', prep_median_minutes: 'float | None', rows: 'tuple[BIPreorderKitchenRow, ...]') */
export interface BIPreorderKitchenReport {
  date_from: string;
  date_to: string;
  orders: number;
  started: number;
  ready: number;
  wait_median_minutes: number | null;
  prep_median_minutes: number | null;
  rows: BIPreorderKitchenRow[];
}

/** BIExploreRow(key: 'str', label: 'str', key2: 'str', label2: 'str', value: 'float') */
export interface BIExploreRow {
  key: string;
  label: string;
  key2: string;
  label2: string;
  value: number;
}

/** BIExploreMetricOption(key: 'str', label: 'str', unit: 'str', dimensions: 'tuple[str, ...]', aggregation: 'str' = 'sum') */
export interface BIExploreMetricOption {
  key: string;
  label: string;
  unit: string;
  dimensions: string[];
  aggregation: string;
}

/** BIExploreReport(metric: 'str', metric_label: 'str', unit: 'str', dimension: 'str', dimension_label: 'str', dimension2: 'str', dimension2_label: 'str', date_from: 'str', date_to: 'str', aggregation: 'str', rows: 'tuple[BIExploreRow, ...]', truncated: 'int', metrics: 'tuple[BIExploreMetricOption, ...]') */
export interface BIExploreReport {
  metric: string;
  metric_label: string;
  unit: string;
  dimension: string;
  dimension_label: string;
  dimension2: string;
  dimension2_label: string;
  date_from: string;
  date_to: string;
  aggregation: string;
  rows: BIExploreRow[];
  truncated: number;
  metrics: BIExploreMetricOption[];
}

/** O provável, e a faixa onde caiu metade dos dias parecidos. */
export interface Expectation {
  expected: number;
  low: number;
  high: number;
}

/** Um ramo condicional: 'se fizer calor', 'se chover'. */
export interface ForecastBranch {
  key: string;
  label: string;
  sample_size: number;
  revenue_q: Expectation;
  orders: Expectation;
}

/** A prestação de contas. Sem ela o número vira promessa. */
export interface ForecastBasis {
  sample_size: number;
  applied: string[];
  relaxed: string[];
  unavailable: string[];
  window_from: string;
  window_to: string;
  excluded_closed: number;
  excluded_disrupted: number;
  without_sales: number;
  without_level: number;
  level_revenue_q: number;
  level_days: number;
}

/** Uma ocorrência passada da mesma data comercial. */
export interface OccasionYear {
  date: string;
  revenue_q: number;
  ratio: number;
}

/** O que ESTA data fez nos anos anteriores. */
export interface ForecastOccasion {
  name: string;
  is_eve: boolean;
  years: OccasionYear[];
  expected_revenue_q: number;
}

/** DayForecast(date: 'str', weekday: 'int', weekday_label: 'str', closed: 'bool', closed_reason: 'str', revenue_q: 'Expectation | None', orders: 'Expectation | None', branches: 'tuple[ForecastBranch, ...]', occasion: 'ForecastOccasion | None', basis: 'ForecastBasis | None', missing_reason: 'str') */
export interface DayForecast {
  date: string;
  weekday: number;
  weekday_label: string;
  closed: boolean;
  closed_reason: string;
  revenue_q: Expectation | null;
  orders: Expectation | null;
  branches: ForecastBranch[];
  occasion: ForecastOccasion | null;
  basis: ForecastBasis | null;
  missing_reason: string;
}

/** BIForecastReport(horizon: 'str', target: 'str', date_from: 'str', date_to: 'str', days: 'tuple[DayForecast, ...]', total_revenue_q: 'Expectation | None', total_orders: 'Expectation | None', total_missing_days: 'tuple[str, ...]') */
export interface BIForecastReport {
  horizon: string;
  target: string;
  date_from: string;
  date_to: string;
  days: DayForecast[];
  total_revenue_q: Expectation | null;
  total_orders: Expectation | null;
  total_missing_days: string[];
}

/** Quanto de troco sai por venda em dinheiro — o hábito do bairro. */
export interface ChangeHabit {
  per_cash_order_q: Expectation;
  band: string;
  measured_days: number;
  measured_orders: number;
  unmeasured_orders: number;
  window_from: string;
  window_to: string;
}

/** A tendência da denominação. Nunca uma contagem de peças. */
export interface ChangeMix {
  tendency: string;
  coin_value_percent: number;
  small_change_percent: number;
  sample_size: number;
}

/** DayChangeForecast(date: 'str', weekday: 'int', weekday_label: 'str', closed: 'bool', closed_reason: 'str', change_q: 'Expectation | None', coin_floor_q: 'float | None', cash_orders: 'Expectation | None', cash_share_percent: 'int', cash_share_days: 'int', missing_reason: 'str') */
export interface DayChangeForecast {
  date: string;
  weekday: number;
  weekday_label: string;
  closed: boolean;
  closed_reason: string;
  change_q: Expectation | null;
  coin_floor_q: number | null;
  cash_orders: Expectation | null;
  cash_share_percent: number;
  cash_share_days: number;
  missing_reason: string;
}

/** BIChangeReport(horizon: 'str', target: 'str', date_from: 'str', date_to: 'str', days: 'tuple[DayChangeForecast, ...]', total_change_q: 'Expectation | None', total_missing_days: 'tuple[str, ...]', habit: 'ChangeHabit | None', mix: 'ChangeMix | None', missing_reason: 'str') */
export interface BIChangeReport {
  horizon: string;
  target: string;
  date_from: string;
  date_to: string;
  days: DayChangeForecast[];
  total_change_q: Expectation | null;
  total_missing_days: string[];
  habit: ChangeHabit | null;
  mix: ChangeMix | null;
  missing_reason: string;
}

/** BIProfileReading(key: 'str', label: 'str') */
export interface BIProfileReading {
  key: string;
  label: string;
}

/** BIProfileBand(key: 'str', label: 'str', title: 'str', start: 'int', end: 'int', hours: 'int') */
export interface BIProfileBand {
  key: string;
  label: string;
  title: string;
  start: number;
  end: number;
  hours: number;
}

/** BIProfileRow(reading: 'str', profile: 'str', label: 'str', orders: 'int', orders_share: 'float', revenue_q: 'int', revenue_share: 'float', average_ticket_q: 'int', units_per_order: 'str', distinct_per_order: 'str', orders_by_band: 'tuple[int, ...]', revenue_by_band_q: 'tuple[int, ...]') */
export interface BIProfileRow {
  reading: string;
  profile: string;
  label: string;
  orders: number;
  orders_share: number;
  revenue_q: number;
  revenue_share: number;
  average_ticket_q: number;
  units_per_order: string;
  distinct_per_order: string;
  orders_by_band: number[];
  revenue_by_band_q: number[];
}

/** BIProfileRange(profile: 'str', label: 'str', min_orders: 'int', max_orders: 'int', min_share: 'float', max_share: 'float', min_revenue_q: 'int', max_revenue_q: 'int') */
export interface BIProfileRange {
  profile: string;
  label: string;
  min_orders: number;
  max_orders: number;
  min_share: number;
  max_share: number;
  min_revenue_q: number;
  max_revenue_q: number;
}

/** BIProfileSensitivity(orders_changed: 'int', share_changed: 'float', ranges: 'tuple[BIProfileRange, ...]') */
export interface BIProfileSensitivity {
  orders_changed: number;
  share_changed: number;
  ranges: BIProfileRange[];
}

/** BIProfileCategoryRow(category: 'str', revenue_q: 'int', share: 'float', ready_beverage_q: 'int') */
export interface BIProfileCategoryRow {
  category: string;
  revenue_q: number;
  share: number;
  ready_beverage_q: number;
}

/** BIStrikeCell(weekday: 'int', band: 'str', orders: 'int', with_beverage: 'int', rate: 'float') */
export interface BIStrikeCell {
  weekday: number;
  band: string;
  orders: number;
  with_beverage: number;
  rate: number;
}

/** BIProfileBeverage(orders_with_beverage: 'int', strike_rate: 'float', prepared_rate: 'float', ready_revenue_q: 'int', ready_share: 'float', local_orders: 'int', per_local_order: 'str', beverage_only_orders: 'int', beverage_only_share: 'float', beverage_only_ticket_q: 'int', beverage_only_by_band: 'tuple[int, ...]', by_weekday_band: 'tuple[BIStrikeCell, ...]', by_weekday: 'tuple[BIStrikeCell, ...]', by_band: 'tuple[BIStrikeCell, ...]') */
export interface BIProfileBeverage {
  orders_with_beverage: number;
  strike_rate: number;
  prepared_rate: number;
  ready_revenue_q: number;
  ready_share: number;
  local_orders: number;
  per_local_order: string;
  beverage_only_orders: number;
  beverage_only_share: number;
  beverage_only_ticket_q: number;
  beverage_only_by_band: number[];
  by_weekday_band: BIStrikeCell[];
  by_weekday: BIStrikeCell[];
  by_band: BIStrikeCell[];
}

/** BIRevpashRow(band: 'str', title: 'str', hours: 'int', revenue_local_q: 'int', days: 'int', seats: 'int', revpash_q: 'int') */
export interface BIRevpashRow {
  band: string;
  title: string;
  hours: number;
  revenue_local_q: number;
  days: number;
  seats: number;
  revpash_q: number;
}

/** A leitura em graus: P(alguém sentou) por cesta = maior peso da cesta. */
export interface BIProfileEstimate {
  seated_orders: number;
  seated_share: number;
  seated_revenue_q: number;
  seated_revenue_share: number;
  takeaway_orders: number;
  takeaway_share: number;
  weighted_orders: number;
  unweighted_orders: number;
  seated_by_band: number[];
  orders_by_band: number[];
}

/** BIProfilesPrevious(date_from: 'str', date_to: 'str', counter_orders: 'int', counter_revenue_q: 'int', rows: 'tuple[BIProfileRow, ...]', estimate: 'BIProfileEstimate') */
export interface BIProfilesPrevious {
  date_from: string;
  date_to: string;
  counter_orders: number;
  counter_revenue_q: number;
  rows: BIProfileRow[];
  estimate: BIProfileEstimate;
}

/** BIConsumptionProfilesReport(date_from: 'str', date_to: 'str', weekday: 'int | None', hour_band: 'str', readings: 'tuple[BIProfileReading, ...]', bands: 'tuple[BIProfileBand, ...]', profiles: 'tuple[BIProfileRow, ...]', counter_orders: 'int', counter_revenue_q: 'int', delivery_orders: 'int', delivery_revenue_q: 'int', revenue_total_q: 'int', coverage: 'float', days_with_sales: 'int', estimate: 'BIProfileEstimate', sensitivity: 'BIProfileSensitivity', categories: 'tuple[BIProfileCategoryRow, ...]', category_lines_revenue_q: 'int', category_header_gap_q: 'int', beverage: 'BIProfileBeverage', revpash: 'tuple[BIRevpashRow, ...]', seats: 'int', seats_source: 'str', previous: 'BIProfilesPrevious', consumption_tags_url: 'str' = '') */
export interface BIConsumptionProfilesReport {
  date_from: string;
  date_to: string;
  weekday: number | null;
  hour_band: string;
  readings: BIProfileReading[];
  bands: BIProfileBand[];
  profiles: BIProfileRow[];
  counter_orders: number;
  counter_revenue_q: number;
  delivery_orders: number;
  delivery_revenue_q: number;
  revenue_total_q: number;
  coverage: number;
  days_with_sales: number;
  estimate: BIProfileEstimate;
  sensitivity: BIProfileSensitivity;
  categories: BIProfileCategoryRow[];
  category_lines_revenue_q: number;
  category_header_gap_q: number;
  beverage: BIProfileBeverage;
  revpash: BIRevpashRow[];
  seats: number;
  seats_source: string;
  previous: BIProfilesPrevious;
  consumption_tags_url: string;
}

/** BIScenario(title: 'str', proposal: 'str', basis: 'tuple[str, ...]', unknowns: 'tuple[str, ...]') */
export interface BIScenario {
  title: string;
  proposal: string;
  basis: string[];
  unknowns: string[];
}

/** BIScenarioReportView(id: 'int', generated_at: 'str', focus: 'str', focus_label: 'str', window_from: 'str', window_to: 'str', model: 'str', status: 'str', duration_ms: 'int', requested_by: 'str', scenarios: 'tuple[BIScenario, ...]', error: 'str') */
export interface BIScenarioReportView {
  id: number;
  generated_at: string;
  focus: string;
  focus_label: string;
  window_from: string;
  window_to: string;
  model: string;
  status: string;
  duration_ms: number;
  requested_by: string;
  scenarios: BIScenario[];
  error: string;
}

/** BIScenarioFocus(key: 'str', label: 'str') */
export interface BIScenarioFocus {
  key: string;
  label: string;
}

/** BIScenariosPage(configured: 'bool', focuses: 'tuple[BIScenarioFocus, ...]', reports: 'tuple[BIScenarioReportView, ...]') */
export interface BIScenariosPage {
  configured: boolean;
  focuses: BIScenarioFocus[];
  reports: BIScenarioReportView[];
}
