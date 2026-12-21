"""O papel que a venda do balcão pediu nunca falha calado: fato e alerta (DEV-2026-1492).

Prova do alpha (21/12/2026, PDV-261221-N85): a venda pediu "imprimir nota", o
servidor compôs a DANFE e o papel não saiu; nada ficou registrado, nenhum aviso
chegou a ninguém. Aqui: o relato da tela vira fato e alerta, o papel enviado
fecha o alerta, e a DANFE composta sem relato é pega pela varredura do
``maintenance_worker``.
"""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from shopman.cashman.models import Shift
from shopman.orderman.models import Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.management.commands import maintenance_worker


def _order(ref: str, *, channels=("print", "email"), composed_ago: timedelta | None = None) -> Order:
    data = {"origin_channel": "pos", "receipt": {"channels": list(channels)}}
    if composed_ago is not None:
        data["danfe_printed_at"] = (timezone.now() - composed_ago).isoformat()
    return Order.objects.create(
        ref=ref,
        channel_ref="pdv",
        session_key=f"s-{ref}",
        status=Order.Status.COMPLETED,
        total_q=4000,
        data=data,
    )


def _open_alerts(ref: str):
    return OperatorAlert.objects.filter(type="pos_print_failed", order_ref=ref, resolved_at__isnull=True)


class PrintOutcomeEndpointTests(TestCase):
    def setUp(self) -> None:
        self.operator = get_user_model().objects.create_user("joyce", password="x", is_staff=True)
        ct = ContentType.objects.get_for_model(Shift)
        self.operator.user_permissions.add(Permission.objects.get(content_type=ct, codename="operate_pos"))
        self.client.force_login(self.operator)

    def _post(self, ref: str, **body):
        return self.client.post(
            f"/api/v1/backstage/pos/orders/{ref}/print-outcome/", body, content_type="application/json"
        )

    def test_failed_paper_becomes_fact_and_alert(self) -> None:
        _order("PDV-PO-1", composed_ago=timedelta(seconds=5))

        response = self._post("PDV-PO-1", document="danfe", status="failed", detail="O agente local não respondeu.")

        self.assertEqual(response.status_code, 200, response.content)
        fact = Order.objects.get(ref="PDV-PO-1").data["counter_print"]["danfe"]
        self.assertEqual(fact["status"], "failed")
        self.assertEqual(fact["detail"], "O agente local não respondeu.")
        alert = _open_alerts("PDV-PO-1").get()
        self.assertIn("O agente local não respondeu.", alert.message)
        self.assertIn("Imprima de novo em Últimas vendas", alert.message)
        self.assertEqual(alert.audience, "operations")

    def test_paper_sent_again_resolves_the_alert(self) -> None:
        _order("PDV-PO-2", composed_ago=timedelta(seconds=5))
        self._post("PDV-PO-2", document="danfe", status="failed", detail="impressora fora")
        self.assertTrue(_open_alerts("PDV-PO-2").exists())

        response = self._post("PDV-PO-2", document="danfe", status="sent")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(_open_alerts("PDV-PO-2").exists())

    def test_receipt_sent_does_not_close_a_danfe_that_did_not_print(self) -> None:
        _order("PDV-PO-3", composed_ago=timedelta(seconds=5))
        self._post("PDV-PO-3", document="danfe", status="failed", detail="impressora fora")

        self._post("PDV-PO-3", document="receipt", status="sent")

        self.assertTrue(_open_alerts("PDV-PO-3").exists())

    def test_unknown_paper_status_or_silent_failure_is_refused_naming_the_field(self) -> None:
        _order("PDV-PO-4")
        for body, field in (
            ({"document": "ficha", "status": "sent"}, "document"),
            ({"document": "danfe", "status": "ok"}, "status"),
            ({"document": "danfe", "status": "failed", "detail": "  "}, "detail"),
        ):
            response = self._post("PDV-PO-4", **body)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["field"], field)
        self.assertNotIn("counter_print", Order.objects.get(ref="PDV-PO-4").data)
        self.assertEqual(self._post("PDV-NAO-EXISTE", document="danfe", status="sent").status_code, 404)


class UnansweredPaperSweepTests(TestCase):
    def setUp(self) -> None:
        # A varredura roda entre os ciclos do worker: é ela o Watchman do papel.
        self.assertIn("sweep_pos_print_outcomes", maintenance_worker.FAST_COMMANDS)

    def test_composed_danfe_without_answer_becomes_alert(self) -> None:
        """O caso do dono: composta às 18:51:39, e a tela nunca disse nada."""
        _order("PDV-SW-1", composed_ago=timedelta(minutes=3))

        call_command("sweep_pos_print_outcomes")

        alert = _open_alerts("PDV-SW-1").get()
        self.assertIn("nunca respondeu", alert.message)

    def test_receipt_sent_later_does_not_close_the_swept_danfe(self) -> None:
        from shopman.backstage.services import pos_print_outcome

        _order("PDV-SW-5", composed_ago=timedelta(minutes=3))
        call_command("sweep_pos_print_outcomes")

        pos_print_outcome.record("PDV-SW-5", document="receipt", status="sent")

        self.assertTrue(_open_alerts("PDV-SW-5").exists())

    def test_sweep_leaves_alone_what_had_an_answer_or_no_print(self) -> None:
        from shopman.backstage.services import pos_print_outcome

        answered = _order("PDV-SW-2", composed_ago=timedelta(minutes=3))
        pos_print_outcome.record(answered.ref, document="danfe", status="sent")
        _order("PDV-SW-3", channels=("email",), composed_ago=timedelta(minutes=3))
        _order("PDV-SW-4", composed_ago=timedelta(seconds=30))  # ainda no prazo da tela

        self.assertEqual(pos_print_outcome.sweep_unanswered(), 0)
        self.assertFalse(OperatorAlert.objects.filter(type="pos_print_failed").exists())
