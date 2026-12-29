"""Número que não é finito no corpo JSON sai com 400 e o campo, em qualquer rota (DEV-2026-2029)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from shopman.backstage.services import pos as pos_service
from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.shop.models import Channel, Shop

CAIXA = "/api/v1/backstage/pos/cash/movement/"
CUPOM = "/api/v1/cart/coupon/"


class NumeroNaoFinitoTests(TestCase):
    def setUp(self):
        Channel.objects.create(ref="pdv", name="Balcão", shop=Shop.objects.create(name="Test", brand_name="Test"))
        dono = get_user_model().objects.create_superuser("dono", password="x")
        self.turno = pos_service.open_cash_shift(operator=dono, opening_amount_raw="100")
        self.pdv, self.loja = APIClient(raise_request_exception=False), APIClient(raise_request_exception=False)
        self.pdv.force_authenticate(dono)
        bind_station(self.pdv, self.turno.terminal.ref)

    def _recusa(self, cliente, rota, corpo, campo):
        for numero in ("1e400", "-1e400", "NaN", "Infinity", "-Infinity"):
            resposta = cliente.post(rota, corpo % numero, content_type="application/json")
            frase = "Número inválido. Confira o valor."
            self.assertEqual(resposta.status_code, 400, (rota, numero))
            self.assertEqual(resposta.json(), {"detail": frase, "field": campo, "errors": {campo: [frase]}}, (rota, numero))

    def test_o_caixa_recusa_e_nao_grava(self):
        self._recusa(self.pdv, CAIXA, '{"client_request_id": "a", "kind": "sangria", "amount": %s, "reason": "Troco"}', "amount")
        self._recusa(self.pdv, CAIXA, '{"client_request_id": "a", "itens": [{"valor": 1}, {"valor": %s}]}', "itens.1.valor")
        self.assertEqual(self.turno.entries.count(), 1)

    def test_a_loja_recusa_igual(self):
        self._recusa(self.loja, CUPOM, '{"code": %s}', "code")

    def test_o_corpo_normal_segue_como_era(self):
        self.assertEqual(self.loja.post(CUPOM, '{"code": 1e308}', content_type="application/json").json()["error_code"], "empty_code")
        self.assertIn("JSON parse error", self.loja.post(CUPOM, '{"code": ', content_type="application/json").json()["detail"])
        fundo = '{"code": ' + "[" * 900 + "1" + "]" * 900 + "}"  # aninhado até onde o leitor aceita, sem estourar
        self.assertLess(self.loja.post(CUPOM, fundo, content_type="application/json").status_code, 500)
