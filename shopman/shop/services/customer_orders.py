"""Customer-facing order reads and mutations.

Storefront and API surfaces should use this module instead of importing
Orderman, Guestman, or Offerman models directly.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.orderman.exceptions import DirectiveTerminalError, DirectiveTransientError

from shopman.shop.services import payment as payment_service
from shopman.shop.services.payment_status import charge_was_tried

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = frozenset({"new", "accepted", "preparing", "ready", "dispatched"})
# O pedido que chegou ao cliente: entregue (delivery) ou finalizado (retirada,
# balcão, e o fechamento depois da entrega). É o que o cliente avalia e o que a
# loja oferece repetir; pedido em andamento, cancelado ou devolvido fica de fora.
CONCLUDED_STATUSES = frozenset({"delivered", "completed"})
DEFAULT_CHANNEL_REF = "web"
ORDER_ACCESS_SESSION_KEY = "shopman_order_access_refs"
MAX_SESSION_ORDER_ACCESS_REFS = 20
#: Os pedidos que ESTE navegador abriu só pelo link do aviso (capacidade de pedido,
#: ``order_view_link``), com a revisão do link no momento da troca: ``{ref: rev}``.
#: Lista separada de propósito: acesso por capacidade não é o acesso de quem fez o
#: pedido neste navegador, e não pode virar ele (DEV-2026-093).
ORDER_CAPABILITY_SESSION_KEY = "shopman_order_capability_refs"

#: Os dois modos de acesso a um pedido. ``full``: staff, o navegador do checkout ou a
#: conta dona do pedido. ``capability``: só o link do aviso.
ACCESS_FULL = "full"
ACCESS_CAPABILITY = "capability"


def get_order(ref: str):
    """Return an order by ref or raise Http404."""
    from shopman.orderman.models import Order

    return get_object_or_404(Order, ref=ref)


def get_accessible_order(request, ref: str):
    """Return an order only when the current customer/session may see it."""
    order = get_order(ref)
    if request_can_access_order(request, order):
        return order
    logger.warning(
        "customer_order_access_denied order=%s user=%s",
        order.ref,
        getattr(getattr(request, "user", None), "pk", None),
    )
    raise Http404


def find_order(ref: str):
    """Return an order by ref, or None when it does not exist."""
    from shopman.orderman.models import Order

    return Order.objects.filter(ref=ref).first()


def grant_order_access(request, order_ref: str, *, via_capability: bool = False, link_rev: int = 0) -> None:
    """Bind an order ref to the current browser session after checkout/access-link.

    ``via_capability``: o acesso veio SÓ do link do aviso (``order_view_link``). Vai
    para a lista separada, com a revisão do link, e nunca para a lista de quem fez o
    pedido neste navegador. Não loga, não cria usuário: é uma linha na sessão anônima.
    """
    if not order_ref or not hasattr(request, "session"):
        return
    if via_capability:
        granted = dict(request.session.get(ORDER_CAPABILITY_SESSION_KEY) or {})
        granted.pop(str(order_ref), None)
        granted[str(order_ref)] = int(link_rev)
        # O mais antigo sai primeiro (dict mantém a ordem de inserção).
        request.session[ORDER_CAPABILITY_SESSION_KEY] = dict(list(granted.items())[-MAX_SESSION_ORDER_ACCESS_REFS:])
        request.session.modified = True
        return
    refs = [
        str(ref)
        for ref in (request.session.get(ORDER_ACCESS_SESSION_KEY) or [])
        if ref
    ]
    if order_ref in refs:
        refs.remove(order_ref)
    refs.append(str(order_ref))
    request.session[ORDER_ACCESS_SESSION_KEY] = refs[-MAX_SESSION_ORDER_ACCESS_REFS:]
    request.session.modified = True


def request_can_access_order(request, order) -> bool:
    """Return True for staff, same checkout session, matching customer, or the order link."""
    return order_access_mode(request, order) is not None


def order_access_mode(request, order) -> str | None:
    """Como este pedido abre para esta requisição: ``full``, ``capability`` ou ``None``.

    ``full`` vence sempre: quem fez o pedido neste navegador, a conta dona dele ou o
    staff. ``capability`` é só o link do aviso, revalidado a cada pedido (revogar ou
    passar da validade fecha na hora, mesmo para quem já tinha trocado o selo).
    """
    user = getattr(request, "user", None)
    if getattr(user, "is_staff", False) or getattr(user, "is_superuser", False):
        return ACCESS_FULL
    if _session_can_access_order(request, order.ref):
        return ACCESS_FULL
    if customer_can_access_order(getattr(request, "customer", None), order):
        return ACCESS_FULL
    if _capability_session_can_access_order(request, order):
        return ACCESS_CAPABILITY
    return None


def get_accessible_order_with_mode(request, ref: str):
    """``(pedido, modo)`` quando esta requisição pode ver o pedido; senão ``Http404``."""
    order = get_order(ref)
    mode = order_access_mode(request, order)
    if mode is not None:
        return order, mode
    logger.warning(
        "customer_order_access_denied order=%s user=%s",
        order.ref,
        getattr(getattr(request, "user", None), "pk", None),
    )
    raise Http404


def grant_order_capability(request, ref: str, cap: str) -> bool:
    """Troca o selo do link do aviso por acesso deste navegador a ESTE pedido.

    Selo inválido, adulterado, vencido, revogado ou de outro pedido: ``False``, sem
    dizer qual (a API responde o mesmo 404 de pedido inexistente). Nunca loga ninguém.
    """
    from shopman.shop.services import order_view_link

    order = find_order(str(ref or ""))
    if order is None or not order_view_link.verify(order, cap):
        logger.warning("customer_order_capability_refused order=%s", ref)
        return False
    grant_order_access(request, order.ref, via_capability=True, link_rev=order_view_link.link_rev(order))
    return True


def user_can_access_order(user, order) -> bool:
    """Return True when a Django user may subscribe/read an order channel."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_staff", False) or getattr(user, "is_superuser", False):
        return True
    customer_ref, phone = _customer_identity_from_user(user)
    return order_matches_customer_identity(order, customer_ref=customer_ref, phone=phone)


def customer_can_access_order(customer_info, order) -> bool:
    """Return True when request.customer matches the order's sealed identity."""
    if customer_info is None:
        return False
    customer_ref, phone = _customer_identity_from_info(customer_info)
    return order_matches_customer_identity(order, customer_ref=customer_ref, phone=phone)


def order_matches_customer_identity(
    order,
    *,
    customer_ref: str | None = None,
    phone: str | None = None,
) -> bool:
    """Compare order identity without exposing whether the ref exists.

    Avalia a MESMA regra do histórico e da projeção do cliente
    (``customer_identity_filter``) sobre este pedido, no banco: pedido com dono
    declarado só abre pelo ref; telefone só abre pedido sem dono (OC-02, X7).
    """
    pk = getattr(order, "pk", None)
    if pk is None:
        return False
    identity = customer_identity_filter(customer_ref=customer_ref, phone=phone)
    if identity is None:
        return False
    return type(order)._default_manager.filter(pk=pk).filter(identity).exists()


def active_order_count_for_customer(
    *,
    customer_ref: str | None = None,
    phone: str | None = None,
) -> int:
    """Count active orders for the authenticated customer identity."""
    from shopman.orderman.models import Order

    identity = customer_identity_filter(customer_ref=customer_ref, phone=phone)
    if identity is None:
        return 0
    return Order.objects.filter(identity, status__in=ACTIVE_STATUSES).distinct().count()


def active_order_count_for_phone(phone: str) -> int:
    """Count active orders for the customer phone used by account badges."""
    return active_order_count_for_customer(phone=phone)


def order_count_for_customer(
    *,
    customer_ref: str | None = None,
    phone: str | None = None,
) -> int:
    """Count every order (any status) for the authenticated customer identity."""
    from shopman.orderman.models import Order

    identity = customer_identity_filter(customer_ref=customer_ref, phone=phone)
    if identity is None:
        return 0
    return Order.objects.filter(identity).distinct().count()


def last_reorder_context(*, customer_uuid, min_days: int) -> tuple[str | None, list[dict]]:
    """Return the last CONCLUDED order ref and its items for the reorder offer.

    Só pedido concluído (``CONCLUDED_STATUSES``): o que ainda está em andamento já
    aparece na faixa do pedido, e oferecer repeti-lo logo abaixo seria repetir o
    pedido que está a caminho (#3560). Cancelado e devolvido também não voltam
    aqui; o pedido vencido sem pagamento tem caminho próprio (``repeat_order``).
    """
    try:
        from shopman.guestman.services import customer as customer_service

        customer = customer_service.get_by_uuid(str(customer_uuid))
    except Exception:
        logger.warning("reorder_customer_lookup_failed customer_uuid=%s", customer_uuid, exc_info=True)
        return None, []

    if customer is None:
        logger.debug("reorder_customer_not_found customer_uuid=%s", customer_uuid)
        return None, []

    try:
        from shopman.orderman.models import Order

        identity = customer_identity_filter(customer_ref=customer.ref, phone=customer.phone)
        if identity is None:
            return None, []

        last = (
            Order.objects.filter(identity, status__in=CONCLUDED_STATUSES)
            .distinct()
            .order_by("-created_at")
            .prefetch_related("items")
            .first()
        )
    except Exception:
        logger.warning("reorder_order_lookup_failed customer_ref=%s", customer.ref, exc_info=True)
        return None, []

    if not last:
        logger.debug("reorder_no_previous_order customer_ref=%s", customer.ref)
        return None, []

    days_since = (timezone.now() - last.created_at).days
    if min_days > 0 and days_since < min_days:
        logger.debug(
            "reorder_previous_order_too_recent order_ref=%s days_since=%s min_days=%s",
            last.ref,
            days_since,
            min_days,
        )
        return None, []

    return last.ref, _reorder_display_items(last)


def _reorder_display_items(order) -> list[dict]:
    """Return display-safe reorder item rows for the compact home CTA."""
    order_items = list(order.items.all())
    if not order_items:
        return _named_snapshot_items((order.snapshot or {}).get("items") or [])

    product_names: dict[str, str] = {}
    skus = {item.sku for item in order_items if item.sku}
    if skus:
        try:
            from shopman.offerman.models import Product

            product_names = dict(
                Product.objects.filter(sku__in=skus).values_list("sku", "name")
            )
        except Exception:
            logger.warning("reorder_product_name_lookup_failed order=%s", order.ref, exc_info=True)

    rows: list[dict] = []
    for item in order_items:
        name = (item.name or "").strip() or product_names.get(item.sku, "").strip()
        if not name:
            continue
        rows.append(
            {
                "sku": item.sku,
                "name": name,
                "qty": item.qty,
                "unit_price_q": item.unit_price_q,
                "line_total_q": item.line_total_q,
            }
        )
    return rows


def _named_snapshot_items(items: list[dict]) -> list[dict]:
    rows: list[dict] = []
    for item in items:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        rows.append({**item, "name": name})
    return rows


def lock_customer_order(order_ref: str):
    from shopman.orderman.models import Order
    return Order.objects.select_for_update().get(ref=order_ref)


def can_rate(order) -> bool:
    """Return whether the customer may submit the order's first rating."""
    if order.status not in CONCLUDED_STATUSES:
        return False
    data = order.data if isinstance(order.data, dict) else {}
    rating = data.get("customer_rating")
    return not (isinstance(rating, dict) and rating.get("rating"))


def save_customer_rating(order, *, rating: int, comment: str) -> None:
    from django.db import transaction
    from shopman.orderman.models import Order
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        data = dict(locked.data or {})
        data["customer_rating"] = {"rating": rating, "comment": comment[:500], "submitted_at": timezone.now().isoformat(), "source": "storefront_nuxt"}
        locked.data = data
        locked.save(update_fields=["data"])
        order.data = data


def get_payment_status(order) -> str | None:
    """Return the canonical payment status for an order."""
    return payment_service.get_payment_status(order)


def resolve_payment_timeout_if_due(order) -> bool:
    """Cancel an unpaid digital order when its displayed payment deadline passed."""
    from shopman.orderman.models import Order

    if _resolve_payment_timeout_directive_if_due(order):
        return True

    payment = (order.data or {}).get("payment") or {}
    method = str(payment.get("method") or "").lower()
    if method not in {"pix", "card"}:
        return False
    if order.status not in {Order.Status.NEW, Order.Status.ACCEPTED}:
        return False

    expires_at = _parse_payment_deadline(payment.get("expires_at"))
    if not expires_at or timezone.now() < expires_at:
        return False

    status = str(get_payment_status(order) or payment.get("status") or "").lower()
    if status == "unknown" or payment_service.has_sufficient_captured_payment(order) is True:
        return False
    if method == "card" and status == "authorized":
        return False

    # Última linha contra webhook perdido: perguntar ao gateway antes de cancelar
    # um pedido digital possivelmente pago — PIX e cartão. Incerto = não cancelar
    # nesta rodada; ``authorized`` (cartão em ``requires_capture``) idem.
    gateway_state = payment_service.settle_from_gateway(order)
    if gateway_state != "unpaid":
        if gateway_state == "paid":
            order.refresh_from_db()
        return False

    from shopman.shop.services import payment_status
    from shopman.shop.services.cancellation import cancel

    # O pedido cancela antes da cobrança: a cobrança morre no ``on_cancelled``.
    # A ordem inversa deixava o Pix pago no limite sem dono (o porquê está em
    # ``handlers/payment_timeout``).
    # Um aviso só ao cliente: o ``order_cancelled`` do lifecycle, com a frase do
    # prazo vencido (mesmo caminho de ``handlers/payment_timeout``).
    cancelled = cancel(
        order,
        reason="payment_timeout",
        actor="payment.timeout",
        extra_data={
            "payment_timeout_at": timezone.now().isoformat(),
            "cancellation_reason_key": payment_status.deadline_reason_key(order),
        },
        expected_unpaid_intent_ref=str(payment.get("intent_ref") or ""),
    )
    if cancelled:
        order.refresh_from_db()
    return cancelled


def resolve_confirmation_timeout_if_due(order) -> bool:
    """Resolve an overdue store-confirmation timeout without requiring a worker."""
    from shopman.shop.directives import CONFIRMATION_TIMEOUT
    from shopman.shop.handlers.confirmation import ConfirmationTimeoutHandler

    return _resolve_due_directive_for_order(
        order,
        topic=CONFIRMATION_TIMEOUT,
        handler=ConfirmationTimeoutHandler(),
        log_name="confirmation_timeout",
    )


def resolve_delivery_auto_complete_if_due(order) -> bool:
    """Fecha um pedido em entrega vencido sem exigir o worker (resolve no acesso)."""
    from shopman.shop.directives import DELIVERY_AUTO_COMPLETE
    from shopman.shop.handlers.delivery_auto_complete import DeliveryAutoCompleteHandler

    return _resolve_due_directive_for_order(
        order,
        topic=DELIVERY_AUTO_COMPLETE,
        handler=DeliveryAutoCompleteHandler(),
        log_name="delivery_auto_complete",
    )


def _resolve_payment_timeout_directive_if_due(order) -> bool:
    from shopman.shop.directives import PAYMENT_TIMEOUT
    from shopman.shop.handlers.payment_timeout import PaymentTimeoutHandler

    return _resolve_due_directive_for_order(
        order,
        topic=PAYMENT_TIMEOUT,
        handler=PaymentTimeoutHandler(),
        log_name="payment_timeout",
    )


def _resolve_due_directive_for_order(order, *, topic: str, handler, log_name: str) -> bool:
    from shopman.orderman.claims import save_if_claimed
    from shopman.orderman.models import Directive

    now = timezone.now()
    with transaction.atomic():
        directive = (
            Directive.objects.select_for_update(skip_locked=True)
            .filter(
                topic=topic,
                status=Directive.Status.QUEUED,
                payload__order_ref=order.ref,
                available_at__lte=now,
            )
            .order_by("available_at", "id")
            .first()
        )
        if directive is None:
            return False
        directive.status = Directive.Status.RUNNING
        directive.attempts += 1
        directive.started_at = now
        directive.save(update_fields=["status", "attempts", "started_at", "updated_at"])
        attempts = directive.attempts

    try:
        handler.handle(message=directive, ctx={"actor": "customer_surface"})
        wrote = save_if_claimed(directive, attempts, now, {
            "status": Directive.Status.DONE, "error_code": "", "last_error": "",
        }, only_if_running=True)
        order.refresh_from_db()
        return wrote and directive.status == Directive.Status.DONE
    except DirectiveTerminalError as exc:
        logger.warning(
            "%s_terminal order=%s directive=%s error=%s",
            log_name,
            order.ref,
            directive.pk,
            exc,
        )
        directive.status = Directive.Status.FAILED
        directive.error_code = "terminal"
        directive.last_error = str(exc)[:500]
        save_if_claimed(directive, attempts, now, {
            "status": directive.status, "error_code": directive.error_code, "last_error": directive.last_error,
        })
        return False
    except DirectiveTransientError as exc:
        logger.warning(
            "%s_transient order=%s directive=%s error=%s",
            log_name,
            order.ref,
            directive.pk,
            exc,
        )
        directive.status = Directive.Status.QUEUED
        directive.error_code = "transient"
        directive.available_at = timezone.now() + timedelta(seconds=30)
        directive.last_error = str(exc)[:500]
        save_if_claimed(directive, attempts, now, {
            "status": directive.status, "error_code": directive.error_code,
            "available_at": directive.available_at, "last_error": directive.last_error,
        })
        return False
    except Exception as exc:
        logger.exception("%s_failed order=%s directive=%s", log_name, order.ref, directive.pk)
        directive.status = Directive.Status.QUEUED
        directive.error_code = "transient"
        directive.available_at = timezone.now() + timedelta(seconds=30)
        directive.last_error = str(exc)[:500]
        save_if_claimed(directive, attempts, now, {
            "status": directive.status, "error_code": directive.error_code,
            "available_at": directive.available_at, "last_error": directive.last_error,
        })
        return False


def payment_is_due(order) -> bool:
    """Return True when the order still owes money the customer must complete.

    The single predicate for "does this order owe money now?" — consumed by the
    tracking promise cascade, the conversational surface, and the storefront API.
    Invariant (``test_invariants``): ``payment_is_due(order) ⇒ status ∈ {new,
    accepted}``, so a due payment never competes with preparing/dispatch.
    """
    payment = (order.data or {}).get("payment") or {}
    method = str(payment.get("method") or "").lower()
    if method not in {"pix", "card"}:
        return False
    # ``new`` deve pagamento quando a cobrança já nasceu: é o cartão (e o Pix)
    # da loja online, que cobra ao pedir. Enquanto este filtro aceitava só
    # ``accepted``, o acompanhamento mostrava "Pague com cartão" e mandava
    # ``payment_due=false`` para a mesma tela, que então nunca conferia o
    # pagamento na volta do Stripe (beta 06/11, F1). Sem cobrança tentada,
    # ``new`` ainda não deve nada (o Pix cobrado depois do aceite). Tentada e
    # falhada, deve: sem isto a tela comemorava um pedido sem Pix nenhum.
    if order.status not in {"new", "accepted"}:
        return False
    if order.status == "new" and not charge_was_tried(order):
        return False
    expires_at = _parse_payment_deadline(payment.get("expires_at"))
    if expires_at and timezone.now() >= expires_at:
        return False

    status = str(get_payment_status(order) or payment.get("status") or "").lower()
    if payment_service.has_sufficient_captured_payment(order) is True:
        return False
    if method == "card" and status == "authorized":
        return False
    return True


def _parse_payment_deadline(value) -> datetime | None:
    if not value:
        return None
    dt = parse_datetime(str(value))
    if dt is None:
        try:
            dt = datetime.fromisoformat(str(value))
        except ValueError:
            # O prazo do pagamento gravado não se lê: o pedido fica sem prazo.
            logger.warning("customer_orders.payment_deadline_unreadable raw=%r", value)
            return None
    if not timezone.is_aware(dt):
        return timezone.make_aware(dt)
    return dt


def ensure_payment_intent(order) -> bool:
    """Ensure a digital payment order has a Payman intent before payment UI.

    A cobrança nasce no lifecycle (commit ou aceite). Isto é a recuperação do
    que o lifecycle não conseguiu fechar, e é COMANDO: roda no POST
    ``orders/<ref>/payment/check/`` do acompanhamento (e na captura simulada),
    nunca numa leitura. ``payment_service.initiate`` is idempotent and remains
    the only writer.
    """
    from shopman.shop.policies.waitlist_charge import charge_waits_for_the_queue
    from shopman.shop.services import waitlist

    payment = (order.data or {}).get("payment") or {}
    method = str(payment.get("method") or "").lower()
    if method not in {"pix", "card"}:
        return False
    # A vaga na fila da fornada passou: o pão já é de outra pessoa, e a loja disse
    # que nada foi cobrado. Relê o pedido, e o que vem abaixo vale para o de agora.
    if waitlist.drop_released_charge(order):
        return False
    if order.status in order.get_terminal_statuses():
        # Pedido morto (cancelado, concluído, devolvido) não ganha cobrança. Sem
        # esta porta, o Pix de um pedido recusado antes do aceite nascia na
        # primeira conferência da tela: um QR pagável na Efí para um pedido que
        # ninguém vai entregar.
        return False
    payment = (order.data or {}).get("payment") or {}
    if payment.get("intent_ref"):
        if payment.get("checkout_url") if method != "pix" else (payment.get("copy_paste") or payment.get("qr_code")):
            return True
        # Efí persists the intent/txid before fetching the QR. The payment
        # check of the tracking screen is the recovery trigger for that partial
        # creation; an intent_ref by itself is not a payable artifact and must
        # not be reported as ready.
        payment_service.initiate(order)
        if waitlist.drop_released_charge(order):
            return False
        refreshed = (order.data or {}).get("payment") or {}
        return bool(
            refreshed.get("intent_ref")
            and (refreshed.get("checkout_url") or refreshed.get("copy_paste") or refreshed.get("qr_code"))
        )
    # A fila da fornada de hoje cobra na confirmação da vaga (política da casa,
    # 28/08/2026). A conferência da tela é recuperação do que o lifecycle não
    # fechou, não um segundo caminho: o que o commit segurou ela não cria.
    if charge_waits_for_the_queue(order):
        return False
    if method == "pix" and not _payment_can_start(order):
        return False

    payment_service.initiate(order)
    # A vaga pode ter passado enquanto o gateway respondia.
    if waitlist.drop_released_charge(order):
        return False
    return bool(((order.data or {}).get("payment") or {}).get("intent_ref"))


def _payment_can_start(order) -> bool:
    if order.status != "new":
        return True
    from shopman.shop.config import ChannelConfig

    cfg = ChannelConfig.for_channel(order.channel_ref)
    return cfg.payment.timing != "post_commit"


def switch_declined_card_to_pix(order) -> bool:
    """O cliente troca o cartão recusado por Pix no acompanhamento (beta 06/11, F3)."""
    return payment_service.switch_declined_card_to_pix(order, actor="customer")


def mock_confirm_payment(order) -> bool:
    """Drive the local mock payment confirmation flow."""
    return payment_service.mock_confirm(order)


def is_cancelled(order) -> bool:
    return order.status == "cancelled"


def can_cancel(order) -> bool:
    return payment_service.can_cancel(order)


@transaction.atomic
def cancel(order, *, actor: str = "customer.self_cancel") -> bool:
    """O autocancelamento do cliente: a mesma política (``can_cancel``) para todo caminho.

    ``actor`` diz por onde o cliente pediu: o site (``customer.self_cancel``) ou a
    Concierge no WhatsApp (``concierge``), que cancela só quando o próprio cliente
    poderia cancelar pelo site, e a pedido dele.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services.cancellation import cancel as cancel_order

    # A régua decide sob o lock da linha do pedido: se a cozinha começou o
    # preparo no mesmo instante, quem chegou primeiro vence, e o cancelamento
    # recusado não cobra, não devolve e não cancela pela metade.
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    payment_service.lock_order_payment(order)
    if not payment_service.can_cancel(order):
        return False
    # ``customer_requested`` vira o motivo ``customer_request`` (``cancel_reasons``).
    cancelled = cancel_order(order, reason="customer_requested", actor=actor)
    if cancelled:
        # Depois do commit: o estorno do lifecycle já rodou e o aviso diz o que
        # aconteceu com o dinheiro, não o que vai acontecer.
        transaction.on_commit(lambda: _tell_orders_the_customer_cancelled(order.ref))
    return cancelled


#: Aviso informativo ao Gestor: o cliente cancelou sozinho antes do preparo.
SELF_CANCELLED_ALERT_TYPE = "customer_self_cancelled"


def self_cancelled_message(order_ref: str, money) -> str:
    """"Cliente cancelou NB-… antes do preparo. Devolução de R$ X feita no Pix."

    Só dado operacional: nada que o cliente escreveu entra no aviso.
    """
    from shopman.utils.monetary import format_money

    head = f"O cliente cancelou o pedido {order_ref} antes do preparo."
    if money is None:
        return head
    amount = f"R$ {format_money(money.amount_q)}"
    where = "no Pix" if money.method == "pix" else "no cartão"
    if money.outcome == "refunded":
        return f"{head} Devolução de {amount} feita {where}."
    if money.outcome == "refund_requested":
        return f"{head} Devolução de {amount} pedida {where}; confira no pedido se ela fechou."
    if money.outcome == "card_hold_released":
        return f"{head} A reserva do cartão foi desfeita; nada foi cobrado."
    return f"{head} Nada tinha sido cobrado."


def _tell_orders_the_customer_cancelled(order_ref: str) -> None:
    from shopman.orderman.models import Order

    from shopman.shop.adapters import alert as alert_adapter

    try:
        order = Order.objects.get(ref=order_ref)
        alert_adapter.create(
            SELF_CANCELLED_ALERT_TYPE,
            "info",
            self_cancelled_message(order.ref, payment_service.cancelled_money(order)),
            order_ref=order.ref,
            audience="orders",
        )
    except Exception:
        logger.exception("customer_orders.self_cancel_alert_failed order=%s", order_ref)


def confirm_received(order) -> bool:
    """Customer confirms a dispatched delivery arrived → mark delivered."""
    from shopman.shop.services import operator_orders

    return operator_orders.confirm_received(order, actor="customer.self_confirm")



def add_reorder_items(
    request,
    order,
    *,
    cart_service=None,
    channel_ref: str = DEFAULT_CHANNEL_REF,
) -> list[str]:
    """Add previous order items to the cart and return display names skipped."""
    from shopman.shop import product_options
    from shopman.shop.services.cart import CartUnavailableError

    if cart_service is None:
        msg = "cart_service is required for customer reorder mutations"
        raise ValueError(msg)

    skipped: list[str] = []

    for item in order.items.all():
        # A taxa de entrega é cobrança gravada como linha do pedido, não
        # mercadoria: não se repete e não vira "ficou de fora" para o cliente.
        if item.sku == "__DELIVERY_FEE__" or (item.meta or {}).get("type") == "delivery_fee":
            continue
        product = _sellable_product(item.sku)
        if product is None:
            # O cliente lê o nome do que pediu, nunca o SKU.
            skipped.append(item.name or item.sku)
            continue

        price_q = _price_q(product, channel_ref=channel_ref, qty=item.qty)
        try:
            # A escolha do pedido de antes (sabor, adicionais) volta como
            # ``[{group, ref}]`` e é conferida contra o cadastro de AGORA: opção
            # que saiu ou está fora recusa, e o item volta como "não deu".
            cart_service.add_item(
                request,
                sku=item.sku,
                qty=int(item.qty),
                unit_price_q=price_q,
                name=product.name,
                options=product_options.selection_of(product_options.line_options(item)),
            )
        except (CartUnavailableError, product_options.OptionSelectionError):
            skipped.append(product.name or item.sku)
        except Exception:
            logger.warning("reorder_add_item_failed order=%s sku=%s", order.ref, item.sku, exc_info=True)
            raise

    return skipped


def _sellable_product(sku: str):
    from shopman.offerman.models import Product

    product = Product.objects.filter(sku=sku, is_published=True).first()
    if product and product.is_sellable:
        return product
    return None


def _session_can_access_order(request, order_ref: str) -> bool:
    if not hasattr(request, "session"):
        return False
    return str(order_ref) in {
        str(ref)
        for ref in (request.session.get(ORDER_ACCESS_SESSION_KEY) or [])
        if ref
    }


def _capability_session_can_access_order(request, order) -> bool:
    if not hasattr(request, "session"):
        return False
    granted = request.session.get(ORDER_CAPABILITY_SESSION_KEY) or {}
    if not isinstance(granted, dict) or str(order.ref) not in granted:
        return False
    from shopman.shop.services import order_view_link

    try:
        rev = int(granted[str(order.ref)])
    except (TypeError, ValueError):  # silêncio-deliberado: selo ilegível na sessão nega o acesso
        return False
    return rev == order_view_link.link_rev(order) and order_view_link.is_within_validity(order)


def _customer_identity_from_info(customer_info) -> tuple[str | None, str | None]:
    customer_ref = None
    try:
        from shopman.shop.projections.customer_context import customer_ref_by_uuid

        customer_ref = customer_ref_by_uuid(customer_info.subject_id)
    except Exception:
        logger.warning(
            "customer_order_access_customer_ref_lookup_failed customer_uuid=%s",
            getattr(customer_info, "uuid", None),
            exc_info=True,
        )
    return customer_ref, getattr(customer_info, "phone", None)


def _customer_identity_from_user(user) -> tuple[str | None, str | None]:
    try:
        from shopman.doorman.models import CustomerUser
        from shopman.guestman.models import Customer

        link = CustomerUser.objects.filter(user=user).first()
        if link is None:
            return None, None
        customer = Customer.objects.filter(uuid=link.customer_id, is_active=True).first()
        if customer is None:
            return None, None
        return customer.ref, customer.phone
    except Exception:
        logger.warning(
            "customer_order_access_user_lookup_failed user=%s",
            getattr(user, "pk", None),
            exc_info=True,
        )
        return None, None


#: Handles de pedido que SÃO o telefone de quem pediu.
PHONE_HANDLE_TYPES: tuple[str, ...] = ("phone", "whatsapp")


def _blank_json_key(path: str) -> Q:
    """A chave ``path`` de ``Order.data`` está ausente, nula ou vazia."""
    return Q(**{f"data__{path}__isnull": True}) | Q(**{f"data__{path}": None}) | Q(**{f"data__{path}": ""})


def _without_declared_owner() -> Q:
    """Pedido sem dono declarado: nem ``customer_ref`` nem ``customer.ref``."""
    return _blank_json_key("customer_ref") & _blank_json_key("customer__ref")


def _phone_variants(phone: str) -> list[str]:
    """As grafias com que o mesmo telefone pode estar gravado no pedido.

    E.164 (``+5543...``), a mesma sem o ``+`` e a forma recebida.
    """
    raw = str(phone).strip()
    try:
        from shopman.utils.phone import normalize_phone

        normalized = normalize_phone(raw)
    except Exception:
        logger.debug("customer_orders._phone_variants degraded; using raw phone", exc_info=True)
        normalized = ""
    variants = (normalized, normalized.lstrip("+"), raw)
    return [value for value in dict.fromkeys(variants) if value]


def customer_identity_filter(
    *,
    customer_ref: str | None = None,
    phone: str | None = None,
):
    """A regra única de titularidade de pedido do cliente (OC-02, X7).

    - Pedido com dono declarado (``data["customer_ref"]`` ou
      ``data["customer"]["ref"]``) só casa pelo ``customer_ref``.
    - Telefone só casa pedido SEM dono declarado (convidado), pelo handle de
      telefone ou pelo telefone gravado no pedido. Operadora recicla número:
      quem herda o número não herda os pedidos de quem tinha dono.

    Casamento individual (``order_matches_customer_identity``), histórico,
    contagens e projeção do cliente usam esta função; não reescreva a regra.
    Devolve ``None`` quando não há identidade nenhuma para casar.
    """
    query = Q()
    if customer_ref:
        query |= Q(data__customer_ref=customer_ref) | Q(data__customer__ref=customer_ref)
    phones = _phone_variants(phone) if phone else []
    if phones:
        by_phone = (
            Q(handle_type__in=PHONE_HANDLE_TYPES, handle_ref__in=phones)
            | Q(data__customer__phone__in=phones)
            | Q(data__customer_phone__in=phones)
        )
        query |= by_phone & _without_declared_owner()
    return query if query.children else None


def _price_q(product, *, channel_ref: str, qty=1) -> int:
    from shopman.offerman.service import CatalogService

    return CatalogService.unit_prices(
        [(product.sku, Decimal(str(qty or 1)))],
        listings=(channel_ref,),
        published_only=True,
    )[0]


__all__ = [
    "ACTIVE_STATUSES",
    "CONCLUDED_STATUSES",
    "ACCESS_CAPABILITY",
    "ACCESS_FULL",
    "ORDER_ACCESS_SESSION_KEY",
    "ORDER_CAPABILITY_SESSION_KEY",
    "active_order_count_for_customer",
    "active_order_count_for_phone",
    "add_reorder_items",
    "can_cancel",
    "can_rate",
    "cancel",
    "customer_can_access_order",
    "customer_identity_filter",
    "ensure_payment_intent",
    "get_accessible_order",
    "get_accessible_order_with_mode",
    "grant_order_capability",
    "order_access_mode",
    "find_order",
    "get_order",
    "get_payment_status",
    "grant_order_access",
    "is_cancelled",
    "last_reorder_context",
    "mock_confirm_payment",
    "order_count_for_customer",
    "order_matches_customer_identity",
    "payment_is_due",
    "resolve_confirmation_timeout_if_due",
    "resolve_payment_timeout_if_due",
    "request_can_access_order",
    "user_can_access_order",
]
