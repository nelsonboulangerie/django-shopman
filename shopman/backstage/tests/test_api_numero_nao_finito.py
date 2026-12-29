"""Número que não é finito, no corpo JSON que a rota lê, sai com 400 (DEV-2026-2029)."""

import io

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import parsers
from rest_framework.exceptions import ParseError
from rest_framework.settings import api_settings
from rest_framework.test import APIClient

from shopman.backstage.services import pos as pos_service
from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.shop.models import Channel, Shop

CAIXA, CUPOM = "/api/v1/backstage/pos/cash/movement/", "/api/v1/cart/coupon/"
NUMERO = "Número inválido. Confira o valor."
ILEGIVEL = "Não conseguimos processar os dados enviados. Confira e tente novamente."
FUNDO = "[" * 200_000


class NumeroNaoFinitoTests(TestCase):
    def setUp(self):
        Channel.objects.create(ref="pdv", name="Balcão", shop=Shop.objects.create(name="Test", brand_name="Test"))
        dono = get_user_model().objects.create_superuser("dono", password="x")
        self.turno = pos_service.open_cash_shift(operator=dono, opening_amount_raw="100")
        self.pdv = APIClient(raise_request_exception=False)
        self.pdv.force_authenticate(dono)
        bind_station(self.pdv, self.turno.terminal.ref)

    def test_o_caixa_e_a_loja_recusam_com_frase_fixa_e_nada_se_grava(self):
        casos = [('{"client_request_id": "a", "kind": "sangria", "reason": "Troco", "amount": ' + numero + "}", NUMERO)
                 for numero in ("1e400", "-1e400", "NaN", "Infinity", "-Infinity")]
        casos += [
            ('{"amount": NaN, "amount": 1}', NUMERO), (r'{"\ud800": 1e400}', NUMERO), ('{"code": NaN, "z": ' + FUNDO, NUMERO),
            ('{"code": ' + FUNDO, ILEGIVEL), (r'{"\ud800": ', ILEGIVEL), (" ", ILEGIVEL),
        ]
        for rota in (CAIXA, CUPOM):
            for corpo, frase in casos:
                resposta = self.pdv.generic("POST", rota, corpo, content_type="application/json")
                self.assertEqual(resposta.status_code, 400, (rota, corpo[:40]))
                # O corpo inteiro: sem ``field``, sem chave nem valor de quem mandou, sem texto de exceção.
                self.assertEqual(resposta.json(), {"detail": frase, "errors": {"non_field_errors": [frase]}}, (rota, corpo[:40]))
        self.assertEqual(self.turno.entries.count(), 1)

    def test_le_igual_ao_leitor_de_fabrica_e_nada_que_ele_recusa_passa_a_entrar(self):
        le = lambda leitor, corpo: repr(leitor().parse(io.BytesIO(corpo), "application/json", {}))  # noqa: E731
        fabrica, da_casa = parsers.JSONParser, api_settings.DEFAULT_PARSER_CLASSES[0]
        for corpo in (b"NaN", b'{"x": NaN, "x": 1}', b'{"x": {"y": Infinity}, "x": 1}', b'{"x": NaN', b"[NaN, " + FUNDO.encode(),
                      b"", b"{'x': 1}", b'{"x": 1,}', b'{"x": 01}', b'"\xff"', b"\xef\xbb\xbf{}"):
            for leitor in (fabrica, da_casa):
                self.assertRaises(ParseError, le, leitor, corpo)
        for corpo in (b'{"x": 1.5, "x": 1e308}', b'{"x": 1e-400}', b'{"x": "NaN"}', b"null", b"[" * 900 + b"1.5" + b"]" * 900):
            self.assertEqual(le(da_casa, corpo), le(fabrica, corpo))
