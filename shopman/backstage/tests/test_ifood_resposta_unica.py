"""O fim que o iFood já deu, lido por todas as portas (DEV-2026-1801).

A tabela inteira: cada pedido (modalidade e estado) contra cada coisa que o iFood pode ter dito.
As 240 células e o que se espera delas são gerados de :func:`_expected`, não escritos à mão.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import transaction
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Directive, Order
from shopman.orderman.signals import order_changed

from shopman.backstage.projections import ifood as ifood_projection
from shopman.backstage.projections.order_queue import build_operator_order
from shopman.backstage.services import closing
from shopman.shop import lifecycle
from shopman.shop.config import ChannelConfig
from shopman.shop.directives import IFOOD_STATUS_CALLBACK
from shopman.shop.handlers import ifood_status
from shopman.shop.services import ifood_callbacks, ifood_events, operator_orders

pytestmark = pytest.mark.django_db
BEFORE_READY = ("new", "accepted", "preparing")
FLOW = (*BEFORE_READY, "ready", "dispatched", "delivered")
ROWS = [(mode, status) for mode in ("IFOOD", "MERCHANT") for status in FLOW]
ROWS += [("pickup", status) for status in FLOW[:4]]
SAID = ("nada", "concluiu", "cancelou", "pendente", "pendente e concluiu", "recusado", "não chegou")
#: O dia que passa não muda resposta nenhuma: o silêncio do iFood é outra tarefa.
COLUMNS = [(said, late) for said in SAID for late in (False, True)] + [("pendente e cancelou", True)]


def _expected(mode: str, status: str, said: str) -> tuple[str, str]:
    """``(onde o pedido termina, o que a tela diz se ele ficar aberto)``."""
    if said.endswith("cancelou"):  # nunca fecha como venda
        return ("cancelled", "") if status in BEFORE_READY else (status, "Cancelado no iFood")
    if said.endswith("concluiu"):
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
        fulfillment=ChannelConfig.Fulfillment(prep_start="operator"),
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
    end, label = _expected(mode, status, said)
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
    if ended:  # o iFood não ouve de novo o que ele mesmo encerrou
        assert Directive.objects.filter(topic=IFOOD_STATUS_CALLBACK).count() == sent


@pytest.mark.parametrize(("mode", "status"), [row for row in ROWS if row[1] not in BEFORE_READY])
def test_cancelado_la_nao_vira_venda_por_nenhum_caminho(mode, status, django_capture_on_commit_callbacks):
    order = _order(mode, status, "cancelou")
    with django_capture_on_commit_callbacks(execute=True):
        operator_orders.confirm_received(order, actor="delivery.auto_complete")
        lifecycle._complete_after_handoff(order)
        assert ifood_events._process_conclusion("con", "remoto") != "error"
        assert ifood_events._process_remote_progress("dsp", "remoto", dispatch=True) != "error"
    call_command("reconcile_ifood_orders", stdout=StringIO())
    order.refresh_from_db()
    assert order.status == status
    for row in closing.pending_open_orders(timezone.localdate()):
        assert "Conclua" not in row["path_sentence"]


def test_entregador_volta_com_o_cancelado_sem_virar_venda():
    order = _order("MERCHANT", "dispatched", "cancelou")
    order.data["payment"] = {"method": "cash", "collection": "on_delivery"}
    order.save(update_fields=["data"])
    assert operator_orders.courier_return(order).cash_q == 0
    assert operator_orders.courier_returned(order, actor="gestor:marina") == [order.ref]
    order.refresh_from_db()
    assert (order.status, operator_orders.courier_return_members(order)) == ("dispatched", [])


def test_codigo_de_entrega_validado_vale_como_conclusao():
    step = {"DELIVERY_DROP_CODE_VALIDATION_SUCCESS": {"observed_at": timezone.now().isoformat()}}
    order = _order("IFOOD", "new", logistics=step)
    screen = build_operator_order(order, user=None)
    assert not screen.can_cancel
    assert "Concluído no iFood" in ifood_projection.remote_ahead_label(order)
    assert ifood_callbacks.remote_status_observed(order, "accepted")
