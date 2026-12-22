"""O evento do iFood que quebra ao ser aplicado avisa o operador na hora (DEV-2026-1362).

Medido no alpha em 17/12/2026: o CON de três pedidos entregues (2013 e 6358 em
05/12, 4067 em 11/12) quebrou no processamento, ficou ``failed`` na idempotência
e sem ACK; o iFood reentregou por uns 40 minutos e desistiu. Ninguém soube: o
poll só registrava no log, e o primeiro sinal foi o ``ifood_order_behind``,
quase 3 h depois, sem dizer que um evento tinha se perdido.

Agora o evento que quebra vira aviso na hora, no pedido: o que o iFood disse, em
que estado o pedido ficou aqui e o que fazer. O aviso fecha sozinho quando a
reentrega dá certo ou quando o pedido chega aonde o evento o levaria.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.test import override_settings
from shopman.orderman.models import IdempotencyKey, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact
from shopman.shop.services import ifood_events, webhook_idempotency

pytestmark = pytest.mark.django_db

ALERT_TYPE = "ifood_event_failed"


@pytest.fixture(autouse=True)
def isolated_ifood_config():
    with override_settings(SHOPMAN_IFOOD={"merchant_id": "test-store"}):
        yield


def _order(status, *, delivered_by="IFOOD"):
    return Order.objects.create(
        ref="IFOOD-261205-2013", channel_ref="ifood", external_ref="order-1", status=status,
        data={
            "fulfillment_type": "delivery",
            "payment": {"method": "external", "status": "paid"},
            "ifood": {"delivered_by": delivered_by, "display_id": "2013"},
        },
    )


def _event(code, event_id="evt-1", order_id="order-1"):
    return {"id": event_id, "code": code, "orderId": order_id, "merchantId": "test-store"}


def _poll(*events):
    with patch.object(ifood_events, "acknowledge", return_value=True) as ack:
        summary = ifood_events.process_events(list(events))
    return summary, ack


def _open_alerts():
    return list(OperatorAlert.objects.filter(type=ALERT_TYPE, resolved_at__isnull=True))


def _the_alert():
    alerts = _open_alerts()
    assert len(alerts) == 1, "o evento que quebrou precisa de UM aviso ao operador"
    return alerts[0]


def _claim_status(event_id):
    key = f"event:{webhook_idempotency.stable_webhook_key(event_id)}"
    return IdempotencyKey.objects.get(scope="webhook:ifood", key=key).status


_BREAKS = RuntimeError("completed -> preparing")


def test_con_que_quebra_avisa_na_hora_com_o_pedido_e_o_que_fazer():
    """O caso do alpha: entregue pelo iFood, o CON quebra e o pedido fica aceito aqui."""
    order = _order(Order.Status.ACCEPTED)

    with patch.object(ifood_events, "_reconcile_locked", side_effect=_BREAKS):
        summary, ack = _poll(_event("CON"))

    assert summary["failed"] == 1
    ack.assert_not_called()
    assert _claim_status("evt-1") == "failed"
    alert = _the_alert()
    assert alert.order_ref == order.ref
    assert alert.audience == "orders"
    assert "O iFood concluiu o pedido IFOOD-261205-2013 (iFood #2013)" in alert.message
    assert "segue aceito" in alert.message
    assert "Encerre o pedido aqui." in alert.message
    assert "—" not in alert.message


def test_reentrega_que_quebra_nao_repete_o_aviso_e_a_que_entra_o_fecha():
    order = _order(Order.Status.ACCEPTED)
    with patch.object(ifood_events, "_reconcile_locked", side_effect=_BREAKS):
        _poll(_event("CON"))
        _poll(_event("CON"))
    assert len(_open_alerts()) == 1  # um aviso por evento, não um por poll

    summary, ack = _poll(_event("CON"))

    assert summary["ingested"] == 1
    ack.assert_called_once_with(["evt-1"])
    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED
    assert _open_alerts() == []
    assert OperatorAlert.objects.filter(type=ALERT_TYPE, resolved_at__isnull=False).count() == 1


@pytest.mark.parametrize(
    ("code", "status", "breaks", "fact", "action", "reached"),
    [
        ("CFM", Order.Status.NEW, "_reconcile_locked", "confirmou", "Aceite o pedido aqui.", Order.Status.ACCEPTED),
        ("DSP", Order.Status.READY, "_reconcile_locked", "despachou", "saída para entrega", Order.Status.DISPATCHED),
        ("CON", Order.Status.ACCEPTED, "_reconcile_locked", "concluiu", "Encerre o pedido aqui.", Order.Status.COMPLETED),
        ("CAN", Order.Status.ACCEPTED, "_record_cancellation_facts", "cancelou", "Não entregue", Order.Status.CANCELLED),
    ],
)
def test_aviso_fecha_quando_o_pedido_chega_aonde_o_evento_levaria(code, status, breaks, fact, action, reached):
    order = _order(status, delivered_by="MERCHANT" if code == "DSP" else "IFOOD")
    with patch.object(ifood_events, breaks, side_effect=_BREAKS):
        _poll(_event(code))
    alert = _the_alert()
    assert f"O iFood {fact} o pedido" in alert.message and action in alert.message

    # Enquanto o pedido não chega lá, o aviso segue aberto.
    resolve_alerts_ended_by_fact()
    assert len(_open_alerts()) == 1

    Order.objects.filter(pk=order.pk).update(status=reached)  # alguém fez aqui o que o iFood disse
    resolve_alerts_ended_by_fact()

    assert _open_alerts() == []
    alert.refresh_from_db()
    assert alert.resolved_by.startswith("sistema: pedido já")


@pytest.mark.parametrize(
    ("code", "status", "delivered_by"),
    [("CFM", Order.Status.NEW, "IFOOD"), ("DSP", Order.Status.READY, "MERCHANT"), ("CON", Order.Status.ACCEPTED, "IFOOD")],
)
def test_pedido_cancelado_aqui_nao_e_o_destino_do_evento_que_leva_adiante(code, status, delivered_by):
    """Achado do revisor no #5421 (#5425): o iFood seguiu o pedido e aqui ele foi cancelado. Divergência, não destino."""
    order = _order(status, delivered_by=delivered_by)
    with patch.object(ifood_events, "_reconcile_locked", side_effect=_BREAKS):
        _poll(_event(code))
    assert len(_open_alerts()) == 1

    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    resolve_alerts_ended_by_fact()

    assert len(_open_alerts()) == 1, f"o {code} que falhou fechou com o pedido cancelado aqui: a divergência sumiu"


def test_evento_que_escapa_avisa_e_nao_derruba_o_lote():
    """Uma exceção fora do tratador (aqui, a alteração de itens) não leva o lote junto."""
    order = _order(Order.Status.ACCEPTED)
    escaped = None
    with patch.object(ifood_events, "_process_patch", side_effect=_BREAKS):
        try:
            summary, ack = _poll(_event("ORDER_PATCHED", "evt-patch"), _event("ADR", "evt-adr"))
        except RuntimeError as exc:
            escaped = exc
    assert escaped is None, "o evento que quebra levou o lote inteiro junto, sem ACK para ninguém"

    assert summary["failed"] == 1 and summary["ignored"] == 1
    ack.assert_called_once_with(["evt-adr"])
    alert = _the_alert()
    assert "alterou os itens do pedido IFOOD-261205-2013" in alert.message
    assert "Confira os itens no Portal do iFood" in alert.message

    # Sem estado a alcançar: pedido encerrado não fecha o aviso; só o evento entrando.
    Order.objects.filter(pk=order.pk).update(status=Order.Status.COMPLETED)
    resolve_alerts_ended_by_fact()
    assert len(_open_alerts()) == 1


def test_evento_de_pedido_que_ainda_nao_existe_nao_avisa():
    """O CON antes do PLACED espera a reentrega calado: o pedido que não entrou tem o aviso dele."""
    summary, ack = _poll(_event("CON", order_id="order-que-nao-veio"))

    assert summary["failed"] == 1
    ack.assert_not_called()
    assert _open_alerts() == []


def test_aviso_que_falha_nao_derruba_o_poll():
    _order(Order.Status.ACCEPTED)
    with (
        patch.object(ifood_events, "_reconcile_locked", side_effect=_BREAKS),
        # O banco do aviso piscou: quebra a camada de baixo, e o código de verdade decide.
        patch("shopman.shop.adapters.alert.create", side_effect=RuntimeError("banco piscou")),
    ):
        summary, ack = _poll(_event("CON"))

    assert summary["failed"] == 1
    ack.assert_not_called()
    assert _claim_status("evt-1") == "failed"
    assert _open_alerts() == []


def test_telefone_novo_que_nao_se_le_avisa_no_mesmo_ciclo():
    """Achado do revisor: a releitura do pedido para o telefone novo quebra, e o tratador a pegava calado."""
    _order(Order.Status.ACCEPTED)
    event = {**_event("DELIVERY_PHONE_CHANGE", "evt-phone"), "oldPhone": "0800 000"}
    with patch("shopman.shop.services.ifood_orders.fetch_order", side_effect=RuntimeError("iFood fora")):
        summary, ack = _poll(event)

    assert summary["failed"] == 1
    ack.assert_not_called()
    alert = _the_alert()
    assert "mudou o telefone do pedido IFOOD-261205-2013" in alert.message
    assert "Confira o telefone no Portal do iFood" in alert.message
