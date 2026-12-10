"""Aceite pendente DEV-2026-312, tarefa 1: dispatch e retry do aceite.

Contra o ``main`` de hoje, o dispatch não manda ``{"deliveredBy": "MERCHANT"}``,
o handler não tem ``retry_delays_seconds`` próprio, o agendado conta o prazo do
``createdAt`` e o ``Tentar de novo`` reabre uma tentativa que o handler
encerraria. Os testes falham por asserção, nunca por coleta.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.dispatch import retry_policy
from shopman.orderman.exceptions import DirectiveTerminalError
from shopman.orderman.models import Directive, Order

from shopman.shop.handlers.ifood_status import IFoodStatusCallbackHandler
from shopman.shop.models import Channel
from shopman.shop.services import ifood_accept_sync, ifood_callbacks, ifood_ingest

IFOOD_CFG = {
    "client_id": "cid",
    "client_secret": "csecret",
    "merchant_id": "merchant-abc",
    "api_base": "https://mock-ifood.test",
}


def _headers():
    return patch(
        "shopman.shop.services.ifood_auth.headers_with_reason",
        return_value=({"Authorization": "Bearer teste"}, ""),
    )


def _channel():
    Channel.objects.update_or_create(
        ref="ifood",
        defaults={
            "name": "iFood",
            "is_active": True,
            "config": {"confirmation": {"mode": "manual", "external_sla_minutes": 8}},
        },
    )


@override_settings(SHOPMAN_IFOOD=IFOOD_CFG)
def test_dispatch_sends_delivered_by_merchant():
    with _headers(), patch("requests.post") as post:
        post.return_value.status_code = 202
        ifood_callbacks.dispatch("o1")

    assert post.call_args[0][0].endswith("/order/v1.0/orders/o1/dispatch")
    assert post.call_args[1]["json"] == {"deliveredBy": "MERCHANT"}


@override_settings(SHOPMAN_IFOOD=IFOOD_CFG)
def test_send_for_status_dispatch_sends_the_body():
    with _headers(), patch("requests.post") as post:
        post.return_value.status_code = 202
        sent = ifood_callbacks.send_for_status(
            "o1", "dispatched", fulfillment_type="delivery", delivered_by="MERCHANT",
        )

    assert sent is True
    assert post.call_args[1]["json"] == {"deliveredBy": "MERCHANT"}


@override_settings(SHOPMAN_IFOOD=IFOOD_CFG)
def test_ifood_delivery_does_not_send_dispatch():
    with _headers(), patch("requests.post") as post:
        sent = ifood_callbacks.send_for_status(
            "o1", "dispatched", fulfillment_type="delivery", delivered_by="IFOOD",
        )

    assert sent is False
    post.assert_not_called()


def test_the_retry_window_reaches_the_ifood_confirm_deadline():
    delays = getattr(IFoodStatusCallbackHandler, "retry_delays_seconds", None)
    assert delays, "o handler precisa de retry_delays_seconds próprio"
    assert 8 * 60 <= sum(delays) <= 9 * 60
    assert delays[0] <= 60
    assert retry_policy(IFoodStatusCallbackHandler(), 1)[0] == len(delays) + 1


def _deadline_payload(order_code, *, timing, created_at, preparation_start_at=None):
    payload = {
        "order_code": order_code,
        "merchant_id": "merchant-abc",
        "created_at": created_at,
        "customer": {"name": "Ana", "phone": "0800"},
        "delivery": {"type": "DELIVERY", "address": "Rua A, 1", "delivered_by": "MERCHANT"},
        "items": [{"sku": "PAO", "name": "Pão", "qty": "1", "unit_price_q": 100}],
        "payments": [],
        "totals": {"order_amount_q": 100},
    }
    if timing:
        payload["order_timing"] = timing
        payload["schedule"] = {"preparation_start_at": preparation_start_at}
    return payload


@pytest.mark.django_db
@pytest.mark.parametrize(("timing", "created_at", "start", "expected"), [
    ("SCHEDULED", "2026-12-10T12:00:00+00:00", "2026-12-12T12:00:00+00:00", "2026-12-12T12:08:00+00:00"),
    # Sem fuso o horário de preparo não é legível: vale o createdAt.
    ("SCHEDULED", "2026-12-10T12:00:00+00:00", "2026-12-12T12:00:00", "2026-12-10T12:08:00+00:00"),
    (None, "2026-12-10T12:00:00+00:00", None, "2026-12-10T12:08:00+00:00"),
])
def test_confirm_deadline_comes_from_the_right_clock(timing, created_at, start, expected):
    _channel()
    order = ifood_ingest.ingest(_deadline_payload("deadline-312", timing=timing, created_at=created_at,
                                                  preparation_start_at=start))

    assert order.data["ifood"]["confirm_by"] == expected


def _order(*, status="accepted", confirm_by=None):
    confirm_by = confirm_by or (timezone.now() + timedelta(minutes=6)).isoformat()
    return Order.objects.create(
        ref="IFD-RETRY",
        channel_ref="ifood",
        external_ref="ifood-order-retry",
        status=status,
        total_q=1000,
        data={"fulfillment_type": "delivery", "ifood": {"delivered_by": "IFOOD", "confirm_by": confirm_by}},
    )


def _accepted_directive(order, *, status="running"):
    return Directive.objects.create(
        topic="ifood.status_callback",
        status=status,
        attempts=1,
        dedupe_key=ifood_accept_sync.dedupe_key(order.ref),
        payload={"order_ref": order.ref, "ifood_order_id": order.external_ref, "status": "accepted"},
    )


@pytest.mark.django_db
def test_no_confirm_after_the_absolute_deadline():
    order = _order(confirm_by=(timezone.now() - timedelta(minutes=1)).isoformat())
    directive = _accepted_directive(order)

    with patch("shopman.shop.services.ifood_callbacks.send_for_status") as send:
        raised = None
        try:
            IFoodStatusCallbackHandler().handle(message=directive, ctx={})
        except DirectiveTerminalError as exc:
            raised = exc

    assert raised is not None, "o handler deveria encerrar a Directive depois do prazo"
    assert "prazo" in str(raised).lower() and "portal do iFood" in str(raised)
    send.assert_not_called()
    from shopman.backstage.models import OperatorAlert

    alert = OperatorAlert.objects.get(type="ifood_accept_not_delivered", order_ref=order.ref)
    # A ação é o tipo do alerta (`ifood_accept_not_delivered`); a copy é revisada na ficha.
    assert alert.message.strip()


@pytest.mark.django_db
def test_tentar_de_novo_recusa_depois_do_prazo():
    order = _order(confirm_by=(timezone.now() - timedelta(minutes=1)).isoformat())
    _accepted_directive(order, status="failed")

    raised = None
    try:
        ifood_accept_sync.retry(order, actor="teste")
    except ifood_accept_sync.AcceptRetryRefused as exc:
        raised = exc
    assert raised is not None, "o Tentar de novo deveria recusar depois do prazo"
    # A recusa é estruturada pelo tipo `AcceptRetryRefused`; a copy é revisada na ficha.
    assert "prazo" in str(raised).lower() and "portal do iFood" in str(raised)


@pytest.mark.django_db
def test_deadline_after_first_failure_updates_the_alert():
    order = _order(confirm_by=(timezone.now() + timedelta(minutes=6)).isoformat())
    directive = _accepted_directive(order)
    ifood_accept_sync.on_attempt_failed(order, directive)
    order.data["ifood"]["confirm_by"] = (timezone.now() - timedelta(minutes=1)).isoformat()
    order.save(update_fields=["data"])
    directive.attempts = 6
    directive.save(update_fields=["attempts"])

    with patch("shopman.shop.services.ifood_callbacks.send_for_status", return_value=True):
        try:
            IFoodStatusCallbackHandler().handle(message=directive, ctx={})
        except DirectiveTerminalError:
            pass

    from shopman.backstage.models import OperatorAlert

    alert = OperatorAlert.objects.get(type="ifood_accept_not_delivered", order_ref=order.ref)
    assert "portal do iFood" in alert.message
    assert "Tentar de novo" not in alert.message


@pytest.mark.django_db
def test_tentar_de_novo_reabre_a_janela_inteira():
    order = _order()
    directive = _accepted_directive(order, status="failed")
    directive.attempts = 5
    directive.last_error = "iFood 503"
    directive.save(update_fields=["attempts", "last_error"])

    ifood_accept_sync.retry(order, actor="teste")

    directive.refresh_from_db()
    assert directive.status == "queued"
    assert directive.attempts == 0
    assert directive.available_at <= timezone.now()
    delays = getattr(IFoodStatusCallbackHandler, "retry_delays_seconds", None)
    assert delays, "a régua nova precisa existir para o Tentar de novo ter a janela inteira"
    assert retry_policy(IFoodStatusCallbackHandler(), 1)[0] == len(delays) + 1
