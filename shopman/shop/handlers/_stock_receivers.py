"""Stock receivers: materialization notifications and production-void cleanup."""

from __future__ import annotations

import logging
from datetime import timedelta

from django.utils import timezone
from shopman.orderman.exceptions import DirectiveTerminalError, DirectiveTransientError
from shopman.utils.formatting import format_clock

from shopman.shop import directives
from shopman.shop.directives import CART_ARRIVAL_NOTICE, PRODUCTION_SHORT_LOT
from shopman.shop.handlers._resilient import resilient_receiver

logger = logging.getLogger(__name__)


def _overbooked_holds_on_production_quants(product_ref, date):
    """Reservas que o cancelamento deixou SEM lastro, e só elas.

    Os quants de produção são compartilhados por todas as fornadas do mesmo
    SKU/data/posição (``StockMovements.receive`` faz get_or_create), e a ponte
    craftsman→stockman já subtraiu deles a contribuição da fornada cancelada.
    O que sobra de reserva acima do saldo é o que perdeu lastro: soltar isso e
    nada mais. Ficam de fora, por construção:

    - o estoque FÍSICO (quant sem ``target_date``) — a vitrine não mudou; a
      reserva de um pedido pago sobre ela continua valendo;
    - as reservas cobertas pelas outras fornadas do dia;
    - as de DEMANDA (``quant=None``), que não se apoiam em fornada alguma.

    Dentro do quant, solta primeiro a sacola (reserva de sessão), depois o
    pedido, e da mais nova para a mais antiga: quem reservou primeiro fica.
    """
    from decimal import Decimal

    from shopman.stockman import Hold
    from shopman.stockman.models import Quant

    doomed = []
    quants = Quant.objects.filter(sku=product_ref, target_date=date)
    for quant in quants:
        active = list(Hold.objects.filter(quant=quant).active().order_by("-pk"))
        excess = sum((h.quantity for h in active), Decimal("0")) - quant.quantity
        if excess <= 0:
            continue

        def _is_order(hold):
            return str((hold.metadata or {}).get("reference") or "").startswith("order:")

        for hold in sorted(active, key=_is_order):  # estável: sacolas antes, mais nova primeiro
            if excess <= 0:
                break
            doomed.append(hold)
            excess -= hold.quantity
    return doomed


@resilient_receiver
def on_production_voided(sender, product_ref, date, action, work_order, **kwargs):
    """Fornada cancelada: solta só as reservas que ela deixou sem lastro.

    Roda DEPOIS da ponte craftsman→stockman (``shopman.craftsman.contrib.stockman``
    vem antes de ``shopman.shop`` no ``INSTALLED_APPS``), que já tirou dos quants
    de produção a contribuição desta fornada. Ver
    ``_overbooked_holds_on_production_quants`` para o que fica e o que sai.

    O pedido aceito que perde a reserva vira fato do pedido: evento na linha do
    tempo e aviso no sino do Gestor (``services.production_promise``, #2547). A
    sacola aberta segue avisada pela notificação ``production_cancelled``.

    Best-effort por desenho (a liberação de cada hold já é engolida em DEBUG); o
    wrapper fecha o único ponto que faltava — a query de topo — para o void de
    uma WO nunca abortar a cadeia de receivers nem o caller.
    """
    if action != "voided" or not date:
        return

    from decimal import Decimal

    from shopman.stockman.service import Stock as stock

    from shopman.shop.services import production_promise

    session_keys = set()
    lost_by_order: dict[str, Decimal] = {}
    for hold in _overbooked_holds_on_production_quants(product_ref, date):
        ref = (hold.metadata or {}).get("reference")
        order_ref = production_promise.order_ref_from_hold_reference(ref)
        try:
            stock.release(hold.hold_id, reason="Produção cancelada")
        except Exception:
            # Reserva sem lastro que não saiu = pão prometido que não vai existir.
            logger.warning(
                "on_production_voided: could not release hold %s", hold.hold_id, exc_info=True,
            )
        if order_ref:
            # O pedido aceito perdeu a reserva: vira fato DELE (#2547), não só
            # linha de estoque. A reserva que não saiu também perdeu o lastro.
            lost_by_order[order_ref] = lost_by_order.get(order_ref, Decimal("0")) + hold.quantity
        elif ref:
            session_keys.add(ref)

    if lost_by_order:
        try:
            production_promise.announce_lost_holds(
                lost_by_order, sku=product_ref, date=date, work_order=work_order,
            )
        except Exception:
            logger.warning("on_production_voided: failed to announce lost order holds", exc_info=True)

    if not session_keys:
        return

    # Notify sessions that had planned holds for this SKU/date
    try:
        from shopman.orderman.models import Directive, Session

        sessions = Session.objects.filter(
            session_key__in=session_keys, state="open",
        )
        for session in sessions:
            check_result = (
                (session.data or {}).get("checks", {}).get("stock", {}).get("result", {})
            )
            if check_result.get("has_planned_holds"):
                from shopman.shop.directives import NOTIFICATION_SEND

                Directive.objects.create(
                    topic=NOTIFICATION_SEND,
                    payload={
                        "session_key": session.session_key,
                        "template": "production_cancelled",
                        "context": {"sku": product_ref, "date": str(date)},
                    },
                )
                logger.info(
                    "on_production_voided: notified session %s about voided production of %s for %s",
                    session.session_key, product_ref, date,
                )
    except Exception:
        logger.warning("on_production_voided: failed to notify sessions", exc_info=True)


@resilient_receiver
def on_production_adjusted(sender, product_ref, date, action, work_order, **kwargs):
    """Plano que encolhe abaixo das sacolas: a sacola solta o que perdeu lastro (#3265).

    A sacola não segura o plano (``adapters.demand.LedgerAwareDemandBackend.committed``
    não a conta): o forneiro pode planejar menos do que as sacolas abertas
    reservaram. Roda depois da ponte craftsman→stockman, que já baixou o saldo
    planejado. O excesso sai da sacola, da mais nova para a mais antiga, como no
    cancelamento. A reserva de pedido não sai daqui: plano abaixo do pedido só
    passa com a falta aprovada pelo operador, e é decisão dele.

    Sem isso a sacola ficava com mais do que o lote vai render, e o pedido que a
    adotasse no checkout nasceria com reserva sem lastro (baixa que falha).
    """
    if action != "adjusted" or not date:
        return

    from shopman.stockman.service import Stock as stock

    from shopman.shop.adapters.stock import is_held_by_a_cart

    for hold in _overbooked_holds_on_production_quants(product_ref, date):
        if not is_held_by_a_cart(hold):
            continue
        try:
            stock.release(hold.hold_id, reason="Plano de produção reduzido")
        except Exception:
            logger.warning(
                "on_production_adjusted: could not release hold %s", hold.hold_id, exc_info=True,
            )


@resilient_receiver
def on_production_finished(sender, product_ref, date, action, work_order, **kwargs):
    """Lote fechado com menos do que as reservas de pedido: vira fato do pedido (#2594).

    Roda depois da ponte craftsman→stockman, que já levou à vitrine as reservas que
    couberam no rendimento. O que sobrou preso ao saldo de produção é avisado
    (``services.production_promise.announce_short_lot``), sem soltar a reserva. Desde #5649, como
    tarefa ``production.short_lot`` (ADR-003): o worker tenta de novo, e o heartbeat repesca a perdida.
    """
    if action != "finished" or not date:
        return

    enqueue_short_lot(work_order, product_ref, date)


def enqueue_short_lot(work_order, product_ref, date):
    """A tarefa do aviso, uma por fornada: o receptor e a repescagem usam a mesma chave."""
    ref, day = str(getattr(work_order, "ref", "") or ""), date.isoformat()
    return directives.create_deduped(PRODUCTION_SHORT_LOT, payload={"work_order_ref": ref, "sku": product_ref, "date": day},
                                     dedupe_key=f"{PRODUCTION_SHORT_LOT}:{ref or f'{product_ref}:{day}'}")


def requeue_short_lots_without_task() -> int:
    """Fornada fechada sem tarefa, com reserva ativa acima do saldo de produção do dia, ganha a sua (#5649)."""
    from shopman.craftsman.models import WorkOrder
    from shopman.orderman.models import Directive
    from shopman.stockman import Hold

    from shopman.shop.services.production_promise import _output_grades, lot_fell_short

    days = Hold.objects.active().filter(quant__target_date__isnull=False).values_list("quant__sku", "quant__target_date")
    created = 0
    for sku, day in sorted(set(days)):
        if not _overbooked_holds_on_production_quants(sku, day):
            continue
        lots = WorkOrder.objects.filter(status=WorkOrder.Status.FINISHED, output_sku=sku, target_date=day)
        for wo in lots.order_by("finished_at", "pk"):  # a que rendeu menos (ou com grau), da mais antiga à mais nova
            owes = lot_fell_short(wo) or _output_grades(wo, sku)
            if owes and not Directive.objects.filter(topic=PRODUCTION_SHORT_LOT, payload__work_order_ref=wo.ref).exists():
                created += enqueue_short_lot(wo, sku, day) is not None
    return created


class ProductionShortLotHandler:
    """Topic ``production.short_lot``: idempotente; a retentativa recalcula o fato do banco, na régua do worker."""

    topic = PRODUCTION_SHORT_LOT

    def handle(self, *, message, ctx: dict) -> None:
        from datetime import date

        from shopman.craftsman.models import WorkOrder

        from shopman.shop.services import production_promise

        payload = message.payload or {}
        work_order = WorkOrder.objects.filter(ref=payload.get("work_order_ref") or None).first()
        production_promise.announce_short_lot(payload["sku"], date.fromisoformat(payload["date"]), work_order=work_order)


def on_holds_materialized(sender, hold_ids, sku, target_date, **kwargs):
    """React when planned holds are materialized (stock became physical).

    One responsibility: fire an **active notification** to the shopper
    (AVAILABILITY-PLAN §8):
       "seu produto chegou, você tem até HH:MM pra confirmar". Honours
       ``feedback_transparent_timeouts`` — the shopper left the site, the
       storefront toast would never reach them. Uses the existing notification
       registry to route through WhatsApp / SMS / email based on
       customer preferences. The Session remains open until a surface reviews
       revision and total and submits an explicit CommitSeal.
    """
    if not hold_ids:
        return

    from shopman.stockman.models import Hold

    session_keys = set()
    hold_ids_by_session: dict[str, list[str]] = {}
    order_refs: set[str] = set()
    for hold_id in hold_ids:
        try:
            pk = int(hold_id.split(":")[1])
            hold = Hold.objects.get(pk=pk)
            ref = (hold.metadata or {}).get("reference")
            if ref and str(ref).startswith("order:"):
                # Hold de PEDIDO (encomenda/commit) materializou: o TTL curto
                # de vitrine (30 min) evaporaria a reserva antes da retirada.
                # O dono é o pedido — vale o mesmo backstop longo dos holds
                # adotados no commit; o ciclo termina por fulfill/release.
                _extend_order_hold_backstop(hold_id)
                order_refs.add(str(ref).removeprefix("order:"))
                continue
            if ref:
                session_keys.add(ref)
                hold_ids_by_session.setdefault(ref, []).append(hold_id)
        except (Hold.DoesNotExist, IndexError, ValueError, TypeError):  # silêncio-deliberado: hold_id malformado ou já apagado não tem sessão a avisar
            pass

    # Encomenda cujo despertador já tocou (ativada na data, baixa pendente de
    # materialização): agora que a fornada existe, completa KDS + baixa.
    # ``activate_preorder`` é guardado (data futura/status errado → no-op).
    for order_ref in order_refs:
        try:
            _complete_activated_preorder(order_ref)
            _complete_lotless_fulfill(order_ref)
        except Exception:
            logger.warning(
                "on_holds_materialized: preorder completion failed order=%s",
                order_ref, exc_info=True,
            )

    if not session_keys:
        return

    from shopman.orderman.models import Session

    sessions = Session.objects.filter(
        session_key__in=session_keys, state="open",
    )

    for session in sessions:
        # Materialization only announces availability. Creating an Order
        # requires a fresh, explicit review and CommitSeal from a real surface.
        try:
            enqueue_arrival_notice(
                session.session_key, sku=sku, target_date=target_date,
                hold_ids=hold_ids_by_session.get(session.session_key, []),
            )
        except Exception:
            logger.warning(
                "on_holds_materialized: arrival notice not queued session=%s sku=%s",
                session.session_key, sku, exc_info=True,
            )


def enqueue_arrival_notice(session_key: str, *, sku: str, target_date, hold_ids: list[str]):
    """O aviso da sacola vira tarefa, na mesma transação que deu prazo à reserva.

    O prazo corre desde a materialização: um aviso que falha calado deixa o cliente
    perder a reserva sem nunca ter sabido dela. Processo que não fala com ninguém de
    fora (o seed) nem enfileira: o worker, que não é suprimido, mandaria depois.
    """
    from shopman.shop.adapters._external import suppressed_reason

    if suppressed_reason() is not None:
        return None
    from shopman.orderman.models import Session

    session = Session.objects.filter(session_key=session_key, state="open").first()
    customer = _resolve_session_customer(session) if session is not None else None
    return directives.create_deduped(
        CART_ARRIVAL_NOTICE,
        available_at=_wait_for_morning(customer, hold_ids),
        payload={
            "session_key": session_key,
            "sku": sku,
            "target_date": target_date.isoformat() if target_date else None,
            "hold_ids": list(hold_ids),
        },
        dedupe_key=f"{CART_ARRIVAL_NOTICE}:{':'.join(sorted(hold_ids)) or f'{session_key}:{sku}'}",
    )


class CartArrivalNoticeHandler:
    """Topic ``stock.cart_arrival_notice``: "seu produto chegou, confirme até HH:MM".

    Confere a sacola e a reserva de AGORA antes de falar, tenta de novo quando o canal
    recusa e grava em ``payload["notification_delivery"]`` o que aconteceu. Resposta que
    se perdeu no meio não é repetida (o cliente pode ter recebido). Esgotou: o Gestor avisa.
    """

    topic = CART_ARRIVAL_NOTICE
    #: A régua do aviso de pedido (``NotificationSendHandler``): cerca de 9 min no total,
    #: dentro dos 30 min que a reserva dura depois de a fornada ficar pronta.
    retry_delays_seconds = (15, 30, 60, 120, 300)

    @property
    def max_attempts(self) -> int:
        return len(self.retry_delays_seconds) + 1

    def handle(self, *, message, ctx: dict) -> None:
        from shopman.orderman.models import Session

        payload = message.payload or {}
        previous = (payload.get("notification_delivery") or {}).get("status")
        if previous in {"accepted", "skipped"}:
            return
        session = Session.objects.filter(session_key=payload.get("session_key"), state="open").first()
        customer = _resolve_session_customer(session) if session is not None else None
        if previous in {"started", "unknown"}:
            self._give_up(message, customer, unknown=True)

        backend = _notification_backend(customer) if customer is not None else None
        holds = _live_hold_ids(payload.get("hold_ids") or [])
        if session is None:
            skip = "cart_closed"
        elif not holds:
            skip = "reservation_over"
        elif customer is None:
            skip = "no_customer"
        elif backend is None:
            skip = "no_consented_channel"
        else:
            skip = ""
        if skip:
            self._record(message, status="skipped", reason=skip)
            return

        if morning := _wait_for_morning(customer, holds):
            self._come_back_at(message, morning)
            return

        self._record(message, status="started", backend=backend)
        result = _notify_stock_arrived(
            session, sku=payload["sku"], target_date=payload.get("target_date"), hold_ids=holds,
        )
        if result is not None and result.success:
            self._record(message, status="accepted", backend=backend, message_id=result.message_id)
            return
        if result is None or result.outcome_unknown:
            self._record(message, status="unknown", backend=backend)
            self._give_up(message, customer, unknown=True)
        self._record(message, status="failed", backend=backend, error=str(result.error or "")[:200])
        if result.retry_after_seconds:
            # Contato ocupado com outra mensagem: volta depois da janela, sem gastar tentativa.
            self._come_back_at(message, timezone.now() + timedelta(seconds=result.retry_after_seconds))
            return
        if message.attempts >= self.max_attempts:
            self._give_up(message, customer, unknown=False)
        raise DirectiveTransientError("cart arrival notice rejected")

    @staticmethod
    def _come_back_at(message, when) -> None:
        message.status = "queued"
        message.attempts = max(0, message.attempts - 1)
        message.available_at = when
        message.save(update_fields=["status", "attempts", "available_at", "updated_at"])

    @staticmethod
    def _record(message, **delivery) -> None:
        kept = {key: value for key, value in delivery.items() if value not in (None, "")}
        message.payload = {
            **(message.payload or {}),
            "notification_delivery": {**kept, "recorded_at": timezone.now().isoformat()},
        }
        message.save(update_fields=["payload", "updated_at"])

    @staticmethod
    def _give_up(message, customer, *, unknown: bool) -> None:
        """Alerta no Gestor e encerra. A reserva tem hora para cair, e a loja pode chamar."""
        from shopman.shop.adapters import alert as alert_adapter

        payload = message.payload or {}
        product = _product_name(payload.get("sku") or "")
        name = (getattr(customer, "first_name", "") or "").strip()
        ref = getattr(customer, "ref", "") or ""
        who = f"{name} ({ref})" if name and ref else ref or "o cliente"
        fact = "Não dá para saber se chegou" if unknown else "Não chegou"
        text = (
            f"{fact} a {who} o aviso de que {product}, reservado na sacola, está pronto."
            f"{_store_deadline_note(payload.get('hold_ids') or [])} "
            "Se der tempo, fale com o cliente pelo contato do cadastro."
        )
        if not alert_adapter.recent_exists(
            "notification_failed", None, message_contains=f"a {who} o aviso de que {product}", order_ref="",
        ):
            alert_adapter.create("notification_failed", "error", text, order_ref="")
        raise DirectiveTerminalError("cart arrival notice not delivered")


def _wait_for_morning(customer, hold_ids: list[str]):
    """No horário de silêncio da loja, a hora em que o aviso sai; fora dele, ``None``.

    A reserva espera junto (dono, 29/12/2026): os 30 minutos dela acabariam antes de a
    pessoa ser avisada. Quem não tem como ser avisado não segura o pão a noite toda.
    """
    from shopman.stockman import Hold

    from shopman.shop.adapters import get_adapter
    from shopman.shop.services import marketing_time

    wait = marketing_time.quiet_wait()
    if wait is None or customer is None or _notification_backend(customer) is None:
        return None
    pks = [int(hold_id.rpartition(":")[2]) for hold_id in _live_hold_ids(hold_ids)]
    for hold in Hold.objects.filter(pk__in=pks, expires_at__lt=wait.reserve_until):
        get_adapter("stock").extend_hold(hold.hold_id, expires_at=wait.reserve_until)
    return wait.send_at


def _live_hold_ids(hold_ids: list[str]) -> list[str]:
    """As reservas do aviso que ainda valem: o prazo não passou e ninguém soltou."""
    from shopman.stockman import Hold

    pks = [int(tail) for tail in (str(item).rpartition(":")[2] for item in hold_ids) if tail.isdigit()]
    return [hold.hold_id for hold in Hold.objects.filter(pk__in=pks).active()]


def _complete_activated_preorder(order_ref: str) -> None:
    from shopman.orderman.models import Order

    from shopman.shop.lifecycle import activate_preorder

    order = Order.objects.filter(ref=order_ref).first()
    if order is None:
        return
    activate_preorder(order)


def _complete_lotless_fulfill(order_ref: str) -> None:
    """O lote registrado na Produção completa a baixa que saiu sem lote (#5409).

    O aviso pediu ``FULFILL_LOT_ASK``: o item já saiu, e a reserva de demanda acabou de
    ganhar o lote, que o inclui. A baixa sai agora (``stock.fulfill`` é idempotente), e a
    varredura fecha o aviso pela baixa feita depois dele.
    """
    from shopman.orderman.models import Order

    from shopman.shop.adapters import alert
    from shopman.shop.services import stock
    from shopman.shop.services.stock import FULFILL_LOT_ASK

    if not alert.exists("stock_fulfill_failed", message_contains=FULFILL_LOT_ASK, order_ref=order_ref):
        return
    order = Order.objects.filter(ref=order_ref).first()
    if order is not None:
        stock.fulfill(order)


def _extend_order_hold_backstop(hold_id: str) -> None:
    """Reaplica o backstop de pedido (48h) a um hold materializado."""
    from datetime import timedelta

    from django.utils import timezone

    from shopman.shop.adapters import get_adapter
    from shopman.shop.services.stock import _ORDER_HOLD_BACKSTOP_HOURS

    try:
        backstop = timezone.now() + timedelta(hours=_ORDER_HOLD_BACKSTOP_HOURS)
        get_adapter("stock").extend_hold(hold_id, expires_at=backstop)
    except Exception:
        logger.warning(
            "on_holds_materialized: backstop extension failed hold=%s", hold_id, exc_info=True
        )


def _product_name(sku: str) -> str:
    try:
        from shopman.offerman.models import Product

        product = Product.objects.filter(sku=sku).first()
        if product is not None:
            return product.name
    except Exception:  # silêncio-deliberado: o aviso degrada para o SKU como nome
        logger.debug("stock_arrived: product lookup failed for sku=%s", sku, exc_info=True)
    return sku


def _notify_stock_arrived(session, *, sku: str, target_date, hold_ids: list[str] | None = None):
    """Dispatch a ``stock_arrived`` notification for the session's shopper.

    Devolve o ``NotificationResult`` do canal, ou ``None`` quando não houve envio a
    medir (sem cliente, sem canal, ou exceção: aí o aceite é desconhecido).

    Resolves the customer from the session, looks up the product name, and
    calls the canonical ``notify()`` registry which routes via the
    customer's preferred channel (ManyChat, SMS, email). Silent no-op when
    the session has no associated customer yet (anonymous cart).
    """
    from shopman.shop.notifications import notify

    customer = _resolve_session_customer(session)
    if customer is None:
        logger.debug(
            "stock_arrived not dispatched (session %s has no customer)",
            session.session_key,
        )
        return None

    product_name = _product_name(sku)
    backend = _notification_backend(customer)
    if backend is None:
        # Sem canal com consentimento (e contato) não há aviso a mandar. Antes
        # isto seguia para ``notify(backend=None)``, que fora de DEBUG não tem
        # backend padrão e grita (fallbacks perigosos, item 14).
        logger.debug(
            "stock_arrived not dispatched (customer %s has no consented channel)",
            getattr(customer, "pk", None),
        )
        return None

    try:
        deadline_at = _deadline_at_for_holds(hold_ids or [])
        return notify(
            event="stock_arrived",
            recipient=_notification_recipient(customer, backend=backend),
            context={
                "sku": sku,
                # ⚠️ `sku` é o nome INTERNO e não vai para o cliente (fica na lista de
                # negação do ManyChat); `product_sku` é o mesmo valor com o nome que a
                # mensagem usa — o sufixo que o template gruda no fim do link do botão.
                "product_sku": sku,
                "product_image_url": _product_image(sku),
                "product_name": product_name,
                "customer_name": (getattr(customer, "first_name", "") or "").strip(),
                "target_date": str(target_date) if target_date else None,
                "deadline_at": deadline_at,
                "cart_url": _cart_url(),
                "session_key": session.session_key,
                # Pedaços prontos p/ o template compartilhado do stock_arrived
                # (o caminho "Me avise" preenche os mesmos placeholders).
                # Quem tem reserva não precisa de escassez: o produto já é dele. A
                # quantidade fica vazia de propósito — apressar quem já está garantido
                # seria urgência fabricada, e o cliente percebe.
                "available_qty": "",
                "reserve_note": " Sua reserva está garantida.",
                "deadline_note": _deadline_note(deadline_at),
                "cta": "Finalize seu pedido:",
                "action_url": _cart_url(),
            },
            backend=backend,
        )
    except Exception:
        logger.warning(
            "stock_arrived dispatch failed sku=%s customer=%s",
            sku, getattr(customer, "pk", None), exc_info=True,
        )
        return None


def _resolve_session_customer(session):
    customer = getattr(session, "customer", None)
    if customer is not None:
        return customer

    data = session.data or {}
    customer_data = data.get("customer") if isinstance(data.get("customer"), dict) else {}
    customer_id = (
        data.get("customer_id")
        or data.get("customer_uuid")
        or customer_data.get("uuid")
    )
    customer_ref = data.get("customer_ref") or customer_data.get("ref")
    phone = data.get("customer_phone") or customer_data.get("phone")

    from shopman.guestman.models import Customer

    if customer_id:
        try:
            customer = Customer.objects.filter(pk=customer_id).first()
            if customer is not None:
                return customer
        except (TypeError, ValueError):  # silêncio-deliberado: id não numérico; tenta como uuid abaixo
            pass
        try:
            customer = Customer.objects.filter(uuid=str(customer_id)).first()
            if customer is not None:
                return customer
        except (TypeError, ValueError):  # silêncio-deliberado: id que não é uuid; segue para o próximo identificador
            pass

    if customer_ref:
        customer = Customer.objects.filter(ref=customer_ref).first()
        if customer is not None:
            return customer

    if phone:
        return Customer.objects.filter(phone=phone, is_active=True).first()

    return None


def _notification_backend(customer) -> str | None:
    try:
        from shopman.shop.projections import customer_context

        enabled = customer_context.enabled_notification_channels(
            customer.ref,
            ("whatsapp", "sms", "email"),
        )
    except Exception:
        logger.debug("stock_receivers._notification_backend degraded; no backends", exc_info=True)
        enabled = frozenset()

    if "whatsapp" in enabled and getattr(customer, "phone", ""):
        return "manychat"
    if "sms" in enabled and getattr(customer, "phone", ""):
        return "sms"
    if "email" in enabled and getattr(customer, "email", ""):
        return "email"
    return None


def _notification_recipient(customer, *, backend: str | None = None) -> str:
    if backend == "email" and getattr(customer, "email", ""):
        return customer.email
    if backend in {"manychat", "sms"} and getattr(customer, "phone", ""):
        return customer.phone
    return (
        getattr(customer, "phone", "")
        or getattr(customer, "email", "")
        or getattr(customer, "ref", "")
        or str(getattr(customer, "pk", ""))
    )


def _product_image(sku: str) -> str:
    """Foto do produto para o cabeçalho de mídia do template aprovado."""
    try:
        from shopman.shop.services.campaign import product_image_url

        return product_image_url(sku)
    except Exception:
        # O aviso de chegada sai sem a foto do produto.
        logger.warning("stock_arrived.product_image_failed sku=%s", sku, exc_info=True)
        return ""


def _deadline_at_for_holds(hold_ids: list[str]) -> str | None:
    pks: list[int] = []
    for hold_id in hold_ids:
        try:
            pks.append(int(hold_id.split(":")[1]))
        except (IndexError, ValueError, TypeError):  # silêncio-deliberado: id fora de "hold:<pk>" não é hold do Stockman
            continue
    if not pks:
        return None

    from shopman.stockman.models import Hold

    deadlines = list(
        Hold.objects.filter(pk__in=pks, expires_at__isnull=False)
        .values_list("expires_at", flat=True)
    )
    if not deadlines:
        return None
    return min(deadlines).isoformat()


def _store_deadline_note(hold_ids: list[str]) -> str:
    """Para o Gestor: " A reserva vale até as HH:MM.", ou vazio sem reserva viva."""
    deadline_at = _deadline_at_for_holds(_live_hold_ids(hold_ids))
    if not deadline_at:
        return ""
    from datetime import datetime

    return f" A reserva vale até as {format_clock(timezone.localtime(datetime.fromisoformat(deadline_at)))}."


def _deadline_note(deadline_at: str | None) -> str:
    """" Confirme até as HH:MM." — vazio sem deadline (nunca prometemos prazo
    que não existe)."""
    if not deadline_at:
        return ""
    try:
        from datetime import datetime

        from django.utils import timezone as _tz

        local = _tz.localtime(datetime.fromisoformat(deadline_at))
        return f" Confirme até as {format_clock(local)}."
    except Exception:
        # O aviso de chegada sai sem o prazo para confirmar.
        logger.warning("stock_receivers.deadline_note_failed deadline=%r", deadline_at, exc_info=True)
        return ""


def _cart_url() -> str:
    # Loja desacoplada (Nuxt): link do carrinho aponta para a loja real, via a fonte
    # única SHOPMAN_STOREFRONT_BASE_URL (caminho canônico /cart).
    from shopman.shop.services.storefront_links import cart_url

    return cart_url()
