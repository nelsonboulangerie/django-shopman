// AUTO-GENERATED — do not edit by hand.
// Source of truth: shopman/backstage/projections/production.py + projections/alerts.py + api/_production_mutations.py + api/print_jobs.py
// Regenerate with: python manage.py export_production_schema

/** How the client must identify retries of one projected mutation. */
export interface ProductionActionIdempotencyProjection {
  required: boolean;
  key_scope: string;
}

/** Confirmation UX required before dispatching a projected mutation. */
export interface ProductionActionConfirmationProjection {
  required: boolean;
  reason_required: boolean;
  title: string;
  confirm_label: string;
}

/** An additional authority requirement; D1 may extend this contract. */
export interface ProductionActionApprovalRequirementProjection {
  capability: string;
  approver_must_differ: boolean;
  reason_required: boolean;
}

/** A server-owned action offered by an operational projection. */
export interface ProductionActionProjection {
  ref: string;
  kind: "plan" | "start" | "finish" | "review_qc" | "review_qc_batch" | "correct_qc" | "quick_finish" | "void" | "oven_arm" | "oven_conclude" | "acknowledge_alert" | "open_alert_context" | "confirm_order" | "allocate_blind_codes" | "print_labels" | "register_old_dough" | "authorize_formula_deviation";
  label: string;
  priority: number;
  enabled: boolean;
  reason: string;
  method: "GET" | "POST";
  href: string;
  payload_schema: string;
  expected_rev: number | null;
  idempotency: ProductionActionIdempotencyProjection;
  confirmation: ProductionActionConfirmationProjection;
  approval_requirement: ProductionActionApprovalRequirementProjection | null;
  source_alert_ref: string | null;
  source_alert_effect: "keeps_open" | "acknowledges" | "resolves" | null;
  proof: string;
}

/** OperatorAlertCountsProjection(active: 'int', critical: 'int') */
export interface OperatorAlertCountsProjection {
  active: number;
  critical: number;
}

/** OperatorAlertProjection(pk: 'int', rev: 'int', type: 'str', type_label: 'str', severity: "Literal['warning', 'error', 'critical']", severity_label: 'str', audience: 'str', message: 'str', order_ref: 'str', created_at_display: 'str', actions: 'tuple[ProductionActionProjection, ...]', respond_by_iso: 'str' = '', deadline_kind: 'str' = '', origin_label: 'str' = '', origin_icon: 'str' = '', subject: 'str' = '', on_screen: 'bool' = False, order_schedule_label: 'str' = '', order_schedule_state: 'str' = '') */
export interface OperatorAlertProjection {
  pk: number;
  rev: number;
  type: string;
  type_label: string;
  severity: "warning" | "error" | "critical";
  severity_label: string;
  audience: string;
  message: string;
  order_ref: string;
  created_at_display: string;
  actions: ProductionActionProjection[];
  respond_by_iso: string;
  deadline_kind: string;
  origin_label: string;
  origin_icon: string;
  subject: string;
  on_screen: boolean;
  order_schedule_label: string;
  order_schedule_state: string;
}

/** OperatorAlertsProjection(alerts: 'tuple[OperatorAlertProjection, ...]', counts: 'OperatorAlertCountsProjection', generated_at: 'str' = '', source_revision: 'str' = '', fresh_until: 'str' = '', contract_version: 'int' = 1) */
export interface OperatorAlertsProjection {
  alerts: OperatorAlertProjection[];
  counts: OperatorAlertCountsProjection;
  generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
}

/** Um pedido que conta no prometido de um produto numa data (WP-F08). */
export interface PromisedOrderProjection {
  ref: string;
  customer_first_name: string;
  due_time: string;
  fulfillment_type: string;
  qty: string;
  status: string;
  status_label: string;
}

/** O prometido de um produto numa data, pela régua das reservas (WP-F08). */
export interface ProductionPromisedProjection {
  date: string;
  planned_qty: string;
  ordered_qty: string;
  free_qty: string;
  over_plan_qty: string;
  orders: PromisedOrderProjection[];
}

/** How much of a base recipe is used by an output SKU recipe. */
export interface BaseRecipeUsageProjection {
  ref: string;
  output_sku: string;
  name: string;
  quantity_display: string;
  per_unit_display: string;
}

/** A single work order card on the production board. */
export interface WorkOrderCardProjection {
  pk: number;
  ref: string;
  rev: number;
  recipe_pk: number;
  recipe_ref: string;
  recipe_name: string;
  base_usages: BaseRecipeUsageProjection[];
  output_sku: string;
  status: string;
  status_label: string;
  tone: string;
  planned_qty: string;
  started_qty: string;
  finished_qty: string;
  yield_rate: string;
  loss: string;
  operator_ref: string;
  position_ref: string;
  target_date_display: string;
  started_at_display: string;
  created_at_display: string;
  progress_pct: number;
  can_void: boolean;
  position_name: string;
  created_at_time: string;
  promised: ProductionPromisedProjection | null;
  suggested_qty: string;
}

/** Aggregate counts for the production board header. */
export interface ProductionCountsProjection {
  total: number;
  planned: number;
  started: number;
  finished: number;
  void: number;
  planned_qty: string;
  started_qty: string;
  finished_qty: string;
  loss_qty: string;
}

/** A recipe available for quick production form. */
export interface RecipeOptionProjection {
  pk: number;
  ref: string;
  name: string;
}

/** A base recipe available as an operational filter. */
export interface BaseRecipeOptionProjection {
  ref: string;
  output_sku: string;
  name: string;
  count: number;
}

/** A stock position available for production form. */
export interface PositionOptionProjection {
  pk: number;
  ref: string;
  name: string;
  is_default: boolean;
}

/** Um insumo que não cobre a sugestão, lido antes de planejar (L3). */
export interface SuggestionMaterialShortageProjection {
  sku: string;
  name: string;
  missing_display: string;
  fits_quantity: string;
}

/** Um dia da amostra que sustenta a sugestão, com o desfecho dele. */
export interface SuggestionDayProjection {
  date: string;
  date_display: string;
  outcome: "soldout" | "leftover" | "ok";
  soldout_at: string;
}

/** O porquê que o B.I. levou a esta linha ("Levar ao plano", ``bi-sobra4`` pino 3). */
export interface PlanCarryNoteProjection {
  source_day: string;
  verdict: string;
  made: string;
  sold: string;
  leftover: string;
  soldout_at: string;
  lost_estimate: string;
}

/** A suggested production row from Craftsman demand planning. */
export interface ProductionSuggestionProjection {
  recipe_pk: number;
  recipe_ref: string;
  recipe_name: string;
  base_usages: BaseRecipeUsageProjection[];
  output_sku: string;
  quantity: string;
  committed: string;
  avg_demand: string;
  confidence: string;
  sample_size: number;
  high_demand_applied: boolean;
  projected: string;
  margin: string;
  safety_percent: number;
  same_weekday: boolean;
  season_label: string;
  soldout_days: number;
  waste_percent: number;
  waste_discounted: boolean;
  material_shortages: SuggestionMaterialShortageProjection[];
  fits_quantity: string;
  season_fallback: boolean;
  current_season_label: string;
  recent_days: SuggestionDayProjection[];
  bi_notes: PlanCarryNoteProjection[];
}

/** A high-volume production matrix row grouped by SKU. */
export interface ProductionMatrixRowProjection {
  recipe_pk: number | null;
  output_sku: string;
  recipe_name: string;
  base_usages: BaseRecipeUsageProjection[];
  suggestion: ProductionSuggestionProjection | null;
  planned_orders: WorkOrderCardProjection[];
  started_orders: WorkOrderCardProjection[];
  finished_orders: WorkOrderCardProjection[];
  planned_qty: string;
  started_qty: string;
  finished_qty: string;
  loss_qty: string;
  output_unit: string;
  promised: ProductionPromisedProjection | null;
}

/** A matrix row within a base recipe group. */
export interface ProductionMatrixGroupRowProjection {
  row: ProductionMatrixRowProjection;
  usage: BaseRecipeUsageProjection | null;
}

/** A group of production matrix rows that share a base recipe. */
export interface ProductionMatrixGroupProjection {
  ref: string;
  output_sku: string;
  name: string;
  rows: ProductionMatrixGroupRowProjection[];
}

/** Effective production capabilities for one operator and station context. */
export interface ProductionSurfaceAccess {
  can_manage_all: boolean;
  can_view_suggested: boolean;
  can_edit_suggested: boolean;
  can_view_planned: boolean;
  can_edit_planned: boolean;
  can_view_started: boolean;
  can_edit_started: boolean;
  can_view_finished: boolean;
  can_edit_finished: boolean;
  can_view_unsold: boolean;
  can_edit_unsold: boolean;
  can_view_plan: boolean;
  can_edit_plan: boolean;
  can_start: boolean;
  can_close_qc: boolean;
  can_correct_qc: boolean;
  can_quick_finish: boolean;
  can_override_shortage: boolean;
  can_void: boolean;
  can_record_oven_fact: boolean;
  can_view_reports: boolean;
  can_reveal_blind_map: boolean;
  can_print_prep: boolean;
}

/** Ocasião e clima do dia planejado (``DayContext``). Sem dado, campo vazio. */
export interface ProductionDayContextProjection {
  occasion: string;
  weather: string;
  weather_kind: "forecast" | "measured" | "";
}

/** Top-level read model for the production board. */
export interface ProductionBoardProjection {
  selected_date: string;
  selected_date_display: string;
  selected_position_ref: string;
  selected_operator_ref: string;
  selected_base_recipe: string;
  work_orders: WorkOrderCardProjection[];
  counts: ProductionCountsProjection;
  planned_queue: WorkOrderCardProjection[];
  started_queue: WorkOrderCardProjection[];
  finished_queue: WorkOrderCardProjection[];
  recipes: RecipeOptionProjection[];
  base_recipes: BaseRecipeOptionProjection[];
  positions: PositionOptionProjection[];
  suggestions: ProductionSuggestionProjection[];
  matrix_rows: ProductionMatrixRowProjection[];
  matrix_groups: ProductionMatrixGroupProjection[];
  default_position_pk: number | null;
  access: ProductionSurfaceAccess;
  actions: ProductionActionProjection[];
  purchase_url: string;
  day_context: ProductionDayContextProjection | null;
  previous_open_count: number;
  previous_open_date: string;
  generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
}

/** A physical, unexpired lot that can satisfy one formula ingredient. */
export interface ProductionAvailableBatchProjection {
  ref: string;
  quantity: string;
  unit: string;
  expiry_date: string;
}

/** One frozen recipe participation available for execution adjustment. */
export interface ProductionFormulaLimitProjection {
  ingredient_ref: string;
  sku: string;
  name: string;
  kind: string;
  minimum: string;
  target: string;
  maximum: string;
  unit: string;
  basis_label: string;
  actual: string;
  available_batches: ProductionAvailableBatchProjection[];
}

/** A started work order card for the production KDS. */
export interface ProductionKDSCardProjection {
  pk: number;
  ref: string;
  rev: number;
  output_sku: string;
  recipe_name: string;
  started_qty: string;
  operator_ref: string;
  position_ref: string;
  started_at_display: string;
  elapsed_seconds: number;
  elapsed_minutes: number;
  target_seconds: number;
  timer_status_code: string;
  timer_tone: string;
  can_finish: boolean;
  order_refs: string[];
  formula_limits: ProductionFormulaLimitProjection[];
}

/** Top-level read model for the production KDS. */
export interface ProductionKDSProjection {
  selected_date: string;
  selected_date_display: string;
  cards: ProductionKDSCardProjection[];
  total_count: number;
  late_count: number;
  access: ProductionSurfaceAccess;
  actions: ProductionActionProjection[];
  generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
}

/** ForecastRowProjection(ref: 'str', output_sku: 'str', recipe_name: 'str', qty: 'str', unit: 'str', eta_display: 'str', eta_is_actual: 'bool', status: 'str', status_label: 'str', history_days: 'int') */
export interface ForecastRowProjection {
  ref: string;
  output_sku: string;
  recipe_name: string;
  qty: string;
  unit: string;
  eta_display: string;
  eta_is_actual: boolean;
  status: string;
  status_label: string;
  history_days: number;
}

/** ProductionForecastProjection(selected_date: 'str', selected_date_display: 'str', generated_at_display: 'str', rows: 'tuple[ForecastRowProjection, ...]', access: 'ProductionSurfaceAccess', actions: 'tuple[ProductionActionProjection, ...]' = (), generated_at: 'str' = '', source_revision: 'str' = '', fresh_until: 'str' = '', contract_version: 'int' = 1) */
export interface ProductionForecastProjection {
  selected_date: string;
  selected_date_display: string;
  generated_at_display: string;
  rows: ForecastRowProjection[];
  access: ProductionSurfaceAccess;
  actions: ProductionActionProjection[];
  generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
}

/** Quanto deste insumo cada receita do dia consome. */
export interface MiseEnPlaceBreakdownProjection {
  recipe_name: string;
  output_sku: string;
  quantity_display: string;
}

/** One aggregated ingredient line for the day's mise en place. */
export interface MiseEnPlaceLineProjection {
  sku: string;
  name: string;
  quantity_display: string;
  unit: string;
  is_subrecipe: boolean;
  available_display: string;
  is_short: boolean;
  breakdown: MiseEnPlaceBreakdownProjection[];
  annotation: string;
  margin_display: string;
  margin_reason: string;
  missing_display: string;
}

/** Aggregated material needs for the day's open work orders. */
export interface ProductionMiseEnPlaceProjection {
  selected_date: string;
  selected_date_display: string;
  expanded: boolean;
  lines: MiseEnPlaceLineProjection[];
  has_lines: boolean;
  work_order_count: number;
  has_stock_readings: boolean;
  yield_margin_applied: boolean;
  yield_margin_note: string;
  access: ProductionSurfaceAccess;
  purchase_url: string;
  previous_open_count: number;
  previous_open_date: string;
  actions: ProductionActionProjection[];
  generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
}

/** One ingredient line for a thermal weighing ticket. */
export interface ProductionWeighingIngredientProjection {
  sku: string;
  name: string;
  quantity_display: string;
  target_display: string;
  annotation: string;
  is_subrecipe: boolean;
  theoretical_g: string | null;
  target_g: string | null;
  rounding_delta_g: string | null;
  accepted_min_g: string | null;
  accepted_max_g: string | null;
}

/** Closed printable row contract for one weighing ingredient. */
export interface ProductionWeighingTableRowProjection {
  cols: string[];
}

/** Versioned table contract shared with the thermal renderer. */
export interface ProductionWeighingTableProjection {
  contract_version: number;
  headers: string[];
  rows: ProductionWeighingTableRowProjection[];
}

/** Print route, media geometry and this device's optional local agent. */
export interface ProductionPrintDestinationProjection {
  label: string;
  status_label: string;
  available: boolean;
  label_width_mm: number;
  label_height_mm: number;
  printable_width_mm: number;
  local_agent_available: boolean;
  local_agent_url: string;
  local_agent_token: string;
}

/** A printable weighing ticket for one recipe/base recipe. */
export interface ProductionWeighingTicketProjection {
  ticket_ref: string;
  recipe_ref: string;
  output_sku: string;
  name: string;
  output_quantity_display: string;
  dough_weight_display: string;
  total_weight_display: string;
  theoretical_total_g: string | null;
  target_total_g: string | null;
  rounding_delta_total_g: string | null;
  sources_display: string;
  ingredients: ProductionWeighingIngredientProjection[];
  table: ProductionWeighingTableProjection;
  blind_code: string;
  made_display: string;
  expiry_display: string;
  validity_configured: boolean;
  validity_source: string;
  lot_refs: string[];
}

/** Printable weighing tickets for saved production planning. */
export interface ProductionWeighingProjection {
  selected_date: string;
  selected_date_display: string;
  selected_position_ref: string;
  selected_base_recipe: string;
  scale_precision_g: string;
  scale_precision_display: string;
  scale_rounding_note: string;
  tickets: ProductionWeighingTicketProjection[];
  codes_ready: boolean;
  print_destination: ProductionPrintDestinationProjection | null;
  access: ProductionSurfaceAccess;
  actions: ProductionActionProjection[];
  generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
}

/** One blind code ↔ prep row of the manager's correlation map. */
export interface ProductionBlindMapRowProjection {
  code: string;
  name: string;
  output_quantity_display: string;
}

/** Manager-only map of the day's blind codes to their preps. */
export interface ProductionBlindMapProjection {
  selected_date: string;
  selected_date_display: string;
  rows: ProductionBlindMapRowProjection[];
  access: ProductionSurfaceAccess;
  actions: ProductionActionProjection[];
  generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
}

/** Uma parte da diferença do lote: o que foi, quanto, por quê, quem e quando. */
export interface LossPartProjection {
  kind: string;
  kind_label: string;
  quantity: string;
  quantity_display: string;
  cause: string;
  who: string;
  at: string;
  counts_as_loss: boolean;
}

/** A perda do dia numa grandeza só (peça, massa ou volume), com as duas partes. */
export interface DayLossByUnitProjection {
  unit_label: string;
  total_display: string;
  declared_display: string;
  shortfall_display: string;
  heading: string;
}

/** A work order history row for production audit reports. */
export interface WorkOrderReportRow {
  ref: string;
  date: string;
  recipe_ref: string;
  recipe_name: string;
  position_ref: string;
  qty_planned: string;
  qty_started: string;
  started_assumed: boolean;
  qty_finished: string;
  qty_loss: string;
  yield_rate: string;
  operator_ref: string;
  started_at: string;
  finished_at: string;
  duration_minutes: string;
  date_display: string;
  position_name: string;
  operator_name: string;
  unit_label: string;
  qty_planned_display: string;
  qty_started_display: string;
  qty_finished_display: string;
  qty_loss_display: string;
  loss_declared: string;
  loss_shortfall: string;
  loss_overshoot: string;
  loss_parts: LossPartProjection[];
  duration_display: string;
}

/** A started work order that exceeded its configured target window. */
export interface ProductionLateWorkOrderProjection {
  pk: number;
  ref: string;
  output_sku: string;
  recipe_name: string;
  operator_ref: string;
  elapsed_minutes: number;
  target_minutes: number;
  operator_name: string;
}

/** Top-level read model for the production dashboard. */
export interface ProductionDashboardProjection {
  selected_date: string;
  selected_date_display: string;
  planned_orders: number;
  started_orders: number;
  finished_orders: number;
  void_orders: number;
  planned_qty: string;
  started_qty: string;
  finished_qty: string;
  loss_qty: string;
  average_yield_rate: string;
  capacity_percent: number | null;
  late_orders: ProductionLateWorkOrderProjection[];
  access: ProductionSurfaceAccess;
  planned_display: string;
  loss_display: string;
  loss_hint: string;
  planned_hint: string;
  loss_by_unit: DayLossByUnitProjection[];
  loss_lots: WorkOrderReportRow[];
  actions: ProductionActionProjection[];
  generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
}

/** Um grau da escala de QC (ADR-017 §6). */
export interface QCGradeProjection {
  ref: string;
  label: string;
  rank: number;
  markdown_percent: number;
  is_default: boolean;
}

/** Um defeito do catálogo de QC — o ``hint`` é a segunda linha do botão. */
export interface QCDefectProjection {
  ref: string;
  label: string;
  hint: string;
  forces_discard: boolean;
}

/** Um motivo pronto de "rendeu menos" ou "rendeu mais" (#3395). */
export interface QCYieldReasonProjection {
  ref: string;
  label: string;
  kind: "shortfall" | "overshoot";
  measure: "any" | "count" | "measured";
}

/** One mutually-exclusive bucket of the effective closed-batch QC. */
export interface QCPartitionGroupProjection {
  quantity: string;
  quality_grade_ref: string;
  quality_defect_ref: string;
  loss: boolean;
}

/** Uma fornada do dia no painel do quiosque de QC. */
export interface QCOrderCardProjection {
  pk: number;
  ref: string;
  rev: number;
  recipe_name: string;
  output_sku: string;
  position_ref: string;
  position_name: string;
  status: string;
  planned_qty: string;
  started_qty: string;
  started_at_display: string;
  elapsed_minutes: number;
  can_close: boolean;
  closed: boolean;
  can_correct: boolean;
  quality_reviewed: boolean;
  partition: QCPartitionGroupProjection[];
  correction_count: number;
  last_correction_at_display: string;
  full_price_qty: string;
  discounted_qty: string;
  loss_qty: string;
  quality_exception: boolean;
  closed_by: string;
  closed_at_display: string;
  typical_loss_qty: string;
  alert_waiting_count: number | null;
  output_unit: string;
  oven_until_display: string;
  promised: ProductionPromisedProjection | null;
}

/** O quiosque do fournil (ADR-017 §9): ordens do dia + catálogos de QC. */
export interface QCKioskProjection {
  selected_date: string;
  selected_date_display: string;
  orders: QCOrderCardProjection[];
  closed_count: number;
  total_count: number;
  grades: QCGradeProjection[];
  defects: QCDefectProjection[];
  recipes: RecipeOptionProjection[];
  yield_reasons: QCYieldReasonProjection[];
  previous_open_count: number;
  previous_open_date: string;
  access: ProductionSurfaceAccess;
  actions: ProductionActionProjection[];
  generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
}

/** Normalized filters for production reports. */
export interface ProductionReportFilters {
  date_from: string;
  date_to: string;
  report_kind: string;
  recipe_ref: string;
  position_ref: string;
  operator_ref: string;
  status: string;
}

/** Aggregated productivity by production operator. */
export interface OperatorProductivityRow {
  operator_ref: string;
  operator_name: string;
  wo_count: number;
  qty_total: string;
  yield_avg: string;
  duration_avg_minutes: string;
  qty_total_display: string;
  duration_avg_display: string;
  qty_count_display: string;
  qty_mass_display: string;
  qty_volume_display: string;
}

/** Aggregated waste by recipe. */
export interface RecipeWasteRow {
  recipe_ref: string;
  recipe_name: string;
  wo_count: number;
  loss_total: string;
  yield_avg: string;
  capacity_utilization: string;
  unit_label: string;
  loss_total_display: string;
  loss_declared_display: string;
  loss_shortfall_display: string;
}

/** Partição de qualidade agregada por receita × grau × defeito (ADR-017). */
export interface QualityReportRow {
  recipe_ref: string;
  recipe_name: string;
  grade_ref: string;
  grade_label: string;
  defect_ref: string;
  defect_label: string;
  quantity: string;
  share: string;
}

/** Top-level read model for production reports. */
export interface ProductionReportsProjection {
  filters: ProductionReportFilters;
  history_rows: WorkOrderReportRow[];
  operator_rows: OperatorProductivityRow[];
  waste_rows: RecipeWasteRow[];
  quality_rows: QualityReportRow[];
  available_recipes: RecipeOptionProjection[];
  available_positions: PositionOptionProjection[];
  access: ProductionSurfaceAccess;
  actions: ProductionActionProjection[];
  generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
}

/** Minimal authoritative WorkOrder state returned after every mutation. */
export interface ProductionMutationCurrent {
  pk: number;
  ref: string;
  status: string;
  rev: number;
}

/** ProductionPlanMutationSuccess(ok: 'bool', result: 'str', output_sku: 'str', wo_ref: 'str', quantity: 'str', current: 'ProductionMutationCurrent | None') */
export interface ProductionPlanMutationSuccess {
  ok: boolean;
  result: string;
  output_sku: string;
  wo_ref: string;
  quantity: string;
  current: ProductionMutationCurrent | null;
}

/** ProductionWorkOrderMutationSuccess(ok: 'bool', wo_ref: 'str', quantity: 'str', current: 'ProductionMutationCurrent | None') */
export interface ProductionWorkOrderMutationSuccess {
  ok: boolean;
  wo_ref: string;
  quantity: string;
  current: ProductionMutationCurrent | null;
}

/** ProductionOldDoughMutationSuccess(ok: 'bool', sku: 'str', name: 'str', batch_ref: 'str', quantity_g: 'str', expiry_date: 'str', recipe_version_ref: 'str', replayed: 'bool') */
export interface ProductionOldDoughMutationSuccess {
  ok: boolean;
  sku: string;
  name: string;
  batch_ref: string;
  quantity_g: string;
  expiry_date: string;
  recipe_version_ref: string;
  replayed: boolean;
}

/** ProductionFormulaDeviationMutationSuccess(ok: 'bool', ingredient_ref: 'str', ingredient_sku: 'str', ingredient_name: 'str', expected: 'dict', actual: 'str', reason: 'str', impact: 'dict', work_order_rev: 'int', replayed: 'bool') */
export interface ProductionFormulaDeviationMutationSuccess {
  ok: boolean;
  ingredient_ref: string;
  ingredient_sku: string;
  ingredient_name: string;
  expected: Record<string, unknown>;
  actual: string;
  reason: string;
  impact: Record<string, unknown>;
  work_order_rev: number;
  replayed: boolean;
}

/** ProductionQualityReviewBatchMutationSuccess(ok: 'bool', reviewed_count: 'int', current: 'tuple[ProductionMutationCurrent, ...]') */
export interface ProductionQualityReviewBatchMutationSuccess {
  ok: boolean;
  reviewed_count: number;
  current: ProductionMutationCurrent[];
}

/** ProductionVoidMutationSuccess(ok: 'bool', wo_ref: 'str', current: 'ProductionMutationCurrent | None') */
export interface ProductionVoidMutationSuccess {
  ok: boolean;
  wo_ref: string;
  current: ProductionMutationCurrent | null;
}

/** ProductionOvenArmMutationSuccess(ok: 'bool', run_id: 'int', run_status: 'str', current: 'ProductionMutationCurrent | None') */
export interface ProductionOvenArmMutationSuccess {
  ok: boolean;
  run_id: number;
  run_status: string;
  current: ProductionMutationCurrent | null;
}

/** ProductionOvenConcludeMutationSuccess(ok: 'bool', measured: 'bool', run_id: 'int', run_status: 'str', current: 'ProductionMutationCurrent | None') */
export interface ProductionOvenConcludeMutationSuccess {
  ok: boolean;
  measured: boolean;
  run_id: number;
  run_status: string;
  current: ProductionMutationCurrent | null;
}

/** AlertAckMutationSuccess(ok: 'bool', pk: 'int') */
export interface AlertAckMutationSuccess {
  ok: boolean;
  pk: number;
}

/** ProductionValidationIssue(field: 'str', code: 'str', message: 'str') */
export interface ProductionValidationIssue {
  field: string;
  code: string;
  message: string;
}

/** ProductionValidationErrorBody(code: "Literal['validation_error']", issues: 'tuple[ProductionValidationIssue, ...]') */
export interface ProductionValidationErrorBody {
  code: "validation_error";
  issues: ProductionValidationIssue[];
}

/** O dialeto da casa (``docs/reference/errors.md``) por cima do superset. */
export interface ProductionValidationErrorEnvelope {
  detail: string;
  error: ProductionValidationErrorBody;
  field: string | null;
  errors: Record<string, string[]> | null;
}

/** ProductionConflictRecovery(action: "Literal['refresh', 'retry']", label: 'str') */
export interface ProductionConflictRecovery {
  action: "refresh" | "retry";
  label: string;
}

/** ProductionConflictErrorBody(code: "Literal['conflict', 'oven_run_missing', 'quick_finish_incomplete', 'quality_correction_blocked']", sent_rev: 'int | None', current_rev: 'int | None', current: 'ProductionMutationCurrent | None', recovery: 'ProductionConflictRecovery') */
export interface ProductionConflictErrorBody {
  code: "conflict" | "oven_run_missing" | "quick_finish_incomplete" | "quality_correction_blocked";
  sent_rev: number | null;
  current_rev: number | null;
  current: ProductionMutationCurrent | null;
  recovery: ProductionConflictRecovery;
}

/** ProductionConflictErrorEnvelope(detail: 'str', error: 'ProductionConflictErrorBody') */
export interface ProductionConflictErrorEnvelope {
  detail: string;
  error: ProductionConflictErrorBody;
}

/** ProductionStaleProjectionErrorBody(code: "Literal['stale_projection']", age_seconds: 'int | None', sent_rev: 'int | None', current_rev: 'int | None', current: 'ProductionMutationCurrent | None', recovery: 'ProductionConflictRecovery') */
export interface ProductionStaleProjectionErrorBody {
  code: "stale_projection";
  age_seconds: number | null;
  sent_rev: number | null;
  current_rev: number | null;
  current: ProductionMutationCurrent | null;
  recovery: ProductionConflictRecovery;
}

/** ProductionStaleProjectionErrorEnvelope(detail: 'str', error: 'ProductionStaleProjectionErrorBody') */
export interface ProductionStaleProjectionErrorEnvelope {
  detail: string;
  error: ProductionStaleProjectionErrorBody;
}

/** ProductionForbiddenRecovery(action: "Literal['request_access']", label: 'str') */
export interface ProductionForbiddenRecovery {
  action: "request_access";
  label: string;
}

/** ProductionForbiddenErrorBody(code: "Literal['forbidden']", capability: 'str', recovery: 'ProductionForbiddenRecovery') */
export interface ProductionForbiddenErrorBody {
  code: "forbidden";
  capability: string;
  recovery: ProductionForbiddenRecovery;
}

/** ProductionForbiddenErrorEnvelope(detail: 'str', error: 'ProductionForbiddenErrorBody') */
export interface ProductionForbiddenErrorEnvelope {
  detail: string;
  error: ProductionForbiddenErrorBody;
}

/** ProductionNotFoundErrorBody(code: "Literal['not_found']", resource: 'str', identifier: 'str') */
export interface ProductionNotFoundErrorBody {
  code: "not_found";
  resource: string;
  identifier: string;
}

/** ProductionNotFoundErrorEnvelope(detail: 'str', error: 'ProductionNotFoundErrorBody') */
export interface ProductionNotFoundErrorEnvelope {
  detail: string;
  error: ProductionNotFoundErrorBody;
}

/** ProductionShortagePossibility(kind: "Literal['retry', 'force', 'confirm', 'purchase', 'request_purchase']", label: 'str', enabled: 'bool', proof: 'str', href: 'str') */
export interface ProductionShortagePossibility {
  kind: "retry" | "force" | "confirm" | "purchase" | "request_purchase";
  label: string;
  enabled: boolean;
  proof: string;
  href: string;
}

/** Quem pode assinar a falta de insumo (Gerente e Dono, D-042). */
export interface ProductionShortageAuthorizer {
  id: number;
  username: string;
  name: string;
  pin_digits: number | null;
}

/** ProductionShortageAuthorizationResponse(override_proof: 'str', authorizer_name: 'str') */
export interface ProductionShortageAuthorizationResponse {
  override_proof: string;
  authorizer_name: string;
}

/** O que ficou solicitado ao Compras: os insumos e a frase de confirmação. */
export interface ProductionPurchaseRequestResponse {
  requested_skus: string[];
  detail: string;
}

/** ProductionMaterialShortageItem(sku: 'str', name: 'str', unit: 'str', needed: 'str', available: 'str', shortage: 'str', shortage_display: 'str', needed_display: 'str', available_display: 'str', produced_here: 'bool') */
export interface ProductionMaterialShortageItem {
  sku: string;
  name: string;
  unit: string;
  needed: string;
  available: string;
  shortage: string;
  shortage_display: string;
  needed_display: string;
  available_display: string;
  produced_here: boolean;
}

/** ProductionMaterialShortageErrorBody(code: "Literal['material_shortage']", stage: "Literal['start', 'finish']", work_order_ref: 'str', idempotency_key: 'str', possibilities: 'tuple[ProductionShortagePossibility, ...]', missing: 'tuple[ProductionMaterialShortageItem, ...]', authorizers: 'tuple[ProductionShortageAuthorizer, ...]') */
export interface ProductionMaterialShortageErrorBody {
  code: "material_shortage";
  stage: "start" | "finish";
  work_order_ref: string;
  idempotency_key: string;
  possibilities: ProductionShortagePossibility[];
  missing: ProductionMaterialShortageItem[];
  authorizers: ProductionShortageAuthorizer[];
}

/** ProductionMaterialShortageErrorEnvelope(detail: 'str', error: 'ProductionMaterialShortageErrorBody') */
export interface ProductionMaterialShortageErrorEnvelope {
  detail: string;
  error: ProductionMaterialShortageErrorBody;
}

/** ProductionOrderShortageLine(ref: 'str', qty: 'str') */
export interface ProductionOrderShortageLine {
  ref: string;
  qty: string;
}

/** ProductionOrderShortageErrorBody(code: "Literal['order_shortage']", work_order_ref: 'str', idempotency_key: 'str', possibilities: 'tuple[ProductionShortagePossibility, ...]', required: 'str', requested: 'str', order_refs: 'tuple[str, ...]', orders: 'tuple[ProductionOrderShortageLine, ...]') */
export interface ProductionOrderShortageErrorBody {
  code: "order_shortage";
  work_order_ref: string;
  idempotency_key: string;
  possibilities: ProductionShortagePossibility[];
  required: string;
  requested: string;
  order_refs: string[];
  orders: ProductionOrderShortageLine[];
}

/** ProductionOrderShortageErrorEnvelope(detail: 'str', error: 'ProductionOrderShortageErrorBody') */
export interface ProductionOrderShortageErrorEnvelope {
  detail: string;
  error: ProductionOrderShortageErrorBody;
}

export interface ProductionPartitionGroupRequest {
  quantity: string;
  quality_grade_ref?: string;
  quality_defect_ref?: string;
  loss?: boolean;
}

export interface ProductionQualityReviewBatchItemRequest {
  work_order_id: number;
  expected_rev: number;
}

export interface ProductionPurchaseRequestRequest {
  purchase_request_proof: string;
}

export interface ProductionShortageAuthorizationRequest {
  override_proof: string;
  username?: string;
  pin?: string;
  badge?: string;
}

export interface ProductionPlanMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  override_proof?: string;
  recipe_id: number;
  work_order_id?: number | null;
  quantity: string;
  target_date: string;
  position_ref: string;
  operator_ref?: string;
  reason?: string;
  source?: "manual" | "suggested";
  force?: boolean;
  expected_rev: number | null;
}

export interface ProductionStartMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  expected_rev: number;
  short_lot_proof?: string;
  material_shortage_proof?: string;
  quantity: string;
  position_id?: string;
  operator_ref?: string;
  note?: string;
}

export interface ProductionOldDoughMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  expected_rev: number;
  quantity: string;
  unit?: "g" | "kg";
  expiry_date: string;
  position_ref?: string;
  note?: string;
}

export interface ProductionFormulaDeviationMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  expected_rev: number;
  ingredient_ref: string;
  actual_quantity: string;
  batch_ref?: string;
  reason: string;
}

export interface ProductionFinishMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  expected_rev: number;
  short_lot_proof?: string;
  override_proof?: string;
  quantity: string;
  force?: boolean;
  reason?: string;
  yield_deviation_confirmed?: boolean;
  yield_deviation_reason?: string;
  quality?: string;
  partition?: ProductionPartitionGroupRequest[];
}

export interface ProductionQualityReviewMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  expected_rev: number;
}

export interface ProductionQualityReviewBatchMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  target_date: string;
  items: ProductionQualityReviewBatchItemRequest[];
}

export interface ProductionQualityCorrectionMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  expected_rev: number;
  partition: ProductionPartitionGroupRequest[];
  reason: string;
}

export interface ProductionQuickFinishMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  override_proof?: string;
  recipe_id: number;
  quantity: string;
  position_id?: string;
  force?: boolean;
  reason?: string;
  partition?: ProductionPartitionGroupRequest[];
}

export interface ProductionVoidMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  expected_rev: number;
  reason: string;
}

export interface ProductionOvenArmMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  expected_rev: number;
  planned_seconds: number;
  operator_ref?: string;
}

export interface ProductionOvenConcludeMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  expected_rev: number;
}

export interface AlertAckMutationRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  expected_rev: number;
}

export interface ProductionWeighingPrintJobRequest {
  idempotency_key: string;
  projection_generated_at: string;
  source_revision: string;
  fresh_until: string;
  contract_version: number;
  action_ref: string;
  action_proof: string;
  selected_date: string;
  position?: string;
  base_recipe?: string;
  mode: "blind" | "explicit";
  transport: "relay" | "browser";
  ticket_refs: string[];
}

/** Generated production writer. Errors use the envelopes above. */
async function postProductionMutation<T>(href: string, body: unknown): Promise<T> {
  const post = $fetch as unknown as (
    request: string,
    options: { method: "POST"; body: unknown },
  ) => Promise<T>;
  return post(href, { method: "POST", body });
}

export function requestProductionPurchase(body: ProductionPurchaseRequestRequest): Promise<ProductionPurchaseRequestResponse> {
  return postProductionMutation<ProductionPurchaseRequestResponse>("/api/v1/backstage/production/purchase-request/", body);
}

export function authorizeProductionShortage(body: ProductionShortageAuthorizationRequest): Promise<ProductionShortageAuthorizationResponse> {
  return postProductionMutation<ProductionShortageAuthorizationResponse>("/api/v1/backstage/production/shortage-authorization/", body);
}

export function planProduction(body: ProductionPlanMutationRequest): Promise<ProductionPlanMutationSuccess> {
  return postProductionMutation<ProductionPlanMutationSuccess>("/api/v1/backstage/production/plan/", body);
}

export function startProductionWorkOrder(workOrderId: number, body: ProductionStartMutationRequest): Promise<ProductionWorkOrderMutationSuccess> {
  return postProductionMutation<ProductionWorkOrderMutationSuccess>(`/api/v1/backstage/production/${workOrderId}/start/`, body);
}

export function registerProductionOldDough(workOrderId: number, body: ProductionOldDoughMutationRequest): Promise<ProductionOldDoughMutationSuccess> {
  return postProductionMutation<ProductionOldDoughMutationSuccess>(`/api/v1/backstage/production/${workOrderId}/old-dough/`, body);
}

export function authorizeProductionFormulaDeviation(workOrderId: number, body: ProductionFormulaDeviationMutationRequest): Promise<ProductionFormulaDeviationMutationSuccess> {
  return postProductionMutation<ProductionFormulaDeviationMutationSuccess>(`/api/v1/backstage/production/${workOrderId}/formula-deviation/`, body);
}

export function finishProductionWorkOrder(workOrderId: number, body: ProductionFinishMutationRequest): Promise<ProductionWorkOrderMutationSuccess> {
  return postProductionMutation<ProductionWorkOrderMutationSuccess>(`/api/v1/backstage/production/${workOrderId}/finish/`, body);
}

export function reviewProductionQuality(workOrderId: number, body: ProductionQualityReviewMutationRequest): Promise<ProductionWorkOrderMutationSuccess> {
  return postProductionMutation<ProductionWorkOrderMutationSuccess>(`/api/v1/backstage/production/${workOrderId}/quality-review/`, body);
}

export function reviewProductionQualityBatch(body: ProductionQualityReviewBatchMutationRequest): Promise<ProductionQualityReviewBatchMutationSuccess> {
  return postProductionMutation<ProductionQualityReviewBatchMutationSuccess>("/api/v1/backstage/production/quality-review/batch/", body);
}

export function correctProductionQuality(workOrderId: number, body: ProductionQualityCorrectionMutationRequest): Promise<ProductionWorkOrderMutationSuccess> {
  return postProductionMutation<ProductionWorkOrderMutationSuccess>(`/api/v1/backstage/production/${workOrderId}/quality-correction/`, body);
}

export function quickFinishProduction(body: ProductionQuickFinishMutationRequest): Promise<ProductionWorkOrderMutationSuccess> {
  return postProductionMutation<ProductionWorkOrderMutationSuccess>("/api/v1/backstage/production/quick-finish/", body);
}

export function voidProductionWorkOrder(workOrderId: number, body: ProductionVoidMutationRequest): Promise<ProductionVoidMutationSuccess> {
  return postProductionMutation<ProductionVoidMutationSuccess>(`/api/v1/backstage/production/${workOrderId}/void/`, body);
}

export function armProductionOven(workOrderId: number, body: ProductionOvenArmMutationRequest): Promise<ProductionOvenArmMutationSuccess> {
  return postProductionMutation<ProductionOvenArmMutationSuccess>(`/api/v1/backstage/production/${workOrderId}/oven/arm/`, body);
}

export function concludeProductionOven(workOrderId: number, body: ProductionOvenConcludeMutationRequest): Promise<ProductionOvenConcludeMutationSuccess> {
  return postProductionMutation<ProductionOvenConcludeMutationSuccess>(`/api/v1/backstage/production/${workOrderId}/oven/conclude/`, body);
}

export function acknowledgeOperatorAlert(alertId: number, body: AlertAckMutationRequest): Promise<AlertAckMutationSuccess> {
  return postProductionMutation<AlertAckMutationSuccess>(`/api/v1/backstage/alerts/${alertId}/ack/`, body);
}
