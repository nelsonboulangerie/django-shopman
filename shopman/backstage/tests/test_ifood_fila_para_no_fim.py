"""O iFood deu o fim do pedido com mensagem nossa a caminho (DEV-2026-1803).

Cada mensagem que age depois sozinha, em cada estado do pedido, contra cada jeito de o iFood dar o fim.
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
from shopman.shop.services import cancellation, ifood_accept_sync, ifood_callbacks, ifood_events

pytestmark = pytest.mark.django_db
#: O que vai na mensagem, o que aconteceu com ela em volta do fim, e como o fim chega.
SENT = {"cancelamento": "cancelled", "aceite": "accepted", "pronto": "ready", "saída": "dispatched"}
FATE = ("na fila", "recusada depois do fim", "esgotada depois do fim", "falhou antes do fim")
END = {"concluiu": "CON", "cancelou": "CAN", "código de entrega": "DELIVERY_DROP_CODE_VALIDATION_SUCCESS"}
CELLS = [(sent, fate, status, end) for sent in SENT for fate in FATE for status in ("accepted", "ready", "dispatched", "delivered")
         for end in END if (sent, end) != ("saída", "código de entrega")]  # quem sai é o iFood: essa mensagem não existe
#: O pedido já tinha acabado aqui quando o fim chegou lá, com o aviso aberto.
CELLS += [(sent, "falhou antes do fim", status, end) for sent in SENT for status in ("completed", "cancelled") for end in END]


@pytest.fixture(autouse=True)
def loja(db):
    Shop.objects.create(name="Loja")
    Channel.objects.create(ref="ifood", name="iFood", is_active=True, config={"payment": {"method": "external", "timing": "external"}})
    with override_settings(SHOPMAN_IFOOD={"merchant_id": "loja"}), patch.object(ifood_events, "acknowledge", return_value=True):
        yield


def _order(status: str, courier: str = "MERCHANT", **data) -> Order:
    return Order.objects.create(ref="IFOOD-FILA", channel_ref="ifood", external_ref="remoto", status=status, total_q=1000, data={
        "fulfillment_type": "delivery", "ifood": {"delivered_by": courier},
        "payment": {"method": "external", "gateway": "ifood", "status": "paid"}, **data})


def _ifood_says(code: str, **event) -> None:
    ifood_events.process_events([{"id": code, "code": code, "orderId": "remoto", "merchantId": "loja", **event}])


def _open_alerts() -> set:
    return set(OperatorAlert.objects.filter(resolved_at=None).values_list("type", flat=True))


@pytest.mark.parametrize(("sent", "fate", "status", "end"), CELLS)
def test_depois_do_fim_nada_sai_e_nenhum_aviso_manda_seguir(sent, fate, status, end, django_capture_on_commit_callbacks):
    message = {"order_ref": "IFOOD-FILA", "ifood_order_id": "remoto", "status": SENT[sent]}
    request = {}
    if sent == "cancelamento":
        request = {"ifood_cancellation_request": {"id": "r", "state": "queued", "context": {}}}
        message |= {"cancellation_request_id": "r", "cancellation_reason": "x", "cancellation_code": "501"}
    final, status = status, "ready" if status in Order.TERMINAL_STATUSES else status
    order = _order(status, "IFOOD" if end == "código de entrega" else "MERCHANT", **request)
    task = create_deduped(IFOOD_STATUS_CALLBACK, payload=message, dedupe_key="m")
    handler, left = IFoodStatusCallbackHandler(), []

    def network(*args, **kwargs):
        left.append(args)
        if fate == "recusada depois do fim":  # já tinha saído: o fim chega antes da resposta
            _ifood_says(END[end])
            raise ifood_callbacks.IFoodCallbackError("recusado", retryable=False)

    with django_capture_on_commit_callbacks(execute=True), patch.object(ifood_callbacks, "send_action", side_effect=network):
        if fate == "falhou antes do fim":
            if sent == "aceite":
                ifood_accept_sync.on_attempt_failed(order, task)
            handler.on_terminal_failure(message=task)
            assert len(_open_alerts()) == 1
            Order.objects.filter(pk=order.pk).update(status=final)
        if fate != "recusada depois do fim":
            _ifood_says(END[end])
        if fate == "esgotada depois do fim":
            handler.on_terminal_failure(message=task)
        else:
            try:
                handler.handle(message=task, ctx={})
            except DirectiveError:
                assert fate == "recusada depois do fim"

    assert len(left) == (fate == "recusada depois do fim")
    assert _open_alerts() <= {"ifood_cancelled_not_applied"}


@pytest.mark.parametrize("end", ["concluiu", "cancelou"])
@pytest.mark.parametrize("status", ["accepted", "ready", "dispatched", "delivered"])
def test_cancelar_depois_do_fim_nao_abre_pedido_nenhum(status, end):
    order = _order(status)
    order.data["ifood"]["remote_concluded" if end == "concluiu" else "remote_cancelled"] = {"observed_at": "2026-12-28T10:00:00-03:00"}
    order.save(update_fields=["data"])
    cancellation.cancel(order, reason="Loja fechando", actor="system:rotina", extra_data={"ifood_cancellation_code": "501"})
    order.refresh_from_db()
    assert "ifood_cancellation_request" not in order.data
    assert not Directive.objects.filter(topic=IFOOD_STATUS_CALLBACK).exists()
    assert order.status == ("cancelled" if (status, end) == ("accepted", "cancelou") else status)


@pytest.mark.parametrize("end", ["CON", "CAN"])
def test_a_recusa_que_chega_como_evento_depois_do_fim_nao_abre_aviso(end, django_capture_on_commit_callbacks):
    _order("ready", ifood_cancellation_request={"id": "r", "state": "sent"})
    with django_capture_on_commit_callbacks(execute=True):
        _ifood_says(end)
        _ifood_says("CANCELLATION_REQUEST_FAILED", metadata={"reason": "x"})
    assert _open_alerts() <= {"ifood_cancelled_not_applied"}


@pytest.mark.parametrize(("end", "status"), [("CON", "delivered"), ("CAN", "accepted")])
def test_a_falha_ao_fechar_o_aviso_nao_desfaz_o_evento_ja_aplicado(end, status):
    _order(status)
    with patch("shopman.shop.handlers.alert_resolution.resolve", side_effect=RuntimeError("banco")):
        summary = ifood_events.process_events([{"id": end, "code": end, "orderId": "remoto", "merchantId": "loja"}])
    assert (summary["failed"], summary["acked"]) == (0, True)
    assert "ifood_event_failed" not in _open_alerts()
