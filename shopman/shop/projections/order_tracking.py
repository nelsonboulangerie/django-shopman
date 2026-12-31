"""Order tracking — read-side Projection of data (surface-agnostic).

This is the policy-laden, semantic read model for order tracking. It decides
*everything* the customer-facing surfaces need — status semantics, the promise
state machine, the progress path, payment state, fulfillment, ETA — and emits
it as **data**: enums/keys, ``_q`` cents, ISO timestamps, booleans, refs and
``Action`` items. It carries **no** rendered copy, money formatting, ETA phrase,
status label, colour token or HTML — those are Presentation, resolved per
surface in ``<surface>/presentation/order_tracking.py`` from this projection
plus the copy catalog (``shop.projections.copy``).

Actions carry resolved ``label`` strings (ADR-012: "copy curta pronta para a
superfície"), resolved here because the orchestrator owns copy
(``OMOTENASHI_DEFAULTS``); no money/locale/HTML formatting happens in this
module.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.orderman.models import Directive

from shopman.shop.adapters import payment_method_disabled
from shopman.shop.omotenashi import resolve_copy
from shopman.shop.policies.waitlist_charge import charge_waits_for_the_queue
from shopman.shop.projections.interaction_context import InteractionContext
from shopman.shop.projections.types import Action
from shopman.shop.services import customer_orders, payment_status
from shopman.shop.services import payment as payment_service

#: Formas DIGITAIS do acompanhamento: o cliente paga por conta própria, e o
#: pedido espera por isso. Pix (QR na tela) mais as sessões hospedadas
#: (cartão da loja online e link do balcão — o cliente abre uma URL e paga lá).
#: Era um literal `{"pix", "card"}` repetido em cinco pontos deste arquivo, e
#: o `link` ficava fora de todos: quem abria o acompanhamento de um pedido de
#: link não encontrava botão nenhum para pagar.
_DIGITAL_PAYMENT_METHODS = frozenset({"pix"}) | payment_service.HOSTED_CHECKOUT_METHODS
from shopman.shop.services.business_calendar import (
    BusinessCalendarState,
    current_business_state,
    format_deadline,
    format_next_opening,
    store_review_deferred_state,
)

logger = logging.getLogger(__name__)

CARRIER_TRACKING_URLS: dict[str, str] = {
    "correios": "https://rastreamento.correios.com.br/?objetos={code}",
    "jadlog": "https://www.jadlog.com.br/tracking?code={code}",
}

# Cadência do polling do acompanhamento (segundos). 30s espelha a referência de
# mercado (iFood) e reduz o "esperei e nada" após o operador mudar o status.
# Configurável por deployment (STOREFRONT_TRACKING_POLL_SECONDS); o push instantâneo
# por SSE é o próximo passo (follow-up G1) e o campo no Admin/Shop é follow-up.
# Cadência vem de `RealtimeConfig` (Shop.realtime ← settings ← default), lida
# por requisição — mudar no Admin vale na próxima carga, sem restart. A
# constante antiga era lida no import e congelava até reiniciar o processo.
def _stale_after_seconds() -> int:
    from shopman.shop.realtime import RealtimeConfig

    return RealtimeConfig.load().tracking_seconds()


# ──────────────────────────────────────────────────────────────────────
# Data DTOs — frozen, semantic, surface-agnostic
# ──────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TrackingItemData:
    """One ordered line — semantic, prices in cents."""

    sku: str
    name: str
    qty: int
    unit_price_q: int
    line_total_q: int
    # A linha como a conta a mostra (dono, 16/11/2026, #2570 decisão 1): com a
    # promoção do produto já abatida e o valor cheio riscado ao lado. O cupom não
    # entra na linha: ele sai uma vez só, embaixo, no resumo. ``bill_*`` é o
    # cobrado mais o cupom desta linha; ``full_line_total_q`` é o preço de lista
    # (o riscado), zero quando a linha não tem promoção.
    bill_unit_price_q: int = 0
    bill_line_total_q: int = 0
    full_line_total_q: int = 0


@dataclass(frozen=True)
class TrackingTimelineEventData:
    """One timeline event. ``label_key`` is the semantic discriminator the
    Presentation maps to a human label: the new status for ``status_changed``
    events, ``shipment_dispatched``/``shipment_delivered`` for fulfillment
    records, or empty (Presentation falls back to ``event_type``)."""

    event_type: str
    at: str  # ISO timestamp
    label_key: str = ""


@dataclass(frozen=True)
class TrackingProgressStepData:
    """One step of the customer-facing operational path."""

    key: str
    state: str  # completed | current | pending | cancelled
    at: str | None = None  # ISO timestamp the step was reached


@dataclass(frozen=True)
class TrackingFulfillmentData:
    """A fulfillment record (delivery or pickup) — semantic."""

    status: str
    tracking_code: str | None
    tracking_url: str | None
    carrier: str | None
    dispatched_at: str | None  # ISO
    delivered_at: str | None  # ISO


@dataclass(frozen=True)
class TrackingPickupData:
    """Pickup point as data — address, directions link, raw opening hours."""

    address: str
    directions_url: str | None
    opening_hours: dict[str, Any]  # raw Shop.opening_hours; Presentation formats


@dataclass(frozen=True)
class TrackingCancellationContactData:
    """O preparo começou: no lugar do cancelar, o contato com o responsável.

    ``requested``: o cliente já pediu, e a tela diz que o responsável vai chamar.
    """

    requested: bool


@dataclass(frozen=True)
class TrackingRatingFollowupData:
    """What follows the customer's rating: the ombudsman offer and the Google invite.

    ``google_review_url`` vale para TODA nota (a política do Google proíbe convidar
    só quem gostou); ``contact_offered`` segue ``policies/rating_contact.py``.
    ``comment`` é o que o cliente escreveu, para a tela copiar no gesto do convite.
    """

    comment: str
    google_review_url: str
    contact_offered: bool
    contact_requested: bool


@dataclass(frozen=True)
class TrackingFiscalNoteData:
    """A NFC-e AUTORIZADA do pedido, do jeito que o cliente pode abrir.

    Só existe com a chave do ``FiscalDocument`` (é fato, não regra). ``url``: o
    DANFE que o provedor hospeda (``danfe_url``) ou, sem ele, a consulta da
    SEFAZ do QR (``qrcode_url``). ``is_test``: emitida em homologação, sem valor
    fiscal — a tela diz isso, como o papel diz. ``cancelled``: a nota foi
    cancelada; a tela não oferece o link de uma nota que não vale mais.
    """

    access_key: str
    number: str
    url: str
    is_test: bool
    cancelled: bool


@dataclass(frozen=True)
class TrackingMoneyOutcomeData:
    """O destino do dinheiro de um pedido cancelado (``payment.cancelled_money``).

    ``outcome``: refunded | refund_requested | card_hold_released | nothing_charged.
    ``late_pix`` marca o Pix que chegou depois do prazo e foi devolvido.
    """

    outcome: str
    amount_q: int = 0
    method: str = ""
    late_pix: bool = False


@dataclass(frozen=True)
class TrackingPromiseData:
    """The active operational promise as data.

    The promise *state machine* is policy and lives here; ``state`` plus the
    surrounding flags (``status``, ``is_delivery``) let Presentation pick the
    title/message/next-step copy. No rendered strings are stored.

    The promise is the single owner of "de quem é a bola agora?": payment now
    lives inside the cascade instead of a second screen, so the promise carries
    the payment block as **data** (``pix_qr_code``/``pix_copy_paste``/
    ``pix_expires_at``/``checkout_url``) for the states where the customer has to
    act (``payment_pix_ready``/``payment_card_ready``). Presentation renders it.
    """

    state: str
    tone: str  # info | warning | danger | success
    deadline_at: str | None
    deadline_kind: str | None
    timer_mode: str
    deadline_action: str
    requires_active_notification: bool
    notification_topic: str | None
    actions: tuple[Action, ...] = ()
    eta_at: str | None = None  # ISO; preparing ETA
    next_opening_phrase: str = ""  # store_closed; resolved against business calendar
    # payment_card_ready do LINK: "hoje às 16h" — o `deadline_at` em copy de
    # cliente, resolvido aqui pelo mesmo motivo do `next_opening_phrase` (o
    # calendário é lado de escrita; a presentation só lê projections).
    payment_deadline_phrase: str = ""
    # Até quando a loja responde ao pedido que ainda espera a decisão dela (ISO),
    # nos dois modos do canal: é o instante em que o ``confirmation.timeout`` do
    # pedido está agendado (aceite automático no ``auto_confirm``, cancelamento
    # com devolução no ``auto_cancel``). Só nos estados em que a bola é da loja.
    acceptance_deadline_at: str | None = None
    # ready_pickup: "hoje às 15h" quando a retirada ainda não pode acontecer
    # agora (a janela combinada não começou ou a loja está fechada). Vazio
    # quando o cliente pode vir já.
    pickup_from_phrase: str = ""
    # ── Payment block (só nos degraus em que há o que pagar) ──────────
    payment_method: str = ""  # pix | card | link | "" — o resto do bloco só faz sentido com um método
    pix_qr_code: str | None = None  # data: URI já normalizada
    pix_copy_paste: str | None = None  # copia-e-cola
    pix_expires_at: str | None = None  # ISO; prazo do Pix
    checkout_url: str | None = None  # sessão hospedada (cartão/link): ambiente seguro externo
    # Fulfillment wait context. Empty for ready-stock orders; "preorder" for
    # future commitments, "planned_batch" for same-day planned holds not yet
    # materialized. Presentation uses this to avoid stock-shelf copy for bakery
    # reservations that are waiting on production.
    fulfillment_wait_kind: str = ""
    fulfillment_wait_until: str | None = None
    # A cobrança do cartão não passou depois do aceite e esta é a cobrança NOVA
    # (``payment.awaiting_repayment``): a frase diz por que pedimos de novo.
    repayment: bool = False
    # ...e o cliente pode trocar para Pix (ação ``pay_with_pix``).
    repayment_pix_allowed: bool = False
    # Entrega pronta ou na rua: onde a corrida está, no vocabulário neutro
    # (``courier.customer_wait``). ``courier_stage`` só em ``ready_delivery``
    # ("" sem corrida viva, "called", "late", "replaced", "coming", "at_store");
    # ``courier_driver`` é o primeiro nome do entregador (em "replaced", o de
    # quem desistiu); ``courier_pickup_eta_at`` (ISO) é a chegada prevista à loja.
    courier_stage: str = ""
    courier_driver: str = ""
    courier_pickup_eta_at: str | None = None
    # Na rua (#2509, opção 1 da coordenação): a posição do entregador vira TEXTO, nunca
    # mapa. ``courier_near`` diz que a posição fresca está a até
    # ``COURIER_NEAR_METERS`` do endereço DESTE pedido; ``courier_seen_at`` (ISO) é a
    # hora da última posição, para a frase dizer a idade quando ela envelhece.
    courier_near: bool = False
    courier_seen_at: str | None = None


@dataclass(frozen=True)
class TrackingData:
    """Canonical full tracking projection — data only."""

    order_ref: str
    status: str
    display_status_key: str
    is_delivery: bool
    is_pickup: bool
    # Encomenda (WP-D): pedido com data futura. ``commitment_date`` é a data
    # ISO combinada (mesma régua do lifecycle: ``get_commitment_date``);
    # ``commitment_slot_ref`` é a ref do slot escolhido no checkout
    # (``Shop.defaults["pickup_slots"]`` resolve o label na presentation).
    is_preorder: bool
    commitment_date: str | None
    commitment_slot_ref: str | None
    promise: TrackingPromiseData
    progress_steps: tuple[TrackingProgressStepData, ...]
    timeline: tuple[TrackingTimelineEventData, ...]
    items: tuple[TrackingItemData, ...]
    total_q: int
    delivery_fee_q: int | None
    delivery_distance_km: float | None
    delivery_fulfillments: tuple[TrackingFulfillmentData, ...]
    pickup_fulfillments: tuple[TrackingFulfillmentData, ...]
    pickup: TrackingPickupData | None
    actions: tuple[Action, ...]
    is_active: bool
    server_now_iso: str
    payment_pending: bool
    payment_expired: bool
    payment_confirmed: bool
    show_payment_confirmed_notice: bool
    payment_status_key: str | None
    payment_expires_at: str | None
    confirmation_countdown: bool
    confirmation_expires_at: str | None
    eta_at: str | None
    whatsapp_url: str
    support_url: str
    shop_name: str
    is_debug: bool
    last_updated_iso: str
    # Cancelamento: motivo escolhido no Gestor e o destino do dinheiro (nada
    # cobrado, reserva desfeita, devolvido, devolvendo) visíveis ao cliente. A
    # página não depende da notificação para contar a história.
    cancellation_note: str = ""
    money_outcome: TrackingMoneyOutcomeData | None = None
    cancellation_contact: TrackingCancellationContactData | None = None
    # O que entrou de dinheiro, para o diálogo de cancelar dizer quanto volta.
    paid_amount_q: int | None = 0  # None: não deu para ler
    paid_method: str = ""  # pix | card
    rating_followup: TrackingRatingFollowupData | None = None
    # Fila de espera (WP-P2E): o acompanhamento é a superfície que SEMPRE
    # existe. A notificação pode não chegar (janela do WhatsApp, número
    # trocado); esta tela não depende dela para o cliente saber que a fornada
    # saiu e que há um prazo correndo.
    waitlist_state: str = "none"
    waitlist_deadline: str | None = None
    waitlist_planned_for: str | None = None
    # Captura simulada (DEBUG/staging): a resposta completa — ambiente E método E
    # estado do pedido. Vira campo, e não só action, porque a superfície precisa
    # dela para decidir se DESENHA a caixa de teste. Enquanto era só action, o
    # storefront recalculava por conta própria com a pergunta pobre ("estamos em
    # ambiente de teste?"), e o botão aparecia em pedido de cartão no Stripe real
    # — botão morto, porque o endpoint pergunta pelo método e devolve 404.
    convenience_pending: tuple[str, ...] = ()
    can_mock_confirm_payment: bool = False
    stale_after_seconds: int = 30  # sobrescrito no build com a config viva
    # O rótulo humano do slot ("A partir das 9h" / "14:00 às 14:30"), resolvido
    # AQUI, no lado de leitura: a presentation não importa shop.services.
    commitment_slot_label: str | None = None
    # A nota fiscal chega ao cliente pela página do pedido (decisão do dono,
    # 25/09/2026): a loja online não imprime nem pede e-mail.
    fiscal_note: TrackingFiscalNoteData | None = None
    # Encomenda paga e não retirada: o recibo do valor que a loja reteve (#3538),
    # a mesma leitura do papel do balcão (``no_show.RetentionReceipt``).
    retention_receipt: Any = None
    # A conta e o que o cliente informou no checkout, para o Resumo do pedido
    # contar o mesmo que a revisão contou (beta 06/11): os descontos selados no
    # commit (vazio quando o pedido foi editado depois: a conta selada já não é
    # a que vale), presente, CPF da nota, observação e endereço de entrega.
    discount_lines: tuple[Any, ...] = ()
    is_gift: bool = False
    gift_recipient_name: str = ""
    gift_message: str = ""
    tax_id: str = ""
    customer_notes: str = ""
    delivery_address: str = ""
    # Como esta tela foi aberta (DEV-2026-093): ``full`` (quem fez o pedido, a conta
    # dona, staff) ou ``capability`` (só o link do aviso). Na capacidade, o endereço
    # sai abreviado, a observação não sai e as ações que pedem entrada saem da lista; ``login_required_for``
    # diz quais saíram, para a tela convidar a entrar no lugar delas.
    access_mode: str = "full"
    login_required_for: tuple[str, ...] = ()


#: O que o link do aviso NÃO faz sem entrar (DEV-2026-093): cancelar, pedir de novo,
#: avaliar e confirmar a vaga da fila. Pagar, falar com a loja e confirmar o
#: recebimento continuam. A API recusa as mesmas no servidor (``tracking.py``).
CAPABILITY_WITHHELD_ACTIONS = ("cancel_order", "reorder", "rate_order")


@dataclass(frozen=True)
class TrackingStatusData:
    """Polling projection for tracking status partials — data only."""

    order_ref: str
    status: str
    display_status_key: str
    progress_steps: tuple[TrackingProgressStepData, ...]
    timeline: tuple[TrackingTimelineEventData, ...]
    is_terminal: bool


# ──────────────────────────────────────────────────────────────────────
# Builders
# ──────────────────────────────────────────────────────────────────────


def _slot_label(slot_ref: str | None) -> str | None:
    """As DUAS grades: canônico da encomenda e meia hora do PDV — um resolvedor só."""
    if not slot_ref:
        return None
    from shopman.shop.services.fulfillment_window import window_label

    return window_label(slot_ref, for_customer=True) or None


def as_customer_sees(order):
    """O pedido no estado que o CLIENTE pode ler agora.

    O pronto da Cozinha entra em READY na hora, mas o aviso de pronto espera a
    janela de desfazer (``order_undo.ready_hold``): até ela fechar, o Gestor
    ainda pode devolver o pedido ao preparo. O cliente não pode ler "Pronto"
    antes do aviso e ver o pronto sumir depois (beta 06/11): enquanto a janela
    estiver aberta, ele vê o pedido em preparo. Devolve uma cópia rasa só para
    leitura; o pedido de verdade não muda.
    """
    if order.status != "ready":
        return order
    from shopman.shop.services import order_undo

    if not order_undo.ready_hold(order):
        return order
    import copy

    held = copy.copy(order)
    held.status = "preparing"
    held.ready_held_for_undo = True
    return held


def build_tracking(order, *, is_debug: bool = False, access_mode: str = "full") -> TrackingData:
    """Build the full tracking data projection for an order.

    ``access_mode="capability"`` (aberto só pelo link do aviso, DEV-2026-093): o
    endereço de entrega sai abreviado (rua e bairro), a observação do pedido não sai
    (pode dizer uma alergia, e o link se encaminha) e cancelar, pedir de novo e
    avaliar saem das ações. Decidido aqui, no servidor; a tela só desenha.
    """
    data = _build_tracking(order, is_debug=is_debug)
    if access_mode != customer_orders.ACCESS_CAPABILITY:
        return data
    return _as_capability_view(order, data)


def _as_capability_view(order, data: TrackingData) -> TrackingData:
    withheld = [action.ref for action in data.actions if action.ref in CAPABILITY_WITHHELD_ACTIONS]
    withheld += [
        action.ref for action in data.promise.actions
        if action.ref in CAPABILITY_WITHHELD_ACTIONS and action.ref not in withheld
    ]
    if data.waitlist_state == "confirming":
        withheld.append("waitlist_confirm")
    return replace(
        data,
        actions=tuple(a for a in data.actions if a.ref not in CAPABILITY_WITHHELD_ACTIONS),
        promise=replace(
            data.promise,
            actions=tuple(a for a in data.promise.actions if a.ref not in CAPABILITY_WITHHELD_ACTIONS),
        ),
        delivery_address=abbreviated_delivery_address(order) if data.delivery_address else "",
        customer_notes="",
        access_mode=customer_orders.ACCESS_CAPABILITY,
        login_required_for=tuple(withheld),
    )


def abbreviated_delivery_address(order) -> str:
    """Rua e bairro, sem número nem complemento: o que a tela aberta pelo link mostra.

    Só do endereço estruturado: o texto livre não separa o número com segurança, e
    sem estrutura a tela não mostra endereço nenhum (o "Entrega" continua).
    """
    structured = (order.data or {}).get("delivery_address_structured") or {}
    if not isinstance(structured, dict):
        return ""
    parts = [
        str(structured.get("route") or "").strip(),
        str(structured.get("neighborhood") or "").strip(),
    ]
    return ", ".join(part for part in parts if part)


def _build_tracking(order, *, is_debug: bool = False) -> TrackingData:
    from shopman.shop.services import order_composition

    order = as_customer_sees(order)
    interaction = InteractionContext.from_order(order, surface_ref="tracking")
    server_now = timezone.now()
    payment_expired = _is_payment_timeout_cancelled(order)
    items = _build_items(order)
    order_data = order.data or {}
    fulfillment_type = order_data.get("fulfillment_type") or order_data.get("delivery_method", "")
    is_delivery = fulfillment_type == "delivery"
    is_pickup = fulfillment_type == "pickup"
    delivery_fulfillments, pickup_fulfillments = _build_fulfillments(
        order,
        is_delivery=is_delivery,
        is_pickup=is_pickup,
    )
    # Pedido cancelado ou devolvido não tem retirada: "Como chegar" ali é
    # convite para uma viagem perdida (beta 06/11, PIXEXP-10).
    pickup = _pickup_data() if is_pickup and order.status not in {"cancelled", "returned"} else None

    delivery_fee_q = order_data.get("delivery_fee_q")
    delivery_distance_km = order_data.get("delivery_distance_km")
    delivery_distance_km = float(delivery_distance_km) if delivery_distance_km is not None else None

    payment_pending, payment_confirmed, payment_status_key, payment_expires_at = _payment_info(order)
    # ⚠️ `cancellation_reason` carrega CÓDIGO DE MÁQUINA (pix_timeout,
    # customer_requested…) e é campo de auditoria — data-schemas.md diz "nunca
    # exibir ao cliente". O que chega ao cliente é o texto revisado da chave do
    # motivo (`cancellation_reason_key`), o mesmo da notificação; a observação
    # interna do operador nunca. Sem chave ou com "Outro motivo", a tela não
    # inventa motivo; no Pix vencido quem explica é a promessa da tela.
    cancellation_note = "" if _is_payment_timeout_cancelled(order) else _cancellation_customer_text(order_data)
    money_outcome = _money_outcome(order)
    if _note_says_card_hold_released(order_data, money_outcome):
        # A frase do motivo já diz que nada foi cobrado e a reserva foi desfeita
        # (é a mesma do aviso, que não tem bloco de dinheiro): repetir abaixo é
        # ler duas vezes a mesma coisa.
        money_outcome = None
    cancellation_contact = _cancellation_contact(order)
    rating_followup = _rating_followup(order)
    progress_steps = _build_progress_steps(
        order,
        is_delivery=is_delivery,
        is_pickup=is_pickup,
        payment_confirmed=payment_confirmed,
    )
    timeline = _build_timeline(order)
    business_state = current_business_state()
    confirmation_countdown, confirmation_expires_at = _confirmation_info(
        order,
        payment_pending=payment_pending,
        business_state=business_state,
    )
    whatsapp_url, support_url, shop_name = _contact_and_share(order)
    eta_at = _eta_at(order)
    commitment_date, is_preorder = _commitment_info(order)
    promise = _build_promise(
        order,
        is_delivery=is_delivery,
        payment_pending=payment_pending,
        payment_confirmed=payment_confirmed,
        payment_expired=payment_expired,
        payment_expires_at=payment_expires_at,
        confirmation_countdown=confirmation_countdown,
        confirmation_expires_at=confirmation_expires_at,
        eta_at=eta_at,
        business_state=business_state,
        is_preorder=is_preorder,
    )

    can_cancel = payment_status.can_cancel(order)
    can_mock_confirm_payment = _mock_confirmation_projection_value(order)
    actions = _build_order_actions(
        order,
        can_cancel=can_cancel,
        cancellation_contact_offered=bool(cancellation_contact and not cancellation_contact.requested),
        can_rate=customer_orders.can_rate(order),
        can_request_contact=bool(rating_followup and rating_followup.contact_offered),
        can_mock_confirm_payment=can_mock_confirm_payment,
    )

    paid_amount_q = _paid_amount_q(order) if can_cancel else 0
    return TrackingData(
        convenience_pending=convenience_pending(order.ref),
        can_mock_confirm_payment=can_mock_confirm_payment,
        stale_after_seconds=_stale_after_seconds(),
        cancellation_note=cancellation_note,
        money_outcome=money_outcome,
        cancellation_contact=cancellation_contact,
        paid_amount_q=paid_amount_q,
        paid_method=(paid_amount_q and payment_service.held_method(order))
        or ("pix" if str(((order_data.get("payment") or {}).get("method")) or "").lower() == "pix" else "card"),
        rating_followup=rating_followup,
        order_ref=interaction.order_ref,
        status=order.status,
        display_status_key=display_status_key(order),
        is_delivery=is_delivery,
        is_pickup=is_pickup,
        is_preorder=is_preorder,
        commitment_date=commitment_date.isoformat() if commitment_date else None,
        commitment_slot_ref=(order_data.get("delivery_time_slot") or None),
        commitment_slot_label=_slot_label(order_data.get("delivery_time_slot") or None),
        promise=promise,
        progress_steps=progress_steps,
        timeline=timeline,
        items=items,
        total_q=order_composition.effective_total_q(order),
        delivery_fee_q=delivery_fee_q,
        delivery_distance_km=delivery_distance_km,
        delivery_fulfillments=delivery_fulfillments,
        pickup_fulfillments=pickup_fulfillments,
        pickup=pickup,
        actions=actions,
        is_active=order.status in customer_orders.ACTIVE_STATUSES,
        server_now_iso=server_now.isoformat(),
        payment_pending=payment_pending,
        payment_expired=payment_expired,
        payment_confirmed=payment_confirmed,
        show_payment_confirmed_notice=_show_payment_confirmed_notice(
            order,
            payment_confirmed=payment_confirmed,
        ),
        payment_status_key=payment_status_key,
        payment_expires_at=payment_expires_at,
        confirmation_countdown=confirmation_countdown,
        confirmation_expires_at=confirmation_expires_at,
        eta_at=eta_at,
        whatsapp_url=whatsapp_url,
        support_url=support_url,
        shop_name=shop_name,
        is_debug=is_debug,
        last_updated_iso=server_now.isoformat(),
        fiscal_note=_fiscal_note(order),
        retention_receipt=_retention_receipt(order),
        discount_lines=_sealed_discount_lines(order),
        is_gift=bool(order_data.get("is_gift")),
        gift_recipient_name=str((order_data.get("recipient") or {}).get("name") or "").strip(),
        gift_message=str(order_data.get("gift_message") or "").strip(),
        tax_id=str((order_data.get("fiscal") or {}).get("tax_id") or "").strip(),
        customer_notes=str(order_data.get("order_notes") or "").strip(),
        delivery_address=str(order_data.get("delivery_address") or "").strip() if is_delivery else "",
        **_waitlist_info(
            order,
            payment_unsettled=payment_pending or payment_status_key in {"card_authorized", "card_capture_failed"},
        ),
    )


def _sealed_discount_lines(order) -> tuple[Any, ...]:
    """Os descontos que o commit selou, na régua da sacola (uma linha por origem).

    Pedido editado depois (``order_composition.adjustment``) não tem conta
    selada que valha: as linhas do desconto contariam a conta velha.
    """
    from shopman.shop.projections.cart import _discount_lines
    from shopman.shop.services import order_composition

    if order_composition.adjustment(order) is not None:
        return ()
    pricing = (order.snapshot or {}).get("pricing") or {}
    # A promoção do produto já está na linha (com o cheio riscado); embaixo sai
    # só o que é da conta: cupom, pontos e os modificadores do pedido.
    discount = dict(pricing.get("discount") or {})
    discount["items"] = [d for d in discount.get("items") or [] if isinstance(d, dict) and d.get("type") == "coupon"]
    return _discount_lines(discount, pricing)


def _retention_receipt(order):
    """O recibo do valor retido de um pedido não retirado, ou ``None`` (#3538)."""
    from shopman.shop.services import no_show

    return no_show.retention_receipt(order)


def _fiscal_note(order) -> TrackingFiscalNoteData | None:
    """A NFC-e do pedido para o cliente abrir, ou ``None`` enquanto não há nota."""
    from shopman.shop.services import fiscal

    document = fiscal.note(order)
    access_key = "".join(ch for ch in str(getattr(document, "access_key", "") or "") if ch.isdigit())
    if not access_key:
        return None
    from django.conf import settings

    environment = str((getattr(settings, "SHOPMAN_FOCUS_NFE", {}) or {}).get("environment", "homologacao")).lower()
    return TrackingFiscalNoteData(
        access_key=access_key,
        number=str(document.number or ""),
        url=str(document.danfe_url or document.qrcode_url or ""),
        is_test="prod" not in environment,
        cancelled=document.status == document.Status.CANCELLED,
    )


def build_tracking_status(order) -> TrackingStatusData:
    """Build the polling data projection for tracking status partials."""
    order = as_customer_sees(order)
    return TrackingStatusData(
        order_ref=order.ref,
        status=order.status,
        display_status_key=display_status_key(order),
        progress_steps=_build_progress_steps(order),
        timeline=_build_timeline(order),
        is_terminal=order.status not in customer_orders.ACTIVE_STATUSES,
    )


# ──────────────────────────────────────────────────────────────────────
# Status semantics
# ──────────────────────────────────────────────────────────────────────


def display_status_key(order) -> str:
    """Resolve the semantic status descriptor the customer sees.

    Returns a key that Presentation maps to a label + colour. Falls back to the
    raw ``order.status`` for the plain cases. Dono único do estado que o cliente
    lê: acompanhamento, lista de pedidos da Conta e faixa da home passam por
    aqui, para que nenhuma superfície diga "Aguardando a loja" com o pagamento
    ainda em aberto.
    """
    order = as_customer_sees(order)
    order_data = order.data or {}
    fulfillment_type = order_data.get("fulfillment_type") or order_data.get("delivery_method", "")
    is_delivery = fulfillment_type == "delivery"
    is_pickup = fulfillment_type == "pickup"
    payment = order_data.get("payment") or {}
    method = str(payment.get("method") or "").lower()
    charge_tried = bool(payment.get("status")) or payment_status.charge_was_tried(order)
    live_payment_status = (payment_status.get_payment_status(order) or "").lower()
    payment_captured = payment_status.has_sufficient_captured_payment(order)

    if _is_payment_timeout_cancelled(order):
        return "payment_expired"
    if order.status == "new" and method in _DIGITAL_PAYMENT_METHODS:
        if payment_captured or live_payment_status == "authorized" or not charge_tried:
            return "waiting_store_confirmation"
        return "payment_pending"
    if (
        method in payment_service.HOSTED_CHECKOUT_METHODS
        and live_payment_status == "authorized"
        and order.status in {"new", "accepted"}
    ):
        if payment_service.capture_failure(order):
            return "card_capture_failed"
        return "card_authorized"
    if (
        order.status == "accepted"
        and method in _DIGITAL_PAYMENT_METHODS
        and not payment_captured
        and live_payment_status != "authorized"
    ):
        return "payment_pending"
    if order.status == "new":
        return "waiting_store_confirmation"
    if order.status == "accepted":
        _, is_preorder = _commitment_info(order)
        if is_preorder:
            return "preorder_scheduled"
    if order.status == "ready":
        if is_delivery:
            return "ready_delivery"
        if is_pickup:
            return "ready_pickup"
    if order.status == "completed":
        return "delivered" if is_delivery else "completed"
    return order.status


def _payment_info(order) -> tuple[bool, bool, str | None, str | None]:
    """Return (pending, confirmed, status_key, expires_at_iso).

    ``status_key`` is a semantic payment descriptor (Presentation labels it),
    not a rendered string.
    """
    payment = (order.data or {}).get("payment") or {}
    method = str(payment.get("method") or "").lower()
    if method not in _DIGITAL_PAYMENT_METHODS:
        return False, False, None, None

    if _is_payment_timeout_cancelled(order):
        return False, False, "payment_expired", payment.get("expires_at") or None
    # Prazo vencido sem captura: NÃO é pagamento pendente. Sem isto o
    # acompanhamento mantinha o CTA "Pagar agora" para um PIX morto, e a tela
    # de pagamento devolvia o cliente para cá — ping-pong sem saída, com as
    # duas telas dizendo coisas opostas.
    if payment_status.payment_deadline_passed(order):
        return False, False, "payment_expired", payment.get("expires_at") or None

    status = (payment_status.get_payment_status(order) or "").lower()
    if payment_status.has_sufficient_captured_payment(order):
        return False, True, "payment_confirmed", payment.get("expires_at") or None
    if status == "authorized" and method in payment_service.HOSTED_CHECKOUT_METHODS:
        if payment_service.capture_failure(order):
            return False, False, "card_capture_failed", payment.get("expires_at") or None
        return False, False, "card_authorized", payment.get("expires_at") or None
    if order.status == "new" and not (payment.get("status") or payment_status.charge_was_tried(order)):
        return False, False, None, None
    if order.status not in {"new", "accepted"}:
        return False, False, None, None
    return True, False, "payment_pending", payment.get("expires_at") or None


def _money_outcome(order) -> TrackingMoneyOutcomeData | None:
    """O que aconteceu com o dinheiro do pedido cancelado, para o cliente ler.

    Lê TODOS os intents do pedido (``payment_service.cancelled_money``): o Pix
    que chega depois do prazo mora num intent próprio, e ler só o canônico
    calava justamente o caso de quem pagou.
    """
    money = payment_service.cancelled_money(order)
    if money is None:
        return None
    return TrackingMoneyOutcomeData(
        outcome=money.outcome,
        amount_q=money.amount_q,
        method=money.method,
        late_pix=money.late_pix,
    )


def _cancellation_contact(order) -> TrackingCancellationContactData | None:
    """O contato no lugar do cancelar: só depois que o preparo começou."""
    from shopman.shop.policies import customer_cancellation
    from shopman.shop.services import customer_contact

    if not customer_cancellation.offers_contact_instead(order.status):
        return None
    requested = customer_contact.current(order, origin=customer_contact.ORIGIN_CANCELLATION) is not None
    return TrackingCancellationContactData(requested=requested)


def _paid_amount_q(order) -> int | None:
    """O que o cancelamento devolve. A régua é a do estorno: TODOS os intents do pedido, e não só o da cobrança da vez.

    O Pix pago no QR anterior também volta, e a tela dizia "Nada foi cobrado até agora" (o Gestor já somava, #2710).
    ``None``: o Payman não respondeu, e a tela não afirma nada.
    """
    referenced_q, held_q = payment_service.captured_balance_q(order), payment_service.held_by_order_q(order)
    return None if referenced_q is None or held_q is None else max(referenced_q, held_q)


def _rating_followup(order) -> TrackingRatingFollowupData | None:
    from shopman.shop.services import customer_contact

    data = order.data if isinstance(order.data, dict) else {}
    rating = data.get("customer_rating")
    if not (isinstance(rating, dict) and rating.get("rating")):
        return None
    return TrackingRatingFollowupData(
        comment=str(rating.get("comment") or ""),
        google_review_url=customer_contact.google_review_url(),
        contact_offered=customer_contact.contact_offered(order),
        contact_requested=customer_contact.current(order, origin=customer_contact.ORIGIN_RATING) is not None,
    )


def _mock_confirmation_projection_value(order) -> bool:
    """Este pedido pode receber uma captura simulada AGORA?

    Pergunta o ambiente ao dono dela (``payment_service.mock_capture_allowed``),
    não a ``is_debug`` — os dois divergiam em staging. O resto é estado do
    pedido: precisa de intent vivo e de um status ainda capturável (o cartão
    autorizado do ``payment_mock`` entra aqui, e é o caso em que o testador
    mais precisa do botão, já que o mock não abre página de gateway).
    """
    if order.status not in {"new", "accepted"}:
        return False
    payment = (order.data or {}).get("payment") or {}
    method = str(payment.get("method") or "").lower()
    if method not in _DIGITAL_PAYMENT_METHODS or not payment.get("intent_ref"):
        return False
    # O ambiente E o método: simular captura de um método cujo gateway é real
    # gravaria no Payman uma captura que o gateway não tem.
    if not payment_service.mock_capture_allowed(method):
        return False
    status = (payment_status.get_payment_status(order) or "").lower()
    return status not in {"", "unknown", "captured", "paid", "refunded", "cancelled", "failed"}


# ──────────────────────────────────────────────────────────────────────
# Actions (Action.label resolved from config — orchestrator owns copy)
# ──────────────────────────────────────────────────────────────────────


def _copy_title(key: str, fallback: str) -> str:
    try:
        entry = resolve_copy(key, moment="*", audience="*")
        return entry.title or fallback
    except Exception:
        logger.warning("order_tracking.copy_title_failed key=%s", key, exc_info=True)
        return fallback


def _copy_message(key: str, fallback: str) -> str:
    try:
        entry = resolve_copy(key, moment="*", audience="*")
        return entry.message or fallback
    except Exception:
        logger.warning("order_tracking.copy_message_failed key=%s", key, exc_info=True)
        return fallback


def _action(
    *,
    ref: str,
    kind: str,
    label: str,
    priority: str = "primary",
    href: str = "",
    enabled: bool = True,
    reason: str = "",
    method: str = "",
    payload_schema: dict | None = None,
    idempotency: str = "required",
    confirmation: dict | None = None,
    value: str = "",
) -> Action:
    return Action(
        ref=ref,
        kind=kind,
        label=label,
        priority=priority,
        enabled=enabled,
        reason=reason,
        href=href,
        method=method,
        payload_schema=payload_schema or {},
        idempotency=idempotency,
        confirmation=confirmation or {},
        value=value,
    )


def _reorder_action(order, *, priority: str = "secondary") -> Action:
    return _action(
        ref="reorder",
        kind="mutation",
        label=_copy_title("TRACKING_REORDER_CTA", "Repetir pedido"),
        priority=priority,
        href=f"/api/v1/orders/{order.ref}/reorder/",
        method="POST",
        payload_schema={
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["append", "replace"]},
                "idempotency_key": {"type": "string"},
            },
        },
        idempotency="required",
    )


def _build_order_actions(
    order,
    *,
    can_cancel: bool,
    cancellation_contact_offered: bool,
    can_rate: bool,
    can_mock_confirm_payment: bool,
    can_request_contact: bool = False,
) -> tuple[Action, ...]:
    actions: list[Action] = []
    if can_cancel:
        actions.append(
            _action(
                ref="cancel_order",
                kind="mutation",
                label=_copy_title("TRACKING_ACTION_CANCEL_ORDER", "Cancelar pedido"),
                priority="danger",
                href=f"/api/v1/orders/{order.ref}/cancel/",
                method="POST",
                payload_schema={
                    "type": "object",
                    "required": ["idempotency_key"],
                    "properties": {
                        "idempotency_key": {"type": "string"},
                    },
                },
                idempotency="required",
                # Sem ``confirmation``: o diálogo do cancelamento é da tela, com a
                # copy de ``tracking.copy.cancel_dialog_*`` e a frase do dinheiro
                # (``cancel_dialog_money_line``). O bloco que vivia aqui ninguém
                # desenhava, e carregava jargão de gateway (beta 06/11, F6).
            )
        )
    elif cancellation_contact_offered:
        # Depois que o preparo começou o pedido não se cancela mais (dono,
        # 06/11/2026): no lugar do cancelar, falar com o responsável, pela mesma
        # ouvidoria da avaliação baixa.
        actions.append(
            _action(
                ref="request_cancellation_contact",
                kind="mutation",
                label=_copy_title("TRACKING_CANCELLATION_CONTACT_CTA", "Quero falar com o responsável"),
                priority="secondary",
                href=f"/api/v1/orders/{order.ref}/contact-request/",
                method="POST",
                payload_schema={
                    "type": "object",
                    "required": ["origin", "idempotency_key"],
                    "properties": {
                        "origin": {"type": "string", "enum": ["cancellation"]},
                        "idempotency_key": {"type": "string"},
                    },
                },
                idempotency="required",
            )
        )
    if can_rate:
        actions.append(
            _action(
                ref="rate_order",
                kind="mutation",
                label=_copy_title("TRACKING_ACTION_RATE_ORDER", "Avaliar pedido"),
                priority="secondary",
                href=f"/api/v1/orders/{order.ref}/rate/",
                method="POST",
                payload_schema={
                    "type": "object",
                    "required": ["rating", "idempotency_key"],
                    "properties": {
                        "rating": {"type": "integer", "minimum": 1, "maximum": 5},
                        "comment": {"type": "string", "maxLength": 500},
                        "idempotency_key": {"type": "string"},
                    },
                },
                idempotency="required",
            )
        )
    if can_request_contact:
        actions.append(
            _action(
                ref="request_contact",
                kind="mutation",
                label=_copy_title("TRACKING_RATING_CONTACT_CTA", "Quero falar com o responsável"),
                priority="primary",
                href=f"/api/v1/orders/{order.ref}/contact-request/",
                method="POST",
                payload_schema={
                    "type": "object",
                    "required": ["idempotency_key"],
                    "properties": {
                        "idempotency_key": {"type": "string"},
                    },
                },
                idempotency="required",
            )
        )
    if can_mock_confirm_payment:
        actions.append(
            _action(
                ref="mock_confirm_payment",
                kind="mutation",
                label=_copy_title("TRACKING_ACTION_MOCK_CONFIRM_PAYMENT", "Capturar pagamento teste"),
                priority="quiet",
                href=f"/api/v1/payment/{order.ref}/mock-confirm/",
                method="POST",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "idempotency_key": {"type": "string"},
                    },
                },
                idempotency="recommended",
            )
        )
    if order.status not in customer_orders.ACTIVE_STATUSES:
        actions.append(_reorder_action(order))
    return tuple(actions)


# ──────────────────────────────────────────────────────────────────────
# Promise state machine (policy → data; copy resolved in Presentation)
# ──────────────────────────────────────────────────────────────────────


def _promise(
    *,
    state: str,
    tone: str,
    deadline_at: str | None = None,
    deadline_kind: str | None = None,
    timer_mode: str = "none",
    deadline_action: str = "none",
    requires_active_notification: bool = False,
    notification_topic: str | None = None,
    actions: tuple[Action, ...] = (),
    eta_at: str | None = None,
    next_opening_phrase: str = "",
    payment_deadline_phrase: str = "",
    acceptance_deadline_at: str | None = None,
    pickup_from_phrase: str = "",
    payment_method: str = "",
    pix_qr_code: str | None = None,
    pix_copy_paste: str | None = None,
    pix_expires_at: str | None = None,
    checkout_url: str | None = None,
    fulfillment_wait_kind: str = "",
    fulfillment_wait_until: str | None = None,
    repayment: bool = False,
    repayment_pix_allowed: bool = False,
    courier_stage: str = "",
    courier_driver: str = "",
    courier_pickup_eta_at: str | None = None,
    courier_near: bool = False,
    courier_seen_at: str | None = None,
) -> TrackingPromiseData:
    return TrackingPromiseData(
        state=state,
        tone=tone,
        deadline_at=deadline_at,
        deadline_kind=deadline_kind,
        timer_mode=timer_mode,
        deadline_action=deadline_action,
        requires_active_notification=requires_active_notification,
        notification_topic=notification_topic,
        actions=actions,
        eta_at=eta_at,
        next_opening_phrase=next_opening_phrase,
        payment_deadline_phrase=payment_deadline_phrase,
        acceptance_deadline_at=acceptance_deadline_at,
        pickup_from_phrase=pickup_from_phrase,
        payment_method=payment_method,
        pix_qr_code=pix_qr_code,
        pix_copy_paste=pix_copy_paste,
        pix_expires_at=pix_expires_at,
        checkout_url=checkout_url,
        fulfillment_wait_kind=fulfillment_wait_kind,
        fulfillment_wait_until=fulfillment_wait_until,
        repayment=repayment,
        repayment_pix_allowed=repayment_pix_allowed,
        courier_stage=courier_stage,
        courier_driver=courier_driver,
        courier_pickup_eta_at=courier_pickup_eta_at,
        courier_near=courier_near,
        courier_seen_at=courier_seen_at,
    )


def _qr_image_src(value: str | None) -> str | None:
    if not value:
        return None
    qr_image = str(value)
    if qr_image.startswith("data:image/"):
        return qr_image
    return f"data:image/png;base64,{qr_image}"


def _pix_payload(payment: dict) -> tuple[str | None, str | None]:
    """QR e copia-e-cola do Pix, nas chaves que os adapters escrevem.

    Mesma leitura que a antiga tela de pagamento fazia: o promise decide se há o
    que pagar pelo mesmo par que renderiza, então botão de copiar e código nunca
    discordam.
    """
    qr_code = _qr_image_src(payment.get("qr_code") or payment.get("pix_qr_code") or None)
    copy_paste = payment.get("copy_paste") or payment.get("pix_copy_paste") or payment.get("pix_code") or None
    return qr_code, copy_paste


def _commitment_info(order):
    """Commitment date + preorder flag, on the lifecycle's own ruler.

    Same predicate as ``lifecycle.awaits_kitchen_release``: the order is a
    preorder while its commitment date is in the future — on the day it
    rejoins the normal flow (KDS, preparing, ready).
    """
    from shopman.shop.services.order_helpers import get_commitment_date

    commitment_date = get_commitment_date(order)
    is_preorder = commitment_date is not None and commitment_date > timezone.localdate()
    return commitment_date, is_preorder


def _pending_planned_hold_date(order) -> date | None:
    """Earliest active planned/demand hold still waiting for materialization."""
    from shopman.shop.services.stock import hold_pks as canonical_hold_pks

    try:
        hold_pks = canonical_hold_pks((order.data or {}).get("hold_ids"))
    except ValueError:
        # A leitura da previsão não repara nem aceita reservas inválidas. O
        # contrato de estoque continua estrito; o cliente ainda pode consultar
        # pagamento, itens e histórico, sem inventar uma promessa de fornada.
        logger.warning("order_tracking.invalid_hold_reference order=%s", order.ref)
        return None
    if not hold_pks:
        return None
    from shopman.stockman import Hold, HoldStatus

    from shopman.shop.services import waitlist

    holds = Hold.objects.filter(
        pk__in=hold_pks,
        status__in=[HoldStatus.PENDING, HoldStatus.CONFIRMED],
        expires_at__isnull=True,
        # Fila espera LOTE, e lote tem quant. Sem esta cláusula um hold de
        # demanda (café) carimbado antes da separação de 29/08 devolve a
        # data de hoje e o acompanhamento abre a narrativa de fornada.
        **waitlist.WAITLIST_HOLD_FILTER,
    ).only("target_date")
    planned_dates = [hold.target_date for hold in holds if hold.target_date]
    return min(planned_dates) if planned_dates else None


def _fulfillment_wait_context(order, *, is_preorder: bool) -> tuple[str, str | None]:
    commitment_date, _ = _commitment_info(order)
    if is_preorder:
        return "preorder", commitment_date.isoformat() if commitment_date else None

    planned_for = _pending_planned_hold_date(order)
    if planned_for is not None:
        return "planned_batch", planned_for.isoformat()
    return "", None


def _build_promise(
    order,
    *,
    is_delivery: bool,
    payment_pending: bool,
    payment_confirmed: bool,
    payment_expired: bool,
    payment_expires_at: str | None,
    confirmation_countdown: bool,
    confirmation_expires_at: str | None,
    eta_at: str | None,
    business_state: BusinessCalendarState,
    is_preorder: bool = False,
) -> TrackingPromiseData:
    """A cascata única: uma pergunta ("de quem é a bola agora?"), seis posses.

    Primeiro match vence, e a ordem é justificada — cada degrau é mais urgente
    que o seguinte, o que impede pagamento e entrega de brigarem. Os degraus de
    pagamento absorvem a antiga tela de pagamento: pagamento é um estado do
    pedido, não um lugar. O bloco de Pix/cartão viaja como dado no promise.
    """
    from shopman.shop.services import waitlist

    payment = (order.data or {}).get("payment") or {}
    method = str(payment.get("method") or "").lower()
    is_digital = method in _DIGITAL_PAYMENT_METHODS
    pix_qr, pix_copy = _pix_payload(payment)
    has_pix_code = bool(pix_qr or pix_copy)
    checkout_url = payment.get("checkout_url") or None
    live_state = (payment_status.get_payment_status(order) or payment.get("status") or "").lower()
    is_captured = payment_status.has_sufficient_captured_payment(order)
    wait_kind, wait_until = _fulfillment_wait_context(order, is_preorder=is_preorder)

    def promise(**kwargs) -> TrackingPromiseData:
        return _promise(
            fulfillment_wait_kind=wait_kind,
            fulfillment_wait_until=wait_until,
            acceptance_deadline_at=(
                _acceptance_deadline_at(order)
                if kwargs.get("state") in _STORE_DECISION_STATES
                else None
            ),
            **kwargs,
        )

    # ── 1. TERMINAL — o pedido acabou; nada mais importa ────────────
    if payment_expired:
        # Prazo do Pix vencido e pedido cancelado: expiração é mais específica
        # que "cancelado" genérico, então vem antes. O aviso que o cliente recebe
        # é UM só, o ``order_cancelled`` com a frase do prazo vencido (P1-9).
        return promise(
            state="payment_expired",
            tone="danger",
            deadline_kind="payment",
            requires_active_notification=True,
            notification_topic="order_cancelled",
        )
    terminal_tone = {
        "delivered": "success",
        "completed": "success",
        "cancelled": "danger",
        # Devolvido é terminal e neutro: nem sucesso nem falha do cliente. Sem
        # ele, um devolvido caía no fallback "received" e dizia "Recebemos seu
        # pedido" — sinal errado.
        "returned": "neutral",
    }
    if order.status in terminal_tone:
        return promise(
            state=order.status,
            tone=terminal_tone[order.status],
            requires_active_notification=order.status == "delivered",
            notification_topic="order_delivered" if order.status == "delivered" else None,
        )

    # ── 2. PRAZO ESTOURADO — o Pix venceu (lazy, antes do cancel) ───
    if is_digital and not is_captured and payment_status.payment_deadline_passed(order):
        return promise(
            state="payment_expired",
            tone="danger",
            deadline_kind="payment",
            requires_active_notification=True,
            notification_topic="order_cancelled",
        )

    # Daqui para frente: status ∈ {new, accepted, preparing, ready, dispatched}.
    # O pagamento só é a bola de alguém enquanto não foi capturado e o pedido
    # ainda está aberto (o invariante ``payment_is_due ⇒ new|accepted``).
    payment_open = is_digital and not is_captured and order.status in {"new", "accepted"}
    # Sessão hospedada autorizada e ainda não capturada (cartão em `manual`;
    # o link só cai aqui se o gateway segurar a captura por conta própria).
    is_hosted = method in payment_service.HOSTED_CHECKOUT_METHODS
    card_authorized = payment_open and is_hosted and live_state == "authorized"
    # Sem código nem link, há duas histórias: a cobrança devia ter nascido, ou a fila
    # da fornada a segura de propósito (``waitlist.confirm`` é quem a cria), e a vaga que
    # passou não se cobra. Ali não há o que pagar nem o que refazer, e a bola é da fornada
    # ou do chamado: "Tente gerar o pagamento de novo" era falso, e escondia o chamado.
    unborn = payment_open and not card_authorized and not (has_pix_code if method == "pix" else checkout_url)
    queue = waitlist.state_for(order) if unborn else waitlist.NONE
    held_by_queue = queue == waitlist.RELEASED or charge_waits_for_the_queue(order, state=queue)

    # ── 3. BOLA DO CLIENTE — precisa agir AGORA (pagar, tentar) ─────
    if payment_open and not card_authorized and not held_by_queue:
        if method == "card" and payment_method_disabled("card"):
            # Cartão online desligado no deploy: a página não chama ao cartão, nem
            # ao "tentar de novo" dele. A saída é o Pix; sem Pix no canal, a cobrança
            # que já nasceu continua valendo (degraus abaixo).
            pix_switch = _pix_switch_action(order, priority="primary")
            if pix_switch is not None:
                return promise(
                    state="payment_retry",
                    tone="warning",
                    actions=(pix_switch,),
                    payment_method=method,
                    **_retry_deadline(order),
                )
        if payment_status.charge_state(order) is payment_status.Charge.FAILED:
            return _payment_retry_promise(order, method=method)
        if method == "pix" and has_pix_code:
            return promise(
                state="payment_pix_ready",
                tone="info",
                deadline_at=payment_expires_at,
                deadline_kind="payment",
                timer_mode="countdown" if payment_expires_at else "none",
                deadline_action="cancel_order_on_timeout" if payment_expires_at else "none",
                requires_active_notification=True,
                notification_topic="payment_requested" if order.status == "accepted" else None,
                actions=(
                    _action(
                        ref="copy_pix",
                        kind="copy",
                        label=_copy_title("TRACKING_PROMISE_PIX_ACTION", "Copiar código Pix"),
                        idempotency="none",
                        # O código que o rótulo promete: a conversa o entrega em
                        # mensagem própria, a página o tem no bloco de pagamento.
                        value=str(pix_copy or ""),
                    ),
                ),
                payment_method="pix",
                pix_qr_code=pix_qr,
                pix_copy_paste=pix_copy,
                pix_expires_at=payment_expires_at,
            )
        if is_hosted and checkout_url:
            # `payment_card_ready` cobre o link também: é a mesma sessão
            # hospedada, o mesmo botão que abre a URL do gateway. O que muda
            # é o `payment_method`, e é ele que a tela rotula.
            #
            # A sessão hospedada tem prazo (link e cartão da loja online): o
            # mesmo `expires_at` que arma o `payment.timeout` vira o prazo da
            # promessa — "pague até hoje às 16h para garantir o pedido" — e a
            # consequência (a reserva é liberada) entra na copy, como no Pix.
            # Sem contagem regressiva: o relógio é de meia hora ou mais, e o
            # mm:ss da tela é instrumento de dez minutos.
            has_deadline = bool(payment_expires_at)
            # A última tentativa foi RECUSADA (webhook ou conferência com o
            # gateway gravaram ``payment.last_decline``): a tela diz que o cartão
            # não passou, em vez de repetir o convite como se nada tivesse
            # acontecido (beta 06/11, F3). A ação é a mesma: a sessão do gateway
            # continua aberta para outro cartão.
            declined = bool(payment.get("last_decline"))
            repayment = payment_service.awaiting_repayment(order)
            pix_action = _pix_switch_action(order)
            pix_switch = (pix_action,) if pix_action is not None else ()
            return promise(
                state="payment_card_declined" if declined else "payment_card_ready",
                tone="warning" if declined else "info",
                deadline_at=payment_expires_at,
                deadline_kind="payment" if has_deadline else None,
                deadline_action="cancel_order_on_timeout" if has_deadline else "none",
                payment_deadline_phrase=(format_deadline(parse_datetime(payment_expires_at)) if has_deadline else ""),
                requires_active_notification=True,
                notification_topic="payment_requested" if order.status == "accepted" else None,
                actions=(
                    _action(
                        ref="pay_card",
                        kind="external",
                        label=_copy_title("TRACKING_PROMISE_CARD_ACTION", "Pagar com cartão"),
                        href=checkout_url,
                        idempotency="none",
                    ),
                    *pix_switch,
                ),
                payment_method=method,
                checkout_url=checkout_url,
                repayment=repayment is not None,
                repayment_pix_allowed=repayment is not None and bool(pix_switch),
            )
        if is_hosted:
            # Sessão hospedada sem URL ainda (o botão do Stripe está nascendo): a
            # mesma ação "tentar de novo" pede a conferência, que regenera o intent.
            return _payment_retry_promise(order, method=method)
        # Pix sem código ainda → não é a bola do cliente; cai para a loja.

    # ── 3b. BOLA DO CLIENTE — a loja está chamando a fila (#2771) ───
    # A fornada ficou pronta e a vaga é do cliente por um prazo curto: quem age
    # é ele, pelo botão do cartão da fila. Sem este degrau a cascata caía em
    # ``store_checking`` e a frase principal dizia "Estamos conferindo a
    # disponibilidade. Avisamos em seguida." ao lado do chamado com relógio:
    # duas mensagens para o mesmo momento, e a primeira mandava esperar.
    #
    # Vem depois dos degraus de pagar: código de pagamento na tela é gesto mais
    # concreto que o chamado. Na prática os dois não se cruzam, porque a
    # cobrança da fila nasce NA confirmação.
    waitlist_calling, waitlist_call_deadline = _waitlist_call(order)
    if waitlist_calling:
        return promise(
            state="waitlist_confirming",
            tone="info",
            deadline_at=waitlist_call_deadline,
            deadline_kind="waitlist" if waitlist_call_deadline else None,
            # Sem ``timer_mode="countdown"``: quem conta o tempo na tela é o cartão
            # da fila, ao lado do botão. Duas contagens seriam ruído.
            deadline_action="release_waitlist_slot" if waitlist_call_deadline else "none",
            requires_active_notification=True,
            notification_topic="waitlist_available",
            # O bloco "Total · Pix · o prazo para pagar começa quando o código
            # aparecer" segue na tela durante o chamado, como estava antes deste
            # degrau existir: é ele que diz quanto e como ela paga DEPOIS de
            # confirmar. Sem a forma de pagamento na promessa o bloco sumia.
            payment_method=method if unborn else None,
        )

    # ── 4. BOLA DO GATEWAY — cartão autorizado, capturando ──────────
    if card_authorized:
        # A cobrança no aceite foi recusada (autorização vencida ou negada pelo
        # emissor): "Cartão autorizado" mentiria. A loja já tem o alerta e o
        # Gestor diz "Cobrança recusada"; aqui a mesma verdade, sem pedir nada
        # ao cliente que ele não possa fazer (beta 06/11).
        if payment_service.capture_failure(order):
            return promise(state="payment_capture_failed", tone="warning", payment_method=method)
        return promise(state="payment_authorized", tone="info", payment_method=method)

    # ── 5. BOLA DA LOJA — o cliente só espera ───────────────────────
    # Chegamos aqui sem bola do cliente pendente; a loja é quem age.
    if _store_confirmation_is_deferred(order, payment_pending=False, business_state=business_state):
        next_opening_phrase = format_next_opening(
            business_state.next_open_at,
            now=business_state.resolved_at,
        )
        return promise(
            state="store_closed",
            tone="info",
            next_opening_phrase=next_opening_phrase or "",
        )

    if (
        unborn
        and method == "pix"
        and order.status == "accepted"
        and payment_status.charge_state(order) is not payment_status.Charge.FAILED
    ):
        # Aceito, código nascendo (janela curta entre o aceite e o QR). O que falhou e
        # chegou até aqui espera a fila, e não nasce "em instantes".
        return promise(state="payment_preparing", tone="info", requires_active_notification=True, payment_method="pix")

    if confirmation_countdown:
        return promise(
            state="store_checking",
            tone="info",
            deadline_at=confirmation_expires_at,
            deadline_kind="availability",
            timer_mode="countdown" if confirmation_expires_at else "none",
            deadline_action="refresh_tracking",
        )

    if unborn and order.status == "new":
        # Loja aberta, cobrança ainda não nasceu → conferindo disponibilidade, ou na fila.
        return promise(state="store_checking", tone="info", requires_active_notification=True, payment_method=method)

    # Encomenda agendada (WP-D): entre a confirmação e a data combinada o pedido
    # está garantido para a data. A presentation compõe "pedido para sábado, a
    # partir das 9h" com ``commitment_date``/``commitment_slot_ref``.
    if is_preorder and order.status == "accepted":
        return promise(state="preorder_scheduled", tone="success" if payment_confirmed else "info")

    if payment_confirmed and order.status in {"new", "accepted"}:
        return promise(state="payment_confirmed", tone="success")

    if order.status == "preparing":
        return promise(state="preparing", tone="info", eta_at=eta_at)

    if order.status == "ready":
        if is_delivery:
            # Entre a chamada do entregador e a coleta, a frase acompanha a
            # corrida (L2 da revisão das Entregas): o ``courier_changed`` do SSE
            # faz a página reler, e o estado vem daqui. O link de rastreio só
            # depois da coleta (decisão 7 = B), no ``dispatched`` abaixo.
            from shopman.shop.services.courier import customer_wait, get_block

            wait = customer_wait(get_block(order))
            return promise(
                state="ready_delivery",
                # Demora e desistência não são boa notícia: o ✔ verde mentiria.
                # Tom neutro (nunca o amarelo, que pediria uma ação que o
                # cliente não tem); o resto do caminho segue como sucesso.
                tone="info" if wait["stage"] in {"late", "replaced"} else "success",
                requires_active_notification=False,
                courier_stage=wait["stage"],
                courier_driver=wait["driver"],
                courier_pickup_eta_at=wait["pickup_eta_at"] or None,
            )
        # Sem ação no painel: "Retirar pedido" era rótulo decorativo com cara de
        # botão. O que resolve de verdade ("Como chegar") vive na aba de retirada.
        return promise(
            state="ready_pickup",
            tone="success",
            pickup_from_phrase=_pickup_from_phrase(order, business_state=business_state),
        )

    if order.status == "dispatched":
        # Produto saiu, courier terceirizado, sem rastreio nem detecção de
        # chegada. Não prometemos "avisamos quando chegar": damos janela estimada
        # e deixamos o cliente fechar o loop ("Recebi"). Quando a corrida é da
        # TaOn e ela deu o link da parada, o cliente segue o entregador por ele.
        actions: tuple[Action, ...] = ()
        if is_delivery:
            actions = (
                _action(
                    ref="confirm_received",
                    kind="mutation",
                    label=_copy_title("TRACKING_ACTION_CONFIRM_RECEIVED", "Recebi meu pedido"),
                    priority="primary",
                    href=f"/api/v1/orders/{order.ref}/confirm-received/",
                    method="POST",
                    payload_schema={
                        "type": "object",
                        "required": ["idempotency_key"],
                        "properties": {"idempotency_key": {"type": "string"}},
                    },
                    idempotency="required",
                ),
            )
            courier_url = _courier_tracking_url(order)
            if courier_url:
                actions += (
                    _action(
                        ref="track_courier",
                        kind="external",
                        label=_copy_title("TRACKING_ACTION_TRACK_COURIER", "Acompanhar o entregador"),
                        priority="secondary",
                        href=courier_url,
                        idempotency="none",
                    ),
                )
        from shopman.shop.services.courier import driver_first_name, get_block

        driver = get_block(order).get("driver") if is_delivery else None
        near, seen_at = _courier_closeness(order) if is_delivery else (False, None)
        return promise(
            state="dispatched",
            tone="info",
            eta_at=eta_at,
            courier_near=near,
            courier_seen_at=seen_at,
            courier_driver=driver_first_name(driver.get("name") or "") if isinstance(driver, dict) else "",
            requires_active_notification=True,
            notification_topic="order_dispatched",
            actions=actions,
        )

    # ── 6. REPOUSO — recebido (fallback) ────────────────────────────
    return promise(state="received", tone="info")


#: "Diego está chegando." a esta distância do endereço do pedido (tela aprovada, §4.5.2).
COURIER_NEAR_METERS = 80
#: Posição mais velha que isto não diz "chegando": a frase passa a dizer a idade.
COURIER_FRESH_SECONDS = 60


def _courier_closeness(order) -> tuple[bool, str | None]:
    """Se o entregador está perto DESTE endereço, e desde quando é a posição (#2509).

    Só a parada do cliente: a distância é até o endereço dele, e nada da rota sai daqui.
    Sem corrida viva, sem posição ou sem coordenada do endereço, ``(False, None)``.
    """
    import math

    from shopman.shop.services import courier_position
    from shopman.shop.services.courier import get_block

    block = get_block(order)
    ride_ref = block.get("ride_ref")
    if not ride_ref or _courier_ride_ended(block):
        return False, None
    position = courier_position.read(ride_ref)
    if position is None:
        return False, None
    address = (order.data or {}).get("delivery_address_structured") or {}
    try:
        lat, lng = float(address.get("latitude")), float(address.get("longitude"))
    except (TypeError, ValueError):
        return False, position["at"].isoformat()
    phi1, phi2 = math.radians(lat), math.radians(position["latitude"])
    dphi, dlmb = phi2 - phi1, math.radians(position["longitude"] - lng)
    h = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    meters = 2 * 6_371_000 * math.asin(math.sqrt(h))
    fresh = courier_position.age_seconds(position) <= COURIER_FRESH_SECONDS
    return fresh and meters <= COURIER_NEAR_METERS, position["at"].isoformat()


def _courier_ride_ended(block: dict) -> bool:
    """A corrida já acabou (entregue, não atendida, cancelada): a parada deixa de
    mostrar o entregador. O estado vem do serviço da corrida (``RideState``)."""
    from shopman.shop.protocols import RideState
    from shopman.shop.services import delivery_services

    return delivery_services.ride_state(block) in (RideState.DONE, RideState.NOT_SERVED, RideState.CANCELLED)


def _pickup_from_phrase(order, *, business_state: BusinessCalendarState) -> str:
    """"hoje às 15h" quando o pedido pronto ainda não pode ser retirado agora.

    Duas coisas seguram a retirada: a janela que o cliente escolheu ainda não
    começou, ou a loja está fechada. Vale a mais tarde das duas. Vazio quando o
    cliente pode vir já. Sem isto a tela dizia "Está esperando por você no
    balcão" às 5h59, com a loja fechada até as 9h e a retirada marcada para as
    15h (beta 06/11, SMS-02).
    """
    from shopman.shop.services import fulfillment_window

    now = timezone.now()
    candidates: list[datetime] = []
    promised = fulfillment_window.promised_at(order)
    if promised is not None and promised > now:
        candidates.append(promised)
    if business_state.is_closed and business_state.next_open_at is not None:
        candidates.append(business_state.next_open_at)
    if not candidates:
        return ""
    return format_deadline(max(candidates), now=now)


def _courier_tracking_url(order) -> str:
    """O link da TaOn para o cliente seguir o entregador, ou ``""``.

    Vem de ``order.data.courier.tracking_url`` (gravado no aceite da corrida,
    ``services/courier._enrich_accepted``), o mesmo que vai no aviso de saída, e
    só quando o link foi casado com a parada DESTE pedido
    (``courier.proven_tracking``): na corrida com várias paradas, o link de outra
    parada mostraria a entrega de outro cliente. Só link http(s): o valor vem de
    terceiro e vira ``href`` na página.
    """
    from shopman.shop.services.courier import proven_tracking

    courier = (order.data or {}).get("courier")
    if not isinstance(courier, dict):
        return ""
    if _courier_ride_ended(courier):
        return ""
    url = proven_tracking(courier)["url"].strip()
    if not url.lower().startswith(("https://", "http://")):
        return ""
    return url


def _pix_switch_action(order, *, priority: str = "secondary"):
    """"Pagar com Pix" num pedido de cartão, ou ``None`` quando a troca não cabe agora."""
    repayment = payment_service.awaiting_repayment(order)
    if repayment is not None:
        # Captura recusada depois do aceite (main, 07/11): o Pix sai pelo
        # mesmo prazo do novo pagamento (``switch_repayment_to_pix``).
        if not repayment.get("pix_allowed") or order.status != "accepted":
            return None
        return _action(
            ref="pay_with_pix",
            kind="mutation",
            label=_copy_title("TRACKING_PROMISE_REPAYMENT_PIX_ACTION", "Pagar com Pix"),
            href=f"/api/v1/orders/{order.ref}/payment/pix/",
            method="POST",
            idempotency="required",
        )
    # Recusado, o Pix entra como saída ao lado de outro cartão, quando o canal
    # aceita Pix e ele pode nascer agora (decisão do dono, F3).
    if payment_service.pix_switch_blocker(order):
        return None
    return _action(
        ref="pay_with_pix",
        kind="mutation",
        label=_copy_title("TRACKING_PROMISE_PIX_SWITCH_ACTION", "Pagar com Pix"),
        priority=priority,
        href=f"/api/v1/orders/{order.ref}/payment/switch-to-pix/",
        method="POST",
        idempotency="required",
    )


def _retry_deadline(order) -> dict:
    """Até quando dá para tentar de novo, no mesmo relógio do Pix. Sem prazo, a tela não promete um."""
    expires_at = payment_status.charge_deadline(order)
    if not expires_at:
        return {"requires_active_notification": False}
    return {
        "deadline_at": expires_at,
        "deadline_kind": "payment",
        "timer_mode": "countdown",
        "deadline_action": "cancel_order_on_timeout",
        "requires_active_notification": True,
    }


def _payment_retry_promise(order, *, method: str) -> TrackingPromiseData:
    """intent_error + sessão hospedada sem URL: o POST de conferência refaz a cobrança."""
    return _promise(
        state="payment_retry",
        tone="warning",
        **_retry_deadline(order),
        actions=(
            _action(
                ref="retry_payment",
                kind="mutation",
                label=_copy_title("TRACKING_PROMISE_RETRY_ACTION", "Tentar novamente"),
                href=f"/api/v1/orders/{order.ref}/payment/check/",
                method="POST",
                idempotency="none",
            ),
            # Do cartão que não nasceu também se sai por Pix (None quando a troca não cabe agora).
            *(action for action in (_pix_switch_action(order),) if action is not None),
        ),
        payment_method=method,
    )


# ──────────────────────────────────────────────────────────────────────
# Timeline & progress
# ──────────────────────────────────────────────────────────────────────


def _build_timeline(order) -> tuple[TrackingTimelineEventData, ...]:
    raw: list[tuple] = []
    # Pedido READY lido como em preparo (``as_customer_sees``): a passagem a
    # pronto ainda está na janela de desfazer, e o histórico não a conta.
    ready_held = bool(getattr(order, "ready_held_for_undo", False))

    for event in order.events.order_by("seq"):
        payload = event.payload or {}
        label_key = payload.get("new_status", "") if event.type == "status_changed" else ""
        if ready_held and label_key == "ready":
            continue
        raw.append((event.created_at, event.type, label_key))

    for ful in order.fulfillments.all():
        if ful.dispatched_at:
            raw.append((ful.dispatched_at, "fulfillment.dispatched", "shipment_dispatched"))
        if ful.delivered_at:
            raw.append((ful.delivered_at, "fulfillment.delivered", "shipment_delivered"))

    raw.sort(key=lambda x: x[0])
    return tuple(
        TrackingTimelineEventData(
            event_type=event_type,
            at=created_at.isoformat(),
            label_key=label_key,
        )
        for created_at, event_type, label_key in raw
    )


def _build_progress_steps(
    order,
    *,
    is_delivery: bool | None = None,
    is_pickup: bool | None = None,
    payment_confirmed: bool | None = None,
) -> tuple[TrackingProgressStepData, ...]:
    """Build the customer-facing operational progress path.

    Intentionally separate from ``timeline``. Timeline is audit history; this is
    the stable path the customer uses to understand what is done, what is
    current, and what is still ahead. Step *labels* are resolved in Presentation
    from each step ``key``.
    """
    order_data = order.data or {}
    if is_delivery is None:
        fulfillment_type = order_data.get("fulfillment_type") or order_data.get("delivery_method", "")
        is_delivery = fulfillment_type == "delivery"
    if is_pickup is None:
        fulfillment_type = order_data.get("fulfillment_type") or order_data.get("delivery_method", "")
        is_pickup = fulfillment_type == "pickup"
    if payment_confirmed is None:
        payment_confirmed = _payment_info(order)[1]

    include_payment = _payment_step_projection_value(order)
    cancelled = order.status == "cancelled"
    active_key = _active_progress_key(
        order,
        is_delivery=is_delivery,
        include_payment=include_payment,
        payment_confirmed=payment_confirmed,
    )

    accepted_at = _progress_timestamp(order, "accepted")
    specs: list[tuple[str, str | None]] = [
        ("received", _iso(order.created_at)),
        ("availability", accepted_at),
    ]
    if include_payment:
        paid_at = _payment_confirmed_timestamp(order)
        payment_spec = ("payment", paid_at)
        paid_dt, accepted_dt = _parse_datetime(paid_at), _parse_datetime(accepted_at)
        if payment_confirmed and paid_dt and (accepted_dt is None or paid_dt < accepted_dt):
            # Pagou ANTES de a loja aceitar (a loja online cobra ao pedir): o
            # passo "Pago" vem antes de "Aceito", na ordem em que aconteceu.
            # Com a ordem fixa, o Pix pago com o pedido ainda novo sumia do
            # histórico, e depois do aceite voltava DEPOIS de "Aceito" e como
            # "em andamento" (beta 06/11, SMS-11).
            specs.insert(1, payment_spec)
        else:
            specs.append(payment_spec)
    specs.append(("preparing", _progress_timestamp(order, "preparing")))
    if is_delivery:
        specs.extend(
            [
                ("ready_delivery", _progress_timestamp(order, "ready")),
                ("dispatched", _progress_timestamp(order, "dispatched")),
                ("delivered", _progress_timestamp(order, "delivered")),
                ("completed", _progress_timestamp(order, "completed")),
            ]
        )
    elif is_pickup:
        specs.extend(
            [
                ("ready", _progress_timestamp(order, "ready")),
                ("completed", _progress_timestamp(order, "completed")),
            ]
        )
    else:
        specs.extend(
            [
                ("ready", _progress_timestamp(order, "ready")),
                ("completed", _progress_timestamp(order, "completed")),
            ]
        )
    if cancelled:
        specs[-1] = ("cancelled", _progress_timestamp(order, "cancelled"))

    active_index = next((idx for idx, (key, _) in enumerate(specs) if key == active_key), 0)
    steps: list[TrackingProgressStepData] = []
    for idx, (key, timestamp) in enumerate(specs):
        if key == "cancelled":
            state = "cancelled"
        elif cancelled:
            state = "completed" if _step_was_reached(order, key, payment_confirmed=payment_confirmed) else "pending"
        elif idx < active_index:
            state = "completed"
        elif idx == active_index:
            state = "current"
        else:
            state = "pending"
        steps.append(TrackingProgressStepData(key=key, state=state, at=timestamp))
    return tuple(step for step in steps if _progress_step_projection_value(step))


def _progress_step_projection_value(step: TrackingProgressStepData) -> bool:
    if step.state == "pending":
        return False
    if step.key == "received":
        return True
    return bool(step.at)


def _active_progress_key(
    order,
    *,
    is_delivery: bool,
    include_payment: bool,
    payment_confirmed: bool,
) -> str:
    if order.status == "cancelled":
        return "cancelled"
    if order.status == "returned":
        return "completed"
    if order.status == "new":
        return "availability" if payment_confirmed else "received"
    if order.status == "accepted":
        # Pagamento confirmado nunca é "em andamento": aceito e pago, o que vem
        # é o preparo.
        if include_payment and payment_confirmed:
            return "preparing"
        return "availability"
    if order.status == "preparing":
        return "preparing"
    if order.status == "ready":
        return "ready_delivery" if is_delivery else "ready"
    if order.status == "dispatched":
        return "dispatched"
    if order.status == "delivered":
        return "delivered"
    if order.status == "completed":
        return "completed"
    return "received"


def _payment_step_projection_value(order) -> bool:
    payment = (order.data or {}).get("payment") or {}
    method = str(payment.get("method") or "").lower()
    if method in _DIGITAL_PAYMENT_METHODS or method == "external":
        return True
    status = str(payment.get("status") or "").lower()
    return status in {"authorized", "captured", "paid"}


def _show_payment_confirmed_notice(order, *, payment_confirmed: bool) -> bool:
    """Show the standalone payment alert only before operation has moved on."""
    return payment_confirmed and order.status in {"new", "accepted"}


def _step_was_reached(order, key: str, *, payment_confirmed: bool) -> bool:
    if key == "received":
        return True
    if key == "availability":
        return bool(_progress_timestamp(order, "accepted"))
    if key == "payment":
        return payment_confirmed
    if key == "preparing":
        return bool(_progress_timestamp(order, "preparing"))
    if key == "ready":
        return bool(_progress_timestamp(order, "ready"))
    if key == "ready_delivery":
        return bool(_progress_timestamp(order, "ready"))
    if key == "dispatched":
        return bool(_progress_timestamp(order, "dispatched"))
    if key == "delivered":
        return bool(_progress_timestamp(order, "delivered"))
    if key == "completed":
        return bool(_progress_timestamp(order, "completed"))
    return False


def _progress_timestamp(order, status: str) -> str | None:
    field_name = f"{status}_at"
    value = getattr(order, field_name, None)
    if value:
        return _iso(value)
    if status == "accepted":
        event = _event_for_status(order, "accepted")
    elif status in {"preparing", "ready", "dispatched", "delivered", "completed", "cancelled"}:
        event = _event_for_status(order, status)
    else:
        event = None
    if event:
        return _iso(event.created_at)
    return None


def _event_for_status(order, status: str):
    return order.events.filter(type="status_changed", payload__new_status=status).order_by("created_at", "seq").first()


def _payment_confirmed_timestamp(order) -> str | None:
    payment = (order.data or {}).get("payment") or {}
    captured_at = _parse_datetime(payment.get("captured_at"))
    if captured_at:
        return _iso(captured_at)
    event = order.events.filter(type="payment.captured").order_by("created_at", "seq").first()
    if event:
        return _iso(event.created_at)
    intent_ref = payment.get("intent_ref")
    if intent_ref:
        try:
            from shopman.payman import PaymentService

            intent = PaymentService.get(intent_ref)
        except Exception:  # silêncio-deliberado: projeção conserva o evento canônico como fallback
            logger.debug(
                "order_tracking_payment_capture_timestamp_failed order=%s intent=%s",
                order.ref,
                intent_ref,
                exc_info=True,
            )
        else:
            if intent.captured_at:
                return _iso(intent.captured_at)
    return None


# ──────────────────────────────────────────────────────────────────────
# Items & fulfillments
# ──────────────────────────────────────────────────────────────────────


def _build_items(order) -> tuple[TrackingItemData, ...]:
    # A linha __DELIVERY_FEE__ é cobrança, não item: a taxa aparece no campo
    # próprio (delivery_fee_q), nunca duplicada na lista de itens.
    # Pedido + ajustes: o acompanhamento mostra o pedido que vale agora.
    from shopman.shop.services import order_composition

    # Pedido editado depois não tem conta selada que valha: a linha mostra o
    # cobrado, sem cupom devolvido e sem riscado (o mesmo de ``_sealed_discount_lines``).
    sealed = order_composition.adjustment(order) is None
    pricing = (order.snapshot or {}).get("pricing") or {}
    discount_records = [d for d in (pricing.get("discount") or {}).get("items") or [] if isinstance(d, dict)]

    from shopman.shop.discount_spread import SPLIT_OF

    items = []
    # A linha que o rateio do desconto partiu (#3240) aparece inteira: a cliente
    # comprou 3 Croissants. A conta devolve o cupom à linha (``_bill_line_of``),
    # então as duas partes têm o mesmo preço na tela e somam sem perder nada.
    row_of: dict[str, int] = {}
    for item in order_composition.effective_items(order):
        if item.sku == "__DELIVERY_FEE__":
            continue
        if sealed:
            bill_unit_q, bill_total_q, full_total_q = _bill_line_of(item, discount_records)
        else:
            bill_unit_q, bill_total_q, full_total_q = int(item.unit_price_q), int(item.line_total_q), 0
        data = TrackingItemData(
            sku=item.sku,
            name=item.name or item.sku,
            qty=int(item.qty),
            unit_price_q=int(item.unit_price_q),
            line_total_q=int(item.line_total_q),
            bill_unit_price_q=bill_unit_q,
            bill_line_total_q=bill_total_q,
            full_line_total_q=full_total_q,
        )
        origin = row_of.get(str((item.meta or {}).get(SPLIT_OF) or ""))
        if origin is not None:
            first = items[origin]
            items[origin] = replace(
                first,
                qty=first.qty + data.qty,
                line_total_q=first.line_total_q + data.line_total_q,
                bill_line_total_q=first.bill_line_total_q + data.bill_line_total_q,
                full_line_total_q=first.full_line_total_q + data.full_line_total_q,
            )
            continue
        row_of[str(item.line_id or "")] = len(items)
        items.append(data)
    return tuple(items)


def _bill_line_of(item, discount_records: list[dict]) -> tuple[int, int, int]:
    """A linha da conta: (unitário, total, total cheio riscado ou 0).

    Todo desconto selado já saiu do preço da linha. A conta devolve à linha o
    CUPOM (que o resumo subtrai uma vez só, embaixo) e deixa nela a promoção do
    produto, com o preço de lista riscado ao lado. O preço de lista vem do
    ``meta._list_q`` (a fonte da sacola) ou, sem ele, do registro selado.
    """
    from decimal import ROUND_HALF_UP, Decimal

    def _round(value: Decimal) -> int:
        return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    charged_q = int(item.line_total_q)
    qty = Decimal(str(item.qty))
    records = [d for d in discount_records if item.line_id and d.get("line_id") == item.line_id]
    if not records:
        records = [d for d in discount_records if not d.get("line_id") and d.get("sku") == item.sku]

    def _off(rows: list[dict]) -> int:
        return sum(int(d.get("discount_q", 0) or 0) * int(d.get("qty", 0) or 0) for d in rows)

    coupon_q = _off([d for d in records if d.get("type") == "coupon"])
    # O cupom de valor FIXO é de PEDIDO: o registro dele (sem ``line_id`` e sem
    # ``sku``) não casa com linha nenhuma, mas o rateio já tirou a fatia do preço
    # desta linha e a carimbou em ``meta._disc`` (``scope="order"``). Sem
    # devolvê-la, o resumo subtraía o cupom de novo (#3246).
    order_disc = (item.meta or {}).get("_disc") or {}
    if order_disc.get("scope") == "order" and order_disc.get("type") == "coupon":
        coupon_q += int(order_disc.get("line_amount_q", 0) or 0)
    bill_total_q = charged_q + coupon_q
    listed = (item.meta or {}).get("_list_q")
    if listed is not None:
        full_q = _round(qty * int(listed))
    else:
        full_q = bill_total_q + _off([d for d in records if d.get("type") != "coupon"])
    bill_unit_q = _round(Decimal(bill_total_q) / qty) if qty else int(item.unit_price_q)
    return bill_unit_q, bill_total_q, (full_q if full_q > bill_total_q else 0)


def _carrier_tracking_url(carrier: str, tracking_code: str) -> str | None:
    if not carrier or not tracking_code:
        return None
    template = CARRIER_TRACKING_URLS.get(carrier.lower())
    if template:
        return template.format(code=tracking_code)
    return None


def _build_fulfillments(
    order,
    *,
    is_delivery: bool | None = None,
    is_pickup: bool | None = None,
) -> tuple[tuple[TrackingFulfillmentData, ...], tuple[TrackingFulfillmentData, ...]]:
    delivery: list[TrackingFulfillmentData] = []
    pickup: list[TrackingFulfillmentData] = []
    if is_delivery is None:
        order_data = order.data or {}
        fulfillment_type = order_data.get("fulfillment_type") or order_data.get("delivery_method", "")
        is_delivery = fulfillment_type == "delivery"
    if is_pickup is None:
        order_data = order.data or {}
        fulfillment_type = order_data.get("fulfillment_type") or order_data.get("delivery_method", "")
        is_pickup = fulfillment_type == "pickup"

    for ful in order.fulfillments.all():
        tracking_url = ful.tracking_url or _carrier_tracking_url(ful.carrier, ful.tracking_code)
        projected = TrackingFulfillmentData(
            status=ful.status,
            tracking_code=ful.tracking_code or None,
            tracking_url=tracking_url,
            carrier=ful.carrier or None,
            dispatched_at=_iso(ful.dispatched_at) if ful.dispatched_at else None,
            delivered_at=_iso(ful.delivered_at) if ful.delivered_at else None,
        )
        if is_delivery or ful.carrier or ful.tracking_code:
            delivery.append(projected)
        elif is_pickup:
            pickup.append(projected)

    return tuple(delivery), tuple(pickup)


# ──────────────────────────────────────────────────────────────────────
# Pickup point
# ──────────────────────────────────────────────────────────────────────


def _pickup_data() -> TrackingPickupData | None:
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        if not shop:
            return None

        directions_url = _pickup_directions_url(shop)
        address = _pickup_display_address(shop)
        opening_hours = dict(shop.opening_hours or {})
        if not (address or opening_hours or directions_url):
            return None
        return TrackingPickupData(
            address=address,
            directions_url=directions_url,
            opening_hours=opening_hours,
        )
    except Exception:
        logger.warning("order_tracking_pickup_info_failed", exc_info=True)
        return None


def _pickup_directions_url(shop) -> str | None:
    from urllib.parse import urlencode

    destination = ""
    route_address = _pickup_route_address(shop)
    if route_address:
        destination = route_address
    elif shop.latitude and shop.longitude:
        destination = f"{shop.latitude},{shop.longitude}"
    if not destination:
        return None

    params = {"api": "1", "destination": destination}
    if shop.place_id:
        params["destination_place_id"] = shop.place_id
    return f"https://www.google.com/maps/dir/?{urlencode(params)}"


def _pickup_display_address(shop) -> str:
    formatted = str(getattr(shop, "formatted_address", "") or "").strip()
    if formatted:
        return formatted
    if not _shop_has_specific_address(shop):
        return ""
    return str(getattr(shop, "full_address", "") or "").strip()


def _pickup_route_address(shop) -> str:
    formatted = str(getattr(shop, "formatted_address", "") or "").strip()
    if formatted:
        return formatted
    if not _shop_has_specific_address(shop):
        return ""
    return _pickup_display_address(shop).replace("\n", ", ")


def _shop_has_specific_address(shop) -> bool:
    return any(
        str(getattr(shop, field_name, "") or "").strip()
        for field_name in ("route", "street_number", "neighborhood", "postal_code")
    )


# ──────────────────────────────────────────────────────────────────────
# Confirmation, ETA, contact
# ──────────────────────────────────────────────────────────────────────


def _confirmation_info(
    order,
    *,
    payment_pending: bool,
    business_state: BusinessCalendarState | None = None,
) -> tuple[bool, str | None]:
    if order.status != "new":
        return False, None
    if payment_pending:
        return False, None
    if business_state is not None and business_state.is_closed:
        return False, None
    from shopman.shop.config import ChannelConfig

    cfg = ChannelConfig.for_channel(order.channel_ref).confirmation
    if cfg.mode == "auto_confirm":
        expires_at = _confirmation_deadline(order)
        if not expires_at:
            return False, None
        if expires_at <= timezone.now():
            return False, None
        return True, expires_at.isoformat()
    return False, None


def _store_confirmation_is_deferred(
    order,
    *,
    payment_pending: bool,
    business_state: BusinessCalendarState,
) -> bool:
    """Com pagamento pendente a bola é do cliente; o resto é o calendário quem diz."""
    if payment_pending:
        return False
    return store_review_deferred_state(order, state=business_state) is not None


#: Os estados em que a bola é da loja e o cliente só espera a decisão dela.
_STORE_DECISION_STATES = frozenset(
    {"payment_authorized", "payment_confirmed", "store_checking", "store_closed", "received"}
)


def _acceptance_deadline_at(order) -> str | None:
    """Até quando a loja responde a ESTE pedido (ISO), ou ``None``.

    A fonte é a própria Directive ``confirmation.timeout`` que o lifecycle
    agendou (``lifecycle._schedule_confirmation_timeout``), qualquer que seja a
    ação dela: no ``auto_confirm`` o pedido é aceito sozinho nesse instante, no
    ``auto_cancel`` é cancelado e o dinheiro volta. O prazo não é recalculado
    aqui: quem conta (tempo de loja aberta, prazo longo da encomenda e da casa
    fechada) é quem agenda, e a tela lê o que ficou agendado.

    Sem prazo a publicar: pedido que a loja já decidiu (aceito, cancelado, em
    preparo), pedido sem Directive na fila, e prazo que já venceu (dizer "até
    8h40" às 8h45 é promessa errada; a frase segue sem o trecho do prazo).
    """
    if order.status != "new":
        return None
    deadline = _confirmation_deadline(order, action=None)
    if deadline is None or deadline <= timezone.now():
        return None
    return deadline.isoformat()


def _confirmation_deadline(order, *, action: str | None = "confirm") -> datetime | None:
    """O instante agendado do ``confirmation.timeout`` do pedido.

    ``action="confirm"`` é a contagem do aceite automático (``auto_confirm``);
    ``action=None`` aceita qualquer ação, para o prazo de resposta da loja.
    """
    timers = Directive.objects.filter(
        topic="confirmation.timeout",
        payload__order_ref=order.ref,
        status="queued",
    )
    if action is not None:
        timers = timers.filter(payload__action=action)
    directive = timers.order_by("available_at", "id").first()
    if not directive:
        return None
    if directive.available_at:
        return directive.available_at
    return _parse_datetime((directive.payload or {}).get("expires_at"))


def _eta_at(order) -> str | None:
    """ETA ISO for the two windows the customer cares about:

    - ``preparing`` → quando o pedido fica pronto: a MESMA conta do Gestor e da
      página do entregador (``kitchen_eta.ready_eta``: o início real do preparo
      mais a mediana dos preparos de agora, ou a meta da estação). Antes era o
      ``prep_time_minutes`` fixo da loja, e o cliente e o balcão liam horas
      diferentes para o mesmo pedido (#3168).
    - ``dispatched`` + delivery → janela estimada de CHEGADA (saída + tempo médio
      de entrega). Couriers são terceirizados/sem rastreio, então é uma estimativa
      honesta por configuração, não um horário rastreado.
    """
    try:
        from shopman.shop.models import Shop
        from shopman.shop.services.order_helpers import delivery_eta_minutes

        shop = Shop.load()
        round_to_5 = False
        not_before: datetime | None = None
        ready_at = None
        if order.status == "preparing":
            from shopman.shop.policies.no_set_time import is_no_set_time
            from shopman.shop.services import kitchen_eta

            if is_no_set_time((order.data or {}).get("delivery_time_slot")):
                return None  # "Sem horário marcado": a casa avisa quando fica disponível, não promete hora

            minutes = 0
            baseline = getattr(order, "preparing_at", None)
            if baseline is None:
                event = _event_for_status(order, "preparing")
                baseline = event.created_at if event else None
            now = timezone.now()
            ready_at = kitchen_eta.ready_eta(
                order,
                kitchen_eta.prep_expectation(now=now),
                now=now,
            )
            not_before = _eta_not_before(order)
        elif order.status == "dispatched":
            data = order.data or {}
            if (data.get("fulfillment_type") or data.get("delivery_method", "")) != "delivery":
                return None
            minutes = delivery_eta_minutes(shop, data)
            round_to_5 = True
            event = _event_for_status(order, "dispatched")
            baseline = event.created_at if event else None
            # Saiu antes da janela escolhida: a chegada prometida não fica antes
            # dela. "Chega por volta de 19:25" para a janela das 19:30 às 20:00
            # desdizia o combinado (beta 06/11).
            from shopman.shop.services import fulfillment_window

            not_before = fulfillment_window.promised_at(order)
        else:
            return None
        if baseline is None:
            return None
        # Preparo antigo não vira uma promessa nova na próxima abertura.
        # Sem uma previsão atualizada, o acompanhamento conserva o estado,
        # mas não inventa um horário para o cliente nem para a notificação.
        if order.status == "preparing" and timezone.localdate(baseline) < timezone.localdate():
            return None
        eta = ready_at if ready_at is not None else baseline + timezone.timedelta(minutes=int(round(minutes)))
        if not_before is not None and not_before > eta:
            eta = not_before
        if round_to_5:
            # Tempo "redondo" e levemente conservador: arredonda PARA CIMA ao
            # próximo múltiplo de 5 (um respiro a mais na promessa).
            eta = eta.replace(second=0, microsecond=0)
            remainder = eta.minute % 5
            if remainder:
                eta += timezone.timedelta(minutes=5 - remainder)
        return eta.isoformat()
    except Exception:
        logger.warning("order_tracking.eta_failed order=%s", order.ref, exc_info=True)
        return None


def _eta_not_before(order) -> datetime | None:
    """O mais cedo que o preparo pode PROMETER: a janela combinada e a abertura.

    O preparo que começa cedo (pedido das 15h separado às 5h40) não antecipa a
    entrega nem a retirada. Somar o tempo de preparo ao início do preparo dava
    "Deve sair para entrega às 06:12" para uma entrega marcada das 15h às 15h30,
    com a loja fechada até as 9h (beta 06/11, SMS-02). O aviso do WhatsApp lê o
    mesmo ``_eta_at``, então os dois mudam juntos.
    """
    from shopman.shop.services import fulfillment_window

    candidates: list[datetime] = []
    promised = fulfillment_window.promised_at(order)
    if promised is not None:
        candidates.append(promised)
    state = current_business_state()
    if state.is_closed and state.next_open_at is not None:
        candidates.append(state.next_open_at)
    return max(candidates) if candidates else None


def _contact_and_share(order) -> tuple[str, str, str]:
    """Return (whatsapp_url, support_base_url, shop_name) as data.

    Presentation appends the localized support message to the base URL and
    builds the share text from ``shop_name`` + order ref.
    """
    whatsapp_url = ""
    shop_name = "loja"
    try:
        from shopman.shop.models import Shop
        from shopman.shop.models.shop import is_whatsapp_link

        shop = Shop.load()
        if shop:
            shop_name = shop.name or "loja"
            for link in shop.social_links or []:
                if is_whatsapp_link(link):
                    whatsapp_url = link
                    break
            if not whatsapp_url and shop.phone:
                digits = "".join(char for char in shop.phone if char.isdigit())
                whatsapp_url = f"https://wa.me/{digits}"
    except Exception:
        logger.warning("order_tracking_contact_failed order=%s", order.ref, exc_info=True)

    return whatsapp_url, whatsapp_url, shop_name


# ──────────────────────────────────────────────────────────────────────
# Small helpers
# ──────────────────────────────────────────────────────────────────────


def _iso(value) -> str | None:
    try:
        return value.isoformat()
    except Exception:  # silêncio-deliberado: valor sem data vira ausente, e a tela omite o campo
        logger.debug("order_tracking._iso degraded for value=%r", value, exc_info=True)
        return None


def _parse_datetime(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        dt = parse_datetime(str(value))
        if dt is None:
            try:
                dt = datetime.fromisoformat(str(value))
            except ValueError:  # silêncio-deliberado: texto ilegível vale data ausente
                return None
    if not timezone.is_aware(dt):
        return timezone.make_aware(dt)
    return dt


_WAITLIST_NONE = {"waitlist_state": "none", "waitlist_deadline": None, "waitlist_planned_for": None}


def _waitlist_call(order) -> tuple[bool, str | None]:
    """A loja está chamando este pedido da fila? E até quando vale o chamado (ISO).

    Mesma verdade de :func:`_waitlist_info` (``waitlist.state_for``), lida aqui
    para a promessa. A consulta ao estado só acontece quando o bloco gravado já
    diz ``confirming``: pedido fora da fila não paga por ela.
    """
    from shopman.shop.services import waitlist

    if order.status not in {"new", "accepted"}:
        return False, None
    block = (order.data or {}).get(waitlist.WAITLIST_KEY) or {}
    if block.get("state") != waitlist.CONFIRMING:
        return False, None
    if waitlist.state_for(order) != waitlist.CONFIRMING:
        return False, None
    return True, block.get("deadline") or None


def _waitlist_info(order, *, payment_unsettled: bool) -> dict:
    """Estado da fila para o acompanhamento (WP-P2E §5).

    ``planned_for`` vem do HOLD, não do bloco gravado: enquanto a fornada não
    sai, a data que interessa é a do lote, e é ela que o hold carrega.

    ⚠️ **Uma bola de cada vez — mas só a bola que atrapalha.** Enquanto há
    pagamento em aberto, a ESPERA da fila não entra em cena. Os dois eixos
    derivam de sinais diferentes e apareciam JUNTOS na mesma tela: "Pague para
    confirmar sua reserva" ao lado de "Você está na fila. Nada foi cobrado
    ainda". Lidos juntos, o segundo desfaz o primeiro — a tela dizia ao cliente
    que a vaga já era dele e que pagar podia ficar para depois.

    Isto NÃO muda a política de 28/08 (fornada do dia não cobra para garantir
    vaga): pedido sem pagamento em aberto continua vendo a fila normalmente. Muda
    só a ordem de quem fala quando os dois têm o que dizer.

    ``payment_unsettled`` inclui o cartão AUTORIZADO, e não só o pendente: com o
    dinheiro já reservado no gateway, "Nada foi cobrado ainda" é meia-verdade — e
    meia-verdade sobre dinheiro é a metade errada.

    ⚠️⚠️ **E o silêncio para em ``fermata``.** Calar a fila inteira custava a
    vaga do cliente, e custava calado. ``fermata`` é uma FRASE — passiva,
    dispensável, e é ela que contradiz o pedido de pagamento. ``confirming`` não
    é frase: é a loja CHAMANDO, com prazo (``waitlist.confirmation_minutes``) e
    com o único botão que existe para aceitar. A tela do cliente só desenha o
    botão quando lê ``confirming``; zerar o estado apagava o chamado, o relógio
    seguia correndo e ``sweep_waitlist_windows`` entregava a vaga ao próximo da
    fila — por uma decisão de diagramação.

    E o buraco não era hipótese: com ``charge_at="confirmation"`` (o default) a
    cobrança nasce NA confirmação, então pagamento em aberto é exatamente o
    estado normal de quem está sendo chamado. O gate cobriria 100% dos casos que
    ele existe para não atrapalhar.

    ``confirmed`` e ``released`` também ficam: são desfecho, e desfecho de vaga
    não se esconde de quem esperou por ela.
    """
    from shopman.shop.services import waitlist

    state = waitlist.state_for(order)
    if payment_unsettled and state == waitlist.FERMATA:
        return dict(_WAITLIST_NONE)
    if state == waitlist.NONE:
        return dict(_WAITLIST_NONE)

    block = (order.data or {}).get(waitlist.WAITLIST_KEY) or {}
    batch_date = waitlist.planned_batch_date(order)
    planned_for = batch_date.isoformat() if batch_date else None
    return {
        "waitlist_state": state,
        "waitlist_deadline": block.get("deadline") if state == waitlist.CONFIRMING else None,
        "waitlist_planned_for": planned_for,
    }


def _cancellation_customer_text(order_data: dict) -> str:
    from shopman.shop.services import cancel_reasons

    if cancel_reasons.cancel_reason(order_data.get("cancellation_reason_key")) is None:
        return ""
    reason = cancel_reasons.cancel_reason(cancel_reasons.reason_key_of(order_data))
    if reason is None or reason.key == cancel_reasons.OTHER:
        return ""
    # Pela função, não pelo campo: o "Não retirado" completa a frase com o
    # destino do dinheiro (``order.data["no_show"]``). Sem a frase do recibo:
    # nesta página ele aparece inteiro (``retention_receipt``).
    return cancel_reasons.customer_text(order_data, receipt_hint=False)


def _note_says_card_hold_released(order_data: dict, money_outcome) -> bool:
    from shopman.shop.services import cancel_reasons

    return (
        money_outcome is not None
        and money_outcome.outcome == "card_hold_released"
        and cancel_reasons.reason_key_of(order_data) == "card_capture_failed"
    )


def _is_payment_timeout_cancelled(order) -> bool:
    if order.status != "cancelled":
        return False
    data = order.data or {}
    return data.get("cancellation_reason") == "payment_timeout" or bool(data.get("payment_timeout_at"))


__all__ = [
    "TrackingData",
    "TrackingFiscalNoteData",
    "TrackingFulfillmentData",
    "TrackingItemData",
    "TrackingPickupData",
    "TrackingProgressStepData",
    "TrackingPromiseData",
    "TrackingStatusData",
    "TrackingTimelineEventData",
    "build_tracking",
    "build_tracking_status",
    "display_status_key",
]


def convenience_pending(order_ref: str) -> tuple[str, ...]:
    from shopman.orderman.models import Directive

    from shopman.shop.directives import CHECKOUT_CONVENIENCE

    return tuple(
        Directive.objects.filter(topic=CHECKOUT_CONVENIENCE, payload__order_ref=order_ref)
        .exclude(status="done")
        .values_list("payload__effect", flat=True)
    )
