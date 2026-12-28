"""O fim que o iFood já deu, lido por todas as portas (DEV-2026-1801).

A tabela inteira, gerada de :func:`_expected`: cada pedido contra cada coisa que o iFood pode ter dito.
"""

from __future__ import annotations

from contextlib import suppress
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import transaction
from django.test import override_settings
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.orderman.models import Directive, Order
from shopman.orderman.signals import order_changed

from shopman.backstage.models import DeliveryDevice, OperatorAlert
from shopman.backstage.projections import ifood as ifood_projection
from shopman.backstage.projections.order_queue import build_operator_order
from shopman.backstage.services import closing
from shopman.backstage.services.delivery_devices import PREFIX
from shopman.shop import lifecycle
from shopman.shop.config import ChannelConfig
from shopman.shop.directives import IFOOD_STATUS_CALLBACK
from shopman.shop.handlers import ifood_status
from shopman.shop.services import courier, ifood_callbacks, ifood_events, operator_orders, order_undo

pytestmark = pytest.mark.django_db
BEFORE_READY = ("new", "accepted", "preparing")
FLOW = (*BEFORE_READY, "ready", "dispatched", "delivered")
ROWS = [(mode, status) for mode in ("IFOOD", "MERCHANT") for status in FLOW] + [("pickup", status) for status in FLOW[:4]]
SAID = ("nada", "concluiu", "cancelou", "pendente", "pendente e concluiu", "recusado", "não chegou")
COLUMNS = [(said, late) for said in SAID for late in (False, True)] + [("pendente e cancelou", True)]


def _expected(mode: str, status: str, said: str, late: bool) -> tuple[str, str]:
    """``(onde termina, o que a tela diz se ficar aberto)``."""
    if said.endswith("cancelou"):  # nunca fecha como venda
        return ("cancelled", "") if status in BEFORE_READY else (status, "Cancelado no iFood")
    if said.endswith("concluiu") or late:  # passado o dia sem o fim, encerra aqui (DEV-2026-1737)
        return "completed", ""
    if said == "pendente":
        return status, "Aguardando cancelamento pelo iFood…"
    if mode == "IFOOD" and status in FLOW[:4]:  # quem diz que saiu é o iFood
        return "ready", "Aguardando entregador iFood…"
    return "completed", ""


@pytest.fixture(autouse=True)
def ifood():
    config = ChannelConfig(
        payment=ChannelConfig.Payment(method="external", timing="external"),
        fulfillment=ChannelConfig.Fulfillment(prep_start="operator", equipment=["card_machine"]),
    )
    order_changed.connect(ifood_status.on_order_status_changed, dispatch_uid="resposta-unica")
    with (
        override_settings(SHOPMAN_IFOOD={"merchant_id": "loja"}),
        patch.object(ChannelConfig, "for_channel", return_value=config),
        patch.object(ifood_callbacks, "fetch_cancellation_reasons", side_effect=AssertionError("consultou o iFood")),
    ):
        yield
    order_changed.disconnect(dispatch_uid="resposta-unica")


def _order(mode: str, status: str, said: str = "nada", late: bool = False, **facts) -> Order:
    seen = {"observed_at": timezone.now().isoformat()}
    if mode != "pickup":
        facts["delivered_by"] = mode
    if mode == "IFOOD" and status in FLOW[4:]:
        facts["remote_dispatched"] = seen
    data = {"fulfillment_type": "pickup" if mode == "pickup" else "delivery", "ifood": facts,
            "payment": {"method": "external", "gateway": "ifood", "status": "paid"}}
    if said.startswith("pendente") or said == "recusado":
        data["ifood_cancellation_request"] = {"id": "r", "state": "sent"}
    elif said == "não chegou":
        data["ifood_cancellation_request"] = {"id": "r", "state": "error", "retryable": False}
    order = Order.objects.create(
        ref="IFOOD-UNICA", channel_ref="ifood", external_ref="remoto", status=status, total_q=1000, data=data)
    if late:
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(days=2))
    if said.endswith("concluiu"):
        ifood_events._process_conclusion("con", "remoto")
    elif said.endswith("cancelou"):
        ifood_events._process_cancellation("can", "remoto", {"CANCEL_ORIGIN": "CUSTOMER"})
    elif said == "recusado":
        ifood_events._process_cancellation_refused({"metadata": {}}, "ref", "remoto")
    call_command("reconcile_ifood_orders", stdout=StringIO())
    order.refresh_from_db()
    return order


def _walk(order: Order, capture) -> Order:
    """Quem está no Gestor tocando em frente até o fim, ou até a porta recusar."""
    for _ in FLOW:
        order = Order.objects.get(pk=order.pk)
        if order.status in Order.TERMINAL_STATUSES:
            break
        step = operator_orders.confirm_order if order.status == "new" else operator_orders.advance_order
        try:
            with capture(execute=True), transaction.atomic():
                step(order, actor="gestor:marina")
        except ValueError:
            break
    return Order.objects.get(pk=order.pk)


def _cancel(order: Order) -> bool:
    try:
        return operator_orders.cancel_order(order, reason="Loja fechando", reason_key="store_closing", actor="gestor:marina")
    except ValueError:
        return False


@pytest.mark.parametrize(("said", "late"), COLUMNS)
@pytest.mark.parametrize(("mode", "status"), ROWS)
def test_celula(mode, status, said, late, django_capture_on_commit_callbacks):
    end, label = _expected(mode, status, said, late)
    order = _order(mode, status, said, late)
    sent = Directive.objects.filter(topic=IFOOD_STATUS_CALLBACK).count()
    ended = said.endswith(("concluiu", "cancelou"))
    if ended and order.status not in Order.TERMINAL_STATUSES:
        screen = build_operator_order(order, user=User(is_superuser=True, is_active=True))
        assert "Aguardando" not in screen.ifood_cancellation_notice + screen.advance_block_label
        assert not screen.can_cancel
        assert ("iFood cancelou" if label else "iFood já concluiu") in screen.cancel_block_label
        assert not _cancel(order)

    order = _walk(order, django_capture_on_commit_callbacks)

    assert order.status == end
    if label:
        screen = build_operator_order(order, user=None)
        assert screen.advance_block_label == label
        assert "gerente" in screen.advance_block_reason or not ended
    if ended or late:  # o iFood não ouve de novo o que ele mesmo encerrou, nem dias depois
        assert Directive.objects.filter(topic=IFOOD_STATUS_CALLBACK).count() == sent


@pytest.mark.parametrize(("mode", "status"), [row for row in ROWS if row[1] not in BEFORE_READY])
def test_cancelado_la_nao_vira_venda_por_nenhum_caminho(mode, status, django_capture_on_commit_callbacks):
    order = _order(mode, status, "cancelou")
    with django_capture_on_commit_callbacks(execute=True):
        operator_orders.confirm_received(order, actor="delivery.auto_complete")
        lifecycle._complete_after_handoff(order)
        assert ifood_events._process_conclusion("con", "remoto") != "error"
        assert ifood_events._process_remote_progress("dsp", "remoto", dispatch=True) != "error"
    OperatorAlert.objects.create(type="ifood_order_behind", severity="warning", message="Encerre aqui", order_ref=order.ref)
    call_command("reconcile_ifood_orders", stdout=StringIO())
    order.refresh_from_db()
    assert order.status == status and not OperatorAlert.objects.filter(type="ifood_order_behind", resolved_at=None).exists()
    for row in closing.pending_open_orders(timezone.localdate()):
        assert "Conclua" not in row["path_sentence"]


#: O que ainda pode estar pendente na entrega da loja quando o fim chega, e em que estado. A fila é a DEV-2026-1803.
PENDING = {"dinheiro": FLOW[3:], "cartão": FLOW[3:], "troco": FLOW[4:], "troco na chamada": FLOW[3:4], "outro pedido junto": FLOW[4:], "corrida": FLOW[3:5],
           "saída a gravar": FLOW[3:4], "retirada a pagar": FLOW[3:4]}
DOOR = {"cartão": ("29,00", "maquininha")} | dict.fromkeys(("dinheiro", "troco", "troco na chamada", "outro pedido junto"), ("29,00", "Entrada de caixa"))


def _pending_order(what: str, status: str, shift, ref: str = "remoto") -> Order:
    due = {"pending_q": 2900, "methods": [{"method": "CASH", "prepaid": False, "value_q": 2900}]}
    order = Order.objects.create(ref=ref, channel_ref="ifood", external_ref=ref, status="ready", total_q=2900, data={
        "fulfillment_type": "pickup" if "retirada" in what else "delivery", "ifood": {"delivered_by": "MERCHANT", "payments": due},
        "payment": {"method": "debit" if what == "cartão" else "cash", "collection": "on_delivery", "change_for_q": 5000 * ("troco" in what)}})
    if what == "troco na chamada":  # a custódia sai com o pedido ainda "pronto"
        operator_orders.record_partner_custody(order, actor="gestor:marina", change_out_q=2100, cash_shift=shift)
    if what in ("corrida", "troco na chamada"):
        order.data["courier"] = {"ride_ref": "R1", "status": "A"}
        order.save(update_fields=["data"])
    if what == "saída a gravar":
        order_undo.request_handoff(order, to_status="dispatched", actor="gestor:marina", seconds=0)
    if status != "ready":
        _leave(order, what, shift)
    if status == "delivered":
        operator_orders.confirm_received(order, actor="gestor:marina")
    return Order.objects.get(pk=order.pk)


def _leave(order: Order, what: str, shift) -> None:
    machine = f"{PREFIX}{DeliveryDevice.objects.get_or_create(label='Azul', identification='AZ')[0].ref}"
    operator_orders.advance_order(
        order, actor="gestor:marina", target_status="dispatched", cash_shift=shift, trip_ref="remoto" if order.ref == "bom" else None,
        change_out_q=2100 if what == "troco" else None, equipment=[machine] if what == "cartão" else None)


@pytest.mark.parametrize("end", ["concluiu", "cancelou"])
@pytest.mark.parametrize(("what", "status"), [(what, status) for what, states in PENDING.items() for status in states])
def test_pendencia_na_hora_do_fim(what, status, end):
    marina = User.objects.create_superuser("marina", password="pw")
    shift = cash.open_shift(operator=marina, float_q=20000)
    order, cancelled = _pending_order(what, status, shift), end == "cancelou"
    good = _pending_order(what, status, shift, "bom") if "junto" in what else None
    if cancelled:
        ifood_events._process_cancellation("can", "remoto", {"CANCEL_ORIGIN": "CUSTOMER"})
    else:
        ifood_events._process_conclusion("con", "remoto")
    order.refresh_from_db()
    if what in ("corrida", "troco na chamada"):
        assert [courier.apply_status(order, letter, source="webhook") for letter in "EF"] == ["applied"] * 2
    if what == "saída a gravar":
        order_undo.commit_handoff(order.ref, order_undo.pending_handoff(order).get("token", ""))
    order.refresh_from_db()
    screen = build_operator_order(order, user=marina)
    if cancelled:
        assert "iFood cancelou" in screen.advance_block_reason and not screen.can_settle_delivery_cash
        assert "iFood cancelou" in operator_orders.counter_hand_over_block(order) or "retirada" not in what
        if (status != "ready" or "chamada" in what) and what in DOOR:
            assert all(word in text for word in DOOR[what] for text in (screen.advance_block_reason, " ".join(screen.courier_return_lines)))
    for gesture in (
        lambda: _leave(order, what, shift), lambda: operator_orders.courier_returned(order, actor="gestor:marina", cash_shift=shift),
        lambda: operator_orders.settle_delivery_cash(order, cash_shift=shift, actor="gestor:marina"),
        lambda: operator_orders.advance_order(order, actor="gestor:marina"),
    ):
        with suppress(ValueError):
            gesture()
        order.refresh_from_db()
    assert not (operator_orders.courier_change(order).pending or operator_orders.equipment_custody(order).pending)
    assert bool(order.data["payment"].get("cod_settled_at")) != cancelled
    assert order.status == (status if cancelled else "completed")
    assert good is None or Order.objects.get(pk=good.pk).status == "completed"


def test_o_que_ja_foi_acertado_nao_diz_que_ficou_fora_do_caixa():
    marina = User.objects.create_superuser("marina", password="pw")
    shift = cash.open_shift(operator=marina, float_q=20000)
    order = _pending_order("cartão", "delivered", shift)
    operator_orders.settle_delivery_cash(order, cash_shift=shift, actor="gestor:marina")
    ifood_events._process_cancellation("can", "remoto", {"CANCEL_ORIGIN": "CUSTOMER"})
    order.refresh_from_db()
    assert build_operator_order(order, user=marina).advance_block_reason.endswith("chame o gerente.")


def test_codigo_de_entrega_validado_vale_como_conclusao():
    step = {"DELIVERY_DROP_CODE_VALIDATION_SUCCESS": {"observed_at": timezone.now().isoformat()}}
    order = _order("IFOOD", "new", logistics=step)
    assert not build_operator_order(order, user=None).can_cancel
    assert "Concluído no iFood" in ifood_projection.remote_ahead_label(order)
    assert ifood_callbacks.remote_status_observed(order, "accepted")
