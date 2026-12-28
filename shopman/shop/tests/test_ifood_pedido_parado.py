"""O pedido do iFood nunca fica preso sem ninguém saber, e o aviso de atraso diz a verdade.

O iFood guarda os eventos por até 8 h depois da entrega, e nem o detalhe do pedido
nem outra chamada diz em que estado ele está (documentação, 27/12/2026). Evento
perdido não volta: sem o fim, o pedido esperava a coleta ou o cancelamento para
sempre, sem gesto que o encerrasse e sem aviso (#2541, #2813).
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.config import ChannelConfig
from shopman.shop.directives import IFOOD_STATUS_CALLBACK
from shopman.shop.services import ifood_callbacks, ifood_events, operator_orders, order_acceptance_alerts

pytestmark = pytest.mark.django_db

DAY = 24 * 60


@pytest.fixture(autouse=True)
def external_channel():
    config = ChannelConfig(
        payment=ChannelConfig.Payment(method="external", timing="external"),
        fulfillment=ChannelConfig.Fulfillment(prep_start="operator"),
    )
    with (
        override_settings(SHOPMAN_IFOOD={"merchant_id": "test-store"}),
        patch.object(ChannelConfig, "for_channel", return_value=config),
    ):
        yield


def _fact(minutes_ago):
    return {"event_id": f"e{minutes_ago}", "observed_at": (timezone.now() - timedelta(minutes=minutes_ago)).isoformat()}


def _order(status, *, minutes_ago, ifood=None, data=None):
    order = Order.objects.create(
        ref="IFOOD-PARADO", channel_ref="ifood", external_ref="remote-order", status=status, total_q=1000,
        data={
            "fulfillment_type": "delivery",
            "ifood": {"delivered_by": "IFOOD", "display_id": "3417", **(ifood or {})},
            "payment": {"method": "external", "gateway": "ifood", "status": "paid"},
            **(data or {}),
        },
    )
    Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(minutes=minutes_ago))
    order.refresh_from_db()
    return order


def _behind():
    return list(OperatorAlert.objects.filter(type="ifood_order_behind", resolved_at__isnull=True))


def _sweep():
    call_command("reconcile_ifood_orders", stdout=StringIO())


# ── O aviso só sai quando há atraso ──────────────────────────────────────────


@pytest.mark.parametrize("status, ifood", [
    ("accepted", {"remote_confirmed": _fact(300)}),
    ("preparing", {"remote_confirmed": _fact(300)}),
    ("ready", {"remote_confirmed": _fact(300), "delivered_by": "MERCHANT"}),
    ("dispatched", {"remote_confirmed": _fact(300), "remote_dispatched": _fact(240), "delivered_by": "MERCHANT"}),
], ids=["agendado aceito", "em preparo", "pronto, entrega da loja", "na rua"])
def test_pedido_no_prazo_com_fato_velho_nao_vira_aviso(status, ifood):
    """O agendado aceito cinco horas atrás para hoje à noite: o aviso mandava encerrá-lo."""
    _order(status, minutes_ago=300, ifood=ifood, data={"delivery_date": timezone.localdate().isoformat()})

    _sweep()

    assert _behind() == []


def test_aviso_errado_ja_aberto_fecha_sozinho():
    order = _order("accepted", minutes_ago=300, ifood={"remote_confirmed": _fact(300)},
                   data={"delivery_date": timezone.localdate().isoformat()})
    OperatorAlert.objects.create(type="ifood_order_behind", severity="warning", order_ref=order.ref, message="aviso antigo")

    _sweep()

    assert _behind() == []


def test_o_aviso_nao_fecha_enquanto_o_pedido_segue_atras_do_ifood():
    """Um fato novo não apaga o aviso: o iFood já despachou, e o pedido daqui só foi aceito."""
    order = _order("new", minutes_ago=300, ifood={"remote_confirmed": _fact(300)},
                   data={"delivery_date": timezone.localdate().isoformat()})
    _sweep()
    assert [alert.order_ref for alert in _behind()] == [order.ref]

    order.refresh_from_db()
    order.data["ifood"]["remote_dispatched"] = _fact(1)
    order.save(update_fields=["data"])
    _sweep()

    order.refresh_from_db()
    assert order.status != "dispatched"
    assert [alert.order_ref for alert in _behind()] == [order.ref]


def test_o_pedido_que_o_ciclo_encerra_sai_com_o_aviso_fechado():
    """O fim chegou dias depois do silêncio: o mesmo ciclo encerra o pedido e fecha o aviso."""
    order = _order("preparing", minutes_ago=2 * DAY, ifood={"remote_confirmed": _fact(2 * DAY)})
    _sweep()
    assert [alert.order_ref for alert in _behind()] == [order.ref]

    order.data["ifood"]["remote_concluded"] = _fact(1)
    order.save(update_fields=["data"])
    _sweep()

    order.refresh_from_db()
    assert order.status == "completed"
    assert _behind() == []


# ── O fim que o iFood nunca avisou ───────────────────────────────────────────

STUCK = {
    "pronto, à espera do entregador do iFood": ("ready", {"remote_confirmed": _fact(2 * DAY)}, {}),
    "pronto, sem dizer quem leva": ("ready", {"delivered_by": ""}, {}),
    "aceito": ("accepted", {"remote_confirmed": _fact(2 * DAY)}, {}),
    "agendado sem horário legível": ("accepted", {"remote_confirmed": _fact(2 * DAY), "order_timing": "SCHEDULED"}, {}),
    "cancelamento pedido e nunca respondido": ("preparing", {"remote_confirmed": _fact(2 * DAY)}, {
        "ifood_cancellation_request": {"id": "r1", "state": "sent", "reason": "x", "code": "501", "context": {}}}),
}


@pytest.mark.parametrize("scenario", STUCK)
@pytest.mark.parametrize("days", [2, 60])
def test_passado_o_dia_sem_o_fim_o_operador_e_avisado_uma_vez(scenario, days):
    status, ifood, data = STUCK[scenario]
    order = _order(status, minutes_ago=days * DAY, ifood=ifood, data=data)

    _sweep()
    _sweep()

    alerts = _behind()
    assert [alert.order_ref for alert in alerts] == [order.ref]
    assert "o iFood não avisou o fim dele" in alerts[0].message
    assert ("cancele" in alerts[0].message) is (status != "ready")  # o que a tela permite em cada etapa


@pytest.mark.parametrize("scenario", STUCK)
def test_passado_o_dia_os_gestos_de_sempre_encerram_sem_falar_com_o_ifood(scenario):
    status, ifood, data = STUCK[scenario]
    with patch.object(ifood_callbacks, "fetch_cancellation_reasons", side_effect=AssertionError("consultou o iFood")):
        order = _order(status, minutes_ago=2 * DAY, ifood=ifood, data=data)
        for _ in range(5):
            if order.status == "completed":
                break
            assert operator_orders.advance_block(order) == operator_orders.AdvanceBlock.NONE
            operator_orders.advance_order(order, actor="gestor:marina")
            order.refresh_from_db()
        assert order.status == "completed"
        _sweep()
        assert _behind() == []
        Order.objects.all().update(ref="IFOOD-AVANCOU", external_ref="outro")

        if status != "ready":
            order = _order(status, minutes_ago=2 * DAY, ifood=ifood, data=data)
            assert operator_orders.cancel_order(
                order, reason="Problemas na loja", reason_key="store_closing", actor="gestor:marina") is True
            order.refresh_from_db()
            assert order.status == "cancelled"
    assert not Directive.objects.filter(topic=IFOOD_STATUS_CALLBACK).exists()


@pytest.mark.parametrize("minutes_ago, data", [
    (60, {}),
    (2 * DAY, {"delivery_date": timezone.localdate().isoformat()}),
    (2 * DAY, {"delivery_date": (timezone.localdate() + timedelta(days=1)).isoformat()}),
], ids=["de agora", "agendado para hoje", "agendado para amanhã"])
def test_no_dia_do_pedido_quem_decide_segue_sendo_o_ifood(minutes_ago, data):
    order = _order("ready", minutes_ago=minutes_ago, data=data)

    assert operator_orders.advance_block(order) == operator_orders.AdvanceBlock.IFOOD_WAITING_PICKUP
    _sweep()
    assert _behind() == []


def test_cancelado_no_ifood_tambem_e_fim_e_nao_se_avanca():
    order = _order("ready", minutes_ago=2 * DAY, ifood={"remote_cancelled": _fact(2 * DAY)})

    _sweep()

    assert _behind() == []
    assert operator_orders.advance_block(order) == operator_orders.AdvanceBlock.IFOOD_WAITING_PICKUP


def test_entregue_com_o_entregador_na_rua_espera_a_volta_dele():
    """O gesto é "Entregador voltou", que o quadro já pede; "avance o pedido" seria recusado."""
    order = _order("delivered", minutes_ago=2 * DAY, ifood={"delivered_by": "MERCHANT"}, data={
        "payment": {"method": "cash", "collection": "on_delivery"}, "dispatch": {"trip_id": "trip-1"}})

    _sweep()

    assert operator_orders.advance_block(order) == operator_orders.AdvanceBlock.COURIER_NOT_BACK
    assert _behind() == []


def test_a_resposta_atrasada_ao_cancelamento_da_loja_nao_vira_susto():
    """O cancelamento que a própria loja pediu, confirmado dias depois, não avisa "Não prepare"."""
    status, ifood, data = STUCK["cancelamento pedido e nunca respondido"]
    order = _order(status, minutes_ago=2 * DAY, ifood=ifood, data=data)

    with patch.object(order_acceptance_alerts, "notify_marketplace_cancellation") as notice:
        outcome = ifood_events._process_cancellation("can-1", order.external_ref, {"CANCEL_ORIGIN": "RESTAURANT"})

    order.refresh_from_db()
    assert (outcome, order.status) == ("ingested", "cancelled")
    notice.assert_not_called()


def test_o_codigo_de_entrega_validado_tambem_libera_o_encerramento():
    """O CON se perdeu, mas o código de entrega diz que o cliente recebeu."""
    order = _order("ready", minutes_ago=240, ifood={
        "remote_confirmed": _fact(230), "logistics": {"DELIVERY_DROP_CODE_VALIDATION_SUCCESS": _fact(200)}})

    _sweep()

    assert "o iFood já concluiu" in _behind()[0].message
    assert operator_orders.advance_block(order) == operator_orders.AdvanceBlock.NONE
