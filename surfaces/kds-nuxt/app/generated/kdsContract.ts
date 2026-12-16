// AUTO-GENERATED — do not edit by hand.
// Source of truth: shopman/backstage/projections/kds.py
// Regenerate with: python manage.py export_kds_schema

/** A single item within a KDS ticket. */
export interface KDSItemProjection {
  sku: string;
  name: string;
  qty: number | string;
  notes: string;
  stock_warning: string;
  line_id: string;
}

/** Uma mudança no que já estava na cozinha, ainda sem Visto da estação. */
export interface KDSChangeProjection {
  kind: string;
  text: string;
}

/** A KDS ticket card (prep/picking station). */
export interface KDSTicketProjection {
  pk: number;
  order_ref: string;
  channel_icon: string;
  customer_name: string;
  fulfillment_icon: string;
  created_at_display: string;
  elapsed_seconds: number;
  target_seconds: number;
  timer_class: string;
  items: KDSItemProjection[];
  status: string;
  previous_tab_ref: string;
  status_label: string;
  is_cancelled: boolean;
  cancelled_at_display: string;
  completed_at_display: string;
  kitchen_note: string;
  customer_note: string;
  service_label: string;
  test_order_label: string;
  finish_block_label: string;
  finish_block_reason: string;
  volumes: number;
  volumes_order_ref: string;
  volumes_revision: string;
  started_by: string;
  started_at_display: string;
  is_preorder: boolean;
  due_time_display: string;
  due_clock_display: string;
  due_in_seconds: number | null;
  seen: boolean;
  changes: KDSChangeProjection[];
  change_ticket_pks: number[];
  order_created_at_display: string;
  order_elapsed_seconds: number | null;
}

/** A KDS instance in the index (station selector). */
export interface KDSInstanceSummaryProjection {
  ref: string;
  name: string;
  type: string;
  type_display: string;
  active_count: number;
}

/** Top-level read model for a KDS display. */
export interface KDSBoardProjection {
  instance_ref: string;
  instance_name: string;
  instance_type: string;
  tickets: KDSTicketProjection[];
  counts: Record<string, number>;
  cancelled_tickets: KDSTicketProjection[];
  recent_done: KDSTicketProjection[];
  density: string;
  sound_enabled: boolean;
  generated_at: string;
  next_turn_in_seconds: number | null;
}

/** Um pedido que passou pela estação hoje e já saiu do quadro (Histórico de hoje). */
export interface KDSHistoryEntryProjection {
  ticket: KDSTicketProjection;
  state: string;
  items_summary: string;
  steps: string[];
  undone: string[];
  prep_display: string;
  can_reopen: boolean;
  reopen_block_reason: string;
}

/** O Histórico de hoje de uma estação (``GET kds/<ref>/history/``). */
export interface KDSHistoryProjection {
  instance_ref: string;
  instance_name: string;
  entries: KDSHistoryEntryProjection[];
  total: number;
  query: string;
}

/** Privacy-safe order status for a customer-facing ready board. */
export interface KDSCustomerOrderProjection {
  ref: string;
  status: string;
  status_label: string;
  updated_at_display: string;
}

/** Customer-facing KDS status split by preparation and pickup readiness. */
export interface KDSCustomerStatusProjection {
  preparing: KDSCustomerOrderProjection[];
  ready: KDSCustomerOrderProjection[];
  updated_at_display: string;
}
