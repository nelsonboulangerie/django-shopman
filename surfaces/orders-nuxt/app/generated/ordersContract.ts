// AUTO-GENERATED — do not edit by hand.
// Source of truth: shopman/backstage/projections/order_queue.py + shopman/shop/projections/types.py + shopman/backstage/projections/catalog.py + shopman/backstage/projections/feeds.py + shopman/backstage/projections/channel_health.py + shopman/backstage/projections/customers.py + shopman/backstage/projections/preorders.py + shopman/backstage/projections/customer_groups.py + shopman/backstage/projections/notification_receipts.py + shopman/backstage/projections/order_history.py + shopman/backstage/projections/order_attention.py + shopman/backstage/projections/deliveries.py + shopman/backstage/projections/house_rides.py + shopman/backstage/projections/order_pending.py + shopman/backstage/projections/order_promise.py + shopman/backstage/projections/order_promise_resolution.py
// Regenerate with: python manage.py export_orders_schema

/** CatalogPricePreviewCell(id: 'int', sku: 'str', surface_ref: 'str', tier: 'str', before_q: 'int', after_q: 'int') */
export interface CatalogPricePreviewCell {
  id: number;
  sku: string;
  surface_ref: string;
  tier: string;
  before_q: number;
  after_q: number;
}

/** CatalogPricePreview(base_revision: 'str', expected_actor_id: 'int', cells: 'tuple[CatalogPricePreviewCell, ...]', limit: 'int') */
export interface CatalogPricePreview {
  base_revision: string;
  expected_actor_id: number;
  cells: CatalogPricePreviewCell[];
  limit: number;
}

/** CatalogPublicationCell(sku: 'str', surface_ref: 'str', tier: 'str', before: 'dict[str, bool]', after: 'dict[str, bool]') */
export interface CatalogPublicationCell {
  sku: string;
  surface_ref: string;
  tier: string;
  before: Record<string, boolean>;
  after: Record<string, boolean>;
}

/** CatalogPublicationSkip(sku: 'str', surface_ref: 'str', reason: 'str') */
export interface CatalogPublicationSkip {
  sku: string;
  surface_ref: string;
  reason: string;
}

/** CatalogPublicationPreview(base_revision: 'str', expected_actor_id: 'int', cells: 'tuple[CatalogPublicationCell, ...]', skipped: 'tuple[CatalogPublicationSkip, ...]', limit: 'int') */
export interface CatalogPublicationPreview {
  base_revision: string;
  expected_actor_id: number;
  cells: CatalogPublicationCell[];
  skipped: CatalogPublicationSkip[];
  limit: number;
}

/** Canonical action offered by a Shopman projection to any surface. */
export interface Action {
  ref: string;
  kind: string;
  label: string;
  priority: string;
  enabled: boolean;
  reason: string;
  href: string;
  method: string;
  payload_schema: Record<string, unknown>;
  idempotency: string;
  confirmation: Record<string, unknown>;
  value: string;
}

/** IFoodNegotiationChoice(value: str, label: str) */
export interface IFoodNegotiationChoice {
  value: string;
  label: string;
}

/** Uma contraproposta que o operador pode enviar. */
export interface IFoodNegotiationAlternative {
  id: string;
  type: string;
  label: string;
  max_amount_q: number;
  max_amount_display: string;
  minutes_options: number[];
  reason_options: IFoodNegotiationChoice[];
}

/** IFoodNegotiationProjection(id: str, type: str, action: str, message: str, expires_at: str, timeout_action: str, state: str, can_respond: bool, response_notice: str, items: tuple[str, ...], evidence_urls: tuple[str, ...], accept_reasons: tuple[str, ...], reject_reasons: tuple[str, ...], alternatives_available: bool, alternatives: tuple[shopman.backstage.projections.ifood_handshake.IFoodNegotiationAlternative, ...], actions: tuple[shopman.shop.projections.types.Action, ...]) */
export interface IFoodNegotiationProjection {
  id: string;
  type: string;
  action: string;
  message: string;
  expires_at: string;
  timeout_action: string;
  state: string;
  can_respond: boolean;
  response_notice: string;
  items: string[];
  evidence_urls: string[];
  accept_reasons: string[];
  reject_reasons: string[];
  alternatives_available: boolean;
  alternatives: IFoodNegotiationAlternative[];
  actions: Action[];
}

/** CatalogSnapshotSummary(id: int, account_ref: str, catalog_ref: str, context: str, captured_at: str, imported_at: str, sha256: str, source: str, item_count: int) */
export interface CatalogSnapshotSummary {
  id: number;
  account_ref: string;
  catalog_ref: string;
  context: string;
  captured_at: string;
  imported_at: string;
  sha256: string;
  source: string;
  item_count: number;
}

/** CatalogProductOption(sku: str, name: str) */
export interface CatalogProductOption {
  sku: string;
  name: string;
}

/** CatalogCurrentBinding(sku: str, name: str, actor: str, confirmed_at: str, revision: int, snapshot_id: int) */
export interface CatalogCurrentBinding {
  sku: string;
  name: string;
  actor: string;
  confirmed_at: string;
  revision: number;
  snapshot_id: number;
}

/** CatalogRemoteCategory(ref: str, name: str, status: str, index: int, mapped_collections: int) */
export interface CatalogRemoteCategory {
  ref: string;
  name: string;
  status: string;
  index: number;
  mapped_collections: number;
}

/** CatalogCollectionCategory(ref: str, name: str, category_ref: str, category_name: str) */
export interface CatalogCollectionCategory {
  ref: string;
  name: string;
  category_ref: string;
  category_name: string;
}

/** CatalogReviewItem(item_id: str, product_ref: str, category_ref: str, category_name: str, item_context_ref: str, name: str, description: str, image_path: str, status: str, price: str, external_code: str, diagnostic: str, notice: str, candidates: tuple[shopman.backstage.projections.catalog_bindings.CatalogProductOption, ...], binding: shopman.backstage.projections.catalog_bindings.CatalogCurrentBinding | None, base_revision: str, can_bind: bool, needs_review: bool, blocked_reason: str, binding_action: shopman.shop.projections.types.Action) */
export interface CatalogReviewItem {
  item_id: string;
  product_ref: string;
  category_ref: string;
  category_name: string;
  item_context_ref: string;
  name: string;
  description: string;
  image_path: string;
  status: string;
  price: string;
  external_code: string;
  diagnostic: string;
  notice: string;
  candidates: CatalogProductOption[];
  binding: CatalogCurrentBinding | null;
  base_revision: string;
  can_bind: boolean;
  needs_review: boolean;
  blocked_reason: string;
  binding_action: Action;
}

/** CatalogBindingReviewProjection(channel_ref: str, channel_name: str, provider: str, snapshots: tuple[shopman.backstage.projections.catalog_bindings.CatalogSnapshotSummary, ...], selected_snapshot: shopman.backstage.projections.catalog_bindings.CatalogSnapshotSummary | None, products: tuple[shopman.backstage.projections.catalog_bindings.CatalogProductOption, ...], items: tuple[shopman.backstage.projections.catalog_bindings.CatalogReviewItem, ...], expected_actor_id: int | None, notice: str, import_action: shopman.shop.projections.types.Action, catalog_ref: str, categories: tuple[shopman.backstage.projections.catalog_bindings.CatalogRemoteCategory, ...], collections: tuple[shopman.backstage.projections.catalog_bindings.CatalogCollectionCategory, ...], categories_error: str, category_action: shopman.shop.projections.types.Action) */
export interface CatalogBindingReviewProjection {
  channel_ref: string;
  channel_name: string;
  provider: string;
  snapshots: CatalogSnapshotSummary[];
  selected_snapshot: CatalogSnapshotSummary | null;
  products: CatalogProductOption[];
  items: CatalogReviewItem[];
  expected_actor_id: number | null;
  notice: string;
  import_action: Action;
  catalog_ref: string;
  categories: CatalogRemoteCategory[];
  collections: CatalogCollectionCategory[];
  categories_error: string;
  category_action: Action;
}

/** FeedCollectionRef(ref: 'str', name: 'str', exists: 'bool') */
export interface FeedCollectionRef {
  ref: string;
  name: string;
  exists: boolean;
}

/** ChannelPeriodOption(key: 'str', label: 'str', enabled: 'bool', reason: 'str' = '') */
export interface ChannelPeriodOption {
  key: string;
  label: string;
  enabled: boolean;
  reason: string;
}

/** O toggle "Ativo" de um card — o mesmo em canal de venda e de exibição. */
export interface ChannelSwitchProjection {
  is_active: boolean;
  state_line: string;
  closed_by_shop: string;
  scheduled_line: string;
  title: string;
  consequence: string;
  periods: ChannelPeriodOption[];
  reasons: string[];
  reason_required: boolean;
  enabled: boolean;
  disabled_reason: string;
  base_revision: string;
  expected_actor_id: number | null;
  requires_manager_approval: boolean;
}

/** ManagerOptionProjection(username: 'str', name: 'str') */
export interface ManagerOptionProjection {
  username: string;
  name: string;
}

/** MenuboardAutomaticProjection(enabled: 'bool', is_sleeping: 'bool', idle_messages: 'tuple[str, ...]', state_line: 'str', lead_minutes: 'int', lag_minutes: 'int') */
export interface MenuboardAutomaticProjection {
  enabled: boolean;
  is_sleeping: boolean;
  idle_messages: string[];
  state_line: string;
  lead_minutes: number;
  lag_minutes: number;
}

/** FeedProjection(ref: 'str', name: 'str', kind: 'str', kind_label: 'str', kind_icon: 'str', capability: 'str', is_active: 'bool', output_path: 'str', collections: 'tuple[FeedCollectionRef, ...]', rotate_seconds: 'int', items_per_page: 'int', automatic: 'MenuboardAutomaticProjection | None', actions: 'tuple[Action, ...]' = (), switch: 'ChannelSwitchProjection | None' = None) */
export interface FeedProjection {
  ref: string;
  name: string;
  kind: string;
  kind_label: string;
  kind_icon: string;
  capability: string;
  is_active: boolean;
  output_path: string;
  collections: FeedCollectionRef[];
  rotate_seconds: number;
  items_per_page: number;
  automatic: MenuboardAutomaticProjection | null;
  actions: Action[];
  switch: ChannelSwitchProjection | null;
}

/** CatalogChannelProjection(ref: 'str', name: 'str', projection_enabled: 'bool', diagnostic: 'str', synced: 'int', pending: 'int', errors: 'int', retracted: 'int', skipped: 'int', observed: 'int', catalog_path: 'str' = '/catalog', is_active: 'bool' = True, switch: 'ChannelSwitchProjection | None' = None) */
export interface CatalogChannelProjection {
  ref: string;
  name: string;
  projection_enabled: boolean;
  diagnostic: string;
  synced: number;
  pending: number;
  errors: number;
  retracted: number;
  skipped: number;
  observed: number;
  catalog_path: string;
  is_active: boolean;
  switch: ChannelSwitchProjection | null;
}

/** CollectionOptionProjection(ref: 'str', name: 'str', product_count: 'int') */
export interface CollectionOptionProjection {
  ref: string;
  name: string;
  product_count: number;
}

/** FeedBoardProjection(feeds: 'tuple[FeedProjection, ...]', all_collections: 'tuple[CollectionOptionProjection, ...]', catalog_channels: 'tuple[CatalogChannelProjection, ...]' = (), managers: 'tuple[ManagerOptionProjection, ...]' = (), viewer_name: 'str' = '') */
export interface FeedBoardProjection {
  feeds: FeedProjection[];
  all_collections: CollectionOptionProjection[];
  catalog_channels: CatalogChannelProjection[];
  managers: ManagerOptionProjection[];
  viewer_name: string;
}

/** ChannelHealthItem(key: 'str', state: 'str', label: 'str', hint: 'str' = '', action_label: 'str' = '', action_target: 'str' = '', action_path: 'str' = '') */
export interface ChannelHealthItem {
  key: string;
  state: string;
  label: string;
  hint: string;
  action_label: string;
  action_target: string;
  action_path: string;
}

/** ChannelHealthLink(label: 'str', target: 'str', path: 'str') */
export interface ChannelHealthLink {
  label: string;
  target: string;
  path: string;
}

/** ChannelHealthProjection(ref: 'str', ready: 'bool', summary: 'str', items: 'tuple[ChannelHealthItem, ...]', preview: 'tuple[ChannelHealthLink, ...]' = ()) */
export interface ChannelHealthProjection {
  ref: string;
  ready: boolean;
  summary: string;
  items: ChannelHealthItem[];
  preview: ChannelHealthLink[];
}

/** ChannelHealthBoardProjection(channels: 'tuple[ChannelHealthProjection, ...]') */
export interface ChannelHealthBoardProjection {
  channels: ChannelHealthProjection[];
}

/** One line item as displayed on order tracking or confirmation. */
export interface OrderItemProjection {
  sku: string;
  name: string;
  qty: string;
  unit_price_display: string;
  total_display: string;
  full_total_display: string;
  notes: string;
}

/** Uma linha de desconto do detalhe: "Cupom BEMVINDO", "−R$ 5,00". */
export interface OrderDiscountLineProjection {
  kind: string;
  label: string;
  amount_display: string;
}

/** A single event in the order timeline. */
export interface TimelineEventProjection {
  label: string;
  event_type: string;
  timestamp_display: string;
  actor: string;
  detail: string;
}

/** Um salto da cadeia (WhatsApp, e-mail, SMS) de um aviso. */
export interface NotificationAttemptProjection {
  channel_label: string;
  outcome: string;
  outcome_label: string;
  time_display: string;
  provider_id: string;
}

/** O comprovante de um aviso ao cliente: o que saiu, por onde, quando e com que prova. */
export interface NotificationReceiptProjection {
  template: string;
  label: string;
  critical: boolean;
  state: string;
  state_label: string;
  tone: string;
  channel_label: string;
  time_display: string;
  provider_id: string;
  detail: string;
  attempts: NotificationAttemptProjection[];
  fallback_whatsapp_url: string;
}

/** A compact production dependency shown on order cards and detail. */
export interface AwaitingWorkOrderProjection {
  ref: string;
  status: string;
  status_label: string;
  output_sku: string;
  recipe_name: string;
  planned_qty: string;
  finished_qty: string;
  progress_pct: number;
}

/** Um motivo de recusar ou cancelar da lista única (``shop/services/cancel_reasons.py``). */
export interface CancelReasonProjection {
  key: string;
  label: string;
  customer_text: string;
  offered_on_ifood: boolean;
}

/** Um pedido pago na porta, para dizer o que voltou diferente ("Voltou diferente"). */
export interface CourierReturnStopProjection {
  ref: string;
  name: string;
  amount_q: number;
  method: string;
  change_q: number;
  not_received_block: string;
}

/** Uma maquininha que o entregador pode levar no despacho (ref do canal + rótulo). */
export interface EquipmentOptionProjection {
  ref: string;
  label: string;
  enabled: boolean;
  reason: string;
  order_ref: string;
}

/** Onde está a maquininha agora: saiu com o entregador deste pedido e não voltou. */
export interface EquipmentOutProjection {
  ref: string;
  label: string;
  order_ref: string;
  customer_name: string;
  out_at: string;
  actions: Action[];
  identified: boolean;
  shared_with: string[];
}

/** Uma entrega pronta que pode entrar numa corrida da TaOn com outras. */
export interface RideCandidateProjection {
  ref: string;
  change_out_suggested_q: number;
  needs_machine: boolean;
  label: string;
  place: string;
  stage: string;
  change_label: string;
}

/** Ouvidoria aberta: o cliente pediu para falar com o responsável. */
export interface ContactRequestProjection {
  rating: number;
  comment: string;
  requested_at_display: string;
  origin: string;
}

/** Quem é este cliente, para o operador decidir como tratá-lo. */
export interface CustomerProfileProjection {
  is_first_order: boolean;
  total_orders: number;
  orders_label: string;
  last_order_display: string;
  average_ticket_display: string;
  favorite_product: string;
  segment: string;
  segment_label: string;
  segment_tone: string;
  notes: string;
  dietary_restrictions: string;
  birthday_display: string;
  is_birthday_today: boolean;
}

/** O que o sistema fez (ou o operador tocou) e ainda pode ser desfeito. */
export interface UndoProjection {
  kind: string;
  label: string;
  detail: string;
  undo_until_iso: string;
  action_ref: string;
  held_effect: string;
  already_out: string;
  undo_since_iso: string;
}

/** Uma estação da Cozinha neste pedido, vista do Gestor (SUITE-UX §15). */
export interface KitchenStationProjection {
  station_ref: string;
  station_name: string;
  prints: boolean;
  state: string;
  state_label: string;
  paper_label: string;
  paper_failed: boolean;
  paper_uncertain: boolean;
  cancelled_items: number;
  can_mark_ready: boolean;
  can_reprint: boolean;
  recall_ticket_pk: number | null;
  items: string[];
}

/** Em que pé a Cozinha está com o pedido: o progresso por estação no cartão. */
export interface KitchenProgressProjection {
  stations: KitchenStationProjection[];
  missing_label: string;
}

/** O lembrete de um pedido. A tela mostra quando o relógio passa de ``due_at_iso``. */
export interface CourierReminderProjection {
  due_at_iso: string;
  since_iso: string;
  since_basis: string;
  short_ref: string;
  stage: string;
}

/** Um produto que a casa pode oferecer no lugar do item em risco. */
export interface OrderPromiseAlternativeProjection {
  sku: string;
  name: string;
  available_display: string;
}

/** Um produto do pedido cuja promessa pede atenção, ou espera o lote. */
export interface OrderPromiseItemProjection {
  sku: string;
  name: string;
  reservation: string;
  cause: string;
  at_risk: boolean;
  qty: string;
  missing_qty: string;
  label: string;
  detail: string;
  batch_date: string;
  batch_status: string;
  batch_ready_at_iso: string;
  work_order_refs: string[];
  next_step: string;
  alternatives: OrderPromiseAlternativeProjection[];
}

/** A promessa de um pedido que pede atenção ou espera: o selo e os itens. */
export interface OrderPromiseProjection {
  state: string;
  label: string;
  items: OrderPromiseItemProjection[];
  blocks_start: boolean;
  since_iso: string;
  actions: Action[];
  next_step: string;
  recommended_action: string;
}

/** Dá para chamar o cliente no WhatsApp? ``reason`` diz por que não. */
export interface OrderPromiseContactProjection {
  enabled: boolean;
  reason: string;
}

/** O aviso aprovado que abre a conversa com o cliente (WP-G07). */
export interface OrderPromiseNoticeProjection {
  enabled: boolean;
  kind: string;
  label: string;
  note: string;
  reason: string;
  line_ids: string[];
}

/** Uma linha da lista FINAL de itens, no formato de ``POST orders/<ref>/edit/``. */
export interface OrderPromiseEditLineProjection {
  line_id: string;
  sku: string;
  qty: string;
}

/** Como a escolha se conclui, depois que o cliente responde. */
export interface OrderPromiseConcludeProjection {
  kind: string;
  label: string;
  href: string;
  items: OrderPromiseEditLineProjection[];
  payload_schema: Record<string, unknown>;
}

/** Uma escolha de "O que fazer" no diálogo "Resolver". */
export interface OrderPromiseChoiceProjection {
  key: string;
  kind: string;
  label: string;
  detail: string;
  enabled: boolean;
  reason: string;
  message: string;
  whatsapp_url: string;
  conclude: OrderPromiseConcludeProjection;
  requires_manager_approval: boolean;
}

/** O diálogo "Resolver" de um pedido com a promessa em risco. */
export interface OrderPromiseResolutionProjection {
  order_ref: string;
  code: string;
  customer_name: string;
  facts: string[];
  contact: OrderPromiseContactProjection;
  notice: OrderPromiseNoticeProjection;
  choices: OrderPromiseChoiceProjection[];
}

/** O cartão de um pedido no quadro do Gestor (Painel, Fila, Tabela, Encomendas). */
export interface OrderCardProjection {
  ref: string;
  status: string;
  actions: Action[];
  status_label: string;
  channel_ref: string;
  channel_name: string;
  channel_icon: string;
  customer_name: string;
  created_at_iso: string;
  server_now_iso: string;
  elapsed_seconds: number;
  timer_class: string;
  items_summary: string;
  items_count: number;
  total_display: string;
  fulfillment_label: string;
  fulfillment_type: string;
  delivery_address: string;
  can_confirm: boolean;
  can_advance: boolean;
  next_status: string;
  payment_method: string;
  payment_method_label: string;
  payment_status: string;
  payment_status_label: string;
  payment_pending: boolean;
  payment_tone: string;
  advance_block_label: string;
  advance_block_reason: string;
  can_settle_delivery_cash: boolean;
  fiscal_status: string;
  has_customer_note: boolean;
  is_gift: boolean;
  gift_has_recipient: boolean;
  assigned_operator: string;
  awaiting_work_orders: AwaitingWorkOrderProjection[];
  confirmation_deadline_iso: string;
  confirmation_action: string;
  card_authorization_expires_iso: string;
  channel_display_id: string;
  courier_status_label: string;
  is_preorder: boolean;
  commitment_date: string;
  commitment_date_display: string;
  schedule_label: string;
  schedule_state: string;
  kitchen_release_at_iso: string;
  kitchen_release_label: string;
  kitchen_released_at_iso: string;
  clock_since_iso: string;
  change_out_suggested_q: number;
  change_out_q: number;
  change_back_pending: boolean;
  change_label: string;
  equipment_options: EquipmentOptionProjection[];
  equipment_label: string;
  equipment_back_pending: boolean;
  dispatch_needs_machine: boolean;
  trip_with: string[];
  courier_return_orders: string[];
  courier_return_lines: string[];
  waitlist_state: string;
  waitlist_label: string;
  ifood_cancellation_notice: string;
  ifood_pickup_code_label: string;
  ifood_logistics_label: string;
  ifood_schedule_label: string;
  ifood_remote_ahead_label: string;
  ifood_negotiations: IFoodNegotiationProjection[];
  ifood_accept_failed: boolean;
  ifood_accept_notice: string;
  test_order_label: string;
  test_order_notice: string;
  danfe_printable: boolean;
  danfe_printed: boolean;
  danfe_state: string;
  danfe_problem: string;
  undo: UndoProjection | null;
  kitchen: KitchenProgressProjection | null;
  volumes: number;
  volumes_checked: number;
  volumes_to_check: number;
  ready_at_iso: string;
  dispatched_at_iso: string;
  attention: string;
  attention_since_iso: string;
  goal_minutes: number;
  goal_label: string;
  ready_eta_iso: string;
  courier_reminder: CourierReminderProjection | null;
  payment_lapsed: boolean;
  awaits_online_payment: boolean;
  customer_whatsapp_url: string;
  advance_block_waits: boolean;
  promise: OrderPromiseProjection | null;
}

/** Uma encomenda na lista, na grade ou no resultado da busca. */
export interface PreorderCardProjection {
  ref: string;
  channel_display_id: string;
  customer_name: string;
  channel_ref: string;
  channel_label: string;
  fulfillment_type: string;
  fulfillment_label: string;
  commitment_date: string;
  commitment_date_display: string;
  window_label: string;
  window_start: string;
  status: string;
  situation: string;
  situation_label: string;
  payment_state: string;
  total_q: number;
  total_display: string;
  balance_q: number | null;
  balance_display: string;
  items_summary: string;
  items_count: number;
  ticket_printed: boolean;
  courier_label: string;
  courier_tone: string;
  courier_call: boolean;
}

/** Entregar no balcão: "Entregar" (pago) ou "Receber e entregar" (com saldo). */
export interface PreorderHandOverProjection {
  allowed: boolean;
  needs_payment: boolean;
  amount_q: number;
  amount_display: string;
  suggested_method: string;
  block_reason: string;
  digital_charge_notice: string;
  kitchen_notice: string;
  counter_pix: Record<string, unknown> | null;
  pix_block_reason: string;
}

/** Cancelar pelo PDV: a mesma régua, política e permissão do Gestor. */
export interface PreorderCancelProjection {
  allowed: boolean;
  requires_approval: boolean;
  block_reason: string;
}

/** Reagendar pelo PDV: a régua do orquestrador (``reschedule.state_refusal``). */
export interface PreorderRescheduleProjection {
  allowed: boolean;
  block_reason: string;
  date: string;
  slot: string;
  skus: string[];
  revision: string;
}

/** Editar pelo PDV: a régua do orquestrador (``order_edit.state_refusal``). */
export interface PreorderEditProjection {
  allowed: boolean;
  block_reason: string;
  cancel_and_redo: boolean;
  revision: string;
}

/** O que só o balcão lê no detalhe do pedido (contexto ``"pos"``). */
export interface CounterOrderProjection {
  card: PreorderCardProjection;
  ticket_printed: boolean;
  revision: string;
  actor_id: number | null;
  hand_over: PreorderHandOverProjection;
  cancel: PreorderCancelProjection;
  reschedule: PreorderRescheduleProjection;
  edit: PreorderEditProjection;
}

/** O gesto que resolve uma pendência. */
export interface OrderPendingActionProjection {
  ref: string;
  label: string;
  enabled: boolean;
  reason: string;
  href: string;
  priority: string;
}

/** Uma linha de "O que falta neste pedido": o fato, o motivo e o que fazer. */
export interface OrderPendingProjection {
  key: string;
  tone: string;
  label: string;
  reason: string;
  actions: OrderPendingActionProjection[];
  next_step: string;
  failure: string;
}

/** O destino do dinheiro de um pedido cancelado, como o Gestor o lê. */
export interface CancelledMoneyProjection {
  state: string;
  label: string;
  amount_display: string;
  customer_line: string;
  settled: boolean;
}

/** O detalhe de um pedido — o MESMO contrato para o Gestor e o PDV (``context``). */
export interface OperatorOrderProjection {
  ref: string;
  status: string;
  actions: Action[];
  revisions: Record<string, string>;
  status_label: string;
  customer_name: string;
  customer_phone: string;
  customer_phone_uri: string;
  customer_whatsapp_url: string;
  customer_relay_phone: string;
  customer_relay_code: string;
  customer_relay_expires_at: string;
  customer_email: string;
  customer_ref: string;
  channel_ref: string;
  channel_icon: string;
  fulfillment_label: string;
  fulfillment_type: string;
  delivery_address: string;
  delivery_instructions: string;
  total_display: string;
  items: OrderItemProjection[];
  discount_lines: OrderDiscountLineProjection[];
  timeline: TimelineEventProjection[];
  kitchen_note: string;
  customer_note: string;
  payment_method: string;
  payment_method_label: string;
  payment_status: string;
  payment_status_label: string;
  can_confirm: boolean;
  can_advance: boolean;
  can_cancel: boolean;
  cancel_requires_approval: boolean;
  cancel_block_label: string;
  advance_block_label: string;
  advance_block_reason: string;
  can_settle_delivery_cash: boolean;
  fiscal_status_label: string;
  fiscal_status: string;
  fiscal_state: string;
  fiscal_links: Record<string, string>[];
  awaiting_work_orders: AwaitingWorkOrderProjection[];
  is_gift: boolean;
  gift_recipient_name: string;
  gift_recipient_phone: string;
  gift_message: string;
  gift_hide_values: boolean;
  cancel_reasons: CancelReasonProjection[];
  kitchen_note_tags: string[];
  customer_profile: CustomerProfileProjection | null;
  courier: Record<string, unknown> | null;
  change_out_suggested_q: number;
  change_out_q: number;
  change_back_pending: boolean;
  change_label: string;
  equipment_options: EquipmentOptionProjection[];
  equipment_label: string;
  equipment_back_pending: boolean;
  dispatch_needs_machine: boolean;
  trip_with: string[];
  courier_return_orders: string[];
  courier_return_lines: string[];
  courier_return_stops: CourierReturnStopProjection[];
  courier_return_machine: string;
  can_resend_payment_link: boolean;
  payment_link_notice: string;
  undo: UndoProjection | null;
  notification_receipts: NotificationReceiptProjection[];
  managers: Record<string, string>[];
  contact_request: ContactRequestProjection | null;
  ifood_cancellation_notice: string;
  ifood_payment_summary: string[];
  ifood_operation_summary: string[];
  ifood_logistics_label: string;
  kitchen_release_label: string;
  ifood_negotiations: IFoodNegotiationProjection[];
  ifood_accept_failed: boolean;
  ifood_accept_notice: string;
  test_order_label: string;
  test_order_notice: string;
  context: string;
  schedule_label: string;
  counter: CounterOrderProjection | null;
  channel_name: string;
  opened_line: string;
  confirmation_deadline_iso: string;
  confirmation_action: string;
  card_authorization_expires_iso: string;
  store_location: Record<string, number> | null;
  cancel_money_effect: string;
  cancel_waits_for_gateway: boolean;
  transferred_from_label: string;
  payment_lapsed: boolean;
  advance_block_waits: boolean;
  pending: OrderPendingProjection[];
  cancelled_money: CancelledMoneyProjection | null;
  danfe_printable: boolean;
  danfe_printed: boolean;
  danfe_state: string;
  danfe_problem: string;
  retention_receipt_printable: boolean;
  retention_receipt_printed: boolean;
  promise: OrderPromiseProjection | null;
}

/** Uma linha de "O sistema fez": o que mudou sozinho e por quê. */
export interface SystemActionProjection {
  order_ref: string;
  verb: string;
  reason: string;
  at_iso: string;
  at_display: string;
  undo_action: string;
  undo_until_iso: string;
}

/** Um produto que não dá para comprar agora (esgotado ou pausado). */
export interface MenuOutageProjection {
  sku: string;
  name: string;
  reason: string;
  line: string;
  detail: string;
}

/** Um canal de venda: recebe pedido agora? */
export interface MenuChannelProjection {
  ref: string;
  name: string;
  active: boolean;
  line: string;
  focus_path: string;
  switch: ChannelSwitchProjection | null;
}

/** QueueAwarenessProjection(system_actions: 'tuple[SystemActionProjection, ...]' = (), system_window_minutes: 'int' = 15, menu_outages: 'tuple[MenuOutageProjection, ...]' = (), menu_outages_more: 'int' = 0, menu_channels: 'tuple[MenuChannelProjection, ...]' = (), can_open_channels: 'bool' = False, kitchen_eta_basis: 'str' = '', managers: 'tuple[ManagerOptionProjection, ...]' = (), viewer_name: 'str' = '') */
export interface QueueAwarenessProjection {
  system_actions: SystemActionProjection[];
  system_window_minutes: number;
  menu_outages: MenuOutageProjection[];
  menu_outages_more: number;
  menu_channels: MenuChannelProjection[];
  can_open_channels: boolean;
  kitchen_eta_basis: string;
  managers: ManagerOptionProjection[];
  viewer_name: string;
}

/** Operator queue grouped by action area: intake, prep and expedition */
export interface TwoZoneQueueProjection {
  intake: OrderCardProjection[];
  preparing_count: number;
  prep: OrderCardProjection[];
  expedition_pickup: OrderCardProjection[];
  expedition_delivery: OrderCardProjection[];
  expedition_delivery_transit: OrderCardProjection[];
  expedition_delivery_count: number;
  expedition_count: number;
  total_count: number;
  service_day: string;
  service_day_ends_at: string;
  preorders: OrderCardProjection[];
  preorders_count: number;
  equipment_out: EquipmentOutProjection[];
  equipment_available: EquipmentOptionProjection[];
  ride_candidates: RideCandidateProjection[];
  ride_action: Action | null;
  ride_suggestions: number;
  ifood_negotiation_orders: OrderCardProjection[];
  cancel_reasons: CancelReasonProjection[];
  awareness: QueueAwarenessProjection | null;
}

/** CustomerFilterOption(ref: 'str', label: 'str', active: 'bool') */
export interface CustomerFilterOption {
  ref: string;
  label: string;
  active: boolean;
}

/** CustomerFormOptionProjection(value: 'str', label: 'str') */
export interface CustomerFormOptionProjection {
  value: string;
  label: string;
}

/** CustomerFormOptionsProjection(customer_types: 'tuple[CustomerFormOptionProjection, ...]', price_tiers: 'tuple[CustomerFormOptionProjection, ...]', default_price_tier_refs: 'tuple[str, ...]' = ()) */
export interface CustomerFormOptionsProjection {
  customer_types: CustomerFormOptionProjection[];
  price_tiers: CustomerFormOptionProjection[];
  default_price_tier_refs: string[];
}

/** Um grupo comercial do cliente. O cliente tem MUITOS, e todos precificam. */
export interface CustomerPriceTierProjection {
  ref: string;
  name: string;
  is_primary: boolean;
}

/** CustomerRowProjection(ref: 'str', name: 'str', phone_display: 'str', email: 'str', document_display: 'str', source_label: 'str', is_ifood: 'bool', orders_label: 'str', last_order_display: 'str', duplicate_hint: 'str', groups: 'tuple[CustomerPriceTierProjection, ...]') */
export interface CustomerRowProjection {
  ref: string;
  name: string;
  phone_display: string;
  email: string;
  document_display: string;
  source_label: string;
  is_ifood: boolean;
  orders_label: string;
  last_order_display: string;
  duplicate_hint: string;
  groups: CustomerPriceTierProjection[];
}

/** CustomerListProjection(query: 'str', filter: 'str', group: 'str', filters: 'tuple[CustomerFilterOption, ...]', items: 'tuple[CustomerRowProjection, ...]', page: 'int', page_size: 'int', total: 'int', has_next: 'bool', total_label: 'str', sort: 'str', form: 'CustomerFormOptionsProjection') */
export interface CustomerListProjection {
  query: string;
  filter: string;
  group: string;
  filters: CustomerFilterOption[];
  items: CustomerRowProjection[];
  page: number;
  page_size: number;
  total: number;
  has_next: boolean;
  total_label: string;
  sort: string;
  form: CustomerFormOptionsProjection;
}

/** CustomerIdentifierProjection(type_label: 'str', value: 'str') */
export interface CustomerIdentifierProjection {
  type_label: string;
  value: string;
}

/** CustomerOrderRowProjection(ref: 'str', channel_label: 'str', status_label: 'str', ordered_at_display: 'str', total_display: 'str') */
export interface CustomerOrderRowProjection {
  ref: string;
  channel_label: string;
  status_label: string;
  ordered_at_display: string;
  total_display: string;
}

/** CustomerCandidateProjection(ref: 'str', name: 'str', phone_display: 'str', document_display: 'str', source_label: 'str', orders_label: 'str', reason_label: 'str') */
export interface CustomerCandidateProjection {
  ref: string;
  name: string;
  phone_display: string;
  document_display: string;
  source_label: string;
  orders_label: string;
  reason_label: string;
}

/** CustomerAddressProjection(id: 'int', revision: 'str', label: 'str', label_code: 'str', formatted_address: 'str', route: 'str', street_number: 'str', complement: 'str', neighborhood: 'str', city: 'str', state_code: 'str', postal_code: 'str', delivery_instructions: 'str', is_default: 'bool', is_verified: 'bool') */
export interface CustomerAddressProjection {
  id: number;
  revision: string;
  label: string;
  label_code: string;
  formatted_address: string;
  route: string;
  street_number: string;
  complement: string;
  neighborhood: string;
  city: string;
  state_code: string;
  postal_code: string;
  delivery_instructions: string;
  is_default: boolean;
  is_verified: boolean;
}

/** CustomerConsentProjection(channel_label: 'str', purpose_label: 'str', status_label: 'str', allowed: 'bool', proof_label: 'str', source: 'str', updated_display: 'str') */
export interface CustomerConsentProjection {
  channel_label: string;
  purpose_label: string;
  status_label: string;
  allowed: boolean;
  proof_label: string;
  source: string;
  updated_display: string;
}

/** CustomerDetailProjection(ref: 'str', name: 'str', is_active: 'bool', merged_into_ref: 'str', phone_display: 'str', email: 'str', document_display: 'str', birthday_display: 'str', source_label: 'str', is_ifood: 'bool', created_display: 'str', notes: 'str', orders_label: 'str', total_spent_display: 'str', last_order_display: 'str', identifiers: 'tuple[CustomerIdentifierProjection, ...]', consents: 'tuple[CustomerConsentProjection, ...]', addresses: 'tuple[CustomerAddressProjection, ...]', recent_orders: 'tuple[CustomerOrderRowProjection, ...]', candidates: 'tuple[CustomerCandidateProjection, ...]', actions: 'tuple[Action, ...]', revision: 'str', first_name: 'str', last_name: 'str', customer_type: 'str', document: 'str', birthday: 'str', phone: 'str', price_tiers: 'tuple[CustomerPriceTierProjection, ...]', tags: 'tuple[str, ...]', house_account: 'bool', house_account_limit: 'str', fiscal_cpf_na_nota: 'bool', fiscal_email_receipt: 'bool', form: 'CustomerFormOptionsProjection') */
export interface CustomerDetailProjection {
  ref: string;
  name: string;
  is_active: boolean;
  merged_into_ref: string;
  phone_display: string;
  email: string;
  document_display: string;
  birthday_display: string;
  source_label: string;
  is_ifood: boolean;
  created_display: string;
  notes: string;
  orders_label: string;
  total_spent_display: string;
  last_order_display: string;
  identifiers: CustomerIdentifierProjection[];
  consents: CustomerConsentProjection[];
  addresses: CustomerAddressProjection[];
  recent_orders: CustomerOrderRowProjection[];
  candidates: CustomerCandidateProjection[];
  actions: Action[];
  revision: string;
  first_name: string;
  last_name: string;
  customer_type: string;
  document: string;
  birthday: string;
  phone: string;
  price_tiers: CustomerPriceTierProjection[];
  tags: string[];
  house_account: boolean;
  house_account_limit: string;
  fiscal_cpf_na_nota: boolean;
  fiscal_email_receipt: boolean;
  form: CustomerFormOptionsProjection;
}

/** CustomerGroupOptionProjection(value: 'str', label: 'str') */
export interface CustomerGroupOptionProjection {
  value: string;
  label: string;
}

/** Uma vantagem TIPADA do grupo, como o gestor lê e edita. */
export interface CustomerGroupAdvantageProjection {
  kind: string;
  kind_label: string;
  is_active: boolean;
  priority: number;
  summary_label: string;
  min_order_q: number;
  min_order_display: string;
  collection_refs: string[];
  campaign_refs: string[];
}

/** CustomerGroupFormOptionsProjection(channels: 'tuple[CustomerGroupOptionProjection, ...]', listings: 'tuple[CustomerGroupOptionProjection, ...]', collections: 'tuple[CustomerGroupOptionProjection, ...]', discount_types: 'tuple[CustomerGroupOptionProjection, ...]') */
export interface CustomerGroupFormOptionsProjection {
  channels: CustomerGroupOptionProjection[];
  listings: CustomerGroupOptionProjection[];
  collections: CustomerGroupOptionProjection[];
  discount_types: CustomerGroupOptionProjection[];
}

/** CustomerGroupProjection(ref: 'str', name: 'str', description: 'str', listing_ref: 'str', listing_name: 'str', priority: 'int', is_default: 'bool', customer_count: 'int', customer_count_label: 'str', discount_type: 'str', discount_value: 'str', discount_label: 'str', channel_refs: 'tuple[str, ...]', channels_label: 'str', pickup_only: 'bool', discount_kind: 'str', rounding: 'bool', savings_message: 'str', advantages: 'tuple[CustomerGroupAdvantageProjection, ...]', revision: 'str') */
export interface CustomerGroupProjection {
  ref: string;
  name: string;
  description: string;
  listing_ref: string;
  listing_name: string;
  priority: number;
  is_default: boolean;
  customer_count: number;
  customer_count_label: string;
  discount_type: string;
  discount_value: string;
  discount_label: string;
  channel_refs: string[];
  channels_label: string;
  pickup_only: boolean;
  discount_kind: string;
  rounding: boolean;
  savings_message: string;
  advantages: CustomerGroupAdvantageProjection[];
  revision: string;
}

/** CustomerGroupListProjection(items: 'tuple[CustomerGroupProjection, ...]', total: 'int', total_label: 'str', form: 'CustomerGroupFormOptionsProjection') */
export interface CustomerGroupListProjection {
  items: CustomerGroupProjection[];
  total: number;
  total_label: string;
  form: CustomerGroupFormOptionsProjection;
}

/** MergeSideProjection(ref: 'str', name: 'str', phone_display: 'str', document_display: 'str', source_label: 'str', orders_label: 'str') */
export interface MergeSideProjection {
  ref: string;
  name: string;
  phone_display: string;
  document_display: string;
  source_label: string;
  orders_label: string;
}

/** MergeMoveProjection(ref: 'str', count: 'int', label: 'str') */
export interface MergeMoveProjection {
  ref: string;
  count: number;
  label: string;
}

/** MergeFillProjection(field_label: 'str', value: 'str') */
export interface MergeFillProjection {
  field_label: string;
  value: string;
}

/** MergePreviewProjection(source: 'MergeSideProjection', target: 'MergeSideProjection', moves: 'tuple[MergeMoveProjection, ...]', fills: 'tuple[MergeFillProjection, ...]', loyalty_label: 'str', summary: 'str', undo_notice: 'str', actions: 'tuple[Action, ...]') */
export interface MergePreviewProjection {
  source: MergeSideProjection;
  target: MergeSideProjection;
  moves: MergeMoveProjection[];
  fills: MergeFillProjection[];
  loyalty_label: string;
  summary: string;
  undo_notice: string;
  actions: Action[];
}

/** MergeAuditRowProjection(id: 'str', source_ref: 'str', target_ref: 'str', target_name: 'str', source_name: 'str', actor: 'str', merged_at_display: 'str', status: 'str', status_label: 'str', moved_label: 'str', loyalty_merged: 'bool', can_undo: 'bool', undo_label: 'str') */
export interface MergeAuditRowProjection {
  id: string;
  source_ref: string;
  target_ref: string;
  target_name: string;
  source_name: string;
  actor: string;
  merged_at_display: string;
  status: string;
  status_label: string;
  moved_label: string;
  loyalty_merged: boolean;
  can_undo: boolean;
  undo_label: string;
}

/** MergeAuditListProjection(items: 'tuple[MergeAuditRowProjection, ...]', undo_window_hours: 'int') */
export interface MergeAuditListProjection {
  items: MergeAuditRowProjection[];
  undo_window_hours: number;
}

/** HistoryFacetOption(value: 'str', label: 'str', count: 'int') */
export interface HistoryFacetOption {
  value: string;
  label: string;
  count: number;
}

/** HistoryFacet(id: 'str', label: 'str', options: 'tuple[HistoryFacetOption, ...]') */
export interface HistoryFacet {
  id: string;
  label: string;
  options: HistoryFacetOption[];
}

/** OrderHistoryRowProjection(ref: 'str', status: 'str', status_label: 'str', status_tone: 'str', channel_ref: 'str', channel_label: 'str', customer_label: 'str', fulfillment: 'str', fulfillment_label: 'str', payment_method: 'str', payment_label: 'str', total_q: 'int', total_display: 'str', closed_at: 'str', closed_display: 'str', closed_label: 'str', money_outcome: 'str', money_outcome_pending: 'bool') */
export interface OrderHistoryRowProjection {
  ref: string;
  status: string;
  status_label: string;
  status_tone: string;
  channel_ref: string;
  channel_label: string;
  customer_label: string;
  fulfillment: string;
  fulfillment_label: string;
  payment_method: string;
  payment_label: string;
  total_q: number;
  total_display: string;
  closed_at: string;
  closed_display: string;
  closed_label: string;
  money_outcome: string;
  money_outcome_pending: boolean;
}

/** OrderHistoryProjection(date_from: 'str', date_to: 'str', today: 'str', period_label: 'str', query: 'str', sku: 'str', sku_name: 'str', facets: 'tuple[HistoryFacet, ...]', items: 'tuple[OrderHistoryRowProjection, ...]', page: 'int', page_size: 'int', total: 'int', has_next: 'bool', total_label: 'str') */
export interface OrderHistoryProjection {
  date_from: string;
  date_to: string;
  today: string;
  period_label: string;
  query: string;
  sku: string;
  sku_name: string;
  facets: HistoryFacet[];
  items: OrderHistoryRowProjection[];
  page: number;
  page_size: number;
  total: number;
  has_next: boolean;
  total_label: string;
}

/** DeliveryPointProjection(latitude: 'float', longitude: 'float') */
export interface DeliveryPointProjection {
  latitude: number;
  longitude: number;
}

/** Um pedido de entrega: na lista Aguardando ou como parada de uma corrida. */
export interface DeliveryStopProjection {
  ref: string;
  code: string;
  customer: string;
  place: string;
  address: string;
  latitude: number | null;
  longitude: number | null;
  stage: string;
  volumes: number;
  done: boolean;
  change_out_suggested_q: number;
  needs_machine: boolean;
  change_label: string;
  group_refusal: string;
  error: string;
  dispatch_action: Action | null;
  dispatch_again_action: Action | null;
  charge_outdated: Record<string, unknown> | null;
  failure_key: string;
  tracking_url: string;
  fiscal_status: string;
  danfe_state: string;
  danfe_problem: string;
}

/** DeliveryDriverProjection(name: 'str', phone: 'str', vehicle: 'str', photo_url: 'str' = '') */
export interface DeliveryDriverProjection {
  name: string;
  phone: string;
  vehicle: string;
  photo_url: string;
}

/** Onde o entregador estava na última posição recebida. */
export interface DeliveryCourierPositionProjection {
  latitude: number;
  longitude: number;
  at: string;
  source_label: string;
}

/** O "Entregue" de UMA parada da rota, pelo balcão. */
export interface HouseStopActionProjection {
  ref: string;
  code: string;
  action: Action;
}

/** O que a corrida da casa mostra e os gestos dela no Gestor. */
export interface DeliveryHouseRideProjection {
  courier_ref: string;
  courier_name: string;
  moment: string;
  hint: string;
  delivered: number;
  total: number;
  link_claimed: boolean;
  depart_action: Action | null;
  deliver_actions: HouseStopActionProjection[];
  resend_action: Action | null;
  release_action: Action | null;
}

/** Uma corrida chamada, viva: do "procurando" à volta do entregador. */
export interface DeliveryRideProjection {
  key: string;
  number: number;
  letter: string;
  state: string;
  status_label: string;
  stops: DeliveryStopProjection[];
  driver: DeliveryDriverProjection | null;
  service_name: string;
  position: DeliveryCourierPositionProjection | null;
  called_at: string;
  called_by: string;
  pickup_eta_at: string;
  near_pickup_at: string;
  arrived_pickup_at: string;
  waited_pickup_at: string;
  picked_up_at: string;
  delivery_eta_at: string;
  tracking_url: string;
  cost_display: string;
  cost_label: string;
  fee_display: string;
  balance_display: string;
  bags: number;
  undeclared: string[];
  lead_ref: string;
  back_action: Action | null;
  back_lines: string[];
  cancel_action: Action | null;
  reopened_at: string;
  reopened_driver: string;
  reopened_reason: string;
  custody_line: string;
  open_too_long: boolean;
  close_here_action: Action | null;
  cancel_state: string;
  cancel_message: string;
  sync_since: string;
  house: DeliveryHouseRideProjection | null;
}

/** Uma corrida que a casa sugere juntar (``ride_plan``), no topo de Aguardando. */
export interface RideSuggestionProjection {
  key: string;
  refs: string[];
  codes: string[];
  places: string;
  quoted: boolean;
  suggested: boolean;
  late_code: string;
  late_minutes: number;
  together_q: number | null;
  minutes: number | null;
  km: number | null;
  with_return: boolean;
  separate_q: number | null;
  saving_q: number | null;
}

/** DeliveryServiceOptionProjection(ref: 'str', name: 'str', kind: 'str', is_default: 'bool') */
export interface DeliveryServiceOptionProjection {
  ref: string;
  name: string;
  kind: string;
  is_default: boolean;
}

/** O plano das corridas (``ride_plan``): o MESMO do sheet de chamar e do Painel. */
export interface RidePlanProjection {
  suggestions: RideSuggestionProjection[];
  empty_reason: string;
  service: string;
  service_reason: string;
  service_options: DeliveryServiceOptionProjection[];
}

/** A corrida que ninguém aceitou ou que foi cancelada, no topo de Aguardando. */
export interface FailedRideProjection {
  key: string;
  message: string;
  refs: string[];
  codes: string[];
  places: string;
  number: number | null;
}

/** DeliveriesProjection(origin: 'DeliveryPointProjection | None', waiting: 'tuple[DeliveryStopProjection, ...]', rides: 'tuple[DeliveryRideProjection, ...]', max_stops: 'int', machines: 'tuple[dict, ...]' = <factory>, courier_on: 'bool' = True, house_on: 'bool' = False, maps_key: 'str' = '', group_action: 'Action | None' = None, free_numbers: 'tuple[int, ...]' = (), next_number: 'int | None' = None, service_day: 'str' = '', ride_plan: 'RidePlanProjection | None' = None, failed_rides: 'tuple[FailedRideProjection, ...]' = ()) */
export interface DeliveriesProjection {
  origin: DeliveryPointProjection | null;
  waiting: DeliveryStopProjection[];
  rides: DeliveryRideProjection[];
  max_stops: number;
  machines: Record<string, unknown>[];
  courier_on: boolean;
  house_on: boolean;
  maps_key: string;
  group_action: Action | null;
  free_numbers: number[];
  next_number: number | null;
  service_day: string;
  ride_plan: RidePlanProjection | null;
  failed_rides: FailedRideProjection[];
}
