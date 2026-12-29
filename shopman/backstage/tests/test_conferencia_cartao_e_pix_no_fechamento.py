"""Cartão e Pix da venda mista conferidos às cegas no fechamento do turno (#5257, DEV-2026-1268).

Decisão do dono, 16/12/2026 (opção A): no fechamento, a gerência digita às cegas o
total do relatório de cada maquininha e o Pix da venda mista; o dono vê esperado,
contado e diferença por meio, com a régua de 0,5% do dinheiro, e recebe alerta
acima dela. A gerência nunca vê esperado nem diferença. O Pix pelo QR da venda já
é confirmado pela Efí e fica fora.

Exemplo do dono: o relatório diz R$ 1.230,00, o esperado é R$ 1.250,00. Faltam
R$ 20,00, acima da tolerância de R$ 6,25: sai alerta ao dono.
"""

from __future__ import annotations

import json
import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from rest_framework.test import APIClient
from shopman.cashman import services as cash
from shopman.cashman.models import Shift
from shopman.payman import PaymentService
from shopman.payman.models import PaymentIntent

from shopman.backstage.models import DayClosing, OperatorAlert
from shopman.backstage.projections.closing import build_day_closing
from shopman.backstage.services import pos as pos_service
from shopman.shop.models import Shop

User = get_user_model()
URL = "/api/v1/backstage/pos/cash/close/"


def _grant(user, model, *codenames):
    ct = ContentType.objects.get_for_model(model)
    for codename in codenames:
        user.user_permissions.add(Permission.objects.get(content_type=ct, codename=codename))
    return User.objects.get(pk=user.pk)


def _noncash(closing):
    """A conferência de cartão e Pix do único turno fechado hoje."""
    return tuple(getattr(closing.cash_review[0], "noncash", ()))


class ConferenciaCartaoEPixTests(TestCase):
    def setUp(self):
        Shop.objects.create(name="Test", brand_name="Test")
        self.fran = _grant(User.objects.create_user("fran", password="x", is_staff=True), Shift, "operate_pos")
        self.gerente = _grant(
            _grant(User.objects.create_user("gerente", password="x", is_staff=True), Shift, "operate_pos"),
            DayClosing,
            "perform_closing",
        )
        self.dono = User.objects.create_superuser("dono", password="x")
        self.shift = pos_service.open_cash_shift(operator=self.fran, opening_amount_raw="100,00")
        # O turno vendeu R$ 1.250,00 no cartão (crédito e débito), R$ 30,00 de Pix
        # atestado numa venda mista e R$ 50,00 de Pix pelo QR (confirmado pela Efí).
        self._sale("PDV-C1", credit=100000)
        self._sale("PDV-C2", debit=25000)
        self._sale("PDV-M1", cash_q=2000, pix_attested=3000)
        self._sale("PDV-Q1", pix_qr=5000)

    def _sale(self, order_ref, *, cash_q=0, credit=0, debit=0, pix_attested=0, pix_qr=0):
        intents = {}
        for method, amount_q in (("cash", cash_q), ("credit", credit), ("debit", debit)):
            if amount_q:
                intents[method] = PaymentService.settle(
                    order_ref, amount_q, method, idempotency_key=f"t:{order_ref}:{method}",
                    gateway_data={"collection": "terminal"},
                ).ref
        if pix_attested:
            intents["pix"] = PaymentService.settle(
                order_ref, pix_attested, "pix", idempotency_key=f"t:{order_ref}:pix",
                gateway_data={"collection": "terminal"}, asserted_at_terminal=True,
            ).ref
        if pix_qr:
            intents["pix"] = PaymentIntent.objects.create(
                ref=f"PI-{order_ref}", order_ref=order_ref, method="pix", status="captured",
                amount_q=pix_qr, gateway="efi", gateway_id=f"tx-{order_ref}",
            ).ref
        cash.record(
            "sale", shift=self.shift, operator=self.fran, amount_q=cash_q,
            order_ref=order_ref, payment_ref=next(iter(intents.values())),
            payload={"method": next(iter(intents)), "collection": "terminal", "intents": intents},
        )

    def _close(self, noncash):
        from shopman.backstage.tests.pos_test_runtime import bind_station

        client = APIClient()
        client.force_authenticate(self.gerente)
        bind_station(client, self.shift.terminal.ref)
        body = {"closing_amount": "120,00", "client_request_id": f"pos-cash:{uuid.uuid4().hex}"}
        if noncash is not None:
            body["noncash_count"] = noncash
        with self.captureOnCommitCallbacks(execute=True):
            return client.post(URL, body, format="json")

    def test_exemplo_do_dono_falta_no_cartao_vai_ao_dono_e_a_gerencia_nao_ve_nada(self):
        resposta = self._close({"card": ["1.000,00", "230,00"], "pix": "30,00"})

        self.assertEqual(resposta.status_code, 200, resposta.content)
        # Quem fecha não recebe esperado, diferença nem veredito na resposta.
        corpo = json.dumps(resposta.json(), ensure_ascii=False)
        for segredo in ("1.250,00", "125000", "20,00", "6,25", "toler"):
            self.assertNotIn(segredo, corpo)

        alerta = OperatorAlert.objects.filter(type="noncash_out_of_tolerance").first()
        self.assertIsNotNone(alerta, "a falta de R$ 20,00 no cartão não chegou ao dono")
        self.assertEqual(alerta.audience, "finance")
        self.assertIn("falta de R$ 20,00", alerta.message)
        self.assertIn("tolerância R$ 6,25", alerta.message)
        self.assertNotIn("Pix conferido no balcão:", alerta.message)

        do_dono = _noncash(build_day_closing(operator=self.dono))
        cartao = next(row for row in do_dono if row.method == "card")
        self.assertEqual(cartao.expected_display, "R$ 1.250,00")
        self.assertEqual(cartao.counted_display, "R$ 1.230,00")
        self.assertEqual(cartao.difference_display, "-R$ 20,00")
        self.assertEqual(cartao.verdict, "outside")
        self.assertEqual(cartao.verdict_display, "Fora da tolerância de R$ 6,25")
        pix = next(row for row in do_dono if row.method == "pix")
        # Só o Pix atestado conta: o do QR (R$ 50,00) já foi confirmado pela Efí.
        self.assertEqual(pix.expected_display, "R$ 30,00")
        self.assertEqual(pix.verdict, "within")

        da_gerencia = _noncash(build_day_closing(operator=self.gerente))
        self.assertEqual([row.counted_display for row in da_gerencia], ["R$ 1.230,00", "R$ 30,00"])
        for row in da_gerencia:
            self.assertEqual((row.expected_display, row.difference_display, row.verdict, row.verdict_display), ("", "", "", ""))
        self.assertNotIn("noncash_out_of_tolerance", self._alert_types_seen_by(self.gerente))

    def test_relatorio_que_bate_nao_alerta(self):
        resposta = self._close({"card": ["1.250,00"], "pix": "30,00"})

        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertFalse(OperatorAlert.objects.filter(type="noncash_out_of_tolerance").exists())
        rows = _noncash(build_day_closing(operator=self.dono))
        self.assertEqual([row.verdict for row in rows], ["within", "within"])
        self.assertEqual([row.difference_display for row in rows], ["R$ 0,00", "R$ 0,00"])

    def test_total_ilegivel_recusa_o_fechamento_sem_tocar_no_livro(self):
        resposta = self._close({"card": ["12,,30"], "pix": "0"})

        self.assertGreaterEqual(resposta.status_code, 400)
        self.assertIn("Confira o valor digitado", resposta.json()["detail"])
        self.shift.refresh_from_db()
        self.assertTrue(self.shift.is_open)

    def _alert_types_seen_by(self, user):
        from django.urls import reverse

        client = APIClient()
        client.force_authenticate(user)
        return {a["type"] for a in client.get(reverse("api-backstage-alerts"), {"scope": "orders"}).json()["alerts"]}
