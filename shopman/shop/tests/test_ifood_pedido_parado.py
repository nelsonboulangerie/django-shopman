"""O pedido do iFood nunca fica preso sem ninguém saber, e o aviso de atraso diz a verdade.

Sem o fim, que o iFood não repete, ele esperava a coleta ou o cancelamento para sempre,
sem gesto que o encerrasse e sem aviso (#2541, #2813).
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.db import transaction
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.config import ChannelConfig
from shopman.shop.directives import IFOOD_STATUS_CALLBACK
from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact
from shopman.shop.services import ifood_callbacks, ifood_cancellation, ifood_events, operator_orders

pytestmark = pytest.mark.django_db

HOUR, DAY = 60, 24 * 60
BLOCK = operator_orders.AdvanceBlock
REQUEST = {"ifood_cancellation_request": {"id": "r1", "state": "sent", "reason": "x", "code": "501", "context": {}}}


@pytest.fixture(autouse=True)
def external_channel():
    config = ChannelConfig(payment=ChannelConfig.Payment(method="external", timing="external"),
                           fulfillment=ChannelConfig.Fulfillment(prep_start="operator"))
    with (
        override_settings(SHOPMAN_IFOOD={"merchant_id": "test-store"}),
        patch.object(ChannelConfig, "for_channel", return_value=config),
        patch.object(ifood_callbacks, "fetch_cancellation_reasons", side_effect=AssertionError("consultou o iFood")),
    ):
        yield


def _fact(minutes_ago):
    return {"event_id": "e1", "observed_at": (timezone.now() - timedelta(minutes=minutes_ago)).isoformat()}


def _order(status, *, minutes_ago, ifood=None, data=None):
    order = Order.objects.create(
        ref="IFOOD-PARADO", channel_ref="ifood", external_ref="remote-order", status=status, total_q=1000,
        data={
            "fulfillment_type": "delivery", "payment": {"method": "external", "gateway": "ifood", "status": "paid"},
            "ifood": {"delivered_by": "IFOOD", "display_id": "3417", **(ifood or {})}, **(data or {}),
        },
    )
    Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(minutes=minutes_ago))
    order.refresh_from_db()
    return order


def _sweep(order) -> list[str]:
    """Roda o ciclo e devolve o texto dos avisos de atraso abertos."""
    call_command("reconcile_ifood_orders", stdout=StringIO())
    order.refresh_from_db()
    return list(OperatorAlert.objects.filter(
        type="ifood_order_behind", order_ref=order.ref, resolved_at__isnull=True).values_list("message", flat=True))


#: O que o iFood já disse, e em que estados daqui isso é atraso depois de 3 h. Passado o dia sem o fim, todos são.
IN_HOUSE = ("new", "accepted", "preparing", "ready")
STATUSES = (*IN_HOUSE, "dispatched", "delivered")
FACTS = {
    "nada": (lambda ago: {}, {}, ()),
    "confirmou": (lambda ago: {"remote_confirmed": _fact(ago)}, {}, ("new",)),
    "confirmou, e a loja pediu o cancelamento": (lambda ago: {"remote_confirmed": _fact(ago)}, REQUEST, ("new",)),
    "coletou": (lambda ago: {"remote_confirmed": _fact(ago), "remote_dispatched": _fact(ago)}, {}, IN_HOUSE),
    "concluiu": (lambda ago: {"remote_concluded": _fact(ago)}, {}, STATUSES),
    "validou o código": (lambda ago: {"logistics": {ifood_events.DELIVERED_STEP: _fact(ago)}}, {}, STATUSES),
    "cancelou": (lambda ago: {"remote_cancelled": _fact(ago)}, REQUEST, None),  # tem o aviso próprio
}


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("fact", FACTS)
@pytest.mark.parametrize("ago", [HOUR, 5 * HOUR, 2 * DAY, 60 * DAY])
def test_aviso_aberto_se_e_so_se_ha_atraso_e_o_gesto_dele_e_aceito(status, fact, ago):
    build, data, behind_in = FACTS[fact]
    order = _order(status, minutes_ago=ago, ifood=build(ago), data=data)
    behind = behind_in is not None and (ago >= DAY or (ago > 3 * HOUR and status in behind_in))

    alerts = _sweep(order)
    before = (order.status, order.data)

    assert len(alerts) == int(behind)
    assert (_sweep(order), (order.status, order.data)) == (alerts, before)  # varrer de novo não muda nada
    assert resolve_alerts_ended_by_fact() == 0  # nem o outro ciclo, que fecha aviso vencido, briga com este
    if fact == "cancelou":  # respondido: nenhuma porta espera nem avisa o iFood, e o pronto segue sem avançar (#6070)
        assert not ifood_cancellation.is_pending(order) and not ifood_cancellation.requires_remote_decision(order)
        assert all(ifood_callbacks.remote_status_observed(order, to) for to in STATUSES)
        assert status != "ready" or operator_orders.advance_block(order) == BLOCK.IFOOD_WAITING_PICKUP
    if not behind:
        return
    text, gestures = alerts[0], 0
    for cited, gesture, lands in (
        ("aceite o pedido", lambda: operator_orders.confirm_order(order, actor="gestor:marina"), {"accepted"}),
        ("fila bater com o iFood, avance", lambda: operator_orders.advance_order(order, actor="gestor:marina"),
         {"preparing", "ready", "dispatched", "delivered", "completed"}),
        ("cancele", lambda: operator_orders.cancel_order(
            order, reason="Problemas na loja", reason_key="store_closing", actor="gestor:marina"), {"cancelled"}),
    ):
        if cited in text:
            gestures += 1
            with transaction.atomic():
                gesture()
                order.refresh_from_db()
                assert order.status in lands
                transaction.set_rollback(True)
            order.refresh_from_db()
    waiting = ago < DAY and bool(data)  # sem gesto agora, o aviso diz o que se espera
    assert bool(gestures) is not waiting and ("Cancelamento solicitado ao iFood" in text) is waiting


@pytest.mark.parametrize("status", ["accepted", "ready"])
def test_o_silencio_e_fato_gravado_e_as_portas_nao_leem_o_relogio(status):
    assert hasattr(ifood_events, "known_end"), "falta a pergunta única do fim no iFood"
    order = _order(status, minutes_ago=2 * DAY, data={**REQUEST, "delivery_date": ""})
    assert (ifood_events.known_end(order), operator_orders.advance_block(order)) == ("", BLOCK.IFOOD_CANCELLATION_PENDING)

    _sweep(order)

    assert ifood_events.known_end(order) == "silent" and ifood_callbacks.remote_status_observed(order, "cancelled")
    assert not ifood_cancellation.is_pending(order) and not ifood_cancellation.requires_remote_decision(order)
    while order.status != "completed":
        operator_orders.advance_order(order, actor="gestor:marina")
    assert _sweep(order) == []
    assert not Directive.objects.filter(topic=IFOOD_STATUS_CALLBACK).exists()


@pytest.mark.parametrize("days_ahead", [0, 1])
def test_no_dia_do_pedido_quem_decide_segue_sendo_o_ifood_e_remarcar_devolve_a_espera(days_ahead):
    order = _order("ready", minutes_ago=2 * DAY, ifood={"remote_confirmed": _fact(2 * DAY)})
    assert len(_sweep(order)) == 1

    order.data["delivery_date"] = (timezone.localdate() + timedelta(days=days_ahead)).isoformat()
    order.save(update_fields=["data"])
    assert _sweep(order) == []
    assert operator_orders.advance_block(order) == BLOCK.IFOOD_WAITING_PICKUP


def test_fato_novo_nao_fecha_o_aviso_do_pedido_que_segue_atras():
    order = _order("new", minutes_ago=5 * HOUR, ifood={"remote_confirmed": _fact(5 * HOUR)}, data=REQUEST)
    assert len(_sweep(order)) == 1

    order.data["ifood"]["remote_dispatched"] = _fact(1)
    order.save(update_fields=["data"])
    assert len(_sweep(order)) == 1 and order.status == "new"


def test_o_texto_acompanha_o_pedido_num_aviso_so_e_o_fim_que_chega_depois_prevalece():
    order = _order("preparing", minutes_ago=2 * DAY)
    assert "não avisou o fim" in (text := "".join(_sweep(order))) and "cancele" in text

    operator_orders.advance_order(order, actor="gestor:marina")
    assert "não avisou" in (text := "".join(_sweep(order))) and "cancele" not in text  # pedido pronto não se cancela
    order.data["ifood"]["remote_concluded"] = _fact(1)
    order.save(update_fields=["data"])
    assert _sweep(order) == [] and order.status == "completed"
    assert OperatorAlert.objects.filter(type="ifood_order_behind").count() == 1


@pytest.mark.parametrize("seed", [True, False])
def test_pedido_de_ensaio_parado_nao_abre_aviso_que_outro_ciclo_fecharia(seed):
    order = _order("ready", minutes_ago=2 * DAY, ifood={"is_test": not seed, "remote_dispatched": _fact(2 * DAY)})
    Order.objects.filter(pk=order.pk).update(snapshot={"seed": "nelson"} if seed else {})
    assert _sweep(order) == []


def test_entregue_com_o_entregador_na_rua_pede_a_volta_dele():
    order = _order("delivered", minutes_ago=2 * DAY, ifood={"delivered_by": "MERCHANT"}, data={
        "dispatch": {"trip_id": "trip-1", "equipment": ["machine:M1"], "equipment_out_at": timezone.now().isoformat()}})

    assert "Toque em Entregador voltou" in "".join(_sweep(order))
    assert operator_orders.courier_return_members(order) == [order]


def test_a_resposta_atrasada_ao_cancelamento_da_loja_nao_vira_susto():
    order = _order("preparing", minutes_ago=2 * DAY, data=REQUEST)
    _sweep(order)

    with patch("shopman.shop.services.order_acceptance_alerts.notify_marketplace_cancellation") as notice:
        outcome = ifood_events._process_cancellation("can-1", order.external_ref, {"CANCEL_ORIGIN": "RESTAURANT"})

    order.refresh_from_db()
    assert (outcome, order.status) == ("ingested", "cancelled")
    notice.assert_not_called()
