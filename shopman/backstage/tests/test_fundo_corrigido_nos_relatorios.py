"""O fundo corrigido conta como fundo, e não como entrada ou saída de caixa (DEV-2026-1982)."""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from shopman.cashman import services as cash
from shopman.cashman.models import Shift
from shopman.doorman.models import PinCredential

from shopman.backstage.projections.bi_cash import build_bi_cash
from shopman.backstage.projections.cash_session import build_cash_session_report
from shopman.backstage.projections.closing import build_day_closing
from shopman.backstage.services import cash_paper
from shopman.backstage.services import pos as pos_service
from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.shop.models import Channel, Shop

URL = "/api/v1/backstage/pos/cash/float-correction/"


class FundoCorrigidoNosRelatoriosTests(TestCase):
    def setUp(self):
        loja = Shop.objects.create(name="Test", brand_name="Test")
        Channel.objects.create(ref="pdv", name="Balcão", shop=loja)
        self.fran = self._pessoa("fran", "operate_pos")
        self.gerente = self._pessoa("gerente", "operate_pos", "adjust_shift")
        PinCredential.set_for(self.gerente, "4321")
        self.shift = pos_service.open_cash_shift(operator=self.fran, opening_amount_raw="1500")

    def _pessoa(self, nome, *permissoes):
        user = get_user_model().objects.create_user(nome, password="x", is_staff=True)
        tipo = ContentType.objects.get_for_model(Shift)
        user.user_permissions.add(*Permission.objects.filter(content_type=tipo, codename__in=permissoes))
        return get_user_model().objects.get(pk=user.pk)

    def _corrige(self, valor="150,00", motivo="Digitei errado", pin="4321", chave=""):
        client = APIClient()
        client.force_authenticate(self.fran)
        bind_station(client, self.shift.terminal.ref)
        corpo = {"amount": valor, "reason": motivo, "client_request_id": chave or f"pos-cash:{uuid.uuid4().hex}"}
        if pin:
            corpo["manager_approval"] = {"username": "gerente", "pin": pin}
        return client.post(URL, corpo, format="json")

    def test_a_correcao_e_fundo_e_nao_entrada_nem_saida_de_caixa(self):
        self.assertEqual(self._corrige().status_code, 200)
        leitura = build_cash_session_report(operator=self.gerente, terminal_ref=self.shift.terminal.ref).x_reading
        self.assertEqual((leitura.opening_amount_q, leitura.movements), (15000, ()))
        self.assertEqual(cash_paper.sweep_unanswered(now=timezone.now() + timedelta(hours=1)), 0)

        cash.close_shift(self.shift, counted_q=15000, actor=self.gerente)

        self.assertEqual(cash.difference(self.shift), 0)
        hoje = timezone.localdate()
        dia = build_bi_cash(date_from=hoje, date_to=hoje).days[0]
        self.assertEqual((dia.sangria_q, dia.suprimento_q), (0, 0))
        causas = build_day_closing(operator=self.gerente).cash_review[0].causes
        self.assertEqual([c.kind for c in causas], ["float_corrected"])
        self.assertIn("De R$ 1.500,00 para R$ 150,00", causas[0].detail)

    def test_corrige_para_mais_de_novo_e_o_caixa_aberto_sem_fundo(self):
        self.assertEqual(self._corrige("0").status_code, 200)
        self.assertEqual(self._corrige("200,00", "Entrou mais troco").status_code, 200)
        self.assertEqual((cash.balance(self.shift), pos_service.recorded_float_q(self.shift)), (20000, 20000))
        cash.close_shift(self.shift, counted_q=20000, actor=self.fran)
        self.shift = pos_service.open_cash_shift(operator=self.fran, opening_amount_raw="0")

        self.assertEqual(self._corrige("80,00").status_code, 200)

        self.assertEqual(pos_service.recorded_float_q(self.shift), 8000)

    def test_abrir_a_gaveta_ou_pedir_troco_nao_impede(self):
        cash.record("drawer_open", shift=self.shift, operator=self.fran, reason="Conferência", payload={"purpose": "no_sale"})
        cash.record("change_requested", shift=self.shift, operator=self.fran, payload={"amount_q": 5000})

        self.assertEqual(self._corrige().status_code, 200)
