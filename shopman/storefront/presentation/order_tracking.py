"""Order tracking — storefront Presentation.

Consumes the data Projection (``shop.projections.order_tracking``) plus the copy
catalog (``shop.projections.copy``) and produces the display shape the tracking
templates and the storefront REST surface consume: resolved copy, money
formatted ``R$``, ETA phrase, status label + colour token, timeline labels,
progress labels, pickup hours. **No policy** is decided here — every decision
(status semantics, promise state, progress path) already arrived sealed in the
data projection.

This module owns the *appearance* DTOs (``OrderTrackingProjection`` &c). The
canonical copy lives in the orchestrator (``OMOTENASHI_DEFAULTS``); the strings
passed to ``catalog.title``/``catalog.message`` are last-resort fallbacks (per
the approved copy.py contract: fallback PT-BR lives in Presentation).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from urllib.parse import urlencode

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.utils.formatting import format_clock, format_local
from shopman.utils.monetary import format_money

from shopman.shop.projections.copy import CopyCatalog, build_copy
from shopman.shop.projections.opening_hours import entry_shifts, format_shifts
from shopman.shop.projections.order_tracking import (
    TrackingData,
    TrackingFulfillmentData,
    TrackingMoneyOutcomeData,
    TrackingPickupData,
    TrackingPromiseData,
    TrackingStatusData,
    build_tracking,
    build_tracking_status,
)
from shopman.shop.projections.types import (
    Action,
    OrderItemProjection,
    TimelineEventProjection,
)
from shopman.storefront.presentation.status import (
    customer_status_label,
    order_status_label,
    payment_method_label,
    status_color,
)
from shopman.storefront.presentation.types import (
    FulfillmentProjection,
    OrderProgressStepProjection,
)

logger = logging.getLogger(__name__)

# Surface display labels for timeline events that are not status changes.
EVENT_LABELS: dict[str, str | None] = {
    # "Criado" é o que o nosso banco fez; "recebido" é o que importa para quem
    # mandou o pedido. A linha do tempo é a loja narrando a jornada do cliente.
    "created": "Pedido recebido",
    "status_changed": None,
    "payment.captured": "Pagamento recebido",
    "payment.capture_failed": "Cobrança do cartão não concluída",
    "payment.repayment_requested": "Novo pagamento solicitado",
    "payment.method_changed": "Forma de pagamento trocada para Pix",
    "payment.refunded": "Pagamento estornado",
    "return_initiated": "Devolução solicitada",
    "refund_processed": "Reembolso processado",
    "customer_contact_requested": "Contato solicitado",
    "customer_cancellation_requested": "Cancelamento solicitado",
    "customer_contact_resolved": "Atendimento concluído",
    "fiscal_cancelled": "Nota fiscal cancelada",
    "fulfillment.dispatched": "Saiu para entrega",
    "fulfillment.delivered": "Pedido entregue",
}

FULFILLMENT_STATUS_LABELS: dict[str, str] = {
    "pending": "Aguardando",
    "in_progress": "Em separação",
    "dispatched": "Saiu para entrega",
    "delivered": "Entregue",
    "cancelled": "Cancelado",
}

# Semantic payment status descriptor → customer-facing label.
PAYMENT_STATUS_LABELS: dict[str, str] = {
    "payment_expired": "Pagamento expirado",
    "payment_confirmed": "Pagamento recebido",
    "card_authorized": "Pagamento autorizado",
    "card_capture_failed": "Cobrança não concluída",
    "payment_pending": "Aguardando pagamento",
}

# Progress step key → (copy key, fallback). Shared by the timeline AND the
# status-panel title, so each is a short status name — the panel message carries
# the detail. Warm "nós" voice; no trailing periods (these are headings).
# Marcos da jornada do PEDIDO — terceira pessoa, particípio, sem repetir
# "Pedido" a cada linha (a lista inteira já é sobre ele). O painel de status usa
# títulos próprios (TRACKING_PROMISE_*_TITLE): manchete e marco são trabalhos
# diferentes, e compartilhar a mesma chave era o que impedia as duas superfícies
# de ficarem coerentes cada uma no seu registro.
STEP_LABEL_COPY: dict[str, tuple[str, str]] = {
    "received": ("TRACKING_STEP_RECEIVED", "Recebido"),
    "availability": ("TRACKING_STEP_AVAILABILITY_CONFIRMED", "Aceito"),
    "payment": ("TRACKING_STEP_PAYMENT_CONFIRMED", "Pago"),
    "preparing": ("TRACKING_STEP_PREPARING", "Em preparo"),
    "ready_delivery": ("TRACKING_STEP_READY_DELIVERY", "Pronto"),
    "dispatched": ("TRACKING_STEP_DISPATCHED", "Saiu para entrega"),
    "delivered": ("TRACKING_STEP_DELIVERED", "Entregue"),
    "completed": ("TRACKING_STEP_COMPLETED", "Concluído"),
    "cancelled": ("TRACKING_STEP_CANCELLED", "Cancelado"),
    # O dinheiro que voltou: marco da loja (não vem dos passos do pedido).
    "refunded": ("TRACKING_STEP_REFUNDED", "Devolvido"),
}

DAY_NAMES_PT = {
    "monday": "Segunda",
    "tuesday": "Terça",
    "wednesday": "Quarta",
    "thursday": "Quinta",
    "friday": "Sexta",
    "saturday": "Sábado",
    "sunday": "Domingo",
}
DAY_ORDER = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


# ──────────────────────────────────────────────────────────────────────
# Presentation DTOs (appearance) — what templates / serializers consume
# ──────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class PickupInfoProjection:
    """Store address and hours shown when the fulfillment type is pickup."""

    heading: str
    address: str
    opening_hours: str
    directions_label: str
    directions_url: str | None
    # O horário combinado ("hoje · 19:30 às 20:00"), ou None quando não houve
    # horário escolhido. A aba Retirada responde "onde" E "quando".
    when_display: str | None


@dataclass(frozen=True)
class OrderTrackingCopyProjection:
    """Surface chrome copy for the tracking page."""

    page_kicker: str
    order_ref_label: str
    menu_label: str
    support_label: str
    progress_heading: str
    live_badge: str
    polling_badge: str
    finished_badge: str
    items_heading: str
    total_label: str
    delivery_fee_label: str
    promise_fallback_message: str
    retry_label: str
    not_found_title: str
    not_found_description: str
    rate_limit_title: str
    cancel_success_title: str
    cancel_success_message: str
    cancel_failed_message: str
    cancel_cta: str
    cancel_dialog_title: str
    cancel_dialog_message: str
    cancel_dialog_confirm: str
    cancel_dialog_back: str
    cancelled_reason_title: str
    mock_payment_success_title: str
    mock_payment_success_message: str
    mock_payment_failed_title: str
    mock_payment_failed_message: str
    rating_success_title: str
    rating_failed_message: str
    rating_comment_placeholder: str
    rating_comment_aria_label: str
    rating_submit_label: str
    rating_thanks: str
    rating_thanks_title: str
    rating_thanks_celebrate: str
    rating_contact_title: str
    rating_contact_message: str
    rating_contact_done: str
    cancellation_contact_title: str
    cancellation_contact_done_title: str
    cancellation_contact_message: str
    rating_google_title: str
    rating_google_share_title: str
    rating_google_message: str
    rating_google_cta: str
    rating_google_copied: str
    page_meta_description: str
    delivery_heading: str
    stale_cta: str
    # Copy estática do bloco de pagamento inline (Pix/cartão), que antes vivia na
    # tela de pagamento (PAYMENT-TRACKING-MERGE).
    pix_instruction: str
    pix_copy_label: str
    pix_copy_btn: str
    pix_copied: str
    pix_expires_label: str
    pix_pending_note: str
    pix_auto_update_note: str
    card_intro: str
    card_security_note: str
    # Fila de espera (WP-P2E): o chamado tem prazo, e a tela tem que dizer isso
    # mesmo quando a notificação não chegou — ela é a superfície que sempre existe.
    waitlist_waiting_title: str
    waitlist_waiting_message: str
    waitlist_confirm_cta: str
    waitlist_confirmed_title: str
    waitlist_released_title: str
    waitlist_released_message: str


@dataclass(frozen=True)
class OrderTrackingPromiseProjection:
    """Current operational promise as rendered for the customer."""

    state: str
    title: str
    message: str
    tone: str
    deadline_at: str | None
    deadline_kind: str | None
    timer_mode: str
    deadline_action: str
    requires_active_notification: bool
    notification_topic: str | None
    actions: tuple[Action, ...] = ()
    # Nota de rodapé: complemento OPCIONAL, sem rótulo, em tom secundário. Não é
    # slot — a maioria dos estados deixa vazio. Serve para tirar da frase
    # principal a consequência que o cliente não precisa ler primeiro ("se o
    # prazo acabar…"), sem escondê-la. Quem tem nota é quem declara CONSEQUENCE.
    footnote: str = ""
    # ── Bloco de pagamento (só nos degraus com o que pagar) ──────────
    # O acompanhamento renderiza Pix/cartão inline; a antiga tela de pagamento
    # deixou de existir. Vazio na esmagadora maioria dos estados.
    payment_method: str = ""
    # Rótulo humano do método, resolvido pelo registro omotenashi (editável no
    # Admin). Sem ele, o acompanhamento reimplementava o de-para no cliente e o
    # mesmo pedido ganhava dois nomes: o checkout obedecia o Admin, a tela de
    # acompanhamento não.
    payment_method_label: str = ""
    pix_qr_code: str | None = None
    pix_copy_paste: str | None = None
    pix_expires_at: str | None = None
    checkout_url: str | None = None
    fulfillment_wait_kind: str = ""
    fulfillment_wait_until: str | None = None


@dataclass(frozen=True)
class CancellationContactProjection:
    """O preparo começou: o cliente não cancela mais, fala com o responsável.

    ``requested``: já pediu; a tela troca o convite pelo "Combinado".
    """

    requested: bool


@dataclass(frozen=True)
class RatingFollowupProjection:
    comment: str
    google_review_url: str
    contact_offered: bool
    contact_requested: bool


@dataclass(frozen=True)
class FiscalNoteProjection:
    """A nota fiscal do pedido, pronta para o cliente abrir.

    ``access_key_display``: a chave em grupos de 4, como no papel — é o que se
    digita na consulta da SEFAZ se o link falhar. ``url``: vazio quando a nota
    foi cancelada (não se oferece nota que não vale).
    """

    title: str
    number_display: str
    access_key_display: str
    url: str
    link_label: str
    note: str


@dataclass(frozen=True)
class RetentionReceiptLineProjection:
    name: str
    qty_display: str
    value_display: str
    #: "40% de R$ 89,00": o cálculo que dá ``retained_display``.
    calculation_display: str
    retained_display: str


@dataclass(frozen=True)
class RetentionReceiptRowProjection:
    label: str
    value_display: str


@dataclass(frozen=True)
class RetentionReceiptProjection:
    """O recibo do valor que a loja reteve de uma encomenda não retirada (#3538).

    O mesmo conteúdo do papel do balcão, escrito para a tela: quem emite (razão
    social e CNPJ), o pedido, o que ficou com a loja, o dinheiro e o que o valor
    é (multa, sem nota fiscal).
    """

    title: str
    issuer_lines: tuple[str, ...]
    order_line: str
    commitment_display: str
    closed_display: str
    lines: tuple[RetentionReceiptLineProjection, ...]
    money_rows: tuple[RetentionReceiptRowProjection, ...]
    retained_label: str
    retained_display: str
    nature: str
    not_fiscal: str


@dataclass(frozen=True)
class TrackingDiscountLineProjection:
    """Uma linha de desconto da conta do pedido ("Cupom BEMVINDO", "- R$ 3,00")."""

    label: str
    amount_display: str


@dataclass(frozen=True)
class TrackingLoginInviteProjection:
    """O convite para entrar no lugar do que o link do aviso não faz (DEV-2026-093).

    A tela aberta só pelo link vê o pedido, paga, fala com a loja e confirma o
    recebimento. Cancelar, avaliar e pedir de novo pedem a entrada: no lugar desses
    botões, a frase diz o que falta e o botão leva a ``/entrar`` e volta ao pedido.

    ``step_up``: a pessoa já entrou e falta só o código; a tela o pede ali mesmo.
    """

    message: str
    cta_label: str
    href: str
    step_up: bool = False


@dataclass(frozen=True)
class TrackingGiftProjection:
    """O presente como o cliente informou: para quem e o bilhete."""

    recipient_name: str
    message: str


@dataclass(frozen=True)
class OrderTrackingProjection:
    """Canonical full tracking projection, rendered."""

    order_ref: str
    status: str
    status_label: str
    status_color: str
    # Encomenda (WP-D): quando o pedido tem data futura, ``when_display`` traz
    # o combinado como o cliente escolheu no checkout ("sábado, 19/07 · A
    # partir das 9h") para o cabeçalho/resumo da página.
    is_preorder: bool
    when_display: str | None
    copy: OrderTrackingCopyProjection
    promise: OrderTrackingPromiseProjection
    promise_deadline_label: str
    progress_steps: tuple[OrderProgressStepProjection, ...]
    timeline: tuple[TimelineEventProjection, ...]
    items: tuple[OrderItemProjection, ...]
    total_display: str
    delivery_fee_display: str | None
    delivery_distance_display: str | None
    is_delivery: bool
    delivery_fulfillments: tuple[FulfillmentProjection, ...]
    pickup_fulfillments: tuple[FulfillmentProjection, ...]
    pickup_info: PickupInfoProjection | None
    actions: tuple[Action, ...]
    is_active: bool
    server_now_iso: str
    payment_pending: bool
    payment_expired: bool
    payment_confirmed: bool
    payment_status_label: str | None
    payment_expires_at: str | None
    confirmation_countdown: bool
    confirmation_expires_at: str | None
    eta_display: str | None
    whatsapp_url: str
    support_url: str
    share_text: str
    is_debug: bool
    last_updated_iso: str
    last_updated_display: str
    stale_after_seconds: int
    waitlist_state: str
    waitlist_deadline: str | None
    waitlist_planned_for_display: str | None
    # Captura simulada (DEBUG/staging). Vem PRONTA da projection do orquestrador,
    # que é o único dono da pergunta: ambiente + método + estado do pedido. A API
    # já a sobrescreveu com a resposta só-de-ambiente, e o resultado era o botão
    # "Simular pagamento" na tela de um pedido de cartão no Stripe real.
    mock_payment_enabled: bool
    # Cancelamento: motivo + o destino do dinheiro numa frase só (nada cobrado,
    # reserva desfeita, devolvido com valor). A página não depende da notificação.
    convenience_pending: tuple[str, ...] = ()
    cancellation_note: str = ""
    cancellation_money_line: str = ""
    # Antes de o cliente confirmar o cancelamento: o que acontece com o dinheiro
    # ("A reserva no seu cartão será desfeita, e nada será cobrado.").
    cancel_dialog_money_line: str = ""
    cancellation_contact: CancellationContactProjection | None = None
    rating_followup: RatingFollowupProjection | None = None
    fiscal_note: FiscalNoteProjection | None = None
    retention_receipt: RetentionReceiptProjection | None = None
    # O Resumo conta o que a revisão do checkout contou (beta 06/11): a conta
    # inteira (subtotal de etiqueta, descontos, entrega, total) e o que o
    # cliente informou. ``schedule_display`` é o combinado (data e janela)
    # sempre que houve janela, e não só na encomenda como ``when_display``.
    subtotal_display: str = ""
    discount_lines: tuple[TrackingDiscountLineProjection, ...] = ()
    schedule_display: str | None = None
    gift: TrackingGiftProjection | None = None
    tax_id_display: str = ""
    customer_notes: str = ""
    delivery_address: str = ""
    # ``full`` ou ``capability`` (aberto só pelo link do aviso). Na capacidade, o
    # endereço já vem abreviado e o convite para entrar ocupa o lugar das ações que
    # pedem a entrada (DEV-2026-093).
    access_mode: str = "full"
    login_invite: TrackingLoginInviteProjection | None = None


@dataclass(frozen=True)
class OrderTrackingStatusProjection:
    """Polling projection for tracking status partials, rendered."""

    order_ref: str
    status: str
    status_label: str
    status_color: str
    progress_steps: tuple[OrderProgressStepProjection, ...]
    timeline: tuple[TimelineEventProjection, ...]
    is_terminal: bool


# ──────────────────────────────────────────────────────────────────────
# Entry points
# ──────────────────────────────────────────────────────────────────────


def build_order_tracking(order, *, access_mode: str = "full") -> OrderTrackingProjection:
    """Build the full tracking page projection for an Order.

    ``access_mode="capability"``: aberto só pelo link do aviso (DEV-2026-093).
    """
    from django.conf import settings

    return present_tracking(build_tracking(order, is_debug=settings.DEBUG, access_mode=access_mode))


def build_order_tracking_status(order) -> OrderTrackingStatusProjection:
    """Build the polling partial projection for an Order."""
    return present_tracking_status(build_tracking_status(order))


def present_tracking(data: TrackingData) -> OrderTrackingProjection:
    copy = build_copy("TRACKING")
    last_updated_display = copy.title("TRACKING_PROMISE_UPDATED_NOW", "Atualizado agora")
    when_display = _when_display(data.commitment_date, data.commitment_slot_label)
    schedule_display = _schedule_display(data, when_display)
    # Quem espera a fornada tem o cartão da fila logo abaixo da frase principal.
    # Com os dois na tela, cada um diz uma coisa: a frase diz ONDE a reserva está
    # e para quando é a fornada; o cartão diz o que acontece depois (o aviso para
    # confirmar) e que nada foi cobrado. Antes os dois diziam o aviso e a data
    # (coordenação, 19/11/2026, defeito "prolixo").
    queue_card = data.waitlist_state == "fermata"
    promise = _present_promise(
        data.promise,
        status=data.status,
        is_delivery=data.is_delivery,
        copy=copy,
        when_display=when_display,
        when_phrase=_when_phrase(data.commitment_date, data.commitment_slot_label),
        payment_confirmed=data.payment_confirmed,
        queue_card=queue_card,
    )
    return OrderTrackingProjection(
        convenience_pending=data.convenience_pending,
        order_ref=data.order_ref,
        status=data.status,
        status_label=customer_status_label(data.display_status_key, data.status, copy=copy),
        status_color=status_color(data.display_status_key, data.status),
        is_preorder=data.is_preorder,
        when_display=_as_label(when_display) if data.is_preorder else None,
        copy=_tracking_copy(copy),
        promise=promise,
        promise_deadline_label=_deadline_label(promise, copy),
        progress_steps=_present_progress_steps(data, copy=copy),
        timeline=_present_timeline(data),
        items=_present_items(data),
        total_display=f"R$ {format_money(data.total_q)}",
        delivery_fee_display=_delivery_fee_display(data.delivery_fee_q),
        delivery_distance_display=_delivery_distance_display(data.delivery_distance_km),
        is_delivery=data.is_delivery,
        delivery_fulfillments=_present_fulfillments(data.delivery_fulfillments, copy=copy),
        pickup_fulfillments=_present_fulfillments(data.pickup_fulfillments, copy=copy, is_pickup=True),
        pickup_info=_present_pickup(
            data.pickup,
            copy=copy,
            # Só a data não é horário combinado: sem janela, a aba não inventa um.
            when_display=_as_label(when_display) if data.commitment_slot_label else None,
        ),
        actions=data.actions,
        is_active=data.is_active,
        server_now_iso=data.server_now_iso,
        payment_pending=data.payment_pending,
        payment_expired=data.payment_expired,
        payment_confirmed=data.payment_confirmed,
        payment_status_label=_payment_status_label(data),
        cancellation_note=data.cancellation_note,
        cancellation_money_line=_money_outcome_line(data.money_outcome, copy),
        cancel_dialog_money_line=_cancel_dialog_money_line(data, copy),
        cancellation_contact=(
            CancellationContactProjection(requested=data.cancellation_contact.requested)
            if data.cancellation_contact
            else None
        ),
        rating_followup=(
            RatingFollowupProjection(
                comment=data.rating_followup.comment,
                google_review_url=data.rating_followup.google_review_url,
                contact_offered=data.rating_followup.contact_offered,
                contact_requested=data.rating_followup.contact_requested,
            )
            if data.rating_followup
            else None
        ),
        payment_expires_at=data.payment_expires_at,
        confirmation_countdown=data.confirmation_countdown,
        confirmation_expires_at=data.confirmation_expires_at,
        eta_display=_eta_display(data.eta_at),
        whatsapp_url=data.whatsapp_url,
        support_url=_support_url(data.support_url, data.order_ref, copy=copy),
        share_text=_share_summary(data, copy=copy),
        is_debug=data.is_debug,
        last_updated_iso=data.last_updated_iso,
        last_updated_display=last_updated_display,
        stale_after_seconds=data.stale_after_seconds,
        waitlist_state=data.waitlist_state,
        waitlist_deadline=data.waitlist_deadline,
        waitlist_planned_for_display=(
            # A frase principal já diz para quando é a fornada: o cartão não repete.
            None
            if queue_card and _queue_sentence_dates_the_batch(promise.message, copy)
            else _waitlist_planned_for_display(data.waitlist_planned_for)
        ),
        mock_payment_enabled=data.can_mock_confirm_payment,
        fiscal_note=_present_fiscal_note(data.fiscal_note),
        retention_receipt=_present_retention_receipt(data.retention_receipt),
        subtotal_display=f"R$ {format_money(_list_subtotal_q(data))}",
        discount_lines=tuple(
            TrackingDiscountLineProjection(
                label=f"Cupom {line.name}" if line.is_coupon else line.name,
                amount_display=f"R$ {format_money(line.amount_q)}",
            )
            for line in data.discount_lines
        ),
        schedule_display=_as_label(schedule_display),
        gift=(
            TrackingGiftProjection(recipient_name=data.gift_recipient_name, message=data.gift_message)
            if data.is_gift
            else None
        ),
        tax_id_display=_masked_tax_id(data.tax_id),
        customer_notes=data.customer_notes,
        delivery_address=data.delivery_address,
        access_mode=data.access_mode,
        login_invite=_login_invite(data, copy=copy),
    )


#: O gesto de cada ação retida, como a frase do convite o diz.
_LOGIN_INVITE_GESTURES = {
    "cancel_order": "cancelar o pedido",
    "rate_order": "avaliar",
    "reorder": "pedir de novo",
    "waitlist_confirm": "confirmar a vaga",
}


def _login_invite(data: TrackingData, *, copy: CopyCatalog) -> TrackingLoginInviteProjection | None:
    """O convite para entrar, só quando o link do aviso reteve alguma ação."""
    gestures = [_LOGIN_INVITE_GESTURES[ref] for ref in data.login_required_for if ref in _LOGIN_INVITE_GESTURES]
    if not gestures:
        return None
    joined = gestures[0] if len(gestures) == 1 else ", ".join(gestures[:-1]) + " ou " + gestures[-1]
    href = f"/entrar?{urlencode({'next': f'/pedido/{data.order_ref}'})}"
    if data.access_mode == "number":
        return TrackingLoginInviteProjection(
            message=f"Para {joined}, confirme com o código que enviamos ao seu número.",
            cta_label="Receber o código",
            href=href,
            step_up=True,
        )
    template = copy.message("TRACKING_LOGIN_INVITE", "Para {gestures}, entre com seu telefone.")
    try:
        message = template.format(gestures=joined)
    except (KeyError, IndexError, ValueError):
        message = f"Para {joined}, entre com seu telefone."
    return TrackingLoginInviteProjection(
        message=message,
        cta_label=copy.title("TRACKING_LOGIN_INVITE", "Entrar com meu telefone"),
        href=href,
    )


def _list_subtotal_q(data: TrackingData) -> int:
    """A soma das linhas da conta (com a promoção já abatida): o que vem antes
    do cupom, dos pontos e da entrega."""
    return sum(item.bill_line_total_q or item.line_total_q for item in data.items)


def _schedule_display(data: TrackingData, when_display: str | None) -> str | None:
    """O combinado do checkout, data e janela, para o Resumo e o resumo enviado.

    A encomenda já tinha o ``when_display``; o pedido do dia com janela escolhida
    ("19:30 às 20:00") não aparecia em lugar nenhum do Resumo.
    """
    if data.commitment_slot_label:
        return when_display or data.commitment_slot_label
    return when_display if data.is_preorder else None


def _masked_tax_id(tax_id: str) -> str:
    """CPF com os extremos escondidos (``***.456.789-**``), como os documentos públicos.

    A tela do pedido vai para captura e para a mão de quem está do lado; o
    cliente reconhece o número pelo meio. CNPJ não é dado pessoal: sai inteiro.
    """
    digits = "".join(ch for ch in tax_id if ch.isdigit())
    if len(digits) == 11:
        return f"***.{digits[3:6]}.{digits[6:9]}-**"
    if len(digits) == 14:
        return f"{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:]}"
    return ""


def _as_label(value: str | None) -> str | None:
    """O valor que aparece SOZINHO na tela (rótulo do Resumo, do horário da retirada)
    começa com maiúscula: "Amanhã · A partir das 9h". Dentro de frase ("para
    amanhã"), o mesmo dado segue minúsculo, e não passa por aqui."""
    return f"{value[:1].upper()}{value[1:]}" if value else value


def _share_when(data: TrackingData) -> str | None:
    """Quando, no texto que vai ser lido DEPOIS e por OUTRA pessoa.

    "Retirada: amanhã" está certo só no dia em que foi escrito: quem recebe o
    resumo no WhatsApp e o abre no dia seguinte lê o dia errado. Aqui a data vai
    sempre por extenso ("quinta-feira, 19/11"), com a janela combinada ou a hora
    prevista.
    """
    try:
        from datetime import date

        from django.utils import formats

        if data.commitment_date and (data.commitment_slot_label or data.is_preorder):
            day = date.fromisoformat(data.commitment_date)
            # O dia da semana em minúscula, como no resto da loja ("sexta-feira, 20/11").
            day_part = f"{formats.date_format(day, 'l').lower()}, {formats.date_format(day, 'd/m')}"
            return f"{day_part} · {data.commitment_slot_label}" if data.commitment_slot_label else day_part
        eta = parse_datetime(data.eta_at) if data.eta_at else None
        if eta is None:
            return None
        local = timezone.localtime(eta)
        return f"{formats.date_format(local, 'l').lower()}, {local:%d/%m}, às {format_clock(local)}"
    except Exception:
        # O resumo para compartilhar sai sem o quando.
        logger.warning("order_tracking.share_when_failed", exc_info=True)
        return None


def _share_summary(data: TrackingData, *, copy: CopyCatalog) -> str:
    """O texto do "Enviar resumo": o pedido contado, sem link.

    O link do pedido é privado (só abre para quem fez o pedido), e quem o recebia
    pelo WhatsApp caía em "Não encontramos este pedido" (beta 06/11). O resumo
    diz o que interessa a quem vai buscar ou receber: itens, quando e onde.
    """
    lines = [f"Pedido {data.order_ref} na {data.shop_name}"]
    lines.extend(f"{item.qty}× {item.name}" for item in data.items)
    heading = (
        copy.title("TRACKING_DELIVERY_HEADING", "Entrega")
        if data.is_delivery
        else copy.title("TRACKING_PICKUP_HEADING", "Retirada")
    )
    when = _share_when(data)
    lines.append(f"{heading}: {when}" if when else heading)
    where = data.delivery_address if data.is_delivery else (data.pickup.address if data.pickup else "")
    if where:
        lines.append(f"Endereço: {where}")
    return "\n".join(lines)


def _present_retention_receipt(receipt) -> RetentionReceiptProjection | None:
    if receipt is None:
        return None

    def money(value_q: int) -> str:
        return f"R$ {format_money(int(value_q or 0))}"

    issuer = tuple(
        line
        for line in (receipt.legal_name or receipt.store_name, f"CNPJ {receipt.tax_id}" if receipt.tax_id else "")
        if line
    )
    if receipt.mixed:
        rows = [RetentionReceiptRowProjection("Valor do pedido", money(receipt.paid_q))]
        if receipt.from_account_q:
            rows.append(RetentionReceiptRowProjection("Saiu da sua conta na loja", money(receipt.from_account_q)))
        rows.append(RetentionReceiptRowProjection("Devolvido a você", money(receipt.refund_q)))
        if receipt.debt_left_q:
            rows.append(RetentionReceiptRowProjection("Continua na sua conta na loja", money(receipt.debt_left_q)))
    else:
        rows = [
            RetentionReceiptRowProjection("Pago", money(receipt.paid_q)),
            RetentionReceiptRowProjection("Devolvido a você", money(receipt.refund_q)),
        ]
    return RetentionReceiptProjection(
        title=receipt.title,
        issuer_lines=issuer,
        order_line=f"Pedido {receipt.order_ref}",
        commitment_display=(
            f"Dia combinado: {receipt.commitment_day:%d/%m/%Y}" if receipt.commitment_day else ""
        ),
        closed_display=(
            f"Encerrado em {format_local(receipt.closed_at)}" if receipt.closed_at else ""
        ),
        lines=tuple(
            RetentionReceiptLineProjection(
                name=line.name,
                qty_display=f"Quantidade: {line.qty}",
                value_display=money(line.value_q),
                calculation_display=f"{line.percent}% de {money(line.value_q)}",
                retained_display=money(line.retained_q),
            )
            for line in receipt.lines
        ),
        money_rows=tuple(rows),
        retained_label="Ficou com a loja",
        retained_display=money(receipt.retained_q),
        nature=receipt.nature,
        not_fiscal="Não é documento fiscal.",
    )


def _present_fiscal_note(note) -> FiscalNoteProjection | None:
    if note is None:
        return None
    digits = note.access_key
    access_key_display = " ".join(digits[i : i + 4] for i in range(0, len(digits), 4))
    if note.cancelled:
        return FiscalNoteProjection(
            title="Nota fiscal",
            number_display=f"NFC-e nº {note.number}" if note.number else "NFC-e",
            access_key_display=access_key_display,
            url="",
            link_label="",
            note="Esta nota foi cancelada e não vale mais.",
        )
    return FiscalNoteProjection(
        title="Nota fiscal",
        number_display=f"NFC-e nº {note.number}" if note.number else "NFC-e",
        access_key_display=access_key_display,
        url=note.url,
        link_label="Abrir a nota fiscal",
        note="Nota de teste, sem valor fiscal." if note.is_test else "",
    )


def _waitlist_planned_for_display(planned_iso: str | None) -> str | None:
    """"hoje" / "amanhã" / dia da semana — o mesmo vocabulário da sacola."""
    from shopman.storefront.presentation.cart import _planned_for_display

    return _planned_for_display(planned_iso)


def present_tracking_status(data: TrackingStatusData) -> OrderTrackingStatusProjection:
    copy = build_copy("TRACKING")
    return OrderTrackingStatusProjection(
        order_ref=data.order_ref,
        status=data.status,
        status_label=customer_status_label(data.display_status_key, data.status, copy=copy),
        status_color=status_color(data.display_status_key, data.status),
        progress_steps=_present_progress_steps_from(data.progress_steps, is_pickup=False, copy=copy),
        timeline=_present_timeline(data),
        is_terminal=data.is_terminal,
    )


# ──────────────────────────────────────────────────────────────────────
# Status, payment, money, ETA
# ──────────────────────────────────────────────────────────────────────


def _money_outcome_line(money: TrackingMoneyOutcomeData | None, copy: CopyCatalog) -> str:
    """O que aconteceu com o dinheiro do pedido cancelado, numa frase com o valor.

    Substitui o "Reembolso: Reembolso concluído", que repetia a palavra e não
    dizia quanto, por onde nem quando (beta 06/11, F5 e PIXEXP-02). Chaves
    literais: o scanner do usage_map lê a chamada, não a variável.
    """
    if money is None:
        return ""
    amount = f"R$ {format_money(money.amount_q)}"
    pix = money.method == "pix"
    if money.outcome == "refunded":
        if money.late_pix:
            line = copy.message(
                "TRACKING_MONEY_LATE_PIX_REFUNDED",
                "Seu Pix de {amount} chegou depois do prazo, e devolvemos o valor para a mesma conta.",
            )
        elif pix:
            line = copy.message(
                "TRACKING_MONEY_REFUNDED_PIX",
                "Devolvemos os {amount} do seu Pix para a mesma conta.",
            )
        else:
            line = copy.message(
                "TRACKING_MONEY_REFUNDED_CARD",
                "Estornamos os {amount} no seu cartão. O valor volta na fatura no prazo do seu banco.",
            )
        return line.replace("{amount}", amount)
    if money.outcome == "refund_requested":
        if money.late_pix:
            line = copy.message(
                "TRACKING_MONEY_LATE_PIX_REFUNDING",
                "Seu Pix de {amount} chegou depois do prazo. Estamos devolvendo o valor para a mesma conta.",
            )
        elif pix:
            line = copy.message(
                "TRACKING_MONEY_REFUNDING_PIX",
                "Estamos devolvendo os {amount} do seu Pix para a mesma conta.",
            )
        else:
            line = copy.message(
                "TRACKING_MONEY_REFUNDING_CARD",
                "Estamos estornando os {amount} no seu cartão. O valor volta na fatura no prazo do seu banco.",
            )
        return line.replace("{amount}", amount)
    if money.outcome == "card_hold_released":
        return copy.message(
            "TRACKING_MONEY_CARD_HOLD_RELEASED",
            "A reserva no seu cartão foi desfeita, e nada foi cobrado.",
        )
    if money.outcome == "nothing_charged":
        return copy.message("TRACKING_MONEY_NOTHING_CHARGED", "Nada foi cobrado.")
    return ""


def _cancel_dialog_money_line(data: TrackingData, copy: CopyCatalog) -> str:
    """Antes de cancelar: o que vai acontecer com o dinheiro.

    O cliente cancela sozinho antes do preparo, pago ou não
    (``policies/customer_cancellation``): o que entrou volta inteiro pelo mesmo
    meio, a reserva do cartão é desfeita, ou nada foi cobrado.
    """
    if data.paid_amount_q > 0:
        amount = f"R$ {format_money(data.paid_amount_q)}"
        if data.paid_method == "pix":
            line = copy.message(
                "TRACKING_CANCEL_MONEY_REFUND_PIX",
                "O preparo ainda não começou. Cancelamos agora e devolvemos os {amount} do seu Pix para a mesma conta.",
            )
        else:
            line = copy.message(
                "TRACKING_CANCEL_MONEY_REFUND_CARD",
                "O preparo ainda não começou. Cancelamos agora e estornamos os {amount} no seu cartão.",
            )
        return line.replace("{amount}", amount)
    if data.payment_status_key in {"card_authorized", "card_capture_failed"}:
        return copy.message(
            "TRACKING_CANCEL_MONEY_CARD_HOLD",
            "A reserva no seu cartão será desfeita, e nada será cobrado.",
        )
    if data.payment_pending:
        return copy.message("TRACKING_CANCEL_MONEY_NOTHING_CHARGED", "Nada foi cobrado até agora.")
    return ""

def _money_event_at(data: TrackingData, event_type: str) -> str | None:
    """A hora do último evento de dinheiro desse tipo no pedido (ISO), ou ``None``."""
    found = [event.at for event in data.timeline if event.event_type == event_type and event.at]
    return found[-1] if found else None


def _paid_when(paid_at_iso: str) -> str:
    """"às 13h34" hoje; "em 18/11 às 13h34" em outro dia. '' se não der para ler."""
    paid_at = parse_datetime(paid_at_iso)
    if paid_at is None:
        return ""
    try:
        local = timezone.localtime(paid_at)
        clock = format_clock(local)
        article = "à" if local.hour == 1 else "às"
        if local.date() == timezone.localdate():
            return f"{article} {clock}"
        return f"em {local:%d/%m} {article} {clock}"
    except Exception:
        # O acompanhamento sai sem a hora do pagamento.
        logger.warning("order_tracking.paid_when_failed", exc_info=True)
        return ""


def _payment_status_label(data: TrackingData) -> str | None:
    """O pagamento no Resumo. Pago online diz o meio, o valor e a hora.

    "Pagamento recebido" sozinho não dizia quanto, por onde nem quando (plano
    EXCELENCIA-STOREFRONT, P1-10): "Pix de R$ 5,10, pago às 13h34". A hora é a
    do evento de captura do pedido; sem ele (pago no balcão, por exemplo) fica o
    rótulo de antes, porque o meio não é conhecido com certeza. O valor só entra
    quando a projeção o traz.
    """
    if not data.payment_status_key:
        return None
    base = PAYMENT_STATUS_LABELS.get(data.payment_status_key)
    if data.payment_status_key != "payment_confirmed":
        return base
    paid_at = _money_event_at(data, "payment.captured")
    when = _paid_when(paid_at) if paid_at else ""
    if not when or data.paid_method not in {"pix", "card"}:
        return base
    method = payment_method_label(data.paid_method)
    amount = f" de R$ {format_money(data.paid_amount_q)}" if data.paid_amount_q else ""
    return f"{method}{amount}, pago {when}"


def _delivery_distance_display(delivery_distance_km: float | None) -> str | None:
    km = delivery_distance_km
    if km is None:
        return None
    if km == int(km):
        return f"{int(km)} km"
    return f"{km:.1f}".replace(".", ",") + " km"


def _delivery_fee_display(delivery_fee_q: int | None) -> str | None:
    if delivery_fee_q is None:
        return None
    return "Grátis" if delivery_fee_q == 0 else f"R$ {format_money(delivery_fee_q)}"


def _eta_display(eta_at: str | None) -> str | None:
    if not eta_at:
        return None
    dt = parse_datetime(eta_at)
    if dt is None:
        return None
    try:
        local = timezone.localtime(dt)
        clock = format_clock(local)
        return clock if local.date() == timezone.localdate() else f"{clock} de {local:%d/%m}"
    except Exception:
        # O acompanhamento sai sem a previsão.
        logger.warning("order_tracking.eta_display_failed", exc_info=True)
        return None


def _when_display(commitment_date_iso: str | None, slot_label: str | None) -> str | None:
    """"sábado, 19/07 · A partir das 9h" — a data e o slot como o cliente
    escolheu no checkout (mesma composição do ``whenSummary`` da loja). O
    rótulo já vem resolvido pela projection (as duas grades: canônico e meia
    hora do PDV); aqui só se compõe."""
    date_part = _commitment_date_display(commitment_date_iso)
    if not date_part:
        return None
    if slot_label:
        return f"{date_part} · {slot_label}"
    return date_part


def _when_phrase(commitment_date_iso: str | None, slot_label: str | None) -> str | None:
    """"hoje, 15:00 às 15:30" / "hoje, a partir das 15h": o combinado dentro de frase.

    Mesmas peças do ``_when_display`` (que é rótulo, com o "·"), na forma que
    cabe depois de "Entrega combinada para". Sem janela, ``None``: só a data não
    é um horário combinado.
    """
    date_part = _commitment_date_display(commitment_date_iso)
    if not (date_part and slot_label):
        return None
    return f"{date_part}, {slot_label[:1].lower()}{slot_label[1:]}"


def _commitment_date_display(commitment_date_iso: str | None) -> str | None:
    if not commitment_date_iso:
        return None
    try:
        from datetime import date, timedelta

        from django.utils import formats

        commitment = date.fromisoformat(commitment_date_iso)
        today = timezone.localdate()
        if commitment == today:
            return "hoje"
        if commitment == today + timedelta(days=1):
            return "amanhã"
        return f"{formats.date_format(commitment, 'l')}, {formats.date_format(commitment, 'd/m')}"
    except Exception:
        # O acompanhamento sai sem o dia combinado.
        logger.warning("order_tracking.commitment_date_display_failed", exc_info=True)
        return None


def _fmt_timestamp(iso: str | None) -> str:
    if not iso:
        return ""
    dt = parse_datetime(iso)
    if dt is None:
        return str(iso)
    try:
        return format_local(dt, "%d/%m às {clock}")
    except Exception:
        # A hora sai crua no acompanhamento.
        logger.warning("order_tracking.timestamp_format_failed iso=%r", iso, exc_info=True)
        return str(iso)


def _clean_label(value: str) -> str:
    return str(value or "").strip().rstrip(":").strip()


def _deadline_label(promise: OrderTrackingPromiseProjection, copy: CopyCatalog) -> str:
    """Rótulo do countdown por tipo de prazo — um relógio único "Prazo" era ambíguo
    (loja confirmando vs. cliente pagando são momentos diferentes)."""
    if promise.deadline_kind == "payment":
        return _clean_label(copy.message("TRACKING_PAYMENT_TIME_LEFT", "Prazo para pagar:"))
    if promise.deadline_kind == "availability":
        # A mensagem acima já diz que estamos conferindo; aqui basta dizer o que
        # o relógio mede.
        return _clean_label(copy.message("TRACKING_AUTO_CONFIRM_LABEL", "Resposta em:"))
    return _clean_label(copy.title("TRACKING_PROMISE_LABEL_DEADLINE", "Prazo:"))


def _support_url(base: str, order_ref: str, *, copy: CopyCatalog) -> str:
    if not base:
        return base
    support_message = copy.message(
        "TRACKING_SUPPORT_WHATSAPP_MESSAGE",
        "Oi! Preciso de ajuda com o pedido {order_ref}.",
    ).format(order_ref=order_ref)
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}{urlencode({'text': support_message})}"


# ──────────────────────────────────────────────────────────────────────
# Promise
# ──────────────────────────────────────────────────────────────────────


# Aviso ativo por estado ("também avisamos você por um canal ativo"). Reduz a
# ansiedade de ficar olhando a tela. Só entram estados que o data projection
_TERMINAL_STATES = {"delivered", "completed", "cancelled", "returned", "payment_expired"}


# ── Obrigações da promessa: conceito, não slot ────────────────────────
#
# A projeção de dados já declara a semântica de cada estado (``actions``,
# ``deadline_action``, ``requires_active_notification``). O que o cliente
# precisa saber NÃO vira campo de texto separado com rótulo ("Próximo passo:",
# "Se expirar:"): vira UMA frase natural que já diz tudo. Rótulo em cima de
# frase curta é o que deixava o acompanhamento com cara de formulário.
#
# ``_PROMISE_COVERS`` é a declaração de que a copy daquele estado cobre cada
# obrigação. O teste de cobertura compara com as obrigações derivadas do dado —
# então a copy pode ser reescrita à vontade sem quebrar teste, mas um estado
# novo que ganhe prazo e esqueça de dizer a consequência quebra na hora.
#
# É declaração, não prova: serve para obrigar quem escreve a encarar a
# obrigação e para aparecer no diff da revisão.
NEXT_STEP = "next_step"        # o pedido espera uma ação do cliente
CONSEQUENCE = "consequence"    # algo acontece sozinho quando o prazo estoura
NOTIFICATION = "notification"  # o sistema avisa, e a copy promete isso

_PROMISE_COVERS: dict[str, frozenset[str]] = {
    "received": frozenset(),
    # Bola da loja: conferindo (com relógio de auto-confirmação ou aguardando o
    # código Pix nascer) e loja fechada.
    "store_checking": frozenset({CONSEQUENCE, NOTIFICATION}),
    "store_closed": frozenset(),
    "preorder_scheduled": frozenset(),
    # Bola do cliente: o código/link existe e ele precisa pagar.
    "payment_pix_ready": frozenset({NEXT_STEP, CONSEQUENCE, NOTIFICATION}),
    # O link do balcão tem prazo com consequência (a reserva é liberada); o
    # cartão da loja online não tem prazo e a nota fica vazia para ele.
    "payment_card_ready": frozenset({NEXT_STEP, CONSEQUENCE, NOTIFICATION}),
    # O último cartão foi recusado: a frase diz que não passou e convida a
    # tentar outro; prazo e aviso seguem os do convite de pagar.
    "payment_card_declined": frozenset({NEXT_STEP, CONSEQUENCE, NOTIFICATION}),
    # A cobrança não nasceu: o relógio mostra até quando tentar, e a nota diz o que
    # acontece se o prazo passar.
    "payment_retry": frozenset({NEXT_STEP, CONSEQUENCE, NOTIFICATION}),
    # Bola do cliente: a loja chamou a fila. A frase diz o gesto (confirmar), o
    # prazo e a consequência (a vaga vai para a próxima pessoa). O aviso que o
    # estado promete é o próprio chamado (``waitlist_available``) que a trouxe
    # até aqui, e o da vaga liberada se o prazo passar.
    "waitlist_confirming": frozenset({NEXT_STEP, CONSEQUENCE, NOTIFICATION}),
    "payment_preparing": frozenset({NOTIFICATION}),
    # Bola do gateway: cartão autorizado, capturando.
    "payment_authorized": frozenset(),
    # A cobrança do cartão autorizado foi recusada no aceite: a loja tem o
    # alerta, o cliente não tem gesto a fazer, e a frase diz só o fato.
    "payment_capture_failed": frozenset(),
    "payment_confirmed": frozenset(),
    "payment_expired": frozenset({CONSEQUENCE}),
    "preparing": frozenset({NOTIFICATION}),
    "ready_pickup": frozenset({NEXT_STEP}),
    "ready_delivery": frozenset(),
    # O aviso que este estado promete é o próprio "saiu para entrega" que trouxe
    # o cliente até aqui. Não prometemos aviso de chegada: sem rastreio de
    # courier o sistema não detecta a entrega — quem fecha o loop é o botão.
    "dispatched": frozenset({NEXT_STEP, NOTIFICATION}),
    "delivered": frozenset(),
    "completed": frozenset(),
    "cancelled": frozenset(),
    "returned": frozenset(),
}


def promise_obligations(data: TrackingPromiseData) -> frozenset[str]:
    """Obrigações que o estado declara no dado — a copy tem que dar conta delas."""
    needs: set[str] = set()
    if data.actions:
        needs.add(NEXT_STEP)
    if data.deadline_action not in {"", "none"}:
        needs.add(CONSEQUENCE)
    if data.requires_active_notification and data.state not in _TERMINAL_STATES:
        needs.add(NOTIFICATION)
    return frozenset(needs)


def _present_promise(
    data: TrackingPromiseData,
    *,
    status: str,
    is_delivery: bool,
    copy: CopyCatalog,
    when_display: str | None = None,
    when_phrase: str | None = None,
    payment_confirmed: bool = False,
    queue_card: bool = False,
) -> OrderTrackingPromiseProjection:
    title, message = _promise_copy(
        data,
        status=status,
        is_delivery=is_delivery,
        copy=copy,
        when_display=when_display,
        when_phrase=when_phrase,
        payment_confirmed=payment_confirmed,
        queue_card=queue_card,
    )
    footnote = _promise_footnote(data, copy=copy, message=message)
    return OrderTrackingPromiseProjection(
        state=data.state,
        title=title,
        message=message,
        tone=data.tone,
        deadline_at=data.deadline_at,
        deadline_kind=data.deadline_kind,
        timer_mode=data.timer_mode,
        deadline_action=data.deadline_action,
        requires_active_notification=data.requires_active_notification,
        notification_topic=data.notification_topic,
        actions=data.actions,
        footnote=footnote,
        payment_method=data.payment_method,
        payment_method_label=(
            payment_method_label(data.payment_method) if data.payment_method else ""
        ),
        pix_qr_code=data.pix_qr_code,
        pix_copy_paste=data.pix_copy_paste,
        pix_expires_at=data.pix_expires_at,
        checkout_url=data.checkout_url,
        fulfillment_wait_kind=data.fulfillment_wait_kind,
        fulfillment_wait_until=data.fulfillment_wait_until,
    )


_PROMISE_FOOTNOTE: dict[str, tuple[str, str]] = {
    "payment_pix_ready": (
        "TRACKING_PROMISE_PAYMENT_FOOTNOTE",
        "Se o prazo acabar, o pedido cancela automaticamente e avisamos você.",
    ),
    "payment_retry": (
        "TRACKING_PROMISE_PAYMENT_FOOTNOTE",
        "Se o prazo acabar, o pedido cancela automaticamente e avisamos você.",
    ),
    "payment_card_ready": (
        "TRACKING_PROMISE_LINK_FOOTNOTE",
        "Se o prazo passar, liberamos a reserva e avisamos você.",
    ),
    "payment_card_declined": (
        "TRACKING_PROMISE_LINK_FOOTNOTE",
        "Se o prazo passar, liberamos a reserva e avisamos você.",
    ),
    "payment_expired": (
        "TRACKING_PROMISE_EXPIRED_FOOTNOTE",
        "Você pode pedir de novo quando quiser.",
    ),
}


def _promise_footnote(data: TrackingPromiseData, *, copy: CopyCatalog, message: str = "") -> str:
    """Complemento opcional do estado — vazio na maioria deles, de propósito."""
    spec = _PROMISE_FOOTNOTE.get(data.state)
    if not spec:
        return ""
    if data.state in {"payment_card_ready", "payment_card_declined"}:
        # A consequência nunca aponta para um prazo que a tela não mostra (beta
        # 06/11): "Se o prazo passar" só ao lado de uma frase que diz o prazo;
        # quando a frase não diz (cartão recusado, encomenda), a nota diz qual.
        deadline = data.payment_deadline_phrase
        if data.deadline_action in {"", "none"} or not deadline:
            return ""
        if deadline not in message:
            return copy.message(
                "TRACKING_PROMISE_CARD_DEADLINE_FOOTNOTE",
                "Se o pagamento não for feito até {deadline}, liberamos a reserva e avisamos você.",
            ).replace("{deadline}", deadline)
    if data.state == "payment_retry" and not data.deadline_at:
        return ""  # sem relógio na tela, a nota apontaria para um prazo que ninguém vê
    key, fallback = spec
    return copy.message(key, fallback)


def _promise_copy(
    data: TrackingPromiseData,
    *,
    status: str,
    is_delivery: bool,
    copy: CopyCatalog,
    when_display: str | None = None,
    when_phrase: str | None = None,
    payment_confirmed: bool = False,
    queue_card: bool = False,
) -> tuple[str, str]:
    """Título e mensagem do estado — UMA frase que já cobre as obrigações.

    Nada de campo separado para "próximo passo" e "como resolver": o que o
    cliente precisa saber entra na própria mensagem, na ordem em que ele pensa
    (o que está acontecendo → o que fazer → o que acontece se não fizer).
    ``_PROMISE_COVERS`` declara o que cada estado cobre; o teste de cobertura
    confere contra as obrigações do dado.
    """
    state = data.state
    # O combinado DENTRO de frase vai na forma de frase ("amanhã, a partir das 15h"),
    # nunca na de rótulo ("amanhã · A partir das 15h"): o ponto do meio e a maiúscula
    # são do valor que aparece sozinho na tela, e no meio de "A loja confirma sua
    # encomenda para … e avisa por aqui." quebravam a leitura (#2752). Sem janela
    # combinada não há forma de frase, e a data sozinha já serve às duas.
    when_in_sentence = when_phrase or when_display
    wait_display = when_in_sentence or _commitment_date_display(data.fulfillment_wait_until)
    # Até quando a loja responde ("até 8h40"), vazio quando o servidor não
    # publicou prazo: a frase segue sem esse trecho, nunca com buraco.
    until = _acceptance_until(data.acceptance_deadline_at)

    if state == "preorder_scheduled":
        title = copy.title("TRACKING_PROMISE_PREORDER_TITLE", "Encomenda confirmada")
        if when_in_sentence:
            message = copy.message(
                "TRACKING_PROMISE_PREORDER_MESSAGE",
                "Pedido garantido para {when}. Preparamos tudo fresco no dia.",
            ).replace("{when}", when_in_sentence)
        else:
            message = copy.message(
                "TRACKING_PROMISE_PREORDER_MESSAGE_NO_DATE",
                "Pedido garantido. Preparamos tudo fresco no dia combinado.",
            )
        return title, message

    if state == "payment_expired":
        # O que aconteceu com o dinheiro ("nada foi cobrado", ou o Pix que chegou
        # tarde e voltou) é a frase do bloco de cancelamento, logo abaixo, antes
        # do convite para pedir de novo.
        return _pair(copy, "TRACKING_PAYMENT_EXPIRED",
                     "Pagamento expirado",
                     "O prazo para pagar acabou e cancelamos o pedido.")

    if state == "payment_card_ready" and data.repayment and data.payment_deadline_phrase:
        # A cobrança do cartão não passou depois do aceite (decisão do dono,
        # 07/11): o pedido espera, e o cliente paga de novo para seguirmos.
        if data.repayment_pix_allowed:
            message = copy.message(
                "TRACKING_PROMISE_CARD_REPAYMENT_PIX_MESSAGE",
                "Nada foi cobrado. Pague com Pix ou com outro cartão até {deadline} para seguirmos com o seu pedido.",
            )
        else:
            message = copy.message(
                "TRACKING_PROMISE_CARD_REPAYMENT_MESSAGE",
                "Nada foi cobrado. Pague com outro cartão até {deadline} para seguirmos com o seu pedido.",
            )
        return (
            copy.title("TRACKING_PROMISE_CARD_REPAYMENT_TITLE", "A cobrança no cartão falhou"),
            message.replace("{deadline}", data.payment_deadline_phrase),
        )

    if state == "payment_card_declined":
        if any(action.ref == "pay_with_pix" for action in data.actions):
            return _pair(copy, "TRACKING_PROMISE_CARD_DECLINED_PIX",
                         "O cartão não foi aprovado",
                         "Nada foi cobrado. Tente outro cartão no ambiente seguro ou pague com Pix.")
        return _pair(copy, "TRACKING_PROMISE_CARD_DECLINED",
                     "O cartão não foi aprovado",
                     "Nada foi cobrado. Tente de novo com outro cartão no ambiente seguro.")

    if state == "payment_pix_ready":
        # Um estado, uma frase: o cliente copia o código e paga. Pix existe em
        # dois contratos: em post_commit a loja já aceitou antes do QR; em
        # at_commit o pedido ainda pode estar new. A copy não inventa resposta
        # de loja nem repete confirmação operacional que já aconteceu.
        if _is_preorder_wait(data):
            message = _payment_wait_message(
                data,
                copy=copy,
                wait_display=wait_display,
                method="pix",
            )
            return copy.title("TRACKING_PAYMENT_REQUESTED", "Falta só o pagamento"), message
        message = (
            copy.message(
                "TRACKING_PAYMENT_PIX_READY_MESSAGE_NEW",
                "Pague com o Pix abaixo. A confirmação do Pix é automática; acompanhe os próximos passos por aqui.",
            )
            if status == "new"
            else copy.message(
                "TRACKING_PAYMENT_PIX_READY_MESSAGE_ACCEPTED",
                "Pedido aceito. Pague com o Pix abaixo. A confirmação do Pix é automática; acompanhe os próximos passos por aqui.",
            )
        )
        return copy.title("TRACKING_PAYMENT_REQUESTED", "Falta só o pagamento"), message

    if state == "payment_card_ready":
        if data.payment_method == "link":
            # O link é o pedido REMOTO anotado no balcão: a casa anotou, o
            # cliente paga do celular, e a encomenda só é liberada contra o
            # pagamento. A frase diz até quando — o mesmo prazo do aviso e da
            # tela do PDV — e a nota de rodapé diz a consequência.
            title = copy.title("TRACKING_PROMISE_LINK_TITLE", "Pague pelo link")
            deadline = data.payment_deadline_phrase
            if deadline:
                message = copy.message(
                    "TRACKING_PROMISE_LINK_MESSAGE_DEADLINE",
                    "Anotamos seu pedido. Pague até {deadline} para garantir.",
                ).replace("{deadline}", deadline)
            else:
                message = copy.message(
                    "TRACKING_PROMISE_LINK_MESSAGE",
                    "Anotamos seu pedido. Finalize o pagamento no ambiente seguro para garantir.",
                )
            return title, message
        if _is_preorder_wait(data):
            message = _payment_wait_message(
                data,
                copy=copy,
                wait_display=wait_display,
                method="card",
            )
            return copy.title("TRACKING_PROMISE_CARD_TITLE", "Pague com cartão"), message
        deadline = data.payment_deadline_phrase
        if deadline:
            # O cartão da loja online tem prazo (o mesmo do `payment.timeout`):
            # a nota de rodapé diz a consequência ("se o prazo passar"), então a
            # frase diz QUAL prazo. Sem isso o cliente lia um prazo que a tela
            # não mostrava.
            card_message = copy.message(
                "TRACKING_PROMISE_CARD_MESSAGE_DEADLINE",
                "Finalize no ambiente seguro até {deadline} para garantir o pedido.",
            ).replace("{deadline}", deadline)
        elif status == "new":
            card_message = copy.message(
                "TRACKING_PROMISE_CARD_MESSAGE_NEW",
                "Finalize no ambiente seguro para autorizar o cartão e acompanhar o pedido por aqui.",
            )
        else:
            card_message = copy.message(
                "TRACKING_PROMISE_CARD_MESSAGE_ACCEPTED",
                "Finalize no ambiente seguro para seguir com o pedido aceito.",
            )
        return (
            copy.title("TRACKING_PROMISE_CARD_TITLE", "Pague com cartão"),
            card_message,
        )

    if state == "waitlist_confirming":
        # O chamado da fila é da frase principal: o que aconteceu (chegou a vez
        # dela), o que fazer e até quando, e o que acontece depois do horário. O
        # cartão da fila, logo abaixo, fica com o relógio e o botão (#2771: antes
        # a frase dizia "Estamos conferindo a disponibilidade. Avisamos em
        # seguida." ao lado do chamado). O título fala da cliente, não da casa:
        # a fornada é da padaria, a vez é dela.
        title = copy.title("TRACKING_WAITLIST_CONFIRM_TITLE", "Chegou a sua vez!")
        call_until = _acceptance_until(data.deadline_at)
        if call_until:
            message = copy.message(
                "TRACKING_WAITLIST_CONFIRM_MESSAGE",
                "Confirme seu pedido {until} para garantir a sua vaga. Depois desse horário, ela passa para a próxima pessoa da fila.",
            ).replace("{until}", call_until)
        else:
            message = copy.message(
                "TRACKING_WAITLIST_CONFIRM_MESSAGE_NO_DEADLINE",
                "Confirme seu pedido para garantir a sua vaga na fila.",
            )
        return title, message

    if state == "payment_retry" and any(action.ref == "pay_with_pix" for action in data.actions):
        return _pair(copy, "TRACKING_PROMISE_CARD_OFF",
                     "Pague com Pix",
                     "O cartão não está disponível agora, e nada foi cobrado. Pague com Pix para seguirmos com o seu pedido.")

    if state == "payment_retry":
        return (
            copy.title("TRACKING_PROMISE_RETRY_TITLE", "Não conseguimos preparar o pagamento"),
            copy.message("TRACKING_PROMISE_RETRY_MESSAGE",
                         "Seu pedido está registrado. Tente gerar o pagamento de novo e, se não der, fale conosco."),
        )

    if state == "payment_preparing":
        if data.fulfillment_wait_kind == "preorder":
            return (
                copy.title("TRACKING_PROMISE_PIX_PREPARING_TITLE", "Gerando seu Pix"),
                copy.message(
                    "TRACKING_PROMISE_PIX_PREPARING_PREORDER_MESSAGE",
                    "Estamos gerando o Pix da sua encomenda. O código aparece aqui em instantes.",
                ),
            )
        if _is_fulfillment_wait(data):
            return (
                copy.title("TRACKING_PROMISE_PIX_PREPARING_TITLE", "Gerando seu Pix"),
                copy.message(
                    "TRACKING_PROMISE_PIX_PREPARING_WAITLIST_MESSAGE",
                    "Estamos gerando o Pix da sua reserva. O código aparece aqui em instantes.",
                ),
            )
        return (
            copy.title("TRACKING_PROMISE_PIX_PREPARING_TITLE", "Gerando seu Pix"),
            copy.message("TRACKING_PROMISE_PIX_PREPARING_MESSAGE",
                         "Pedido aceito. O código Pix aparece aqui em instantes."),
        )

    if state == "store_closed":
        if payment_confirmed:
            # Pago com a loja fechada: o pagamento entra na mesma frase, como no
            # ``store_checking``. Sem isto o cliente que acabou de pagar o Pix lia
            # só "Pedido recebido. Estamos fechados agora." (beta 06/11, PIXEXP-06).
            if data.next_opening_phrase:
                message = copy.message(
                    "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE_PAID_NEXT",
                    "Pagamento recebido. Estamos fechados agora e conferimos seu pedido quando abrirmos, {next}. Se não conseguirmos confirmar, devolvemos o valor.",
                ).replace("{next}", data.next_opening_phrase)
            else:
                message = copy.message(
                    "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE_PAID",
                    "Pagamento recebido. Estamos fechados agora e conferimos seu pedido assim que abrirmos. Se não conseguirmos confirmar, devolvemos o valor.",
                )
            return copy.title("TRACKING_PROMISE_RECEIVED_TITLE", "Pedido recebido"), message
        if data.next_opening_phrase:
            message = copy.message(
                "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE_NEXT",
                "Estamos fechados agora. Conferimos seu pedido quando abrirmos, {next}.",
            ).replace("{next}", data.next_opening_phrase)
        else:
            message = copy.message(
                "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE",
                "Estamos fechados agora. Conferimos seu pedido assim que abrirmos.",
            )
        return copy.title("TRACKING_PROMISE_RECEIVED_TITLE", "Pedido recebido"), message

    if state == "payment_capture_failed":
        return _pair(copy, "TRACKING_CARD_CAPTURE_FAILED",
                     "Não conseguimos cobrar o cartão",
                     "A cobrança no seu cartão falhou, e nada foi cobrado. A loja já foi avisada; acompanhe por aqui.")

    if state == "payment_authorized":
        if _is_fulfillment_wait(data):
            # O que existe é dinheiro reservado no cartão, cobrado quando a loja
            # aceitar. "Sua reserva está na fila de espera" soava como produto em
            # lista de espera (beta 06/11).
            if status == "new":
                # Duas coisas, duas frases (#2749): até quando a loja confirma, e
                # para quando é o pedido. Juntas ("...seu pedido para amanhã, a
                # partir das 15h") liam como se a loja fosse confirmar amanhã às 15h.
                # Sem prazo publicado, a frase só nomeia o pedido quando a frase do
                # dia não vem logo depois: "...seu pedido. Seu pedido é para..."
                # repetia o substantivo.
                #
                # O verbo é "confirmar", o mesmo da revisão do checkout e das
                # frases do Pix: um ato da loja, um verbo só (dono, 19/11/2026).
                if until:
                    acceptance = copy.message(
                        "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_UNTIL",
                        "O valor está reservado no seu cartão e só é cobrado quando a loja confirmar, {until}.",
                    ).replace("{until}", until)
                elif wait_display:
                    acceptance = copy.message(
                        "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_NO_UNTIL",
                        "O valor está reservado no seu cartão e só é cobrado quando a loja confirmar.",
                    )
                else:
                    acceptance = copy.message(
                        "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_NO_DATE",
                        "O valor está reservado no seu cartão e só é cobrado quando a loja confirmar seu pedido.",
                    )
                message = _with_commitment(
                    acceptance,
                    copy.message("TRACKING_PROMISE_ORDER_IS_FOR", "Seu pedido é para {when}."),
                    wait_display,
                )
            elif wait_display:
                message = copy.message(
                    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_ACCEPTED",
                    "Pedido aceito para {when}. Estamos cobrando o valor reservado no seu cartão.",
                ).replace("{when}", wait_display)
            else:
                message = copy.message(
                    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_ACCEPTED_NO_DATE",
                    "Pedido aceito. Estamos cobrando o valor reservado no seu cartão.",
                )
            return copy.title("TRACKING_CARD_AUTHORIZED", "Pagamento autorizado"), message
        message = (
            copy.message("TRACKING_CARD_AUTHORIZED_MESSAGE_NEW",
                         "Cartão autorizado. Acompanhe o pedido por aqui.")
            if status == "new"
            else copy.message("TRACKING_CARD_AUTHORIZED_MESSAGE_CONFIRMED",
                              "Cartão autorizado. Pedido aceito; acompanhe o andamento por aqui.")
        )
        return copy.title("TRACKING_CARD_AUTHORIZED", "Pagamento autorizado"), message

    if state == "store_checking":
        # Pago e conferindo é UM momento, não dois recados. O aviso separado
        # "Pagamento recebido." empilhava uma terceira linha dizendo o que a
        # frase já podia dizer — e o histórico registra o passo de qualquer jeito.
        # Chaves literais: o scanner do usage_map lê a chamada, não a variável.
        title = copy.title("TRACKING_PROMISE_RECEIVED_TITLE", "Pedido recebido")
        if _is_fulfillment_wait(data):
            message = (
                _paid_fulfillment_wait_message(data, copy=copy, wait_display=wait_display, until=until)
                if payment_confirmed
                else _waitlist_message(data, copy=copy, wait_display=wait_display, awaiting_store=True, until=until, queue_card=queue_card)
            )
            return title, message
        if payment_confirmed:
            return title, copy.message(
                "TRACKING_PROMISE_AVAILABILITY_MESSAGE_PAID",
                "Pagamento recebido. Estamos conferindo a disponibilidade. Se não conseguirmos confirmar, devolvemos o valor.",
            )
        return title, copy.message(
            "TRACKING_PROMISE_AVAILABILITY_MESSAGE",
            "Estamos conferindo a disponibilidade. Avisamos em seguida.",
        )

    if state == "received":
        # `received` é o fallback da máquina de estados, e na prática quem chega
        # aqui é o pedido JÁ confirmado esperando a cozinha (balcão, dinheiro,
        # iFood). Prometer conferência de disponibilidade ali seria mentira: ela
        # já aconteceu. Com o pedido ainda `new` (canal sem auto-confirmação), a
        # conferência de fato é o que falta.
        if status == "accepted":
            if _is_fulfillment_wait(data):
                return (
                    copy.title("TRACKING_PROMISE_CONFIRMED_WAITING", "Pedido aceito"),
                    _waitlist_message(data, copy=copy, wait_display=wait_display, queue_card=queue_card),
                )
            return _pair(copy, "TRACKING_PROMISE_CONFIRMED_WAITING",
                         "Pedido aceito",
                         "Acompanhe o andamento por aqui.")
        if _is_fulfillment_wait(data):
            return (
                copy.title("TRACKING_PROMISE_RECEIVED_TITLE", "Pedido recebido"),
                _waitlist_message(data, copy=copy, wait_display=wait_display, awaiting_store=True, until=until, queue_card=queue_card),
            )
        return (
            copy.title("TRACKING_PROMISE_RECEIVED_TITLE", "Pedido recebido"),
            copy.message("TRACKING_PROMISE_AVAILABILITY_MESSAGE",
                         "Estamos conferindo a disponibilidade. Avisamos em seguida."),
        )

    if state == "payment_confirmed":
        if _is_fulfillment_wait(data):
            # O título já diz "Pagamento recebido"; a frase diz quem confirma e,
            # enquanto a loja não aceitou, que o valor volta se ela não puder.
            message = _waitlist_message(
                data, copy=copy, wait_display=wait_display, awaiting_store=status == "new", paid=True, until=until,
                queue_card=queue_card,
            )
            return copy.title("TRACKING_PROMISE_PAYMENT_TITLE", "Pagamento recebido"), message
        message = (
            copy.message("TRACKING_PROMISE_PAYMENT_CONFIRMED_MESSAGE_NEW",
                         "Estamos conferindo a disponibilidade. Se não conseguirmos confirmar, devolvemos o valor.")
            if status == "new"
            else copy.message("TRACKING_PROMISE_PAYMENT_CONFIRMED_MESSAGE_CONFIRMED",
                              "Pedido aceito. Acompanhe o andamento por aqui.")
        )
        return copy.title("TRACKING_PROMISE_PAYMENT_TITLE", "Pagamento recebido"), message

    if state == "preparing":
        eta_display = _eta_display(data.eta_at)
        if is_delivery and when_phrase:
            # Entrega com janela combinada: a promessa é a janela, não a hora em
            # que o preparo termina (beta 06/11, SMS-02).
            message = copy.message(
                "TRACKING_PROMISE_PREPARING_MESSAGE_DELIVERY_WINDOW",
                "Entrega combinada para {when}. Avisamos quando sair.",
            ).replace("{when}", when_phrase)
        elif is_delivery:
            # O número é a hora em que o pedido fica PRONTO, não a hora de saída:
            # a frase diz o que o número é.
            message = (
                copy.message("TRACKING_PROMISE_PREPARING_MESSAGE_DELIVERY_ETA",
                             "Fica pronto por volta de {eta}. Avisamos quando sair para entrega.")
                .replace("{eta}", eta_display)
                if eta_display
                else copy.message("TRACKING_PROMISE_PREPARING_MESSAGE_DELIVERY",
                                  "Avisamos quando sair para entrega.")
            )
        else:
            message = (
                copy.message("TRACKING_PROMISE_PREPARING_MESSAGE_PICKUP_ETA",
                             "Deve ficar pronto às {eta}. Avisamos quando estiver.")
                .replace("{eta}", eta_display)
                if eta_display
                else copy.message("TRACKING_PROMISE_PREPARING_MESSAGE_PICKUP",
                                  "Avisamos assim que estiver pronto.")
            )
        return copy.title("TRACKING_PROMISE_PREPARING_TITLE", "Preparando…"), message

    if state == "ready_delivery":
        return _ready_delivery_copy(data, copy=copy)

    if state == "ready_pickup":
        title = copy.title("TRACKING_PROMISE_READY_PICKUP_TITLE", "Pronto para retirada")
        if data.pickup_from_phrase:
            # A janela combinada não começou, ou a loja está fechada: "esperando
            # por você no balcão" às 6h, com a loja abrindo às 9h, mandava o
            # cliente para uma porta fechada (beta 06/11, SMS-02).
            return title, copy.message(
                "TRACKING_PROMISE_READY_PICKUP_MESSAGE_FROM",
                "Já está separado. Pode retirar a partir de {when}.",
            ).replace("{when}", data.pickup_from_phrase)
        return title, copy.message("TRACKING_PROMISE_READY_PICKUP_MESSAGE",
                                   "Está esperando por você no balcão.")

    if state == "dispatched":
        eta_display = _eta_display(data.eta_at)
        if data.courier_driver:
            # Decisão 7 = B (revisão das Entregas, 16/11): quem leva, pelo nome,
            # e a hora. O "Recebi meu pedido" segue no botão. A posição vira texto
            # (#2509, tela aprovada §4.5.2): aos 80 m, "Diego está chegando.".
            if data.courier_near:
                message = copy.message("TRACKING_PROMISE_DISPATCHED_MESSAGE_DRIVER_NEAR", "{driver} está chegando.")
            elif eta_display:
                message = copy.message(
                    "TRACKING_PROMISE_DISPATCHED_MESSAGE_DRIVER_ETA",
                    "{driver} está a caminho. Deve chegar por volta de {eta}.",
                ).replace("{eta}", eta_display)
            else:
                message = copy.message("TRACKING_PROMISE_DISPATCHED_MESSAGE_DRIVER", "{driver} está a caminho.")
            message = _with_driver(message, data.courier_driver)
            age = _position_age_phrase(data.courier_seen_at)
            if age and not data.courier_near:
                message = f"{message} " + copy.message(
                    "TRACKING_PROMISE_DISPATCHED_POSITION_AGE", "Última posição há {age}.").replace("{age}", age)
            return copy.title("TRACKING_PROMISE_DISPATCHED_TITLE", "Saiu para entrega"), message
        message = (
            copy.message("TRACKING_PROMISE_DISPATCHED_MESSAGE_ETA",
                         "Chega por volta de {eta}. Confirme aqui quando receber.")
            .replace("{eta}", eta_display)
            if eta_display
            else copy.message("TRACKING_PROMISE_DISPATCHED_MESSAGE",
                              "Está a caminho. Confirme aqui quando receber.")
        )
        return copy.title("TRACKING_PROMISE_DISPATCHED_TITLE", "Saiu para entrega"), message

    terminal = _TERMINAL_PROMISE_COPY.get(state)
    if terminal:
        title_key, title_fb, message_key, message_fb = terminal
        return (
            copy.title(title_key, title_fb),
            copy.message(message_key, message_fb) if message_key else message_fb,
        )

    # Estado inesperado (ex.: um terminal novo ainda sem copy dedicada): nunca
    # afirmar "Recebemos seu pedido" — seria um sinal errado num pedido que já
    # saiu daquele momento. Mensagem neutra e honesta, sem próximo passo inventado.
    return (
        copy.title("TRACKING_PROMISE_FALLBACK_TITLE", "Acompanhando seu pedido"),
        copy.message("TRACKING_PROMISE_FALLBACK_MESSAGE", "Acompanhando atualizações do pedido."),
    )


# state → (title_key, title_fb, message_key, message_fb)
_TERMINAL_PROMISE_COPY: dict[str, tuple[str, str, str, str]] = {
    "delivered": (
        "TRACKING_STEP_DELIVERED", "Entregue",
        "TRACKING_DELIVERED_YOIN", "Bom apetite!",
    ),
    "completed": (
        "TRACKING_STEP_COMPLETED", "Concluído",
        "TRACKING_PROMISE_COMPLETED_MESSAGE", "Obrigada pela preferência!",
    ),
    "cancelled": (
        "TRACKING_STEP_CANCELLED", "Cancelado",
        "TRACKING_PROMISE_CANCELLED_MESSAGE", "Pedido cancelado.",
    ),
    "returned": (
        "TRACKING_STEP_RETURNED", "Devolvido",
        "TRACKING_PROMISE_RETURNED_MESSAGE", "Pedido devolvido.",
    ),
}


def _pair(copy: CopyCatalog, key: str, fallback_title: str, fallback_message: str) -> tuple[str, str]:
    return copy.title(key, fallback_title), copy.message(key, fallback_message)


def _position_age_phrase(seen_at: str | None, *, now=None) -> str:
    """ "2 min" quando a última posição do entregador passou de 1 min; vazio antes.

    A idade só aparece quando a posição envelhece (coordenação, #2509): a frase fresca
    não precisa dizer de quando é.
    """
    from shopman.shop.projections.order_tracking import COURIER_FRESH_SECONDS

    moment = parse_datetime(seen_at) if seen_at else None
    if moment is None:
        return ""
    seconds = ((now or timezone.now()) - moment).total_seconds()
    if seconds <= COURIER_FRESH_SECONDS:
        return ""
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h"


def _with_driver(text: str, driver: str) -> str:
    """Põe o nome do entregador em ``{driver}``; sem nome, "o entregador".

    A frase começa com maiúscula de qualquer jeito: "O entregador não pôde vir".
    """
    text = text.replace("{driver}", driver or "o entregador")
    return text[:1].upper() + text[1:]


def _ready_delivery_copy(data: TrackingPromiseData, *, copy: CopyCatalog) -> tuple[str, str]:
    """Pronto para entrega: um fato útil por momento da corrida, até a coleta.

    L2 da revisão das Entregas, decisão 7 = B (dono, 16/11/2026): ao cliente não
    se fala em corrida, aceite nem no nome da empresa de entrega, não se promete
    aviso, e o link de rastreio só aparece depois da coleta. O momento vem da
    projeção (``courier_stage``), que lê o estado neutro da corrida.
    """
    stage = data.courier_stage
    if stage == "called":
        return _pair(copy, "TRACKING_DELIVERY_COURIER_CALLED",
                     "Seu pedido está pronto", "Estamos chamando o entregador.")
    if stage == "late":
        return _pair(copy, "TRACKING_DELIVERY_COURIER_LATE",
                     "Seu pedido está pronto",
                     "Está demorando mais que o normal. Seguimos chamando o entregador.")
    if stage == "replaced":
        title, message = _pair(copy, "TRACKING_DELIVERY_COURIER_REPLACED",
                               "{driver} não pôde vir", "Estamos chamando outro entregador.")
        if not data.courier_driver:
            # Sem o nome de quem desistiu, "O entregador não pôde vir" soaria
            # como se ninguém fosse vir: o título volta ao pedido pronto.
            title = copy.title("TRACKING_DELIVERY_COURIER_CALLED", "Seu pedido está pronto")
        return _with_driver(title, data.courier_driver), message
    if stage == "coming":
        title = _with_driver(
            copy.title("TRACKING_DELIVERY_COURIER_COMING", "{driver} vem buscar seu pedido"),
            data.courier_driver,
        )
        eta_display = _eta_display(data.courier_pickup_eta_at)
        if eta_display:
            return title, copy.message(
                "TRACKING_DELIVERY_COURIER_COMING",
                "Chega à loja por volta de {eta}.",
            ).replace("{eta}", eta_display)
        return title, copy.message("TRACKING_DELIVERY_COURIER_COMING_NO_ETA", "Seu pedido está pronto.")
    if stage == "at_store":
        return (
            _with_driver(
                copy.title("TRACKING_DELIVERY_COURIER_AT_STORE", "{driver} chegou à loja"),
                data.courier_driver,
            ),
            copy.message("TRACKING_DELIVERY_COURIER_AT_STORE", "Logo sai com seu pedido."),
        )
    return _pair(copy, "TRACKING_DELIVERY_WAITING_COURIER",
                 "Seu pedido está pronto", "Logo sai para entrega.")


#: Dia da semana em minúscula, na ordem de ``date.weekday()``.
_ACCEPTANCE_WEEKDAYS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")


def _acceptance_until(deadline_iso: str | None) -> str:
    """Até quando a loja responde, na forma que cabe na frase: "até 8h40".

    Prazo de hoje diz só a hora. Prazo que cai em outro dia diz o dia, como a
    revisão do checkout diz antes de enviar: "até amanhã, sexta, às 10h";
    depois de amanhã, com a data ("até segunda, 23/11, às 10h"). Sem prazo
    publicado, ou com ele já vencido, vazio: a frase não promete hora nenhuma.
    """
    if not deadline_iso:
        return ""
    try:
        from datetime import timedelta

        deadline = parse_datetime(deadline_iso)
        if deadline is None:
            return ""
        if timezone.is_naive(deadline):
            deadline = timezone.make_aware(deadline)
        if deadline <= timezone.now():
            return ""
        local = timezone.localtime(deadline)
        clock = format_clock(local)
        if not clock:
            return ""
        today = timezone.localdate()
        if local.date() == today:
            return f"até {clock}"
        weekday = _ACCEPTANCE_WEEKDAYS[local.weekday()]
        article = "à" if local.hour == 1 else "às"
        if local.date() == today + timedelta(days=1):
            return f"até amanhã, {weekday}, {article} {clock}"
        return f"até {weekday}, {local:%d/%m}, {article} {clock}"
    except Exception:
        # O acompanhamento sai sem o prazo da confirmação.
        logger.warning("order_tracking.acceptance_until_failed", exc_info=True)
        return ""


def _with_commitment(acceptance: str, commitment_template: str, when: str | None) -> str:
    """A frase do aceite e, em frase própria, para quando é o pedido."""
    if not when:
        return acceptance
    return f"{acceptance} {commitment_template.replace('{when}', when)}"


def _is_fulfillment_wait(data: TrackingPromiseData) -> bool:
    return data.fulfillment_wait_kind in {"planned_batch", "preorder"}


def _is_preorder_wait(data: TrackingPromiseData) -> bool:
    """Só a ENCOMENDA cobra para garantir a vaga.

    Encomenda e fornada do dia são necessidades diferentes, e o risco também é.
    Na encomenda a casa produz para uma pessoa nomeada numa data futura: se ela
    não vem, a perda é total, e por isso o pagamento antecipado se justifica.
    Na fornada de HOJE o pão vai ser assado de qualquer jeito — quem não aparece
    devolve o pão para a gôndola, que o vende. Cobrar adiantado ali é pedir
    garantia contra um prejuízo que não existe.

    A espera pelo lote do dia é do WP-P2E (``waitlist_state``), que promete de
    graça e cobra quando o lote sai.
    """
    return data.fulfillment_wait_kind == "preorder"


def _waitlist_message(
    data: TrackingPromiseData,
    *,
    copy: CopyCatalog,
    wait_display: str | None,
    awaiting_store: bool = False,
    paid: bool = False,
    until: str = "",
    queue_card: bool = False,
) -> str:
    # Encomenda que a loja ainda não aceitou não está "reservada": a Conta diz
    # "Aguardando a loja" e o acompanhamento diz a mesma coisa (laudo 09/11).
    # Paga, a frase promete a devolução, como a frase irmã do pedido do dia
    # (plano EXCELENCIA-STOREFRONT, P1-07: quem pagou não lia que o valor volta).
    #
    # Até quando a loja confirma e para quando é a encomenda são duas frases
    # (#2749): "A loja confirma sua encomenda para amanhã, a partir das 15h"
    # lia como se a confirmação fosse amanhã às 15h.
    if awaiting_store and paid and data.fulfillment_wait_kind == "preorder":
        # Sem prazo publicado, a frase do aceite só nomeia a encomenda quando a
        # frase do dia não vem logo depois (o substantivo não se repete).
        if until:
            acceptance = copy.message(
                "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_PAID_UNTIL",
                "A loja confirma {until} e avisa por aqui. Se não puder, devolvemos o valor.",
            ).replace("{until}", until)
        elif wait_display:
            acceptance = copy.message(
                "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_PAID_NO_UNTIL",
                "A loja confirma e avisa por aqui. Se não puder, devolvemos o valor.",
            )
        else:
            acceptance = copy.message(
                "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_PAID_NO_DATE",
                "A loja confirma sua encomenda e avisa por aqui. Se não puder, devolvemos o valor.",
            )
        return _with_commitment(
            acceptance,
            copy.message("TRACKING_PROMISE_PREORDER_IS_FOR", "Sua encomenda é para {when}."),
            wait_display,
        )
    if awaiting_store and data.fulfillment_wait_kind == "preorder":
        if until:
            acceptance = copy.message(
                "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_UNTIL",
                "A loja confirma {until} e avisa por aqui.",
            ).replace("{until}", until)
        elif wait_display:
            acceptance = copy.message(
                "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_NO_UNTIL",
                "A loja confirma e avisa por aqui.",
            )
        else:
            acceptance = copy.message(
                "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_NO_DATE",
                "A loja confirma sua encomenda e avisa por aqui.",
            )
        return _with_commitment(
            acceptance,
            copy.message("TRACKING_PROMISE_PREORDER_IS_FOR", "Sua encomenda é para {when}."),
            wait_display,
        )
    if wait_display:
        if data.fulfillment_wait_kind == "preorder":
            return copy.message(
                "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE",
                "Sua encomenda está reservada para {when}. Preparamos tudo fresco no dia.",
            ).replace("{when}", wait_display)
        if queue_card:
            # O cartão da fila, logo abaixo, é quem promete o aviso.
            return _queue_sentence(copy).replace("{when}", wait_display)
        return copy.message(
            "TRACKING_PROMISE_WAITLIST_MESSAGE",
            "Sua reserva está na fila de espera da fornada prevista para {when}. Avisamos quando ficar pronta.",
        ).replace("{when}", wait_display)
    if data.fulfillment_wait_kind == "preorder":
        return copy.message(
            "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_NO_DATE",
            "Sua encomenda está reservada. Preparamos tudo fresco no dia combinado.",
        )
    if queue_card:
        return copy.message(
            "TRACKING_PROMISE_WAITLIST_MESSAGE_QUEUED_NO_DATE",
            "Sua reserva está na fila de espera da fornada.",
        )
    return copy.message(
        "TRACKING_PROMISE_WAITLIST_MESSAGE_NO_DATE",
        "Sua reserva está na fila de espera. Avisamos quando estiver pronto.",
    )


def _queue_sentence(copy: CopyCatalog) -> str:
    """A frase principal de quem espera a fornada COM o cartão da fila na tela.

    Mantém "fila de espera" e a data como previsão (COPY-WAITLIST-001); perde só
    o "Avisamos quando ficar pronta.", que o cartão diz.
    """
    return copy.message(
        "TRACKING_PROMISE_WAITLIST_MESSAGE_QUEUED",
        "Sua reserva está na fila de espera da fornada prevista para {when}.",
    )


def _queue_sentence_dates_the_batch(message: str, copy: CopyCatalog) -> bool:
    """A frase principal é a da fila com a data da fornada?

    Quando é, o cartão da fila não repete "Fornada prevista para …". Quando a
    frase principal é outra (sem data, ou outro estado), a linha do cartão fica.
    """
    before_when, _, after_when = _queue_sentence(copy).partition("{when}")
    return bool(before_when) and message.startswith(before_when) and message.endswith(after_when)


def _payment_wait_message(
    data: TrackingPromiseData,
    *,
    copy: CopyCatalog,
    wait_display: str | None,
    method: str,
) -> str:
    if data.fulfillment_wait_kind == "preorder":
        if method == "card":
            if wait_display:
                return copy.message(
                    "TRACKING_PROMISE_CARD_PREORDER_MESSAGE",
                    "Finalize no ambiente seguro para garantir sua encomenda para {when}.",
                ).replace("{when}", wait_display)
            return copy.message(
                "TRACKING_PROMISE_CARD_PREORDER_MESSAGE_NO_DATE",
                "Finalize no ambiente seguro para garantir sua encomenda.",
            )
        if wait_display:
            return copy.message(
                "TRACKING_PAYMENT_PIX_PREORDER_MESSAGE",
                "Pague com o Pix abaixo para confirmar sua encomenda para {when}.",
            ).replace("{when}", wait_display)
        return copy.message(
            "TRACKING_PAYMENT_PIX_PREORDER_MESSAGE_NO_DATE",
            "Pague com o Pix abaixo para confirmar sua encomenda.",
        )

    # Só encomenda chega aqui (ver _is_preorder_wait): a fornada do dia não pede
    # pagamento para garantir vaga. Se algum caminho novo cair aqui, a tela
    # devolve a frase honesta de pagamento — degradar com graça, nunca colapsar.
    if method == "card":
        return copy.message(
            "TRACKING_PROMISE_CARD_MESSAGE_NEW",
            "Finalize no ambiente seguro para autorizar o cartão e acompanhar o pedido por aqui.",
        )
    return copy.message(
        "TRACKING_PAYMENT_PIX_READY_MESSAGE_NEW",
        "Pague com o Pix abaixo. A confirmação do Pix é automática; acompanhe os próximos passos por aqui.",
    )


def _paid_fulfillment_wait_message(
    data: TrackingPromiseData,
    *,
    copy: CopyCatalog,
    wait_display: str | None,
    until: str = "",
) -> str:
    """Pago e a loja ainda não aceitou (``store_checking``/``new``)."""
    if data.fulfillment_wait_kind == "preorder":
        if until:
            acceptance = copy.message(
                "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_PAID_UNTIL",
                "Pagamento recebido. A loja confirma {until} e avisa por aqui. Se não puder, devolvemos o valor.",
            ).replace("{until}", until)
        elif wait_display:
            acceptance = copy.message(
                "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_PAID_NO_UNTIL",
                "Pagamento recebido. A loja confirma e avisa por aqui. Se não puder, devolvemos o valor.",
            )
        else:
            acceptance = copy.message(
                "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_PAID_NO_DATE",
                "Pagamento recebido. A loja confirma sua encomenda e avisa por aqui. Se não puder, devolvemos o valor.",
            )
        return _with_commitment(
            acceptance,
            copy.message("TRACKING_PROMISE_PREORDER_IS_FOR", "Sua encomenda é para {when}."),
            wait_display,
        )

    if wait_display:
        return copy.message(
            "TRACKING_PROMISE_WAITLIST_MESSAGE_PAID",
            "Pagamento recebido. Sua reserva está na fila de espera da fornada prevista para {when}. Avisamos quando ficar pronta.",
        ).replace("{when}", wait_display)
    return copy.message(
        "TRACKING_PROMISE_WAITLIST_MESSAGE_PAID_NO_DATE",
        "Pagamento recebido. Sua reserva está na fila de espera. Avisamos quando estiver pronto.",
    )


# ──────────────────────────────────────────────────────────────────────
# Items, timeline, progress, fulfillments, pickup
# ──────────────────────────────────────────────────────────────────────


def _present_items(data: TrackingData) -> tuple[OrderItemProjection, ...]:
    return tuple(
        OrderItemProjection(
            sku=item.sku,
            name=item.name,
            qty=item.qty,
            unit_price_display=f"R$ {format_money(item.bill_unit_price_q or item.unit_price_q)}",
            total_display=f"R$ {format_money(item.bill_line_total_q or item.line_total_q)}",
            full_total_display=f"R$ {format_money(item.full_line_total_q)}" if item.full_line_total_q else "",
        )
        for item in data.items
    )


def _timeline_label(event_type: str, label_key: str) -> str:
    if event_type == "status_changed" and label_key:
        return order_status_label(label_key)
    if label_key == "shipment_dispatched":
        return "Enviado"
    if label_key == "shipment_delivered":
        return "Entregue"
    label = EVENT_LABELS.get(event_type)
    if label is None:
        label = event_type.replace(".", " ").replace("_", " ").capitalize()
    return label


def _present_timeline(data: TrackingData | TrackingStatusData) -> tuple[TimelineEventProjection, ...]:
    return tuple(
        TimelineEventProjection(
            label=_timeline_label(event.event_type, event.label_key),
            event_type=event.event_type,
            timestamp_display=_fmt_timestamp(event.at),
        )
        for event in data.timeline
    )


def _step_label(key: str, *, is_pickup: bool, copy: CopyCatalog) -> str:
    if key == "ready":
        if is_pickup:
            return copy.title("TRACKING_STEP_READY_PICKUP", "Pronto")
        return copy.title("TRACKING_STEP_READY_GENERIC", "Pronto")
    spec = STEP_LABEL_COPY.get(key)
    if spec:
        return copy.title(spec[0], spec[1])
    return key


def _present_progress_steps(data: TrackingData, *, copy: CopyCatalog) -> tuple[OrderProgressStepProjection, ...]:
    steps = _present_progress_steps_from(data.progress_steps, is_pickup=data.is_pickup, copy=copy)
    return _with_money_steps(steps, data, copy=copy)


def _with_money_steps(
    steps: tuple[OrderProgressStepProjection, ...], data: TrackingData, *, copy: CopyCatalog,
) -> tuple[OrderProgressStepProjection, ...]:
    """O dinheiro não some do Histórico (plano EXCELENCIA-STOREFRONT, P1-10).

    O passo "Pago" dos dados depende do saldo capturado, que zera com o estorno:
    no pedido pago e cancelado o Histórico ficava "Recebido, Cancelado", sem o
    pagamento que houve nem a devolução. Os dois fatos estão nos eventos do
    pedido (``payment.captured`` e ``payment.refunded``), com hora: aqui eles
    voltam como marcos, na ordem em que aconteceram. O valor da devolução vem do
    destino do dinheiro do pedido cancelado, quando a projeção o traz.
    """
    paid_at = _money_event_at(data, "payment.captured")
    refunded_at = _money_event_at(data, "payment.refunded")
    cancelled = any(step.state == "cancelled" for step in steps)
    add_paid = bool(paid_at) and cancelled and all(step.key != "payment" for step in steps)
    if not add_paid and not refunded_at:
        return steps

    # (hora ISO, ordem original, passo): passo sem hora fica onde estava.
    raw_at = {step.key: step.at for step in data.progress_steps}
    dated: list[tuple[str, int, OrderProgressStepProjection]] = []
    last_at = ""
    for index, step in enumerate(steps):
        last_at = raw_at.get(step.key) or last_at
        dated.append((last_at, index, step))

    def insert(at: str, step: OrderProgressStepProjection) -> None:
        position = len(dated)
        for index, (other_at, _order, _step) in enumerate(dated):
            if other_at and other_at > at:
                position = index
                break
        dated.insert(position, (at, -1, step))

    if add_paid:
        insert(paid_at, OrderProgressStepProjection(
            label=_step_label("payment", is_pickup=data.is_pickup, copy=copy),
            key="payment",
            state="completed",
            timestamp_display=_fmt_timestamp(paid_at),
        ))
    if refunded_at:
        label = _step_label("refunded", is_pickup=data.is_pickup, copy=copy)
        outcome = data.money_outcome
        if outcome is not None and outcome.outcome == "refunded" and outcome.amount_q:
            label = f"{label} · R$ {format_money(outcome.amount_q)}"
        insert(refunded_at, OrderProgressStepProjection(
            label=label,
            key="refunded",
            state="completed",
            timestamp_display=_fmt_timestamp(refunded_at),
        ))
    return tuple(step for _at, _order, step in dated)


def _present_progress_steps_from(steps, *, is_pickup: bool, copy: CopyCatalog) -> tuple[OrderProgressStepProjection, ...]:
    return tuple(
        OrderProgressStepProjection(
            label=_step_label(step.key, is_pickup=is_pickup, copy=copy),
            key=step.key,
            state=step.state,
            timestamp_display=_fmt_timestamp(step.at) if step.at else None,
        )
        for step in steps
    )


def _fulfillment_tracking_label(carrier: str | None, copy: CopyCatalog) -> str:
    if carrier:
        template = copy.title("TRACKING_TRACK_SHIPMENT_WITH_CARRIER", "Acompanhar via {carrier}")
        return template.format(carrier=carrier)
    return copy.title("TRACKING_TRACK_SHIPMENT", "Rastrear envio")


def _present_fulfillments(
    fulfillments: tuple[TrackingFulfillmentData, ...],
    *,
    copy: CopyCatalog,
    is_pickup: bool = False,
) -> tuple[FulfillmentProjection, ...]:
    # Retirada não tem envio a acompanhar: a linha sobrava com um "Em preparo"
    # solto, sem código, sem link e sem nada que o painel já não dissesse.
    if is_pickup:
        return ()
    labels = FULFILLMENT_STATUS_LABELS
    return tuple(
        FulfillmentProjection(
            status=ful.status,
            status_label=labels.get(ful.status, ful.status),
            # Retirada não tem envio a rastrear — só entrega ganha o rótulo/link.
            tracking_label="" if is_pickup else _fulfillment_tracking_label(ful.carrier, copy),
            tracking_code=ful.tracking_code,
            tracking_url=ful.tracking_url,
            carrier=ful.carrier,
            dispatched_at_display=_fmt_timestamp(ful.dispatched_at) if ful.dispatched_at else None,
            delivered_at_display=_fmt_timestamp(ful.delivered_at) if ful.delivered_at else None,
        )
        for ful in fulfillments
    )


def _present_pickup(
    pickup: TrackingPickupData | None,
    *,
    copy: CopyCatalog,
    when_display: str | None = None,
) -> PickupInfoProjection | None:
    if pickup is None:
        return None
    return PickupInfoProjection(
        heading=copy.title("TRACKING_PICKUP_HEADING", "Retirada"),
        address=pickup.address,
        opening_hours=_format_opening_hours(pickup.opening_hours),
        directions_label=copy.title("TRACKING_PICKUP_DIRECTIONS_CTA", "Como chegar"),
        directions_url=pickup.directions_url,
        when_display=when_display,
    )


def _format_opening_hours(opening_hours: dict) -> str:
    if not opening_hours:
        return ""

    day_hours: list[tuple[str, str]] = []
    for day in DAY_ORDER:
        shifts = entry_shifts(opening_hours.get(day))
        if shifts:
            day_hours.append((day, format_shifts(shifts)))
        else:
            day_hours.append((day, "Fechado"))

    groups: list[tuple[list[str], str]] = []
    for day, hours in day_hours:
        if groups and groups[-1][1] == hours:
            groups[-1][0].append(day)
        else:
            groups.append(([day], hours))

    result = []
    for days, hours in groups:
        if len(days) == 1:
            label = DAY_NAMES_PT[days[0]]
        elif len(days) == 2:
            label = f"{DAY_NAMES_PT[days[0]]} e {DAY_NAMES_PT[days[1]]}"
        else:
            label = f"{DAY_NAMES_PT[days[0]]} a {DAY_NAMES_PT[days[-1]]}"
        result.append({"label": label, "hours": hours})
    return "; ".join(f"{hour['label']}: {hour['hours']}" for hour in result)


def _tracking_copy(copy: CopyCatalog) -> OrderTrackingCopyProjection:
    return OrderTrackingCopyProjection(
        page_kicker=copy.title("TRACKING_PAGE_KICKER", "Acompanhamento"),
        order_ref_label=copy.title("TRACKING_ORDER_REF_LABEL", "Pedido"),
        menu_label=copy.title("TRACKING_MENU_CTA", "Ver cardápio"),
        support_label=copy.title("TRACKING_SUPPORT_CTA", "Ajuda"),
        progress_heading=copy.title("TRACKING_PROGRESS_HEADING", "Etapas do pedido"),
        live_badge=copy.title("TRACKING_LIVE_BADGE", "Ao vivo"),
        polling_badge=copy.title("TRACKING_POLLING_BADGE", "Atualização periódica"),
        finished_badge=copy.title("TRACKING_FINISHED_BADGE", "Finalizado"),
        items_heading=copy.title("TRACKING_ITEMS_HEADING", "Itens do pedido"),
        total_label=copy.title("TRACKING_TOTAL_LABEL", "Total"),
        delivery_fee_label=copy.title("TRACKING_DELIVERY_FEE_LABEL", "Entrega"),
        promise_fallback_message=copy.message(
            "TRACKING_PROMISE_FALLBACK_MESSAGE",
            "Acompanhando atualizações do pedido.",
        ),
        retry_label=copy.title("TRACKING_RETRY_CTA", "Tentar novamente"),
        not_found_title=copy.title("TRACKING_NOT_FOUND_TITLE", "Pedido não encontrado"),
        not_found_description=copy.message(
            "TRACKING_NOT_FOUND_MESSAGE",
            "Confira o link do pedido ou fale com a equipe.",
        ),
        rate_limit_title=copy.title("TRACKING_RATE_LIMIT_TITLE", "Atualização pausada por um instante"),
        cancelled_reason_title=copy.title("TRACKING_CANCELLED_REASON_TITLE", "Motivo do cancelamento"),
        cancel_success_title=copy.title("TRACKING_CANCEL_SUCCESS_TITLE", "Pedido cancelado"),
        cancel_success_message=copy.message(
            "TRACKING_CANCEL_SUCCESS_MESSAGE",
            "Recebemos o cancelamento. Acompanhe o status nesta página.",
        ),
        cancel_failed_message=copy.message(
            "TRACKING_CANCEL_FAILED_MESSAGE",
            "Não foi possível cancelar este pedido agora.",
        ),
        cancel_cta=copy.title("TRACKING_CANCEL_CTA", "Cancelar pedido"),
        cancel_dialog_title=copy.title("TRACKING_CANCEL_HEADING", "Cancelar pedido?"),
        cancel_dialog_message=copy.message(
            "TRACKING_CANCEL_CONFIRM",
            "Vamos avisar a loja e atualizar o acompanhamento.",
        ),
        cancel_dialog_confirm=copy.title("TRACKING_CANCEL_YES", "Sim, cancelar"),
        cancel_dialog_back=copy.title("TRACKING_CANCEL_BACK", "Voltar"),
        mock_payment_success_title=copy.title("TRACKING_MOCK_PAYMENT_SUCCESS_TITLE", "Pagamento teste capturado"),
        mock_payment_success_message=copy.message(
            "TRACKING_MOCK_PAYMENT_SUCCESS_MESSAGE",
            "Atualizamos o pedido com o estado financeiro simulado.",
        ),
        mock_payment_failed_title=copy.title(
            "TRACKING_MOCK_PAYMENT_FAILED_TITLE",
            "Não foi possível capturar o pagamento teste",
        ),
        mock_payment_failed_message=copy.message(
            "TRACKING_MOCK_PAYMENT_FAILED_MESSAGE",
            "Atualize o pedido e tente novamente.",
        ),
        rating_success_title=copy.title("TRACKING_RATING_SUCCESS_TITLE", "Avaliação registrada"),
        rating_failed_message=copy.message(
            "TRACKING_RATING_FAILED_MESSAGE",
            "Não foi possível registrar a avaliação agora.",
        ),
        rating_comment_placeholder=copy.title("TRACKING_RATING_COMMENT_PLACEHOLDER", "Comentário opcional"),
        rating_comment_aria_label=copy.title("TRACKING_RATING_COMMENT_ARIA_LABEL", "Comentário da avaliação"),
        rating_submit_label=copy.title("TRACKING_RATING_SUBMIT_CTA", "Enviar avaliação"),
        rating_thanks=copy.message("TRACKING_RATE_THANKS", "Valorizamos muito seu retorno."),
        rating_thanks_title=copy.title("TRACKING_RATE_THANKS", "Obrigada!"),
        rating_thanks_celebrate=copy.message(
            "TRACKING_RATING_THANKS_CELEBRATE",
            "Ficamos muito felizes que você gostou. Esperamos você de novo em breve.",
        ),
        rating_contact_title=copy.title(
            "TRACKING_RATING_CONTACT_TITLE",
            "Sentimos muito que não foi como você esperava",
        ),
        rating_contact_message=copy.message(
            "TRACKING_RATING_CONTACT_MESSAGE",
            "O responsável pela casa te chama no WhatsApp para entender o que houve.",
        ),
        rating_contact_done=copy.message(
            "TRACKING_RATING_CONTACT_DONE",
            "Combinado. O responsável pela casa vai te chamar no WhatsApp.",
        ),
        cancellation_contact_title=copy.title(
            "TRACKING_CANCELLATION_CONTACT_TITLE",
            "Quer cancelar?",
        ),
        cancellation_contact_done_title=copy.title(
            "TRACKING_CANCELLATION_CONTACT_DONE_TITLE",
            "Contato solicitado",
        ),
        cancellation_contact_message=copy.message(
            "TRACKING_CANCELLATION_CONTACT_MESSAGE",
            "O preparo já começou e o pedido é feito para você, então ele não pode mais ser "
            "cancelado. Se algo não está certo, fale com o responsável.",
        ),
        rating_google_title=copy.title("TRACKING_RATING_GOOGLE_TITLE", "Quer contar no Google também?"),
        rating_google_share_title=copy.title("TRACKING_RATING_GOOGLE_SHARE_TITLE", "Coisa boa é pra compartilhar"),
        rating_google_message=copy.message(
            "TRACKING_RATING_GOOGLE_MESSAGE",
            "Sua opinião ajuda outras pessoas a conhecer a casa.",
        ),
        rating_google_cta=copy.title("TRACKING_RATING_GOOGLE_CTA", "Avaliar no Google"),
        rating_google_copied=copy.message(
            "TRACKING_RATING_GOOGLE_COPIED",
            "Ao tocar, copiamos seu comentário. No Google, toque no campo de texto e cole.",
        ),
        page_meta_description=copy.message("TRACKING_PAGE_META_DESCRIPTION", "Acompanhe seu pedido"),
        delivery_heading=copy.title("TRACKING_DELIVERY_HEADING", "Entrega"),
        stale_cta=copy.message("TRACKING_PROMISE_STALE", "Atualizar"),
        pix_instruction=copy.message(
            "TRACKING_PAYMENT_PIX_INSTRUCTION",
            "Escaneie o QR Code no app do banco ou copie o código Pix.",
        ),
        pix_copy_label=copy.title("TRACKING_PAYMENT_PIX_COPY_LABEL", "Pix Copia e Cola"),
        pix_copy_btn=copy.title("TRACKING_PAYMENT_PIX_COPY_BTN", "Copiar código"),
        pix_copied=copy.title("TRACKING_PAYMENT_PIX_COPIED", "Código Pix copiado."),
        pix_expires_label=copy.message("TRACKING_PAYMENT_PIX_EXPIRES_LABEL", "Tempo para pagar"),
        pix_pending_note=copy.message(
            "TRACKING_PAYMENT_PIX_PENDING_NOTE",
            "O prazo para pagar começa quando o código aparecer.",
        ),
        pix_auto_update_note=copy.message(
            "TRACKING_PAYMENT_PIX_AUTO_UPDATE_NOTE",
            "Quando o Pix for confirmado, atualizamos esta tela automaticamente.",
        ),
        card_intro=copy.message(
            "TRACKING_PAYMENT_CARD_INTRO",
            "Conclua o pagamento no nosso ambiente seguro. Assim que a confirmação chegar, atualizamos esta tela.",
        ),
        card_security_note=copy.message("TRACKING_PAYMENT_CARD_SECURITY_NOTE", "Pagamento processado por provedor seguro. Nós não recebemos os dados do seu cartão."),
        waitlist_waiting_title=copy.title("TRACKING_WAITLIST_WAITING_TITLE", "Você está na fila"),
        waitlist_waiting_message=copy.message(
            "TRACKING_WAITLIST_WAITING_MESSAGE",
            "Quando a fornada ficar pronta, avisamos para você confirmar. Nada foi cobrado ainda.",
        ),
        waitlist_confirm_cta=copy.title("TRACKING_WAITLIST_CONFIRM_CTA", "Confirmar meu pedido"),
        waitlist_confirmed_title=copy.title("TRACKING_WAITLIST_CONFIRMED_TITLE", "Confirmado, já vamos separar"),
        waitlist_released_title=copy.title("TRACKING_WAITLIST_RELEASED_TITLE", "A vaga passou a vez"),
        waitlist_released_message=copy.message(
            "TRACKING_WAITLIST_RELEASED_MESSAGE",
            "O prazo de confirmação passou e liberamos a sua vaga. Nada foi cobrado, e você pode entrar na fila da próxima fornada.",
        ),
    )


__all__ = [
    "OrderTrackingCopyProjection",
    "OrderTrackingProjection",
    "OrderTrackingPromiseProjection",
    "OrderTrackingStatusProjection",
    "PickupInfoProjection",
    "build_order_tracking",
    "build_order_tracking_status",
    "present_tracking",
    "present_tracking_status",
]
