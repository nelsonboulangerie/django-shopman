"""
SSE emitters — publish availability changes to subscribed clients.

Each event is published per sales channel (one SSE channel per ``Channel.ref``
listing the affected SKU). Payloads carry only ``sku`` plus the bare minimum
state diff; clients refetch the canonical partial via the existing endpoints,
keeping ``availability.check`` as the single source of truth.

Wired in ``shopman.shop.handlers.__init__._register_sse_emitters`` and only
active when ``django_eventstream`` is installed (it is, since WP-AV-10).

Every publish is deferred to ``transaction.on_commit``: the receivers fire
inside the transaction that is mutating state, and the client reacts to the
event by refetching the canonical endpoint (ADR-016) — an event delivered
before COMMIT would make that refetch read stale state. Payloads are built
eagerly (value snapshots at signal time, never live model instances) and only
the publish itself waits for the COMMIT. Outside an atomic block, Django runs
``on_commit`` callbacks immediately, so non-transactional callers keep the
synchronous behavior.

Dentro de um request, o envio vai para DEPOIS da resposta e o evento idêntico
(mesmo canal, tipo e payload) sai uma vez só (:func:`_publish_after_commit`).
Fechar uma venda do PDV publica o mesmo ``order-<ref>`` a cada transição do
pedido e o mesmo ``stock-update`` a cada reserva, confirmação e baixa do SKU;
cada envio são quatro consultas, e o operador esperava por todas.
"""

from __future__ import annotations

import json
import logging

from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save

from shopman.shop.handlers._resilient import resilient_receiver
from shopman.shop.request_memo import run_at_request_end

logger = logging.getLogger(__name__)


def _publish_after_commit(key: tuple, publish) -> None:
    """Publica depois do COMMIT; num request, depois da resposta e sem repetir o idêntico.

    ``key`` identifica o evento inteiro (canal, tipo, payload): dois avisos iguais
    no mesmo request dizem a mesma coisa a quem refaz o fetch (ADR-016), e só
    eles se fundem. Avisos diferentes saem todos.
    """
    try:
        identity = ("sse", *key[:-1], json.dumps(key[-1], sort_keys=True, default=str))
    except (TypeError, ValueError):
        identity = ("sse", *key[:-1], id(publish))
    transaction.on_commit(lambda: run_at_request_end(identity, publish))


def _is_pos_counter_order(order) -> bool:
    """Balcão não pertence ao Gestor; tracking e KDS continuam independentes."""
    from shopman.shop.services.pos_sales_mode import is_pos_counter_order

    return is_pos_counter_order(order)


# ── Channel resolution ──────────────────────────────────────────────


def _channels_for_sku(sku: str) -> list[str]:
    """Return the ``Channel.ref`` values whose Listing exposes this SKU.

    Listings are coupled to channels by convention (``Listing.ref ==
    Channel.ref``), so we resolve membership through ``ListingItem`` filtered
    by active listings only. Falls back to every active channel when the SKU
    has no Listing yet (rare — products created before listing setup).
    """
    from shopman.offerman.models import ListingItem

    from shopman.shop.models import Channel

    refs = (
        ListingItem.objects.filter(
            product__sku=sku,
            listing__is_active=True,
        )
        .values_list("listing__ref", flat=True)
        .distinct()
    )
    refs = [ref for ref in refs if ref]
    if refs:
        return refs
    # Fallback: todo canal de VENDA. Canal `display` tem stream próprio
    # (`stock-catalog`), não entra no fan-out por canal.
    return list(
        Channel.objects.filter(
            is_active=True, commerce_policy=Channel.CommercePolicy.ORDER
        ).values_list("ref", flat=True)
    )


# ── Emit helper ──────────────────────────────────────────────────────


def _emit_for_sku(sku: str, *, event_type: str, extra: dict | None = None) -> None:
    """Publish an SSE event for ``sku`` to every channel that lists it.

    Also invalidates the per-channel availability cache so the next API read
    sees fresh data — without this, push updates would race the 10s cache TTL
    in :mod:`shopman.shop.api.availability`.

    Publish (and the cache invalidation that accompanies it) waits for the
    COMMIT — deleting the cache before COMMIT would let a concurrent request
    refill it with pre-commit data.
    """
    if not sku:
        return

    payload = {"sku": sku, **(extra or {})}
    _publish_after_commit(
        ("sku", sku, event_type, payload),
        lambda: _publish_for_sku(sku, event_type=event_type, payload=payload),
    )


def _publish_for_sku(sku: str, *, event_type: str, payload: dict) -> None:
    try:
        from django_eventstream import send_event
    except ImportError:
        logger.warning("django_eventstream not installed; SSE emit skipped")
        return

    channel_refs: list[str] = []
    try:
        channel_refs = _channels_for_sku(sku)
        for ref in channel_refs:
            cache.delete(f"availability:{sku}:{ref}")
            send_event(f"stock-{ref}", event_type, payload)
        cache.delete(f"availability:{sku}:default")
        # Canal global p/ Feeds (menuboard): não são canais, mas refletem o
        # estado canônico do produto — qualquer mudança de disponibilidade os atualiza.
        send_event("stock-catalog", event_type, payload)
    except Exception:
        logger.warning(
            "SSE emit failed sku=%s type=%s", sku, event_type, exc_info=True,
        )
    # A vitrine pública (#2784): o SKU só sai quando o que qualquer visitante vê dele
    # mudou. Depois do bloco acima, que já apagou o cache de disponibilidade do canal:
    # a assinatura é lida fresca.
    _publish_public_shelf(sku, channel_refs)
    # Estoque mexeu ⇒ "Últimas X unidades" pode ter mudado. Independente do
    # bloco acima: uma falha no stream de estoque não deve calar o FOMO.
    _publish_fomo(sku, reason=event_type)


def _publish_public_shelf(sku: str, channel_refs: list[str]) -> None:
    try:
        from django_eventstream import send_event

        from shopman.shop.services import public_shelf

        targets = [(sku, channel_refs)]
        targets += [(bundle, _channels_for_sku(bundle)) for bundle in public_shelf.bundles_using(sku)]
        for target, refs in targets:
            for ref in public_shelf.changed_channels(target, refs):
                send_event(public_shelf.shelf_channel(ref), public_shelf.SHELF_EVENT, {"sku": target})
    except Exception:
        logger.warning("SSE public shelf emit failed sku=%s", sku, exc_info=True)


# ── FOMO badges ──────────────────────────────────────────────────────


def emit_fomo_for_sku(sku: str, *, reason: str) -> None:
    """Publica mudança de urgência (badges FOMO) para um SKU.

    Mesmo contrato do estoque: o evento só diz que mudou, o cliente refaz o
    fetch canônico (``/api/v1/fomo/<sku>/``). Ver ADR-016.
    """
    if not sku:
        return
    _publish_after_commit(("fomo", sku, reason), lambda: _publish_fomo(sku, reason=reason))


def _publish_fomo(sku: str, *, reason: str) -> None:
    try:
        from django_eventstream import send_event
    except ImportError:
        return
    try:
        from shopman.shop.services.fomo import cache_key

        for ref in [*_channels_for_sku(sku), None]:
            cache.delete(cache_key(sku, ref))
        payload = {"sku": sku, "reason": reason}
        send_event(f"fomo-{sku}", "fomo-update", payload)
        send_event("fomo-catalog", "fomo-update", payload)
    except Exception:
        logger.warning("FOMO SSE emit failed sku=%s reason=%s", sku, reason, exc_info=True)


def emit_surface_changed(surface_ref: str) -> None:
    """Publica um evento no canal público ``stock-{ref}`` da superfície.

    Para mutações em lote (queryset.update, que não disparam post_save): o
    menuboard e consumidores do stream refazem a leitura. Coarse por design.
    """
    if not surface_ref:
        return
    transaction.on_commit(lambda: _publish_surface_changed(surface_ref))
    emit_catalog_changed()


def _publish_surface_changed(surface_ref: str) -> None:
    try:
        from django_eventstream import send_event
    except ImportError:
        return
    try:
        send_event(f"stock-{surface_ref}", "listing-changed", {"surface_ref": surface_ref})
        # A vitrine pública relê tudo: sem SKU, o aviso vale para qualquer página (#2784).
        send_event(f"shelf-{surface_ref}", "shelf-update", {})
        # A TV (menuboard) assina ``stock-catalog``, não ``stock-{ref}``: sem este
        # segundo envio, ligar/desligar, trocar coleções ou rotação só chegava ao
        # quadro no poll de 30 s. O quadro filtra nada — relê o próprio estado.
        send_event("stock-catalog", "listing-changed", {"surface_ref": surface_ref})
    except Exception:
        logger.warning("SSE surface emit failed ref=%s", surface_ref, exc_info=True)


def emit_catalog_changed() -> None:
    """Invalidate the private catalog/feed reads; never publish editable state."""
    _emit_backstage("catalog", "backstage-catalog-update", {})


def _on_catalog_saved(sender, instance, **kwargs):
    emit_catalog_changed()


# ── Signal receivers ────────────────────────────────────────────────


def _connect() -> None:
    """Wire post_save / pre_save receivers. Called once from ``register_all``."""
    from shopman.craftsman.signals import production_changed
    from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product
    from shopman.orderman.models import OrderEvent
    from shopman.orderman.signals import order_changed
    from shopman.payman.signals import (
        payment_authorized,
        payment_cancelled,
        payment_captured,
        payment_failed,
        payment_refunded,
    )
    from shopman.stockman.models import Hold, Move

    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.adapters import kds as kds_adapter
    from shopman.shop.models import CatalogSyncState, Channel

    for model in (Product, Listing, ListingItem, Collection, CollectionItem, Channel, CatalogSyncState):
        for signal in (post_save, post_delete):
            signal.connect(_on_catalog_saved, sender=model, weak=False,
                dispatch_uid=f"shopman.catalog_sse.{model._meta.label_lower}.{signal is post_save}")

    # Canal ligado/desligado: a Fila do Gestor mostra o estado dos canais de venda.
    post_save.connect(_on_channel_saved_for_orders, sender=Channel, weak=False,
                      dispatch_uid="shopman.orders_sse.channel_menu")
    post_save.connect(_on_hold_saved, sender=Hold, weak=False)
    post_save.connect(_on_move_saved, sender=Move, weak=False)
    pre_save.connect(_track_product_sellable, sender=Product, weak=False)
    post_save.connect(_on_product_saved, sender=Product, weak=False)
    pre_save.connect(_track_listing_item_state, sender=ListingItem, weak=False)
    post_save.connect(_on_listing_item_saved, sender=ListingItem, weak=False)
    kds_ticket_model = kds_adapter.get_ticket_model()
    pre_save.connect(_track_kds_ticket_state, sender=kds_ticket_model, weak=False)
    post_save.connect(_on_kds_ticket_saved, sender=kds_ticket_model, weak=False)
    post_save.connect(_on_order_context_event, sender=OrderEvent, weak=False, dispatch_uid="shopman.shop.order_context_sse")
    post_save.connect(_on_order_event_for_kitchen, sender=OrderEvent, weak=False, dispatch_uid="shopman.shop.kds_source_sse")
    order_changed.connect(
        _on_order_changed,
        dispatch_uid="shopman.shop.handlers._sse_emitters.on_order_changed",
        weak=False,
    )
    production_changed.connect(
        _on_production_changed,
        dispatch_uid="shopman.shop.handlers._sse_emitters.on_production_changed",
        weak=False,
    )
    for signal, name in (
        (payment_authorized, "payment_authorized"),
        (payment_captured, "payment_captured"),
        (payment_failed, "payment_failed"),
        (payment_cancelled, "payment_cancelled"),
        (payment_refunded, "payment_refunded"),
    ):
        signal.connect(
            _on_payment_changed,
            dispatch_uid=f"shopman.shop.handlers._sse_emitters.on_{name}",
            weak=False,
        )
    alert_adapter.connect_saved(
        _on_operator_alert_saved,
        dispatch_uid="shopman.shop.handlers._sse_emitters.on_operator_alert_saved",
        weak=False,
    )
    logger.info("shopman.handlers: SSE emitters connected.")


# ── Order tracking events ────────────────────────────────────────────


def _emit_for_order(order_ref: str, *, event_type: str, payload: dict | None = None) -> None:
    """Publish an SSE event on the per-order channel ``order-{ref}``.

    Tracking pages subscribe to this channel so customers see status
    transitions live without HTMX polling.
    """
    if not order_ref:
        return
    payload = dict(payload) if payload else {"ref": order_ref}
    _publish_after_commit(
        ("order", order_ref, event_type, payload),
        lambda: _publish_for_order(order_ref, event_type=event_type, payload=payload),
    )


def _publish_for_order(order_ref: str, *, event_type: str, payload: dict) -> None:
    try:
        from django_eventstream import send_event
    except ImportError:
        logger.warning("django_eventstream not installed; SSE order emit skipped")
        return
    try:
        send_event(f"order-{order_ref}", event_type, payload)
    except Exception:
        logger.warning(
            "SSE order emit failed ref=%s type=%s", order_ref, event_type, exc_info=True,
        )


def _on_order_context_event(sender, instance, created, **kwargs):
    if not created or instance.type not in {"kitchen_note_changed", "order_assigned", "order_unassigned", "operator_comment", "equipment_returned", "payment_collected", "handoff_requested", "handoff_undone", "handoff_refused", "auto_ready_undone", "volumes_declared", "volume_checked", "volume_check_wrong_bag", "ifood_accept_failed", "ifood_accept_sent", "ifood_accept_retried", "ifood_accept_confirmed"}:
        return
    order = instance.order
    # Operational context is private: no customer tracking channel or note text.
    if not _is_pos_counter_order(order):
        _emit_backstage("orders", "backstage-orders-update", {"ref": order.ref, "kind": instance.type}, scope=_scope_for_order(order))


#: Fatos do PEDIDO que o card da cozinha mostra e que não passam pelo ticket.
_KITCHEN_ORDER_EVENTS = frozenset({
    "kitchen_note_changed", "order_edited", "order_rescheduled", "volumes_declared", "ifood_delivery_change",
})


def _on_order_event_for_kitchen(sender, instance, created, **kwargs):
    if created and instance.type in _KITCHEN_ORDER_EVENTS:
        emit_kds_source_changed(instance.order.session_key)


def _on_order_changed(sender, order, event_type, actor, **kwargs):
    if event_type not in ("created", "status_changed"):
        return
    # A comanda paga vira pedido (muda de nome no card) e o pedido confirmado destrava o
    # Pronto. Os degraus seguintes nascem no próprio ticket, que já avisou a estação.
    if event_type == "created" or order.status == "accepted":
        emit_kds_source_changed(order.session_key)
    _emit_for_order(
        order.ref,
        event_type="order-update",
        payload={"ref": order.ref, "status": order.status, "kind": event_type},
    )
    # O painel de retirada mostra também a venda do balcão: o aviso dele sai
    # antes do corte do Gestor logo abaixo.
    emit_pickup_board_changed()
    if _is_pos_counter_order(order):
        return
    _emit_backstage(
        "orders",
        "backstage-orders-update",
        {"ref": order.ref, "status": order.status, "kind": event_type},
        scope=_scope_for_order(order),
    )
    if event_type == "status_changed" and order.status in ("cancelled", "returned"):
        # Cancelar não é devolver: se a venda tinha dinheiro capturado, acabou de
        # NASCER uma devolução pendente que outra estação precisa ver sem F5. O
        # evento não confere se havia dinheiro — é sinal, não estado (ADR-016):
        # o cliente refaz o fetch canônico e a Projection responde a verdade.
        # Cancelamento é raro; um refetch em vão é mais barato que duplicar aqui
        # a derivação de ``pending_cash_refunds``.
        emit_cash_event("refund_pending", {"ref": order.ref})


def emit_courier_update(order, payload: dict) -> None:
    """Publish courier-ride changes for the tracking page and the orders board.

    Necessário porque ``_on_order_changed`` só emite em created/status_changed —
    mudanças da corrida (aceita, entregador a caminho, falhou) não transitam o
    pedido, mas o gestor precisa refletir na hora.
    """
    body = {"ref": order.ref, "kind": "courier_changed", **payload}
    _emit_for_order(order.ref, event_type="order-update", payload=body)
    if _is_pos_counter_order(order):
        return
    _emit_backstage(
        "orders",
        "backstage-orders-update",
        {**body, "status": order.status},
        scope=_scope_for_order(order),
    )


def emit_courier_position(ride_ref: str) -> None:
    """A posição do entregador da corrida mudou: a página Entregas do Gestor relê.

    Só a corrida vai no aviso, nunca a coordenada: o canal ``backstage-orders`` guarda
    histórico, e a posição do entregador é dado pessoal. O limite de um aviso a cada
    10 s por corrida é de quem grava (``courier_position.store_position``).
    """
    _emit_backstage("orders", "backstage-courier-position", {"ride": str(ride_ref)})


def emit_fiscal_update(order) -> None:
    """A NFC-e do pedido mudou (autorizou): o quadro do Gestor relê.

    Sem este sinal o card só descobria a nota no poll de 30 s — e a DANFE da
    entrega, que sai sozinha quando a autorização chega
    (``backstage/services/order_danfe.py``), saía depois de a sacola ir embora.
    """
    if _is_pos_counter_order(order):
        return
    _emit_backstage(
        "orders",
        "backstage-orders-update",
        {"ref": order.ref, "status": order.status, "kind": "fiscal_changed"},
        scope=_scope_for_order(order),
    )


def emit_danfe_update(order) -> None:
    """A impressão da DANFE da entrega mudou (enviada, saiu, não saiu): o quadro relê.

    Quem imprime é o relay do servidor (``backstage/services/order_danfe.py``);
    o card acompanha pelo mesmo canal dos pedidos, sem esperar o poll.
    """
    if _is_pos_counter_order(order):
        return
    _emit_backstage(
        "orders",
        "backstage-orders-update",
        {"ref": order.ref, "status": order.status, "kind": "danfe_changed"},
        scope=_scope_for_order(order),
    )


def _on_payment_changed(sender, intent=None, order_ref=None, **kwargs):
    order_ref = order_ref or getattr(intent, "order_ref", "")
    if not order_ref:
        return
    payment_status = getattr(intent, "status", "")
    payload = {
        "ref": order_ref,
        "payment_status": payment_status,
        "kind": "payment_changed",
    }
    _emit_for_order(order_ref, event_type="order-update", payload=payload)

    try:
        from shopman.orderman.models import Order

        order = Order.objects.get(ref=order_ref)
    except Exception:
        logger.debug("_sse_emitters._on_payment_changed degraded; using fallback", exc_info=True)
        return

    # O card diz "Pix não confirmado" e trava o Pronto: a confirmação tem de soltá-lo na hora.
    emit_kds_source_changed(order.session_key)
    if _is_pos_counter_order(order):
        return

    _emit_backstage(
        "orders",
        "backstage-orders-update",
        {**payload, "status": order.status},
        scope=_scope_for_order(order),
    )


@resilient_receiver
def _on_production_changed(sender, product_ref, date, action, work_order, **kwargs):
    _emit_backstage(
        "production",
        "backstage-production-update",
        {
            "ref": work_order.ref,
            "status": work_order.status,
            "action": action,
            "output_sku": work_order.output_sku,
        },
        scope=_default_backstage_scope(),
    )
    if action == "finished":
        # O selo de fornada pronta nasce aqui e vale 60 min. O storefront precisa saber
        # na hora — é o badge mais perecível do sistema.
        emit_fomo_for_sku(work_order.output_sku, reason="production_finished")
        # A vitrine pública (cardápio e página do produto) ouve a prateleira, e a
        # assinatura dela não muda quando um produto já disponível ganha fornada:
        # sem este aviso, o selo "Fornada pronta" só chegava no próximo poll (#2807).
        sku = work_order.output_sku
        if sku:
            _publish_after_commit(("shelf-fresh", sku), lambda: _publish_fresh_batch(sku))


def _publish_fresh_batch(sku: str) -> None:
    try:
        from django_eventstream import send_event

        from shopman.shop.services import public_shelf

        for ref in sorted(set(_channels_for_sku(sku)) & public_shelf.public_channels()):
            send_event(public_shelf.shelf_channel(ref), public_shelf.SHELF_EVENT, {"sku": sku})
    except Exception:
        logger.warning("SSE fresh batch shelf emit failed sku=%s", sku, exc_info=True)


def _on_operator_alert_saved(sender, instance, created, **kwargs):
    # Resolver/escalar também muda a fila: as outras telas precisam refazê-la.
    _emit_backstage(
        "alerts",
        "backstage-alerts-update",
        {
            "id": instance.pk,
            "type": instance.type,
            "severity": instance.severity,
        },
        scope=_default_backstage_scope(),
    )


def emit_cash_event(kind: str, payload: dict | None = None, *, terminal_ref: str = "") -> None:
    """Publica um fato de caixa no canal ``cash`` do PDV.

    É o push que faz OUTRA estação enxergar sem F5 o pedido de troco, a
    devolução pendente e o turno aberto/fechado — hoje essas telas só atualizam
    depois de ação própria ou do botão "Atualizar". O corpo é sinal mínimo
    (``kind`` + ``ref``, ADR-016): quem recebe refaz o fetch canônico da
    Projection do terminal, onde valor e cédulas já vivem atrás do gate do PDV.

    O ``scope`` é o ref do terminal (``backstage-cash-<terminal>``): com uma
    gaveta só o cliente assina o ``main``, mas o dia do balcão + totem já nasce
    endereçável, como o KDS por estação.
    """
    body = {"kind": kind, **(payload or {})}
    _emit_backstage("cash", "backstage-cash-update", body, scope=terminal_ref or None)


def emit_kds_change(ticket, *, event_type: str = "backstage-kds-update", scope: str | None = None) -> None:
    """Publish a Backstage KDS event for ticket creation/status/item changes."""
    station_ref = ticket.kds_instance.ref if ticket.kds_instance_id else ""
    order_ref = ""
    if ticket.session_key:
        from shopman.orderman.models import Order
        order_ref = (
            Order.objects.filter(session_key=ticket.session_key)
            .values_list("ref", flat=True)
            .first()
            or ""
        )
    payload = {
        "ticket_ref": f"KDS-{ticket.pk}",
        "ticket_id": ticket.pk,
        "kds_instance_ref": station_ref,
        "status": ticket.status,
        "station": station_ref,
        "session_key": ticket.session_key,
        "order_ref": order_ref,
        "count_active": _active_kds_count(ticket.kds_instance_id),
    }
    _emit_backstage("kds", event_type, payload, scope=scope or station_ref)
    # O MESMO fato, contado ao balcão — no canal dele e sem nada da cozinha
    # junto. O PDV mostra "Na cozinha" na linha disparada, e esse selo ficava
    # congelado: o ticket virava "Pronto" ou "Cancelado" e o operador só
    # descobria clicando em "Atualizar". Aqui vai só a chave da comanda; quem
    # recebe refaz o fetch canônico da Projection, que já é filtrada pelo gate
    # do balcão (ADR-016 — o push é sinal, o fetch é a verdade).
    if ticket.session_key:
        _emit_backstage(
            "tabs",
            "backstage-tabs-update",
            {"kind": "kitchen", "session_key": ticket.session_key},
        )
    # E ao painel de retirada, que mostra a comanda andando antes do pagamento.
    emit_pickup_board_changed()


def emit_kds_source_changed(session_key: str) -> None:
    """A VENDA que a cozinha tem na tela mudou fora do ticket: as estações dela releem.

    A nota da cozinha, o pagamento que entrou, a comanda que virou pedido, o horário
    combinado: tudo isso aparece no card e mora no pedido, então o ``post_save`` do
    ticket não vê. Com o tempo real de pé o quadro só relê por evento (#5366), e sem
    este a estação seguia preparando pelo card velho, com a tela dizendo "Ao vivo".

    A leitura das estações espera o COMMIT e o fim do request, junto do envio: fechar uma
    venda conta vários destes fatos e a cozinha relê uma vez.
    """
    if session_key:
        _publish_after_commit(("kds-source", session_key), lambda: _publish_kds_source(session_key))


def _publish_kds_source(session_key: str) -> None:
    from shopman.shop.adapters import kds as kds_adapter

    try:
        stations = kds_adapter.stations_holding(session_key)
    except Exception:
        logger.warning("SSE kds source emit failed session=%s", session_key, exc_info=True)
        return
    for ref in stations:
        _publish_backstage(
            "kds",
            "backstage-kds-update",
            {"kind": "source", "kds_instance_ref": ref, "station": ref, "session_key": session_key},
            ref,
        )


#: Canal PÚBLICO do painel de retirada (``kds-nuxt`` ``/pickup``). A TV do salão
#: abre o painel sem sessão de operador, ou com a sessão do caixa; os canais
#: ``backstage-*`` recusam os dois (403 ``stream-error``), e a tela ficava só no
#: poll. O corpo é VAZIO: o painel refaz o GET público
#: ``/api/v1/backstage/kds/pickup/``, que já é a verdade sem nome nem valor
#: (ADR-016). Nada passa por aqui que o GET público não mostre.
PICKUP_BOARD_CHANNEL = "pickup-board"


def emit_pickup_board_changed() -> None:
    """Algo que o painel de retirada mostra mudou: a cozinha, ou o pedido."""
    _publish_after_commit(
        ("pickup", PICKUP_BOARD_CHANNEL, "pickup-board-update", {}),
        _publish_pickup_board,
    )


def _publish_pickup_board() -> None:
    try:
        from django_eventstream import send_event
    except ImportError:
        logger.warning("django_eventstream not installed; pickup board SSE emit skipped")
        return
    try:
        send_event(PICKUP_BOARD_CHANNEL, "pickup-board-update", {})
    except Exception:
        logger.warning("Pickup board SSE emit failed", exc_info=True)


def emit_kds_station_settings(instance) -> None:
    """A estação mudou densidade ou som: todas as telas dela releem o quadro."""
    _emit_backstage(
        "kds",
        "backstage-kds-update",
        {"kind": "station", "kds_instance_ref": instance.ref, "station": instance.ref},
        scope=instance.ref,
    )


def _track_kds_ticket_state(sender, instance, **kwargs):
    if not instance.pk:
        instance._sse_old_status = None
        instance._sse_old_instance_id = None
        instance._sse_old_items = None
        return
    try:
        old = sender.objects.only("status", "kds_instance_id", "items").get(pk=instance.pk)
        instance._sse_old_status = old.status
        instance._sse_old_instance_id = old.kds_instance_id
        instance._sse_old_items = old.items
    except sender.DoesNotExist:
        instance._sse_old_status = None
        instance._sse_old_instance_id = None
        instance._sse_old_items = None


def _on_kds_ticket_saved(sender, instance, created, update_fields=None, **kwargs):
    # Um fato, um evento (#5263): cada evento vira uma releitura em toda tela da
    # estação. O ticket novo publicava "created" e "update", com o mesmo payload, e
    # o quadro relia duas vezes. O nome é o do fato mais específico da gravação.
    event_type = _kds_ticket_event_type(instance, created, update_fields)
    if event_type:
        emit_kds_change(instance, event_type=event_type)


def _kds_ticket_event_type(instance, created: bool, update_fields=None) -> str:
    if created:
        return "backstage-kds-created"

    def written(*names: str) -> bool:
        # Só conta o que a gravação escreveu: o que mudou só em memória não é fato.
        return update_fields is None or any(name in update_fields for name in names)

    old_status = getattr(instance, "_sse_old_status", None)
    old_instance_id = getattr(instance, "_sse_old_instance_id", None)
    old_items = getattr(instance, "_sse_old_items", None)
    station_moved = written("kds_instance", "kds_instance_id") and old_instance_id != instance.kds_instance_id
    status_moved = written("status") and old_status != instance.status
    if station_moved and old_instance_id:
        return "backstage-kds-station-changed"
    if status_moved and old_status is not None:
        return "backstage-kds-status-changed"
    if written("items") and old_items is not None and old_items != instance.items:
        return "backstage-kds-update"
    if status_moved or station_moved:
        return "backstage-kds-update"
    return ""


def _active_kds_count(kds_instance_id) -> int:
    if not kds_instance_id:
        return 0
    try:
        from shopman.shop.adapters import kds as kds_adapter

        return kds_adapter.active_ticket_count(kds_instance_id)
    except Exception:
        logger.debug("kds_active_count_failed", exc_info=True)
        return 0


def emit_orders_menu_update() -> None:
    """O cardápio ou um canal de venda mudou: a Fila do Gestor relê "Agora no cardápio"."""
    _emit_backstage("orders", "backstage-orders-update", {"kind": "menu"})


def _on_channel_saved_for_orders(sender, instance, **kwargs):
    emit_orders_menu_update()


def emit_delivery_device_update() -> None:
    """Inventory configuration changed; authorized readers reload their projection."""
    _emit_backstage("orders", "backstage-orders-update", {"kind": "delivery_device"})


def _emit_backstage(kind: str, event_type: str, payload: dict, *, scope: str | None = None) -> None:
    payload = dict(payload)
    _publish_after_commit(
        ("backstage", kind, event_type, scope, payload),
        lambda: _publish_backstage(kind, event_type, payload, scope),
    )


def _publish_backstage(kind: str, event_type: str, payload: dict, scope: str | None) -> None:
    try:
        from django_eventstream import send_event
    except ImportError:
        logger.warning("django_eventstream not installed; backstage SSE emit skipped")
        return
    try:
        send_event(f"backstage-{kind}-main", event_type, payload)
        if scope and scope != "main":
            send_event(f"backstage-{kind}-{scope}", event_type, payload)
    except Exception:
        logger.warning(
            "Backstage SSE emit failed kind=%s type=%s", kind, event_type, exc_info=True,
        )


def _scope_for_order(order) -> str:
    try:
        from shopman.shop.models import Channel

        channel = Channel.objects.select_related("shop").filter(ref=order.channel_ref).first()
        if channel and channel.shop_id:
            return f"shop-{channel.shop_id}"
    except Exception:
        logger.warning("backstage_sse.order_scope_failed order=%s", getattr(order, "ref", ""), exc_info=True)
    return _default_backstage_scope()


def _default_backstage_scope() -> str:
    try:
        from shopman.shop.models import Shop

        shop = Shop.objects.only("pk").first()
        return f"shop-{shop.pk}" if shop else "main"
    except Exception:
        logger.debug("backstage_sse.default_scope_failed", exc_info=True)
        return "main"


# Hold and Move always represent stock motion — emit unconditionally.


def _on_hold_saved(sender, instance, **kwargs):
    _emit_for_sku(instance.sku, event_type="stock-update")


def _on_move_saved(sender, instance, **kwargs):
    if not instance.quant_id:
        return
    sku = getattr(instance.quant, "sku", None)
    if sku:
        _emit_for_sku(sku, event_type="stock-update")


def _track_product_sellable(sender, instance, **kwargs):
    """Snapshot the previous ``is_sellable`` value so post_save can diff it."""
    if not instance.pk:
        instance._sse_was_sellable = None
        return
    try:
        old = sender.objects.only("is_sellable").get(pk=instance.pk)
        instance._sse_was_sellable = old.is_sellable
    except sender.DoesNotExist:
        instance._sse_was_sellable = None


def _on_product_saved(sender, instance, created, **kwargs):
    previous = getattr(instance, "_sse_was_sellable", None)
    if created or previous is None or previous == instance.is_sellable:
        return
    _emit_for_sku(
        instance.sku,
        event_type="product-paused",
        extra={"is_sellable": instance.is_sellable},
    )


def _track_listing_item_state(sender, instance, **kwargs):
    if not instance.pk:
        instance._sse_was_published = None
        instance._sse_was_sellable = None
        instance._sse_was_price_q = None
        return
    try:
        old = sender.objects.only("is_published", "is_sellable", "price_q").get(pk=instance.pk)
        instance._sse_was_published = old.is_published
        instance._sse_was_sellable = old.is_sellable
        instance._sse_was_price_q = old.price_q
    except sender.DoesNotExist:
        instance._sse_was_published = None
        instance._sse_was_sellable = None
        instance._sse_was_price_q = None


def _on_listing_item_saved(sender, instance, created, **kwargs):
    prev_pub = getattr(instance, "_sse_was_published", None)
    prev_sell = getattr(instance, "_sse_was_sellable", None)
    prev_price = getattr(instance, "_sse_was_price_q", None)
    if created:
        return
    changed = (
        (prev_pub is not None and prev_pub != instance.is_published)
        or (prev_sell is not None and prev_sell != instance.is_sellable)
        or (prev_price is not None and prev_price != instance.price_q)
    )
    if not changed:
        return
    sku = instance.product.sku
    _emit_for_sku(sku, event_type="listing-changed")
