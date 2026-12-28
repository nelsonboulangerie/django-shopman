"""O iFood deu o fim do pedido com mensagem nossa a caminho (DEV-2026-1803).

Cada mensagem que age depois sozinha, em cada estado aberto, contra "concluiu" e "cancelou".
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.test import override_settings
from shopman.orderman.exceptions import DirectiveError
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.directives import IFOOD_STATUS_CALLBACK, create_deduped
from shopman.shop.handlers.ifood_status import IFoodStatusCallbackHandler
from shopman.shop.models import Channel, Shop
from shopman.shop.services import cancellation, ifood_callbacks, ifood_events

pytestmark = pytest.mark.django_db
#: O que vai na mensagem, e o que aconteceu com ela em volta do fim.
SENT = {"cancelamento": "cancelled", "pronto": "ready", "saída": "dispatched"}
FATE = ("na fila", "recusada depois do fim", "esgotada depois do fim", "esgotada antes do fim")
CELLS = [(sent, fate, status, end) for sent in SENT for fate in FATE for status in ("ready", "dispatched", "delivered")
         for end in ("concluiu", "cancelou")]


@pytest.fixture(autouse=True)
def loja(db):
    Shop.objects.create(name="Loja")
    Channel.objects.create(ref="ifood", name="iFood", is_active=True, config={"payment": {"method": "external", "timing": "external"}})
    with override_settings(SHOPMAN_IFOOD={"merchant_id": "loja"}):
        yield


def _order(status: str, **data) -> Order:
    return Order.objects.create(ref="IFOOD-FILA", channel_ref="ifood", external_ref="remoto", status=status, total_q=1000, data={
        "fulfillment_type": "delivery", "ifood": {"delivered_by": "MERCHANT"},
        "payment": {"method": "external", "gateway": "ifood", "status": "paid"}, **data})


def _ifood_says(end: str) -> None:
    if end == "concluiu":
        ifood_events._process_conclusion("con", "remoto")
    else:
        ifood_events._process_cancellation("can", "remoto", {"CANCEL_ORIGIN": "CUSTOMER"})


@pytest.mark.parametrize(("sent", "fate", "status", "end"), CELLS)
def test_depois_do_fim_nada_sai_e_nenhum_aviso_manda_seguir(sent, fate, status, end, django_capture_on_commit_callbacks):
    message = {"order_ref": "IFOOD-FILA", "ifood_order_id": "remoto", "status": SENT[sent]}
    request = {}
    if sent == "cancelamento":
        request = {"ifood_cancellation_request": {"id": "r", "state": "queued", "context": {}}}
        message |= {"cancellation_request_id": "r", "cancellation_reason": "x", "cancellation_code": "501"}
    _order(status, **request)
    task = create_deduped(IFOOD_STATUS_CALLBACK, payload=message, dedupe_key="m")
    handler, left = IFoodStatusCallbackHandler(), []

    def network(*args, **kwargs):
        left.append(args)
        if fate == "recusada depois do fim":  # já tinha saído: o fim chega antes da resposta
            _ifood_says(end)
            raise ifood_callbacks.IFoodCallbackError("recusado", retryable=False)

    with django_capture_on_commit_callbacks(execute=True), patch.object(ifood_callbacks, "send_action", side_effect=network):
        if fate == "esgotada antes do fim":
            handler.on_terminal_failure(message=task)
            assert OperatorAlert.objects.filter(resolved_at=None).count() == 1
        if fate != "recusada depois do fim":
            _ifood_says(end)
        if fate == "esgotada depois do fim":
            handler.on_terminal_failure(message=task)
        else:
            try:
                handler.handle(message=task, ctx={})
            except DirectiveError:
                assert fate == "recusada depois do fim"

    assert len(left) == (fate == "recusada depois do fim")
    open_types = set(OperatorAlert.objects.filter(resolved_at=None).values_list("type", flat=True))
    assert open_types <= {"ifood_cancelled_not_applied"}


@pytest.mark.parametrize("status", ["ready", "dispatched", "delivered"])
def test_cancelar_o_que_o_ifood_concluiu_nao_abre_pedido_nenhum(status):
    order = _order(status)
    order.data["ifood"]["remote_concluded"] = {"observed_at": "2026-12-28T10:00:00-03:00"}
    order.save(update_fields=["data"])
    assert cancellation.cancel(order, reason="Loja fechando", actor="system:rotina") is False
    order.refresh_from_db()
    assert "ifood_cancellation_request" not in order.data
    assert not Directive.objects.filter(topic=IFOOD_STATUS_CALLBACK).exists()
