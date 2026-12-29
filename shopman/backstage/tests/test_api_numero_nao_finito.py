"""Número que não é finito, no corpo JSON que a rota lê, sai com 400 (DEV-2026-2029)."""

import contextlib
import io

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import parsers
from rest_framework.exceptions import APIException
from rest_framework.settings import api_settings
from rest_framework.test import APIClient

from shopman.backstage.services import pos as pos_service
from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.shop.models import Channel, Shop

CAIXA, CUPOM = "/api/v1/backstage/pos/cash/movement/", "/api/v1/cart/coupon/"
FRASE = "Número inválido. Confira o valor."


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
            self.assertEqual((resposta.status_code, resposta.json()["detail"]), (400, FRASE), corpo % numero)
            self.assertEqual(resposta.json().get("field"), campo, corpo % numero)

    def test_o_caixa_e_a_loja_recusam_e_nada_se_grava(self):
        self._recusa(self.pdv, CAIXA, '{"client_request_id": "a", "kind": "sangria", "amount": %s, "reason": "Troco"}', "amount")
        self._recusa(self.pdv, CAIXA, '{"client_request_id": "a", "itens": [{"valor": 1}, {"valor": %s}]}', "itens.1.valor")
        self._recusa(self.loja, CUPOM, '{"code": %s}', "code")
        # A chave repetida esconde o número de quem confere o objeto pronto: recusa, sem o campo.
        self._recusa(self.pdv, CAIXA, '{"client_request_id": "a", "kind": "sangria", "amount": %s, "amount": 1, "reason": "Troco"}', None)
        self.assertEqual(self.turno.entries.count(), 1)

    def test_nada_que_o_leitor_de_fabrica_recusa_passa_a_entrar(self):
        def recusa(leitor, corpo):
            with contextlib.suppress(APIException):
                leitor().parse(io.BytesIO(corpo), "application/json", {})
                return False
            return True

        fabrica, da_casa = parsers.JSONParser, api_settings.DEFAULT_PARSER_CLASSES[0]
        for corpo in (b"NaN", b'{"x": NaN, "x": 1}', b'{"x": {"y": Infinity}, "x": 1}', b'{"x": NaN', b"[NaN, " + b"[" * 200_000,
                      b"", b"{'x': 1}", b'{"x": 1,}', b'{"x": 01}', b'"\xff"', b"\xef\xbb\xbf{}"):
            self.assertEqual((recusa(fabrica, corpo), recusa(da_casa, corpo)), (True, True), corpo[:40])
        for corpo in (b'{"x": 1.5, "x": 1e308}', b'{"x": 1e-400}', b'{"x": "NaN"}', b"null", b"[" * 900 + b"1.5" + b"]" * 900):
            self.assertEqual((recusa(fabrica, corpo), recusa(da_casa, corpo)), (False, False), corpo[:40])
