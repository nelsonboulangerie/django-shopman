"""A DANFE pedida no fechamento fica devida quando a nota autoriza (DEV-2026-1488).

A rede de baixo do caminho da tela: o Pix confirmado depois de um recarregar, ou a
aba fechada, deixavam a nota sem papel e sem aviso. Com a nota autorizada, o papel
pedido vira ``requested``; se a tela nunca o compuser, a varredura alerta.
"""

from __future__ import annotations

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.models import OperatorAlert
from shopman.backstage.services import pos_print_outcome
from shopman.shop.signals import nfce_authorized


def _order(ref: str, *, channel="pdv", channels=("print",), fulfillment="pickup", counter_print=None) -> Order:
    data = {"receipt": {"channels": list(channels)}, "fulfillment_type": fulfillment}
    if counter_print is not None:
        data["counter_print"] = counter_print
    return Order.objects.create(
        ref=ref, channel_ref=channel, session_key=f"s-{ref}", status=Order.Status.COMPLETED, total_q=1000, data=data
    )


def _danfe(ref: str) -> dict:
    return (Order.objects.get(ref=ref).data.get("counter_print") or {}).get("danfe") or {}


class DanfeDueOnAuthorizationTests(TestCase):
    def _authorize(self, order: Order) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            nfce_authorized.send(sender=type(self), order=order)

    def test_counter_sale_that_asked_for_paper_owes_the_danfe(self) -> None:
        order = _order("PDV-ND-1")

        self._authorize(order)

        self.assertEqual(_danfe("PDV-ND-1").get("status"), "requested")

    def test_the_screen_never_printing_becomes_an_alert(self) -> None:
        """O Pix confirmou depois de um recarregar: a tela não sabia que a nota era devida."""
        order = _order("PDV-ND-2")
        self._authorize(order)

        pos_print_outcome.sweep_unanswered(now=timezone.now() + timedelta(minutes=3))

        self.assertEqual(_danfe("PDV-ND-2").get("status"), "failed")
        self.assertTrue(OperatorAlert.objects.filter(type="pos_print_failed", order_ref="PDV-ND-2").exists())

    def test_what_the_screen_already_said_wins(self) -> None:
        sent = {"danfe": {"status": "sent", "detail": "", "at": timezone.now().isoformat(), "terminal_ref": ""}}
        order = _order("PDV-ND-3", counter_print=sent)

        self._authorize(order)

        self.assertEqual(_danfe("PDV-ND-3").get("status"), "sent")

    def test_no_paper_owed_without_print_for_delivery_or_outside_the_counter(self) -> None:
        for order in (
            _order("PDV-ND-4", channels=("email",)),
            _order("PDV-ND-5", fulfillment="delivery"),  # a DANFE da entrega sai no despacho
            _order("WEB-ND-6", channel="web"),
        ):
            self._authorize(order)
            self.assertEqual(_danfe(order.ref), {}, order.ref)
