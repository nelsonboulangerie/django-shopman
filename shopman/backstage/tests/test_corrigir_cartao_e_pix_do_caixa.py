"""Corrigir o total de cartão ou Pix digitado errado no fechamento (#5278, DEV-2026-1274).

A conferência às cegas do cartão e do Pix da venda mista (#5273) grava uma nota
``noncash_count`` no fechamento, e o dono recebe ``noncash_out_of_tolerance`` fora da
régua. A correção da contagem do Fim do dia (#5254) valia só para o dinheiro: um
total de maquininha digitado errado não tinha conserto, e o alerta falso ficava.

O mesmo gesto agora corrige o cartão e o Pix: nova nota ``noncash_count`` com motivo
e a assinatura do gerente, apontando para a que valia, sem apagá-la. A última vale.
O veredito e o alerta se refazem; o alerta que deixa de valer se resolve. A gerência
continua sem ver esperado nem diferença.
"""

from __future__ import annotations

import json
import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from rest_framework.test import APIClient
from shopman.cashman import services as cash
from shopman.payman import PaymentService

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.closing import build_day_closing
from shopman.backstage.services import pos as pos_service
from shopman.shop.models import Shop

User = get_user_model()
CLOSE_URL = "/api/v1/backstage/pos/cash/close/"
URL = "/api/v1/backstage/closing/count-correction/"
ALERT = "noncash_out_of_tolerance"
REASON = "Digitei 230 no lugar de 250 na segunda maquininha"


def _user(username, *perms):
    from shopman.doorman.models import PinCredential

    user = User.objects.create_user(username, password="x", is_staff=True)
    for app, codename in perms:
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
    PinCredential.set_for(user, "4321")
    return User.objects.get(pk=user.pk)


def _notes(shift):
    from shopman.cashman.models import Entry

    return list(
        Entry.objects.filter(shift=shift, kind=Entry.Kind.NOTE, payload__event="noncash_count").order_by("pk")
    )


class CorrigirCartaoEPixTests(TestCase):
    def setUp(self):
        Shop.objects.create(name="Test", brand_name="Test")
        self.gerente = _user(
            "gerente",
            ("cashman", "operate_pos"), ("cashman", "adjust_shift"), ("backstage", "perform_closing"),
        )
        self.dono = User.objects.create_superuser("dono", password="x")
        self.shift = pos_service.open_cash_shift(operator=self.gerente, opening_amount_raw="100,00")
        # O turno vendeu R$ 1.250,00 no cartão e R$ 30,00 de Pix atestado numa venda mista.
        self._sale("PDV-C1", "credit", 100000)
        self._sale("PDV-C2", "debit", 25000)
        self._sale("PDV-M1", "pix", 3000)

    def _sale(self, order_ref, method, amount_q):
        intent = PaymentService.settle(
            order_ref, amount_q, method, idempotency_key=f"t:{order_ref}",
            gateway_data={"collection": "terminal"}, asserted_at_terminal=method == "pix",
        )
        cash.record(
            "sale", shift=self.shift, operator=self.gerente, amount_q=0, order_ref=order_ref,
            payment_ref=intent.ref, payload={"method": method, "collection": "terminal", "intents": {method: intent.ref}},
        )

    def _close(self, noncash):
        from shopman.backstage.tests.pos_test_runtime import bind_station

        client = APIClient()
        client.force_authenticate(self.gerente)
        bind_station(client, self.shift.terminal.ref)
        body = {"closing_amount": "100,00", "client_request_id": f"pos-cash:{uuid.uuid4().hex}"}
        if noncash is not None:
            body["noncash_count"] = noncash
        with self.captureOnCommitCallbacks(execute=True):
            response = client.post(CLOSE_URL, body, format="json")
        self.assertEqual(response.status_code, 200, response.content)

    def _correct(self, noncash, **body):
        client = APIClient()
        client.force_authenticate(self.gerente)
        payload = {
            "shift_id": self.shift.pk,
            "noncash_count": noncash,
            "reason": REASON,
            "manager_approval": {"username": "gerente", "pin": "4321"},
            **body,
        }
        with self.captureOnCommitCallbacks(execute=True):
            return client.post(URL, payload, format="json")

    def _review(self, user):
        return build_day_closing(operator=user).cash_review[0]

    def test_exemplo_do_dono_o_total_corrigido_refaz_o_veredito_e_resolve_o_alerta_falso(self):
        self._close({"card": ["1.000,00", "230,00"], "pix": "30,00"})
        alerta = OperatorAlert.objects.get(type=ALERT)
        fechamento = _notes(self.shift)[0]

        resposta = self._correct({"card": ["1.000,00", "250,00"], "pix": "30,00"})

        self.assertEqual(resposta.status_code, 200, resposta.content)
        # Cega: a resposta não traz esperado, diferença nem veredito.
        corpo = json.dumps(resposta.json(), ensure_ascii=False)
        for segredo in ("1.250,00", "125000", "20,00", "6,25", "toler"):
            self.assertNotIn(segredo, corpo)
        # Nova nota com motivo e as duas assinaturas, apontando para a anterior, que fica.
        notas = _notes(self.shift)
        self.assertEqual(len(notas), 2)
        self.assertEqual(notas[0].pk, fechamento.pk)
        self.assertEqual(notas[0].payload["methods"]["card"]["counted_q"], 123000)
        correcao = notas[1]
        self.assertEqual(correcao.parent_id, fechamento.pk)
        self.assertEqual(correcao.reason, REASON)
        self.assertEqual(correcao.operator, self.gerente)
        self.assertEqual(correcao.approved_by, self.gerente)
        self.assertEqual(correcao.payload["card_reports_q"], [100000, 25000])
        # O alerta falso deixou de valer e se resolve; nenhum novo nasce.
        alerta.refresh_from_db()
        self.assertIsNotNone(alerta.resolved_at)
        self.assertFalse(OperatorAlert.objects.filter(type=ALERT, resolved_at__isnull=True).exists())
        # O dono lê a última conferência, dentro da régua.
        cartao = next(row for row in self._review(self.dono).noncash if row.method == "card")
        self.assertEqual((cartao.counted_display, cartao.difference_display, cartao.verdict), ("R$ 1.250,00", "R$ 0,00", "within"))
        # A gerência vê o contado e a correção, nunca esperado, diferença ou veredito.
        da_gerencia = self._review(self.gerente)
        self.assertIn(f"por gerente: {REASON}.", getattr(da_gerencia, "noncash_correction_display", ""))
        self.assertEqual(da_gerencia.correction_display, "")
        for row in da_gerencia.noncash:
            self.assertEqual((row.expected_display, row.difference_display, row.verdict), ("", "", ""))
        # O dinheiro não muda.
        self.assertEqual(cash.counted(self.shift), 10000)

    def test_correcao_que_sai_da_regua_alerta_com_os_numeros_novos(self):
        self._close({"card": ["1.250,00"], "pix": "30,00"})
        self.assertFalse(OperatorAlert.objects.filter(type=ALERT).exists())

        resposta = self._correct({"card": ["1.250,00"], "pix": "0"}, reason="O Pix da mesa 4 caiu no QR")

        self.assertEqual(resposta.status_code, 200, resposta.content)
        alerta = OperatorAlert.objects.get(type=ALERT, resolved_at__isnull=True)
        self.assertIn("Pix conferido no balcão: falta de R$ 30,00", alerta.message)
        self.assertIn("corrigida", alerta.message)
        self.assertEqual(_notes(self.shift)[-1].payload.get("alert_id"), alerta.pk)

        # Corrigir de novo resolve esse e, se ainda fora, só o novo fica aberto.
        self.assertEqual(self._correct({"card": ["1.250,00"], "pix": "10,00"}).status_code, 200)
        alerta.refresh_from_db()
        self.assertIsNotNone(alerta.resolved_at)
        abertos = OperatorAlert.objects.filter(type=ALERT, resolved_at__isnull=True)
        self.assertEqual(abertos.count(), 1)
        self.assertIn("falta de R$ 20,00", abertos.get().message)
        self.assertEqual(len(_notes(self.shift)), 3)

    def test_os_mesmos_totais_recusam_antes_do_pin(self):
        self._close({"card": ["1.000,00", "230,00"], "pix": "30,00"})

        # Mesma soma com outro rateio entre maquininhas: nada muda para o veredito.
        resposta = self._correct({"card": ["1.230,00"], "pix": "30,00"}, manager_approval={})

        self.assertEqual(resposta.status_code, 409)
        self.assertEqual(resposta.json()["detail"], "São os mesmos totais da conferência registrada. Nada a corrigir.")
        self.assertEqual(len(_notes(self.shift)), 1)

    def test_sem_o_pin_do_gerente_pede_a_assinatura_e_nao_grava(self):
        self._close({"card": ["1.230,00"], "pix": "30,00"})

        resposta = self._correct({"card": ["1.250,00"], "pix": "30,00"}, manager_approval={})

        self.assertEqual(resposta.status_code, 422)
        self.assertEqual(resposta.json()["error"]["code"], "manager_approval_required")
        self.assertEqual(len(_notes(self.shift)), 1)
        self.assertTrue(OperatorAlert.objects.filter(type=ALERT, resolved_at__isnull=True).exists())

    def test_total_ilegivel_recusa_e_diz_o_campo(self):
        self._close({"card": ["1.230,00"], "pix": "30,00"})

        resposta = self._correct({"card": ["12,,50"], "pix": "30,00"})

        self.assertEqual(resposta.status_code, 409)
        self.assertEqual(resposta.json()["field"], "noncash_count")
        self.assertEqual(len(_notes(self.shift)), 1)

    def test_caixa_fechado_sem_conferencia_nao_tem_o_que_corrigir(self):
        self._close(None)

        resposta = self._correct({"card": ["1.250,00"], "pix": "30,00"})

        self.assertEqual(resposta.status_code, 409)
        self.assertIn("sem a conferência do cartão e do Pix", resposta.json()["detail"])
        self.assertEqual(_notes(self.shift), [])

    def _legacy_note(self, card_counted_q):
        """A nota como o main de antes deste conserto (#5273) a gravava: o alerta nasce e a nota não o guarda."""
        from shopman.cashman.models import Entry

        from shopman.backstage.services import cash_noncash

        self._close(None)
        self.shift.refresh_from_db()
        diff = card_counted_q - 125000
        card = {"expected_q": 125000, "counted_q": card_counted_q, "difference_q": diff, "tolerance_q": 625, "within": False}
        pix = {"expected_q": 3000, "counted_q": 3000, "difference_q": 0, "tolerance_q": 200, "within": True}
        cash_noncash._alert(self.shift, methods={"card": card})
        cash.record(
            Entry.Kind.NOTE, shift=self.shift, operator=self.gerente, reason="Conferência do cartão e do Pix",
            payload={"event": "noncash_count", "card_reports_q": [card_counted_q], "methods": {"card": card, "pix": pix},
                     "policy": {"percent": "0.5", "min_q": 200, "max_q": 1000}},
        )
        return OperatorAlert.objects.get(type=ALERT)

    def test_nota_de_antes_do_alert_id_tambem_resolve_o_alerta_falso(self):
        alerta = self._legacy_note(123000)

        self.assertEqual(self._correct({"card": ["1.250,00"], "pix": "30,00"}).status_code, 200)

        alerta.refresh_from_db()
        self.assertIsNotNone(alerta.resolved_at)
        self.assertFalse(OperatorAlert.objects.filter(type=ALERT, resolved_at__isnull=True).exists())

    def test_nota_de_antes_do_alert_id_corrigida_ainda_fora_deixa_aberto_so_o_novo(self):
        antigo = self._legacy_note(123000)

        self.assertEqual(self._correct({"card": ["1.240,00"], "pix": "30,00"}).status_code, 200)

        antigo.refresh_from_db()
        self.assertIsNotNone(antigo.resolved_at)
        aberto = OperatorAlert.objects.get(type=ALERT, resolved_at__isnull=True)
        self.assertIn("corrigida", aberto.message)
        self.assertIn("falta de R$ 10,00", aberto.message)
