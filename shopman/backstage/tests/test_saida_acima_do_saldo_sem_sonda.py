"""Saída de caixa acima do saldo: a gerência não sonda o saldo (#5239, DEV-2026-1265).

A recusa "A gaveta não tem esse valor" era um sim ou não sobre o saldo, um por
tentativa: com o PIN do gerente, umas dez tentativas por bisseção davam o esperado
ao real, e quem sabe o esperado digita o esperado na contagem cega. Decisão do dono,
16/12/2026 (opção B): para quem não vê a diferença do caixa, a saída acima do saldo
grava como qualquer outra, e o dono vê a sobra e a linha que a explica na contagem
do mesmo dia. O dono, que vê o saldo, continua recebendo a recusa (lado conservador).

O aceite mede a invariante pela resposta da API: com valor abaixo e acima do saldo,
a gerência recebe a MESMA resposta.
"""

from __future__ import annotations

import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from rest_framework.test import APIClient
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Shift
from shopman.doorman.models import PinCredential

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.closing import build_day_closing
from shopman.backstage.services import pos as pos_service
from shopman.shop.models import Shop

User = get_user_model()
URL = "/api/v1/backstage/pos/cash/movement/"


def _grant(user, model, *codenames):
    ct = ContentType.objects.get_for_model(model)
    for codename in codenames:
        user.user_permissions.add(Permission.objects.get(content_type=ct, codename=codename))
    return User.objects.get(pk=user.pk)


class SaidaAcimaDoSaldoTests(TestCase):
    def setUp(self):
        Shop.objects.create(name="Test", brand_name="Test")
        self.fran = _grant(User.objects.create_user("fran", password="x", is_staff=True), Shift, "operate_pos")
        self.gerente = _grant(
            _grant(User.objects.create_user("gerente", password="x", is_staff=True), Shift, "operate_pos", "adjust_shift"),
            DayClosing,
            "perform_closing",
        )
        PinCredential.set_for(self.gerente, "4321")
        # A gaveta tem R$ 100,00 no livro.
        self.shift = pos_service.open_cash_shift(operator=self.fran, opening_amount_raw="100,00")

    def _saida(self, operador, assina, valor, pin="4321"):
        from shopman.backstage.tests.pos_test_runtime import bind_station

        client = APIClient()
        client.force_authenticate(operador)
        bind_station(client, self.shift.terminal.ref)
        return client.post(
            URL,
            {
                "kind": "sangria",
                "amount": valor,
                "reason": "depósito",
                "client_request_id": f"pos-cash:{uuid.uuid4().hex}",
                "manager_approval": {"username": assina.username, "pin": pin},
            },
            format="json",
        )

    def test_gerencia_recebe_a_mesma_resposta_abaixo_e_acima_do_saldo(self):
        abaixo = self._saida(self.fran, self.gerente, "40,00")
        acima = self._saida(self.fran, self.gerente, "5000")

        self.assertEqual(abaixo.status_code, 200, abaixo.content)
        self.assertEqual(acima.status_code, abaixo.status_code, acima.content)
        self.assertEqual(set(acima.json()), set(abaixo.json()))
        self.assertEqual(acima.json()["ok"], abaixo.json()["ok"])
        saidas = Entry.objects.filter(shift=self.shift, kind=Entry.Kind.CASH_OUT).order_by("id")
        self.assertEqual([e.amount_q for e in saidas], [-4000, -500000])
        self.assertEqual({e.approved_by_id for e in saidas}, {self.gerente.pk})

    def test_dono_que_ve_o_saldo_continua_recebendo_a_recusa(self):
        dono = User.objects.create_superuser("dono", password="x")
        PinCredential.set_for(dono, "9876")

        resposta = self._saida(dono, dono, "5000", pin="9876")

        self.assertEqual(resposta.status_code, 400, resposta.content)
        self.assertIn("não tem esse valor", resposta.json()["detail"])
        self.assertNotIn("100", resposta.json()["detail"])
        self.assertFalse(Entry.objects.filter(shift=self.shift, kind=Entry.Kind.CASH_OUT).exists())

    def test_dono_ve_a_sobra_e_a_linha_que_a_explica_e_a_gerencia_nao(self):
        self.assertEqual(self._saida(self.fran, self.gerente, "5000").status_code, 200)
        with self.captureOnCommitCallbacks(execute=True):
            pos_service.close_cash_shift(actor_user=self.gerente, closing_amount_raw="100,00")
        self.assertEqual(cash.difference(self.shift), 500000)

        dono = User.objects.create_superuser("dono", password="x")
        do_dono = build_day_closing(operator=dono).cash_review[0]
        linha = [c for c in do_dono.causes if c.kind == "cash_out_above_ledger"]
        self.assertEqual(len(linha), 1)
        self.assertIn("R$ 5.000,00", linha[0].detail)
        self.assertEqual(do_dono.difference_display, "+R$ 5.000,00")

        da_gerencia = build_day_closing(operator=self.gerente).cash_review[0]
        self.assertNotIn("cash_out_above_ledger", [c.kind for c in da_gerencia.causes])
        self.assertEqual(da_gerencia.difference_display, "")
        for cause in do_dono.causes:
            self.assertNotIn("—", cause.label + cause.detail)
