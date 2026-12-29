"""CheckoutProjection — immutable UI projection for the checkout page (Fase 2).

The builder pulls together all static context the checkout form needs:
cart summary (via CartProjection), customer pre-fills, saved addresses,
payment methods, pickup slots, and shop config. It does NOT carry transient
form state (errors, POST values) — those travel separately in the view
context so the projection remains a stable contract.

Never imports from ``shopman.storefront.views.*``.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from shopman.utils.monetary import format_money

from shopman.shop.omotenashi import resolve_copy
from shopman.shop.projections import checkout as checkout_projection
from shopman.shop.projections import customer_context
from shopman.shop.projections.channel_state import ChannelCapabilities, channel_capabilities
from shopman.shop.projections.delivery_fiscal import FROM_DOCUMENT
from shopman.shop.projections.interaction_context import InteractionContext
from shopman.shop.projections.types import (
    Action,
    PickupSlotProjection,
    SavedAddressProjection,
)
from shopman.storefront.constants import get_default_ddd
from shopman.storefront.identity import get_authenticated_customer, knows_only_the_number
from shopman.storefront.presentation.address_privacy import address_projection
from shopman.storefront.presentation.status import payment_method_label
from shopman.storefront.presentation.types import PaymentMethodOptionProjection

from .cart import CartProjection, build_cart

if TYPE_CHECKING:
    from django.http import HttpRequest

logger = logging.getLogger(__name__)

from shopman.storefront.constants import STOREFRONT_CHANNEL_REF as _DEFAULT_CHANNEL_REF

# ──────────────────────────────────────────────────────────────────────
# Dataclass
# ──────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CheckoutCopyProjection:
    """Copy do checkout resolvida do registro omotenashi (admin-configurável).

    Fonte única para os textos que o Vue consome sem hardcode: validação do
    passo "quando", diálogo de trocar conta e o prefixo do valor de fidelidade.
    """

    when_required: str
    switch_account_title: str
    switch_account_message: str
    switch_account_confirm: str
    switch_account_keep: str
    loyalty_savings_prefix: str


@dataclass(frozen=True)
class StripeTestCardProjection:
    """Um cartão de teste do Stripe, para o testador do alpha copiar."""

    label: str
    number: str
    hint: str


@dataclass(frozen=True)
class PaymentMoneyNoticeProjection:
    """O que acontece com o dinheiro, por forma de pagamento, dito antes de enviar.

    ``method`` é a forma (``pix``, ``card``); ``text`` é a frase inteira, já com
    o prazo que a loja tem para confirmar o pedido.
    """

    method: str
    text: str


@dataclass(frozen=True)
class CheckoutProjection:
    """Full projection for the checkout page.

    Templates consume this alongside a separate ``errors`` dict and
    ``form_data`` dict supplied by the view for error re-renders.
    """

    copy: CheckoutCopyProjection

    # Cart summary panel
    cart: CartProjection

    # Customer pre-fills
    customer_phone: str
    customer_name: str
    is_authenticated: bool
    requires_authentication: bool
    auth_action: Action | None

    # Saved addresses
    saved_addresses: tuple[SavedAddressProjection, ...]
    # Id of the address to pre-select (default → geo → last → most-used → None)
    preselected_address_id: int | None

    # Payment methods available on this channel
    payment_methods: tuple[PaymentMethodOptionProjection, ...]
    default_payment_method: str
    payment_constraints: dict

    # Resolved options/actions for the surface
    actions: tuple[Action, ...]
    fulfillment_options: tuple[str, ...]
    default_fulfillment_type: str
    has_pickup: bool
    has_delivery: bool

    # Pickup slots
    pickup_slots: tuple[PickupSlotProjection, ...]
    earliest_slot_ref: str | None
    # "half_hour" (hoje: as meias horas que ainda dão) ou "canonical" (encomenda:
    # os turnos da casa). A tela desenha a grade compacta numa e a lista na outra.
    pickup_grid: str

    # Loyalty
    loyalty_balance_q: int
    loyalty_value_display: str | None

    # Shop configuration (pre-serialised for Alpine)
    max_preorder_days: int
    closed_dates_json: str

    # Dev toggle
    is_debug: bool

    # Recovery/contact target sourced from Shop configuration
    support_whatsapp_url: str

    # DDD padrão da loja (Shop.default_ddd): o checkout assume quando o cliente
    # digita um número sem DDD. Vive aqui (e não só no home/public_config) porque
    # o checkout normaliza telefone mesmo em acesso direto/SSR sem passar pelo home.
    default_ddd: str = ""

    # Disponibilidade robusta de datas (nunca oferecer dia fechado):
    # próximas datas em que a loja opera + dias da semana sem expediente.
    available_dates: tuple[str, ...] = ()
    closed_weekdays: tuple[int, ...] = ()
    # Hoje é dia de loja aberta e as retiradas e entregas de hoje já acabaram:
    # "Hoje" sai de ``available_dates`` e a tela diz por quê.
    today_over: bool = False
    # O "hoje" da loja (ISO), no fuso dela. A tela calcula "hoje", "amanhã" e os
    # limites do calendário a partir daqui, e não do relógio do aparelho. "" se
    # a leitura falhar (a tela cai no relógio do aparelho).
    today: str = ""
    # A frase do dinheiro de cada forma de pagamento, para a revisão do pedido:
    # paga agora, até quando a loja confirma e o que acontece se não confirmar.
    # Vazio quando não há prazo a prometer (ver ``_money_notices``).
    money_notices: tuple[PaymentMoneyNoticeProjection, ...] = ()

    # Fulfillment contextual hints shown below the pickup/delivery chips
    pickup_hint: str = ""
    delivery_hint: str = ""
    # Economia do grupo, pronta para a tela ("Hoje você economizou R$ X por ser
    # [grupo]"). Vazia quando não houve desconto do grupo.
    group_savings_message: str = ""

    # Provedor de cartão (Stripe/Efí) p/ o storefront dar previsibilidade no
    # checkout ("pagamento seguro via X"). Vazio quando não há provedor real
    # configurado (ex.: mock no dev). Tenant-safe: vem do adapter, não hardcoded.
    card_provider: str = ""

    # Cartões de teste do Stripe. VAZIO em produção — a lista só existe quando a
    # chave configurada é `pk_test_`/`sk_test_`. Como o bloco é renderizado a
    # partir desta tupla, chave `live` não deixa os números nem no HTML.
    stripe_test_cards: tuple[StripeTestCardProjection, ...] = ()

    # CPF/CNPJ NA NOTA. Toda entrega pede o documento; na retirada é o "CPF na
    # nota?" do balcão, opcional (decisões do dono, 24 e 25/09/2026).
    # ``prefill_tax_id``: o documento que já vem no campo — o do cadastro ou,
    # sem ele, o da última entrega da pessoa (vazio em sessão que só conhece o
    # número). ``prefill_tax_id_source``: de onde veio (``document`` |
    # ``last_delivery``), para a tela dizer isso ao lado. ``offer_save_tax_id``:
    # a pessoa é conhecida e o cadastro dela ainda NÃO tem documento, então a
    # tela pode PERGUNTAR "guardar no seu cadastro?" (desmarcada).
    prefill_tax_id: str = ""
    prefill_tax_id_source: str = ""
    offer_save_tax_id: bool = False

    # Janelas de ENTREGA da data pedida: a mesma grade da concierge
    # (``fulfillment_window.delivery_windows_for``: meia hora hoje, turno na
    # encomenda), anotadas com a prontidão do carrinho. O servidor confere a
    # escolha contra esta grade no commit (decisão do dono, 14/10/2026).
    delivery_windows: tuple[PickupSlotProjection, ...] = ()
    earliest_delivery_window_ref: str | None = None


# ──────────────────────────────────────────────────────────────────────
# Builder
# ──────────────────────────────────────────────────────────────────────


def build_checkout(
    *,
    request: HttpRequest,
    channel_ref: str = _DEFAULT_CHANNEL_REF,
    delivery_date: str | None = None,
) -> CheckoutProjection:
    """Build a ``CheckoutProjection`` for the current visitor.

    Always returns a projection. Missing services (loyalty down, addresses
    unavailable) degrade gracefully to empty/zero values.
    """
    from django.conf import settings

    cart = build_cart(request=request, channel_ref=channel_ref)

    customer_info = getattr(request, "customer", None)
    customer_phone = ""
    customer_name = ""
    saved_addresses: tuple[SavedAddressProjection, ...] = ()
    preselected_address_id: int | None = None
    loyalty_balance_q = 0
    loyalty_value_display: str | None = None

    if customer_info:
        phone_handle = customer_info.handle("phone") or customer_info.handle("whatsapp")
        customer_phone = phone_handle.value if phone_handle else ""
        customer_name = customer_info.name or ""
        (
            saved_addresses,
            preselected_address_id,
            loyalty_balance_q,
            loyalty_value_display,
        ) = _load_customer_context(
            customer_info, reduced=knows_only_the_number(request),
        )

    remembered_defaults: dict = {}
    if customer_info:
        try:
            customer = get_authenticated_customer(request)
            remembered_defaults = checkout_projection.customer_checkout_defaults(
                customer.ref if customer else "",
                channel_ref,
            )
        except Exception:
            logger.warning("checkout_projection_customer_defaults_identity_failed", exc_info=True)

    interaction = InteractionContext.from_request(
        request,
        channel_ref=channel_ref,
        surface_ref="django_penguin",
        target_kind="checkout",
    )
    policy = channel_capabilities(interaction.channel_ref)
    payment_methods = _payment_methods(channel_ref)
    requested_date = _delivery_date_from_context(request, delivery_date)
    pickup_slots, earliest_slot_ref, pickup_grid = _pickup_slots(
        cart, delivery_date=requested_date, channel_ref=channel_ref,
    )
    max_preorder_days, closed_dates, support_whatsapp_url = _shop_config()
    available_dates, closed_weekdays, today_over = checkout_projection.availability_dates(max_preorder_days)

    is_authenticated = customer_info is not None
    requires_authentication = _requires_authentication(channel_ref)
    reduced_identity = knows_only_the_number(request) if customer_info else True
    prefill = _delivery_tax_id_prefill(customer_info=customer_info, reduced=reduced_identity)

    fulfillment_options = policy.fulfillment_types
    delivery_windows, earliest_delivery_window_ref = (
        _delivery_windows(cart, delivery_date=requested_date, channel_ref=channel_ref)
        if "delivery" in fulfillment_options
        else ((), None)
    )
    remembered_fulfillment = str(remembered_defaults.get("fulfillment_type") or "")
    default_fulfillment_type = (
        remembered_fulfillment
        if remembered_fulfillment in fulfillment_options
        else (fulfillment_options[0] if fulfillment_options else "pickup")
    )

    payment_refs = {method.ref for method in payment_methods}
    remembered_payment = str(remembered_defaults.get("payment_method") or "")
    default_payment_method = (
        remembered_payment
        if remembered_payment in payment_refs
        else (payment_methods[0].ref if payment_methods else "cash")
    )

    try:
        remembered_address_id = int(remembered_defaults.get("delivery_address_id") or 0)
    except (TypeError, ValueError):
        remembered_address_id = 0
    saved_address_ids = {address.id for address in saved_addresses}
    if remembered_address_id in saved_address_ids:
        preselected_address_id = remembered_address_id

    remembered_slot = str(remembered_defaults.get("delivery_time_slot") or "")
    enabled_slot_refs = {slot.ref for slot in pickup_slots if slot.enabled}
    if remembered_slot in enabled_slot_refs:
        earliest_slot_ref = remembered_slot
    if remembered_slot in {window.ref for window in delivery_windows if window.enabled}:
        earliest_delivery_window_ref = remembered_slot

    return CheckoutProjection(
        copy=_checkout_copy(),
        cart=cart,
        customer_phone=customer_phone,
        customer_name=customer_name,
        is_authenticated=is_authenticated,
        requires_authentication=requires_authentication,
        auth_action=_auth_action() if requires_authentication and not is_authenticated else None,
        saved_addresses=saved_addresses,
        preselected_address_id=preselected_address_id,
        payment_methods=payment_methods,
        default_payment_method=default_payment_method,
        payment_constraints=_payment_constraints(),
        actions=_checkout_actions(
            policy,
            cart=cart,
            is_authenticated=is_authenticated,
            requires_authentication=requires_authentication,
        ),
        fulfillment_options=fulfillment_options,
        default_fulfillment_type=default_fulfillment_type,
        has_pickup="pickup" in fulfillment_options,
        has_delivery="delivery" in fulfillment_options,
        pickup_slots=pickup_slots,
        earliest_slot_ref=earliest_slot_ref,
        pickup_grid=pickup_grid,
        loyalty_balance_q=loyalty_balance_q,
        loyalty_value_display=loyalty_value_display,
        max_preorder_days=max_preorder_days,
        closed_dates_json=json.dumps(closed_dates),
        available_dates=available_dates,
        closed_weekdays=closed_weekdays,
        today_over=today_over,
        today=_shop_today_iso(),
        money_notices=_money_notices(channel_ref, payment_methods, requested_date),
        is_debug=settings.DEBUG,
        support_whatsapp_url=support_whatsapp_url,
        pickup_hint="Gratuita",
        delivery_hint=_delivery_hint(cart),
        group_savings_message=cart.group_savings_message,
        card_provider=_card_provider(),
        stripe_test_cards=_stripe_test_cards(),
        default_ddd=get_default_ddd(),
        delivery_windows=delivery_windows,
        earliest_delivery_window_ref=earliest_delivery_window_ref,
        prefill_tax_id=prefill.tax_id,
        prefill_tax_id_source=prefill.source,
        offer_save_tax_id=not reduced_identity and prefill.source != FROM_DOCUMENT,
    )


def _delivery_hint(cart) -> str:
    """Aviso ao lado de "Entrega" quando escolhê-la custa um desconto de retirada.

    Vale para QUALQUER desconto restrito à retirada (o ``fulfillment_types`` da
    promoção, que o motor carimba no registro): a sacola mostra a linha de
    desconto e a entrega a derruba. O aviso aparece no momento da ESCOLHA, ao lado
    da própria opção.

    Lê o lado de leitura (o próprio ``CartProjection``), sem a presentation tocar
    em ``shop.services`` (regra R-A de ``test_import_boundaries``).
    """
    if not any(getattr(line, "requires_pickup", False) for line in (cart.discount_lines or ())):
        return ""
    return "Sem o desconto do grupo"


def _card_provider() -> str:
    """Nome amigável do provedor de cartão configurado (Stripe/Efí).

    Derivado do adapter em ``SHOPMAN_PAYMENT_ADAPTERS["card"]`` — tenant-safe,
    nada hardcoded. Mock/sem provedor real → string vazia.
    """
    from django.conf import settings

    path = (getattr(settings, "SHOPMAN_PAYMENT_ADAPTERS", {}) or {}).get("card") or ""
    if "stripe" in path:
        return "Stripe"
    if "efi" in path:
        return "Efí"
    return ""


# Cartões de teste do Stripe (documentação oficial). Só aparecem em modo de
# teste — ver `_stripe_test_cards`.
_STRIPE_TEST_CARDS: tuple[tuple[str, str, str], ...] = (
    ("Pagamento aprovado", "4242 4242 4242 4242", "O caminho feliz."),
    ("Cartão recusado", "4000 0000 0000 0002", "Para ver a mensagem de recusa."),
    ("Pede autenticação", "4000 0025 0000 3155", "Abre o desafio 3D Secure."),
)


def _stripe_test_cards() -> tuple[StripeTestCardProjection, ...]:
    """Números de teste do Stripe — só quando o gateway está em modo de teste.

    Estamos em alpha e quem testa precisa dos números à mão, na própria tela.
    Mas isto é conteúdo que JAMAIS pode aparecer numa loja de verdade, então a
    condição não é ``DEBUG`` (o alpha roda com ``DEBUG=False``) nem uma flag
    manual (flag manual vaza): é a chave do Stripe dizer ``test``.

    Devolve tupla vazia quando o cartão não está no Stripe ou quando a chave é
    ``live``. A tela renderiza a partir desta tupla, então vazio = nada no HTML.
    """
    if _card_provider() != "Stripe":
        return ()

    from shopman.shop.adapters import payment_stripe

    if not payment_stripe.test_mode():
        return ()

    return tuple(
        StripeTestCardProjection(label=label, number=number, hint=hint)
        for label, number, hint in _STRIPE_TEST_CARDS
    )


# ──────────────────────────────────────────────────────────────────────
# Internals
# ──────────────────────────────────────────────────────────────────────


def _load_customer_context(
    customer_info, *, reduced: bool = False,
) -> tuple[tuple[SavedAddressProjection, ...], int | None, int, str | None]:
    """Return (saved_addresses, preselected_address_id, loyalty_balance_q, loyalty_value_display).

    ``reduced=True`` esconde a rua dos endereços salvos — ver ``_reduced_address``.
    """
    try:
        context = customer_context.checkout_customer_context(customer_info.subject_id)
    except Exception:
        # O checkout sai sem endereço salvo e sem pontos do cliente.
        logger.warning("checkout_projection_customer_context_failed", exc_info=True)
        return (), None, 0, None

    saved_addresses = tuple(
        address_projection(addr, reduced=reduced)
        for addr in context.saved_addresses
    )

    loyalty_balance_q = context.loyalty_balance_q
    loyalty_value_display: str | None = None
    if loyalty_balance_q > 0:
        loyalty_value_display = f"R$ {format_money(loyalty_balance_q)}"

    return (
        saved_addresses,
        context.preselected_address_id,
        loyalty_balance_q,
        loyalty_value_display,
    )


def _payment_methods(channel_ref: str) -> tuple[PaymentMethodOptionProjection, ...]:
    """Resolve channel payment methods from ChannelConfig."""
    from shopman.shop.config import ChannelConfig

    methods = ChannelConfig.for_channel(channel_ref).payment.available_methods

    return tuple(
        PaymentMethodOptionProjection(
            ref=m,
            label=payment_method_label(m),
            is_default=(i == 0),
        )
        for i, m in enumerate(methods)
    )


def _delivery_tax_id_prefill(*, customer_info, reduced: bool):
    """O CPF/CNPJ que já vem no campo da nota da entrega.

    Sessão que só conhece o número não vê documento. Se a leitura quebrar, o
    campo vem vazio e a pessoa digita: o pedido não depende do pré-preenchimento.
    """
    from shopman.shop.projections.delivery_fiscal import DeliveryTaxIdPrefill, delivery_tax_id_prefill

    if customer_info is None or reduced:
        return DeliveryTaxIdPrefill()
    try:
        return delivery_tax_id_prefill(customer_info.subject_id)
    except Exception:
        logger.warning("checkout_projection_delivery_tax_id_prefill_failed", exc_info=True)
        return DeliveryTaxIdPrefill()


def _payment_constraints() -> dict:
    """Provider-test capabilities resolved from the effective runtime adapter."""
    from shopman.shop.projections.payment_constraints import payment_constraints_payload

    return payment_constraints_payload()


def _checkout_actions(
    policy: ChannelCapabilities,
    *,
    cart: CartProjection,
    is_authenticated: bool,
    requires_authentication: bool,
) -> tuple[Action, ...]:
    auth_blocked = requires_authentication and not is_authenticated
    cart_checkout = next((action for action in cart.actions if action.ref == "checkout"), None)
    cart_allowed = cart_checkout is not None and cart_checkout.enabled
    enabled = policy.can_checkout and cart_allowed and not cart.is_empty and not auth_blocked
    reason = ""
    if cart.is_empty:
        reason = resolve_copy("CART_CHECKOUT_BLOCK_EMPTY", moment="*", audience="*").message or "Sacola vazia."
    elif auth_blocked:
        reason = "Entre por telefone para continuar."
    elif not cart_allowed:
        reason = (cart_checkout.reason if cart_checkout else "") or "Revise a sacola antes de finalizar."
    elif not policy.can_checkout:
        reason = (
            resolve_copy("CART_CHECKOUT_BLOCK_CHANNEL", moment="*", audience="*").message
            or "Checkout indisponível para este canal."
        )

    return (
        Action(
            ref="checkout",
            kind="mutation",
            label=(resolve_copy("CHECKOUT_CONFIRM_CTA", moment="*", audience="*").title or "Enviar pedido"),
            priority="primary",
            enabled=enabled,
            reason=reason,
            method="POST",
            href="/api/v1/checkout/",
            payload_schema={
                "required": ["name", "phone", "fulfillment_type", "payment_method"],
                "optional": [
                    "delivery_address",
                    "saved_address_id",
                    "delivery_time_slot",
                    "notes",
                    "use_loyalty",
                ],
            },
            idempotency="required",
        ),
    )


def _checkout_copy() -> CheckoutCopyProjection:
    """Textos do checkout resolvidos do registro omotenashi (admin-configurável)."""
    def title(key: str) -> str:
        return (resolve_copy(key, moment="*", audience="*").title or "").strip()

    def message(key: str) -> str:
        return (resolve_copy(key, moment="*", audience="*").message or "").strip()

    return CheckoutCopyProjection(
        when_required=message("CHECKOUT_WHEN_REQUIRED"),
        switch_account_title=title("CHECKOUT_SWITCH_ACCOUNT_TITLE"),
        switch_account_message=message("CHECKOUT_SWITCH_ACCOUNT_MESSAGE"),
        switch_account_confirm=title("CHECKOUT_SWITCH_ACCOUNT_CONFIRM_CTA"),
        switch_account_keep=title("CHECKOUT_SWITCH_ACCOUNT_KEEP_CTA"),
        loyalty_savings_prefix=message("CHECKOUT_LOYALTY_SAVINGS_PREFIX"),
    )


def _requires_authentication(channel_ref: str) -> bool:
    """Storefront checkout currently requires a phone-authenticated customer."""
    return channel_ref == _DEFAULT_CHANNEL_REF


def _auth_action() -> Action:
    return Action(
        ref="checkout_login",
        kind="link",
        label="Entrar por telefone",
        priority="primary",
        href="/login?next=/checkout",
        idempotency="none",
    )


def _pickup_slots(
    cart: CartProjection,
    *,
    delivery_date: str = "",
    channel_ref: str | None = None,
) -> tuple[tuple[PickupSlotProjection, ...], str | None, str]:
    """Os horários de retirada da data pedida, anotados para o carrinho.

    A grade é a de ``fulfillment_window`` (meia hora hoje, turno na encomenda),
    a mesma da entrega, conferida no commit por ``validate_pickup_slot_selection``.
    """
    try:
        from shopman.storefront.services.pickup_slots import annotate_slots_for_checkout

        ctx = annotate_slots_for_checkout(
            [item.sku for item in cart.items], delivery_date=delivery_date, channel_ref=channel_ref,
            on_lot=_on_lot(cart), cart_lines=[(item.sku, item.qty) for item in cart.items],
        )
    except Exception:
        # Sem grade não há horário a escolher, e o servidor recusaria qualquer um.
        logger.warning("checkout_projection_slots_failed", exc_info=True)
        return (), None, "canonical"
    slots = tuple(
        PickupSlotProjection(
            ref=str(s.get("ref") or ""),
            label=str(s.get("label") or ""),
            starts_at=str(s.get("starts_at") or ""),
            enabled=bool(s.get("enabled", True)),
            reason=str(s.get("reason") or ""),
            is_earliest=bool(s.get("is_earliest", False)),
        )
        for s in ctx.get("pickup_slots") or []
    )
    return slots, ctx.get("earliest_slot_ref"), str(ctx.get("grid") or "canonical")


def _delivery_windows(
    cart: CartProjection,
    *,
    delivery_date: str = "",
    channel_ref: str | None = None,
) -> tuple[tuple[PickupSlotProjection, ...], str | None]:
    """As janelas de entrega da data pedida (hoje, sem data), anotadas para o carrinho.

    A grade é a de ``fulfillment_window.delivery_windows_for``, a que a concierge
    oferece e que o commit confere; a anotação (janela apagada com o motivo,
    "X sai às 12:00") é a mesma da retirada. A leitura passa pelo serviço da
    loja, como a da retirada: a apresentação não importa ``shop.services``.
    """
    try:
        from shopman.storefront.services.pickup_slots import annotate_delivery_windows_for_checkout

        context = annotate_delivery_windows_for_checkout(
            [item.sku for item in cart.items], delivery_date=delivery_date, channel_ref=channel_ref,
            on_lot=_on_lot(cart), cart_lines=[(item.sku, item.qty) for item in cart.items],
        )
    except Exception:
        # Sem grade não há janela a escolher, e o servidor recusaria qualquer
        # uma: a tela precisa saber que a leitura falhou, não só ver a lista vazia.
        logger.warning("checkout_projection_delivery_windows_failed", exc_info=True)
        return (), None
    earliest = context.get("earliest_ref") or None
    windows = tuple(
        PickupSlotProjection(
            ref=str(window.get("ref") or ""),
            label=str(window.get("label") or ""),
            starts_at=str(window.get("starts_at") or ""),
            enabled=bool(window.get("enabled", True)),
            reason=str(window.get("reason") or ""),
            is_earliest=str(window.get("ref") or "") == earliest,
        )
        for window in context.get("windows") or []
    )
    return windows, earliest


def _on_lot(cart: CartProjection) -> list[str]:
    """As linhas reservadas contra o lote que ainda não fechou: a mesma leitura da sacola (#5417)."""
    return [item.sku for item in cart.items if item.is_awaiting_confirmation]


def _shop_today_iso() -> str:
    try:
        return checkout_projection.shop_today().isoformat()
    except Exception:
        # O checkout sai sem o dia de hoje da loja.
        logger.warning("checkout_projection_shop_today_failed", exc_info=True)
        return ""


_WEEKDAYS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")


def _acceptance_when(window: checkout_projection.AcceptanceWindow, *, today) -> str:
    """Até quando a loja confirma, do jeito que a frase diz.

    Com o prazo inteiro no expediente em curso: "em até 5 minutos". Fora disso
    (casa fechada, ou o fechamento chega antes do fim do prazo), o instante em
    que ele vence: "até amanhã, quinta, às 10h". "Em até 60 minutos" seria
    mentira para quem pede às 23h.
    """
    from datetime import timedelta

    from django.utils import timezone
    from shopman.utils.formatting import format_clock

    if window.runs_now:
        unit = "minuto" if window.minutes == 1 else "minutos"
        return f"em até {window.minutes} {unit}"
    deadline = timezone.localtime(window.deadline)
    day = deadline.date()
    weekday = _WEEKDAYS[day.weekday()]
    if day == today:
        day_label = "hoje"
    elif day == today + timedelta(days=1):
        day_label = f"amanhã, {weekday}"
    else:
        day_label = f"{weekday}, {day:%d/%m}"
    article = "à" if deadline.hour == 1 else "às"
    return f"até {day_label}, {article} {format_clock(deadline)}"


def _money_notices(
    channel_ref: str,
    payment_methods: tuple[PaymentMethodOptionProjection, ...],
    requested_date: str,
    *,
    now=None,
) -> tuple[PaymentMoneyNoticeProjection, ...]:
    """A frase do dinheiro, por forma de pagamento (plano EXCELENCIA-STOREFRONT, P1-06).

    Antes de "Enviar pedido" a cliente não lia que paga agora, que a loja
    confere em seguida, nem que o valor volta se a loja não confirmar. A frase
    só existe na loja que cobra ao pedir (``payment.timing == "at_commit"``,
    ADR-036) e que tem prazo de aceite a prometer: o Pix é pago no pedido e
    volta inteiro; o cartão é só reservado e a cobrança é o aceite.
    """
    from datetime import date

    from django.utils import timezone

    from shopman.shop.config import ChannelConfig

    # Fora de qualquer ``try``: canal sem configuração é defeito de instância e
    # falha gritando, nunca vira "sem frase" em silêncio.
    if ChannelConfig.for_channel(channel_ref).payment.timing != "at_commit":
        return ()
    try:
        order_date = date.fromisoformat(requested_date) if requested_date else None
    except ValueError:  # silêncio-deliberado: data ilegível no rascunho; sem data não há prazo a prometer
        return ()
    moment = now or timezone.now()
    window = checkout_projection.acceptance_window(channel_ref, order_date=order_date, now=moment)
    if window is None:
        return ()
    when = _acceptance_when(window, today=timezone.localdate(moment))
    texts = {
        "pix": (
            f"Você paga agora, pelo Pix. A loja confirma o pedido {when}; "
            "se não confirmar, o valor volta inteiro para a mesma conta."
        ),
        "card": (
            "O valor fica reservado no cartão agora e só é cobrado quando a loja "
            f"confirmar o pedido, {when}. Se não confirmar, a reserva é desfeita e "
            "nada é cobrado."
        ),
    }
    return tuple(
        PaymentMoneyNoticeProjection(method=method.ref, text=texts[method.ref])
        for method in payment_methods
        if method.ref in texts
    )


def _delivery_date_from_context(request: HttpRequest, delivery_date: str | None) -> str:
    if delivery_date is not None:
        return str(delivery_date or "").strip()
    try:
        return str(request.GET.get("delivery_date") or request.POST.get("delivery_date") or "").strip()
    except Exception:
        # O checkout esquece a data que o cliente escolheu.
        logger.warning("checkout_projection_delivery_date_failed", exc_info=True)
        return ""


def _shop_config() -> tuple[int, list, str]:
    """Return (max_preorder_days, closed_dates, support_whatsapp_url)."""
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        if shop:
            defaults = shop.defaults or {}
            return (
                int(defaults.get("max_preorder_days", 30)),
                defaults.get("closed_dates", []),
                shop.whatsapp_url,
            )
    except Exception:
        # Sem a config da loja, o calendário cai no padrão e ignora os dias
        # fechados: degradação que alguém precisa ver.
        logger.warning("checkout_projection_shop_config_failed", exc_info=True)
    return 30, [], ""


__all__ = [
    "CheckoutProjection",
    "build_checkout",
]
