"""A abertura do caixa segue a mesma regra de valor do "Corrigir fundo" (DEV-2026-2036)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from shopman.cashman.models import Shift, Terminal

from shopman.backstage.services import cash_float
from shopman.backstage.tests.pos_test_runtime import bind_station

ABRIR = "/api/v1/backstage/pos/cash/open/"


class FundoDaAberturaTests(TestCase):
    def setUp(self):
        self.gaveta, _ = Terminal.objects.get_or_create(ref="balcao", defaults={"label": "Balcão"})
        self.dono = get_user_model().objects.create_superuser("dono", password="x")
        self.pdv = APIClient()
        self.pdv.force_authenticate(self.dono)
        bind_station(self.pdv, self.gaveta.ref)

    def _abre(self, valor):
        corpo = {"opening_amount": valor, "terminal_ref": self.gaveta.ref, "client_request_id": f"abrir-{valor}"}
        return self.pdv.post(ABRIR, corpo, format="json")

    def test_valor_fora_da_regra_nao_abre_e_a_recusa_diz_por_que(self):
        for valor, frase in (
            ("100000,01", "O fundo passa de R$ 100.000,00. Confira o valor."),
            ("99999999999", "O fundo passa de R$ 100.000,00. Confira o valor."),
            ("-10,00", "Informe o valor certo."),
        ):
            resposta = self._abre(valor)
            self.assertEqual((resposta.status_code, resposta.json().get("detail")), (400, frase), valor)
            self.assertEqual(resposta.json()["error"]["field"], "opening_amount")
            self.assertFalse(Shift.objects.exists(), valor)

    def test_o_teto_abre_e_reenviar_com_outro_valor_devolve_o_mesmo_turno(self):
        self.assertEqual(self._abre("100.000,00").json().get("float_q"), cash_float.MAX_FLOAT_Q)
        repetida = self._abre("100000,01")
        self.assertEqual((repetida.status_code, repetida.json().get("float_q")), (200, cash_float.MAX_FLOAT_Q))
        self.assertEqual(Shift.objects.count(), 1)
