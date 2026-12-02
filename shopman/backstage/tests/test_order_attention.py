"""V4-G4: a Fila "Precisa de você" do Gestor no servidor.

O cartão diz o fato humano que o pedido espera (e a meta da etapa); a projeção do
quadro traz, na mesma leitura, o que o sistema fez nos últimos 15 minutos e o estado
do cardápio e dos canais.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Order, OrderEvent, OrderItem
from shopman.utils.formatting import format_clock

from shopman.backstage.models import KDSInstance, KDSTicket, OutageReason, ShelfOutage
from shopman.backstage.projections.order_queue import build_two_zone_queue
from shopman.shop.models import Channel, Shop
from shopman.shop.services import kds as kds_core

pytestmark = [pytest.mark.django_db, pytest.mark.channels("ifood")]


@pytest.fixture
def shop(db):
    Shop.objects.create(name="Loja")
    Channel.objects.update_or_create(ref='web', defaults={'name': 'Loja online', 'config': {}})[0]
    return None


@pytest.fixture
def operator(shop):
    user = User.objects.create_user("gestor-fila", password="pw", is_staff=True)
    user.user_permissions.add(Permission.objects.get(
        content_type=ContentType.objects.get(app_label="shop", model="shop"), codename="manage_orders",
    ))
    return user


def _order(ref: str, status=Order.Status.NEW, fulfillment="pickup", payment=None) -> Order:
    order = Order.objects.create(
        ref=ref, channel_ref="web", session_key=f"sk-{ref}", status=status, total_q=1500,
        data={"customer": {"name": "Ana"}, "fulfillment_type": fulfillment, "payment": payment or {"method": "cash"}},
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=1500, line_total_q=1500)
    return order


def _cards(user=None):
    queue = build_two_zone_queue(user=user)
    cards = [*queue.intake, *queue.prep, *queue.expedition_pickup, *queue.expedition_delivery, *queue.expedition_delivery_transit]
    return queue, {card.ref: card for card in cards}


def test_new_order_needs_a_decision_with_the_confirmation_goal(operator):
    _order("ATT-NEW")
    _, cards = _cards(operator)
    card = cards["ATT-NEW"]
    assert card.attention == "confirm"
    assert card.goal_minutes == 5
    assert card.goal_label == "meta 5 min"
    assert card.attention_since_iso


def test_ready_pickup_waits_the_handoff_counted_from_the_ready(operator):
    order = _order("ATT-RDY", status=Order.Status.PREPARING)
    order.transition_status(Order.Status.READY)
    _, cards = _cards(operator)
    card = cards[order.ref]
    assert card.attention == "handoff"
    assert card.goal_label == "no balcão"
    assert card.ready_at_iso
    assert card.attention_since_iso == card.ready_at_iso


def test_ready_delivery_waits_the_dispatch_against_the_whole_promise(operator):
    order = _order("ATT-DLV", status=Order.Status.READY, fulfillment="delivery")
    _, cards = _cards(operator)
    card = cards[order.ref]
    assert card.attention == "dispatch"
    assert card.goal_label == "meta 30 min"
    assert card.attention_since_iso == order.created_at.isoformat()


def test_stage_goals_default_to_the_owner_numbers():
    """Sem config de canal valem os padrões do dono (04/10/2026)."""
    from shopman.backstage.projections.order_attention import stage_goal

    assert {kind: stage_goal(kind) for kind in (
        "start", "station", "mark_ready", "handoff", "dispatch", "courier_back", "settle", "blocked",
    )} == {
        "start": 5, "station": 15, "mark_ready": 15, "handoff": 10,
        "dispatch": 30, "courier_back": 45, "settle": 15, "blocked": 5,
    }


def test_station_goal_on_the_card_is_fifteen_by_default(operator):
    preparing = _order("ATT-GOAL-ST", status=Order.Status.PREPARING)
    _, cards = _cards(operator)
    card = cards[preparing.ref]
    assert card.attention == "mark_ready"
    assert card.goal_minutes == 15
    assert card.goal_label == "meta 15 min"


def test_channel_overrides_one_stage_goal_and_inherits_the_rest(operator):
    """O canal declara só a etapa que muda (cascata por chave); a loja também pode."""
    Channel.objects.filter(ref="web").update(config={"fulfillment": {"stage_goal_minutes": {"dispatch": 40}}})
    shop = Shop.objects.get()
    shop.defaults = {"fulfillment": {"stage_goal_minutes": {"station": 25}}}
    shop.save()
    delivery = _order("ATT-GOAL-DLV", status=Order.Status.READY, fulfillment="delivery")
    preparing = _order("ATT-GOAL-PRP", status=Order.Status.PREPARING)
    ready = _order("ATT-GOAL-RDY", status=Order.Status.READY)
    _, cards = _cards(operator)
    assert cards[delivery.ref].goal_minutes == 40
    assert cards[delivery.ref].goal_label == "meta 40 min"
    assert cards[preparing.ref].goal_minutes == 25
    assert cards[ready.ref].goal_minutes == 10


def test_stage_goal_config_refuses_unknown_stage_and_non_positive_minutes():
    from shopman.shop.config import ChannelConfig, deep_merge

    for bad in ({"despacho": 30}, {"dispatch": 0}, {"dispatch": "30"}, {"dispatch": True}):
        config = ChannelConfig.from_dict(deep_merge(ChannelConfig.defaults(), {"fulfillment": {"stage_goal_minutes": bad}}))
        with pytest.raises(ValueError, match="stage_goal_minutes"):
            config.validate()


def test_kitchen_work_and_the_road_need_nobody(operator):
    preparing = _order("ATT-PREP", status=Order.Status.PREPARING)
    station = KDSInstance.objects.create(ref="forno-att", name="Forno", type="prep")
    KDSTicket.objects.create(session_key=preparing.session_key, kds_instance=station, status="in_progress", items=[{"sku": "PAO", "name": "Pão", "qty": 1}])
    on_road = _order("ATT-ROAD", status=Order.Status.READY, fulfillment="delivery")
    on_road.transition_status(Order.Status.DISPATCHED)
    _, cards = _cards(operator)
    assert cards[preparing.ref].attention == ""
    assert cards[on_road.ref].attention == ""
    assert cards[on_road.ref].goal_label == ""


def test_system_did_lists_the_automatic_ready_with_undo_inside_the_window(operator):
    order = _order("ATT-AUTO", status=Order.Status.PREPARING)
    station = KDSInstance.objects.create(ref="forno-auto", name="Forno", type="prep")
    ticket = KDSTicket.objects.create(session_key=order.session_key, kds_instance=station, status="in_progress", items=[{"sku": "PAO", "name": "Pão", "qty": 1}])
    kds_core.complete_ticket(ticket, actor="kds:op")

    queue, _ = _cards(operator)
    lines = [line for line in queue.awareness.system_actions if line.order_ref == order.ref]
    assert len(lines) == 1
    assert lines[0].verb == "Pronto"
    assert lines[0].reason == "Cozinha concluiu"
    assert lines[0].undo_action == "undo-ready"
    assert lines[0].undo_until_iso


def test_system_did_ignores_what_a_person_did_and_old_events(operator):
    manual = _order("ATT-MAN", status=Order.Status.READY)
    manual.transition_status(Order.Status.COMPLETED, actor="gestor:ana")
    timed = _order("ATT-TIME")
    timed.transition_status(Order.Status.ACCEPTED, actor="confirmation.timeout")
    old = _order("ATT-OLD")
    old.transition_status(Order.Status.ACCEPTED, actor="confirmation.timeout")
    OrderEvent.objects.filter(order=old).update(created_at=timezone.now() - timedelta(minutes=20))

    queue, _ = _cards(operator)
    refs = {line.order_ref: line for line in queue.awareness.system_actions}
    assert "ATT-MAN" not in refs
    assert "ATT-OLD" not in refs
    assert refs["ATT-TIME"].verb == "Aceito"
    assert refs["ATT-TIME"].reason == "prazo de confirmação"
    assert refs["ATT-TIME"].undo_action == ""


def test_menu_lists_open_outages_one_per_product(operator):
    Product.objects.create(sku="BICHON", name="Bichon au Citron", base_price_q=1200)
    Channel.objects.update_or_create(ref='ifood', defaults={'name': 'iFood', 'config': {}})[0]
    now = timezone.now()
    ShelfOutage.objects.create(sku="BICHON", channel_ref="web", reason=OutageReason.SOLD_OUT, started_at=now - timedelta(minutes=5))
    ShelfOutage.objects.create(sku="BICHON", channel_ref="ifood", reason=OutageReason.SOLD_OUT, started_at=now - timedelta(minutes=4))
    ShelfOutage.objects.create(sku="BICHON", channel_ref="web", reason=OutageReason.SOLD_OUT, started_at=now - timedelta(hours=3), ended_at=now - timedelta(hours=2))

    queue, _ = _cards(operator)
    outages = queue.awareness.menu_outages
    assert [o.sku for o in outages] == ["BICHON"]
    assert outages[0].line == "Bichon au Citron esgotado"
    assert outages[0].detail.startswith("fora de ")
    assert "Loja online" in outages[0].detail and "iFood" in outages[0].detail


def test_board_endpoint_carries_the_awareness_block(client, operator):
    client.force_login(operator)
    _order("ATT-API")
    body = client.get(reverse("api-backstage-orders")).json()["queue"]
    assert set(body["awareness"]) >= {"system_actions", "menu_outages", "menu_channels", "system_window_minutes", "can_open_channels"}
    assert body["awareness"]["system_window_minutes"] == 15
    card = next(c for c in body["intake"] if c["ref"] == "ATT-API")
    assert card["attention"] == "confirm"


def test_product_detail_says_where_it_can_be_bought_now(shop):
    from shopman.offerman.models import Listing, ListingItem

    from shopman.backstage.services.catalog import get_product_detail

    croissant = Product.objects.create(sku="CROISSANT", name="Croissant Manteiga", base_price_q=1300)
    Channel.objects.update_or_create(ref='ifood', defaults={'name': 'iFood', 'config': {}})[0]
    # Só está à venda onde está listado (beta 05/11, GES-03): sem vínculo é ``not_listed``.
    for ref in ("web", "ifood"):
        listing, _ = Listing.objects.get_or_create(ref=ref, defaults={"name": ref, "is_active": True})
        ListingItem.objects.create(listing=listing, product=croissant, price_q=1300)
    ShelfOutage.objects.create(sku="CROISSANT", channel_ref="ifood", reason=OutageReason.SOLD_OUT, started_at=timezone.now())

    rows = {row["ref"]: row for row in get_product_detail("CROISSANT")["channel_availability"]}
    assert rows["web"]["state"] == "available"
    assert rows["ifood"]["state"] == "sold_out"
    assert rows["ifood"]["since"]
    assert rows["ifood"]["automatic"] is True
    assert rows["web"]["automatic"] is False


def _ifood_dispute_order(ref: str, *, expires_in: timedelta, status=Order.Status.COMPLETED) -> Order:
    now = timezone.now()
    raw = {
        "id": "dispute-1", "action": "CANCELLATION", "handshakeType": "AFTER_DELIVERY",
        "expiresAt": (now + expires_in).isoformat(), "timeoutAction": "ACCEPT_CANCELLATION",
        "acceptCancellationReasons": ["CUSTOMER_SATISFACTION"],
    }
    order = Order.objects.create(
        ref=ref, channel_ref="ifood", session_key=f"sk-{ref}", status=status, total_q=1500,
        data={
            "customer": {"name": "Ana"}, "fulfillment_type": "pickup", "payment": {"method": "external"},
            "ifood": {"handshake_pending": True, "handshakes": {"dispute-1": {
                "state": "open", "settlements": {}, "raw": raw,
                "received_at": (now - timedelta(minutes=2)).isoformat(),
            }}},
        },
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=1500, line_total_q=1500)
    return order


def test_open_ifood_negotiation_is_what_the_order_waits_even_after_delivery(operator):
    """Decisão do dono (07/10/2026): a negociação entra no "Precisa de você", na mesma
    régua dos outros pedidos: o tempo conta da chegada, a meta é o prazo do iFood."""
    order = _ifood_dispute_order("ATT-NEG", expires_in=timedelta(minutes=8))
    queue = build_two_zone_queue(user=operator)
    card = next(card for card in queue.ifood_negotiation_orders if card.ref == order.ref)
    assert card.attention == "negotiation"
    assert card.goal_minutes == 10  # recebida há 2 min, vence em 8
    # O prazo esperado sai do pedido, não de um segundo `now()`: se o minuto virasse
    # entre a criação e a conferência, "17:43" viraria "17:44" e o teste mentiria.
    raw_expires = order.data["ifood"]["handshakes"]["dispute-1"]["raw"]["expiresAt"]
    expires = timezone.localtime(datetime.fromisoformat(raw_expires))
    assert card.goal_label == f"responder até {format_clock(expires)}"
    assert card.attention_since_iso


def test_answered_ifood_negotiation_waits_nobody(operator):
    order = _ifood_dispute_order("ATT-NEG-OK", expires_in=timedelta(minutes=8))
    data = order.data
    data["ifood"]["handshakes"]["dispute-1"]["state"] = "queued"
    order.data = data
    order.save(update_fields=["data"])
    queue = build_two_zone_queue(user=operator)
    card = next(card for card in queue.ifood_negotiation_orders if card.ref == order.ref)
    assert card.attention != "negotiation"


# ── Prazo de aceite: 5 min no dia, 60 na encomenda (dono, 09/11/2026) ───────


_WEB_PAYS_AT_ORDER = {
    "confirmation": {"mode": "auto_cancel", "timeout_minutes": 5, "preorder_timeout_minutes": 60},
    "payment": {"method": ["pix", "card"], "timing": "at_commit", "timeout_minutes": 10},
}


def _paid_pix(order: Order) -> Order:
    """O Pix caiu: é ele que abre o prazo de aceite (``_on_paid``), e só com ele o
    pedido pede alguém (DEV-2026-091: sem dinheiro, nada a aceitar)."""
    from shopman.payman import PaymentService

    intent = PaymentService.create_intent(order_ref=order.ref, amount_q=order.total_q, method="pix")
    order.data["payment"] = {"method": "pix", "intent_ref": intent.ref}
    order.save(update_fields=["data", "updated_at"])
    PaymentService.authorize(intent.ref, gateway_id=f"gw-{order.ref}")
    PaymentService.capture(intent.ref)
    order.refresh_from_db()
    return order


def _accept_deadline_order(ref: str, *, delivery_date=None) -> Order:
    from shopman.shop.config import ChannelConfig
    from shopman.shop.lifecycle import _schedule_confirmation_timeout

    Channel.objects.filter(ref="web").update(config=_WEB_PAYS_AT_ORDER)
    order = _paid_pix(_order(ref, payment={"method": "pix"}))
    if delivery_date is not None:
        order.data["delivery_date"] = delivery_date.isoformat()
        order.save(update_fields=["data"])
    _schedule_confirmation_timeout(order, ChannelConfig.for_channel("web"), action="cancel", source="payment_confirmed")
    return order


def test_relogio_do_pedido_do_dia_conta_5_minutos(operator):
    before = timezone.now()
    order = _accept_deadline_order("ATT-DIA")
    _, cards = _cards(operator)
    card = cards[order.ref]

    assert card.confirmation_action == "cancel"
    deadline = datetime.fromisoformat(card.confirmation_deadline_iso)
    assert before + timedelta(minutes=5) <= deadline <= timezone.now() + timedelta(minutes=5)
    assert card.goal_minutes == 5


def test_relogio_da_encomenda_conta_60_minutos(operator):
    before = timezone.now()
    order = _accept_deadline_order("ATT-ENC", delivery_date=timezone.localdate() + timedelta(days=1))
    queue = build_two_zone_queue(user=operator)
    # A encomenda NOVA espera aceite na Entrada, não em "Agendados" (beta 09/11).
    card = next(card for card in queue.intake if card.ref == order.ref)
    assert order.ref not in {card.ref for card in queue.preorders}

    assert card.confirmation_action == "cancel"
    deadline = datetime.fromisoformat(card.confirmation_deadline_iso)
    assert before + timedelta(minutes=60) <= deadline <= timezone.now() + timedelta(minutes=60)
    assert card.attention == "confirm"
    assert card.goal_minutes == 60


def test_pix_pago_aos_7_minutos_nao_nasce_atrasado(operator):
    """A meta conta do prazo agendado, não da criação: o prazo acabou de começar."""
    Channel.objects.filter(ref="web").update(config=_WEB_PAYS_AT_ORDER)
    order = _paid_pix(_order("ATT-PIX7", payment={"method": "pix"}))
    Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(minutes=7))
    order.refresh_from_db()
    from shopman.shop.config import ChannelConfig
    from shopman.shop.lifecycle import _schedule_confirmation_timeout

    paid_at = timezone.now()
    _schedule_confirmation_timeout(order, ChannelConfig.for_channel("web"), action="cancel", source="payment_confirmed")
    _, cards = _cards(operator)
    card = cards[order.ref]

    since = datetime.fromisoformat(card.attention_since_iso)
    assert card.goal_minutes == 5
    assert since >= paid_at
    # O número do card chega à meta junto com o "cancela sozinho em".
    assert since + timedelta(minutes=card.goal_minutes) == datetime.fromisoformat(card.confirmation_deadline_iso)
    elapsed = (timezone.now() - since).total_seconds()
    assert elapsed / (card.goal_minutes * 60) < 0.8


def test_meta_da_encomenda_agendada_na_vespera_continua_60_no_dia(operator):
    """O timer contou 60 na véspera; lido no dia combinado, o card não vira "meta 5 min"."""
    from unittest.mock import patch

    yesterday_night = timezone.now() - timedelta(days=1)
    with patch("django.utils.timezone.now", return_value=yesterday_night):
        order = _accept_deadline_order("ATT-VESP", delivery_date=timezone.localdate() + timedelta(days=1))
    assert order.data["delivery_date"] == timezone.localdate().isoformat()

    _, cards = _cards(operator)
    card = cards[order.ref]

    assert card.goal_minutes == 60
    assert card.goal_label == "meta 60 min"
    deadline = datetime.fromisoformat(card.confirmation_deadline_iso)
    assert datetime.fromisoformat(card.attention_since_iso) == deadline - timedelta(minutes=60)


def test_encomenda_nova_aos_10_minutos_nao_fica_urgente(operator):
    """O tom do aceite conta o prazo do timer (60 min), não 5 min da criação."""
    from unittest.mock import patch

    order = _accept_deadline_order("ATT-ENC10", delivery_date=timezone.localdate() + timedelta(days=2))
    with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(minutes=10)):
        _, cards = _cards(operator)
    assert cards[order.ref].timer_class == "timer-ok"
    # Passou da metade do prazo: atenção, como o iFood (dono, 13/11/2026).
    with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(minutes=32)):
        _, cards = _cards(operator)
    assert cards[order.ref].timer_class == "timer-warning"
    with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(minutes=50)):
        _, cards = _cards(operator)
    assert cards[order.ref].timer_class == "timer-urgent"


def test_pedido_do_dia_sem_timer_segue_urgente_aos_4_minutos(operator):
    order = _order("ATT-DIA4")
    Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(minutes=4, seconds=5))
    _, cards = _cards(operator)
    assert cards[order.ref].timer_class == "timer-urgent"


@pytest.fixture
def expediente():
    """Relógio fixo às 15h de hoje (Brasília), meio do expediente.

    A hora combinada de hoje só entra no quadro dentro do expediente; com o relógio
    solto, o teste quebrava entre a meia-noite e a abertura (#3820). Sem `skip` por hora:
    o teste passa em qualquer hora do dia.
    """
    # UTC, como o `timezone.now()` real devolve.
    quinze = timezone.localtime().replace(hour=15, minute=0, second=0, microsecond=0).astimezone(UTC)
    with patch("django.utils.timezone.now", return_value=quinze):
        yield quinze


def _agreed(ref: str, *, status, at: datetime, fulfillment="pickup") -> Order:
    """Pedido de hoje com hora combinada (a meia hora do expediente). Use com `expediente`."""
    order = _order(ref, status=status, fulfillment=fulfillment)
    local = timezone.localtime(at)
    end = local + timedelta(minutes=30)
    order.data["delivery_date"] = local.date().isoformat()
    order.data["delivery_time_slot"] = f"{local:%H:%M}-{end:%H:%M}"
    order.save(update_fields=["data"])
    return order


def test_hora_combinada_mede_o_inicio_contra_o_combinado(operator, expediente):
    """Aceito há 20 min para daqui a 30: iniciar mede contra o combinado, não contra o aceite.

    O combinado fica perto o bastante para o pedido já estar no quadro: com mais
    folga que preparo + antecedência, o pedido de hoje com hora combinada espera a
    hora da Cozinha na lista "Encomendas" e não pede início (#2548).
    """
    from shopman.shop.services.fulfillment_window import promised_at

    order = _agreed("ATT-HC-START", status=Order.Status.ACCEPTED, at=timezone.now() + timedelta(minutes=30))
    Order.objects.filter(pk=order.pk).update(accepted_at=timezone.now() - timedelta(minutes=20))
    order.refresh_from_db()
    _, cards = _cards(operator)
    card = cards[order.ref]
    promised = promised_at(order)

    assert card.attention == "start"
    since = datetime.fromisoformat(card.attention_since_iso)
    # A meta chega ao combinado menos o preparo (meta da estação, 15).
    assert abs((since + timedelta(minutes=card.goal_minutes)) - (promised - timedelta(minutes=15))) < timedelta(minutes=1)
    assert card.goal_label == f"combinado para as {format_clock(promised)}"
    assert (timezone.now() - since).total_seconds() / (card.goal_minutes * 60) < 0.8


def test_hora_combinada_vencida_fica_atrasada(operator, expediente):
    order = _agreed("ATT-HC-LATE", status=Order.Status.READY, fulfillment="delivery",
                    at=timezone.now() - timedelta(minutes=10))
    Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(minutes=20))
    _, cards = _cards(operator)
    card = cards[order.ref]

    assert card.attention == "dispatch"
    since = datetime.fromisoformat(card.attention_since_iso)
    # Chegou há 20 min, combinado há 10: passou da meta (que é o combinado).
    assert (timezone.now() - since).total_seconds() >= card.goal_minutes * 60


def test_hora_combinada_da_entrega_nao_estoura_aos_30_min(operator, expediente):
    order = _agreed("ATT-HC-DLV", status=Order.Status.READY, fulfillment="delivery",
                    at=timezone.now() + timedelta(hours=2))
    Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(minutes=40))
    _, cards = _cards(operator)
    card = cards[order.ref]

    assert card.attention == "dispatch"
    assert card.goal_minutes > 150
    assert card.goal_label.startswith("combinado para as ")


def test_combinado_de_outro_dia_diz_o_dia_como_o_selo(operator):
    """A meta e o selo do mesmo pedido não discordam sobre o dia (WP-G01)."""
    ontem = timezone.localdate() - timedelta(days=1)
    order = _order("ATT-HC-ONTEM", status=Order.Status.READY, fulfillment="delivery")
    order.data["delivery_date"] = ontem.isoformat()
    order.data["delivery_time_slot"] = "15:00-15:30"
    order.save(update_fields=["data"])
    _, cards = _cards(operator)
    card = cards[order.ref]

    assert card.attention == "dispatch"
    assert card.goal_label.startswith("combinado para ontem às 15h")
    assert card.schedule_label.startswith("Era para ontem · ")


def test_pronto_antes_da_hora_combinada_nao_e_atraso_no_balcao(operator, expediente):
    order = _agreed("ATT-HC-BAL", status=Order.Status.PREPARING, at=timezone.now() + timedelta(hours=1))
    order.transition_status(Order.Status.READY)
    _, cards = _cards(operator)
    card = cards[order.ref]

    assert card.attention == "handoff"
    assert card.goal_label == "no balcão"
    # A meta do balcão (10) conta do combinado: uma hora mais a meta.
    assert card.goal_minutes >= 69


def test_previsao_de_pronto_respeita_a_hora_combinada(operator, expediente):
    from shopman.shop.services.fulfillment_window import promised_at
    from shopman.shop.services.kitchen_eta import PrepExpectation, ready_eta

    order = _agreed("ATT-HC-ETA", status=Order.Status.ACCEPTED, at=timezone.now() + timedelta(hours=2))
    now = timezone.now()
    eta = ready_eta(order, PrepExpectation(minutes=None, samples=0), now=now)
    assert eta == promised_at(order)

    immediate = _order("ATT-ETA-NOW", status=Order.Status.ACCEPTED)
    assert ready_eta(immediate, PrepExpectation(minutes=None, samples=0), now=now) == now + timedelta(minutes=30)  # a promessa, #3178
