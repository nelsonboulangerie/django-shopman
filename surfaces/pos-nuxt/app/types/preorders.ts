// Contrato da seção Encomendas — espelho de `shopman/backstage/projections/preorders.py`.
// `GET /api/v1/backstage/pos/preorders/?week=2026-W40` (ou `?date_from=&date_to=`),
// `GET /api/v1/backstage/pos/preorders/search/?q=&include_completed=1`,
// `GET /api/v1/backstage/pos/preorders/<ref>/` e
// `POST /api/v1/backstage/pos/preorders/<ref>/hand-over/`.

import type { OperatorOrderDetail } from "../../../operator-kit/app/types/orderDetail";
import type { KeyedReason } from "../../../operator-kit/app/types/reason";
import type { CourierChargeOutdated } from "../../../operator-kit/app/presentation/courierCharge";
import type { CourierCancelState } from "../../../operator-kit/app/presentation/courierCancel";

import type { POSManagerProjection, POSPaymentResultProjection, POSTabPayload } from "./pos";

export type PreorderSituation =
  /** Ninguém aceitou ainda (o "Novo" do Gestor, #3166). */
  | "new"
  | "to_pay"
  | "paid"
  | "on_account"
  | "check_payment"
  | "ready"
  | "out_for_delivery"
  | "delivered";

/**
 * O DINHEIRO, à parte da mercadoria (a situação diz "Pronto" mesmo com saldo).
 * É o que os filtros Todas · A receber · Pagas leem. `on_account` nunca é "a
 * receber" nem "paga"; `check` (o Payman não respondeu) tem aviso próprio.
 */
export type PreorderPaymentState = "to_receive" | "paid" | "on_account" | "check";

export interface PreorderCard {
  ref: string;
  /** Número do iFood, só quando o ref não o carrega (mesma régua do Gestor). */
  channel_display_id: string;
  customer_name: string;
  channel_ref: string;
  channel_label: string;
  fulfillment_type: "pickup" | "delivery" | string;
  fulfillment_label: string;
  commitment_date: string;
  commitment_date_display: string;
  window_label: string;
  /** "HH:MM" ou "" quando não houve janela combinada. */
  window_start: string;
  status: string;
  situation: PreorderSituation;
  situation_label: string;
  payment_state: PreorderPaymentState;
  total_q: number;
  total_display: string;
  /** `null` = o Payman não respondeu; a situação diz "Conferir pagamento". */
  balance_q: number | null;
  balance_display: string;
  items_summary: string;
  items_count: number;
  /** A Via Pedido já saiu (o carimbo `ticket_printed_at`). */
  ticket_printed: boolean;
  /**
   * A corrida do entregador (TaOn) numa linha, lida do bloco do Gestor
   * (`preorders.courier_line`): "Entregador não chamado", "Procurando
   * entregador", "Não atendida"... "" quando não há o que dizer.
   */
  courier_label?: string;
  courier_tone?: "" | "neutral" | "info" | "success" | "warning" | "danger";
  /** O detalhe oferece "Chamar entregador" ou "Chamar de novo" agora. */
  courier_call?: boolean;
}

export interface PreorderDay {
  date: string;
  date_display: string;
  weekday_display: string;
  day_display: string;
  is_today: boolean;
  orders_count: number;
  /** As SOMAS do dia vêm `null` para quem não audita o caixa (D4: contagem cega). */
  total_q: number | null;
  total_display: string | null;
  /** Soma dos saldos "a receber" do dia (sem conta da casa, sem "a conferir"). */
  to_receive_q: number | null;
  to_receive_display: string | null;
  orders: PreorderCard[];
}

export interface PreorderListResponse {
  ok: boolean;
  date_from: string;
  date_to: string;
  today: string;
  count: number;
  /** Somas do período: `null` para quem não audita o caixa, como no dia. */
  total_q: number | null;
  total_display: string | null;
  to_receive_q: number | null;
  to_receive_display: string | null;
  days: PreorderDay[];
  /** O teto do lote da Via Pedido (servidor). */
  max_batch: number;
}

/**
 * "Cliente veio buscar" — sem período. `open`: em aberto, de qualquer data;
 * `completed`: só com `include_completed`, as dos últimos `completed_days` dias.
 * `*_count` é o total achado; as listas param no teto do servidor.
 */
export interface PreorderSearchResponse {
  ok: boolean;
  query: string;
  today: string;
  include_completed: boolean;
  completed_days: number;
  open_count: number;
  open: PreorderCard[];
  completed_count: number;
  completed: PreorderCard[];
}

/**
 * O que só o balcão lê no detalhe (`order.counter`, contexto "pos"): a encomenda
 * como a lista a mostra (situação e saldo) e os gestos, cada um com a régua do
 * orquestrador. Espelho de `preorders.CounterOrderProjection`.
 */
export interface PreorderCounter {
  card: PreorderCard;
  ticket_printed: boolean;
  /** Base das mutações: a revisão operacional do pedido e quem está identificado. */
  revision: string;
  actor_id: number | null;
  hand_over: PreorderHandOver;
  cancel: PreorderCancel;
  reschedule: PreorderReschedule;
  edit: PreorderEdit;
}

/**
 * O detalhe da encomenda — o MESMO detalhe do pedido do Gestor
 * (`order_queue.build_operator_order`, contexto "pos"): as seções comuns vêm do
 * contrato do kit (`OperatorOrderDetail`), e o que é do balcão, de `counter`.
 */
export interface PreorderDetail extends OperatorOrderDetail {
  counter: PreorderCounter;
  /**
   * A corrida do entregador: o MESMO bloco do Gestor (`order_queue._courier_block`).
   * `null` quando não se aplica (retirada, entrega do marketplace, TaOn desligada).
   */
  courier?: PreorderCourier | null;
  /** As maquininhas da casa (e quem está na rua com elas), para a custódia da chamada. */
  equipment_options?: PreorderEquipmentOption[];
  /** "Entregador voltou": o que a mão do operador deve receber (a lista do diálogo do
   *  Gestor, `order_queue._trip_fields`). Vazio quando não há saída aberta. */
  courier_return_lines?: string[];
  /** Quem pode assinar o cancelamento de pedido pago (a lista do PDV). */
  managers: POSManagerProjection[];
  /** Os motivos de cancelar: a lista única do backend, a mesma do Gestor (`cancel_reasons`). */
  cancel_reasons: KeyedReason[];
  /**
   * O que cancelar faz com o dinheiro, com o valor ("R$ 93,00 em dinheiro ficam a
   * devolver no caixa."): a frase do Gestor (`order_queue._cancel_money_effect`).
   * "" quando o servidor não sabe dizer.
   */
  cancel_money_effect?: string;
  /**
   * A promessa em risco (WP-G08, #2721 item 3): o MESMO fato do Gestor
   * (`order_queue._pos_promise`), com uma saída só, "Resolver no Gestor". `null`
   * quando a promessa está de pé.
   */
  promise?: PreorderPromise | null;
}

/** A promessa em risco vista do balcão: os itens em falta e o "Resolver" do Gestor. */
export interface PreorderPromise {
  state: string;
  label: string;
  items: { sku: string; at_risk: boolean; label: string; detail: string }[];
  actions: { ref: string; label: string; href: string; enabled: boolean; reason: string }[];
}

/** O bloco da corrida — espelho do `CourierBlock` do Gestor (`orders-nuxt/types/orders.ts`). */
export interface PreorderCourier {
  provider: string;
  /** A letra crua do serviço: só diz se há corrida. O estado é `ride_state`. */
  status: string;
  /** O estado da corrida no vocabulário da casa (`RideState` do servidor). */
  ride_state: string;
  /** O nome do serviço da corrida como o cadastro diz. */
  service_name: string;
  status_label: string;
  active: boolean;
  driver: {
    name: string;
    phone: string;
    vehicle_plate: string;
    vehicle_model: string;
    vehicle_color?: string;
    /** A foto servida pelo servidor, só com a corrida viva (#3150); vazio = sem foto. */
    photo_url?: string;
  } | null;
  tracking_url: string;
  confirmation_code: string;
  attempts_count: number;
  /** Andamento lido da TaOn, em instantes ISO (`courier.progress_view`); a tela conta os minutos. */
  pickup_eta_at?: string;
  arrived_pickup_at?: string;
  delivery_eta_at?: string;
  /** Desde quando a TaOn não informa a corrida (vazio com a leitura em dia). */
  sync_since?: string;
  /** O entregador desistiu e a TaOn procura outro para a MESMA corrida (`courier.reopen_view`). */
  reopened_at?: string;
  reopened_driver?: string;
  /** `withdrew` (desistiu) ou `transfer` (a TaOn está trocando o entregador). */
  reopened_reason?: string;
  error: { message: string; at: string } | null;
  can_dispatch: boolean;
  /** A última chamada ficou sem resposta da TaOn: "Chamar de novo" libera e chama outra. */
  can_dispatch_again?: boolean;
  /** A corrida pode ser cancelada (antes da coleta, régua da central). */
  can_cancel?: boolean;
  /** O cancelamento pedido (`courier.cancel_state`): `pending`, `unknown` ou `failed`; vazio sem pedido. */
  cancel_state?: CourierCancelState;
  /** O que a chamada pergunta: troco da gaveta e maquininha da casa. */
  custody?: { change_out_suggested_q: number; needs_machine: boolean; recorded: boolean };
  /** O pedido mudou depois da chamada e a corrida leva a cobrança antiga (`courier.charge_outdated`). */
  charge_outdated?: CourierChargeOutdated | null;
}

/** Uma maquininha da casa (`card_machine:<ref>`), livre ou na rua com um pedido. */
export interface PreorderEquipmentOption {
  ref: string;
  label: string;
  enabled?: boolean;
  reason?: string;
  order_ref?: string;
}

/** `GET /api/v1/backstage/pos/preorders/<ref>/` — o envelope de leitura do Gestor. */
export interface PreorderDetailResponse {
  order: PreorderDetail;
  /** A encomenda deve cartão: a tela pede `pos/preorders/<ref>/payment/check/` (POST). */
  payment_check_due?: boolean;
  generated_at: string;
  contract_version: number;
}

/** Entregar no balcão — a régua é do servidor (`counter_hand_over_block`). */
export interface PreorderHandOver {
  allowed: boolean;
  /** Há saldo: o gesto é receber e entregar num toque. */
  needs_payment: boolean;
  amount_q: number;
  amount_display: string;
  /** A forma que o cliente combinou, quando é de balcão; "" quando não disse. */
  suggested_method: "" | CounterMethod;
  block_reason: string;
  /**
   * Pix ou link pendente que o balcão cancela ao receber: a linha que o diálogo
   * mostra antes de confirmar. "" quando não há cobrança digital viva.
   */
  digital_charge_notice: string;
  /**
   * A cozinha ainda não deu o pronto: entregar afirma o pronto (como o "Marcar
   * pronto" do Gestor). A linha que o diálogo mostra; "" quando já está pronta.
   */
  kitchen_notice?: string;
  /**
   * O Pix do saldo cobrado no balcão (#2897) ainda pagável, no formato da venda
   * (`_pos_payment_response`): a tela de Pagamento volta direto ao QR. `null`
   * quando não há Pix do balcão vivo.
   */
  counter_pix?: POSPaymentResultProjection | null;
  /** Por que o saldo não sai em Pix no balcão agora (a forma fica apagada); "" quando sai. */
  pix_block_reason?: string;
}

export type CounterMethod = "cash" | "debit" | "credit";

/** Cancelar pelo PDV — a mesma régua, política e permissão do Gestor. */
export interface PreorderCancel {
  allowed: boolean;
  requires_approval: boolean;
  block_reason: string;
}

/** Reagendar pelo PDV — a régua do orquestrador (`reschedule.state_refusal`). */
export interface PreorderReschedule {
  allowed: boolean;
  block_reason: string;
  /** O combinado de hoje. */
  date: string;
  slot: string;
  /** Os itens: a janela oferecível depende deles. */
  skus: string[];
  /**
   * A base do gesto: a revisão da DATA, que é a que o reagendar confere. A
   * revisão geral do detalhe (`revision`) é outra, e mandá-la aqui fazia todo
   * reagendamento pelo PDV voltar 409.
   */
  revision: string;
}

/** Editar pelo PDV — a régua do orquestrador (`order_edit.state_refusal`). */
export interface PreorderEdit {
  allowed: boolean;
  block_reason: string;
  /** A NFC-e já saiu: o caminho é cancelar e refazer, não editar. */
  cancel_and_redo: boolean;
  /** A base da gravação da edição (revisão `edit`). */
  revision: string;
}

export interface PreorderRescheduleResponse {
  ok: boolean;
  changed: boolean;
  activated_now: boolean;
}

export interface PreorderHandOverResponse {
  ok: boolean;
  ref: string;
  received_q: number;
  status: string;
  /**
   * Onde a NFC-e está depois da entrega (`fiscal_service.fiscal_state`):
   * `queued`/`authorized` = há DANFE a imprimir quando autorizar.
   */
  fiscal_state?: string;
}

// ── Editar a encomenda na tela de venda (WP-E6) ─────────────────────────────

/** A encomenda como estava ao abrir a edição — para mandar só o que mudou. */
export interface OrderEditOriginal {
  items: { line_id: string; sku: string; qty: number | string }[];
  fulfillment_type: "pickup" | "delivery";
  delivery_address: string;
  delivery_address_structured: Record<string, unknown>;
  delivery_date: string;
  delivery_time_slot: string;
  order_notes: string;
  fiscal_tax_id: string;
  delivery_fee_override_q?: number | null;
}

/** O contexto da comanda virtual da edição (`POST pos/preorders/<ref>/edit-session/`). */
export interface OrderEditContext {
  order_ref: string;
  /** A revisão `edit` que a gravação confere. */
  base_revision: string;
  actor_id: number | null;
  original: OrderEditOriginal;
  /** Desconto e cupom da venda, já dentro do preço das linhas: só para dizer. */
  sold_discount?: SoldDiscount | null;
}
export type SoldDiscount = Pick<POSTabPayload, "discount_type" | "discount_value" | "coupon_code"> & { discount_reason?: string };

export interface OrderEditSessionResponse {
  ok: boolean;
  tab: POSTabPayload;
  edit: OrderEditContext;
}

/** "Cancelar e refazer": a comanda de venda comum pré-montada com a encomenda cancelada. */
export interface PreorderRedoContext {
  order_ref: string;
  /** A comanda já estava aberta com itens: nada foi remontado. */
  resumed: boolean;
  /** A data antiga não valia mais: a razão e a data com que a comanda veio. */
  schedule_dropped: string;
}

export interface PreorderRedoResponse {
  ok: boolean;
  tab: POSTabPayload;
  redo: PreorderRedoContext;
}

export type OrderEditSettlementKind = "none" | "collect" | "refund_gateway" | "refund_cash" | "refund_card_machine";

export interface OrderEditPreviewItem {
  line_id: string;
  sku: string;
  name: string;
  qty: number | string;
  unit_price_q: number;
  line_total_q: number;
  is_new: boolean;
  is_delivery_fee: boolean;
}

/** A prévia da edição — a régua do servidor (`order_edit.plan`). */
export interface OrderEditPreview {
  changed: boolean;
  items_changed: boolean;
  items: OrderEditPreviewItem[];
  previous_total_q: number;
  total_q: number;
  difference_q: number;
  notes: { before: string; after: string; changed: boolean };
  fulfillment: {
    before: "pickup" | "delivery";
    after: "pickup" | "delivery";
    changed: boolean;
    delivery_address: string;
    delivery_fee_before_q: number;
    delivery_fee_after_q: number;
  };
  schedule: { changed: boolean; date: string; slot: string };
  settlement: { kind: OrderEditSettlementKind; amount_q: number; method: string };
  balance_before_q: number;
  balance_after_q: number;
  requires_manager_approval: boolean;
  /** A frase que o cliente recebe no aviso "pedido atualizado". */
  customer_note: string;
}

export interface OrderEditPreviewResponse {
  ok: boolean;
  ref: string;
  base_revision: string;
  preview: OrderEditPreview;
}

export interface OrderEditResponse {
  ok: boolean;
  changed: boolean;
  revision: number | null;
  preview: OrderEditPreview;
}

/**
 * Trocar o item que falta (#2765): `GET pos/preorders/<ref>/swap/?sku=…`.
 *
 * O endereço que o Gestor abre leva só a intenção (`?swap=<sku>`); nome, preço,
 * quantidade e alternativas vêm daqui, lidos na hora (`order_promise.alternatives_for`).
 */
export interface PreorderSwapOption {
  sku: string;
  name: string;
  /** O verbo do diálogo "Resolver" do Gestor: "Trocar por Fendu". */
  label: string;
  /** O que o lote da data cobre: "10 livres para amanhã". */
  available_display: string;
  /** O que entra, na quantidade da linha: "4x Fendu". */
  qty_label: string;
  enabled: boolean;
  reason: string;
  total_before_q: number;
  total_after_q: number;
  difference_q: number;
  total_before_display: string;
  total_after_display: string;
  /** "R$ 4,00 a mais", "R$ 2,00 a menos", "Mesmo total". */
  difference_display: string;
  /** O que acontece com a diferença, na frase da prévia da edição. */
  money: string;
  requires_manager_approval: boolean;
  /** O que volta ao cliente quando a troca fica mais barata numa encomenda paga. */
  refund_q: number;
}

export interface PreorderSwapItem {
  sku: string;
  name: string;
  qty: string;
  /** O que sai: "4x Baguete". */
  qty_label: string;
  /** A frase do aviso quando o item está em risco; vazia quando não está. */
  fact: string;
  /** `false`: a busca não pôde rodar. A tela não diz que não há alternativa. */
  searched: boolean;
  options: PreorderSwapOption[];
  /** A busca rodou e não achou nada: "Nenhum produto parecido livre para amanhã." */
  empty_phrase: string;
}

export interface PreorderSwapResponse {
  order_ref: string;
  base_revision: string;
  expected_actor_id: number | null;
  /** Por que a encomenda não se edita agora (pronta, NFC-e autorizada, iFood). */
  refusal_code: string;
  refusal: string;
  items: PreorderSwapItem[];
}
