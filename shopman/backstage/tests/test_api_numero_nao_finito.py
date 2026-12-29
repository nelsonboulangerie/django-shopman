"""Número que não é finito, no corpo JSON que a rota lê, sai com 400 (DEV-2026-2029)."""

import ast
import io
import itertools
from pathlib import Path

from django.test import TestCase
from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser
from rest_framework.settings import api_settings

from shopman.backstage.models import Workstation
from shopman.backstage.tests import test_pos_fila_de_outro_dispositivo as fila

CAIXA, CUPOM, DA_CASA = "/api/v1/backstage/pos/cash/movement/", "/api/v1/cart/coupon/", api_settings.DEFAULT_PARSER_CLASSES[0]
NUMERO = "Número inválido. Confira o valor."
ILEGIVEL = "Não conseguimos processar os dados enviados. Confira e tente novamente."
FUNDO = "[" * 200_000


class NumeroNaoFinitoTests(TestCase):
    setUp = fila.FilaDeOutroDispositivoTests.setUp  # caixa aberto, o tablet vinculado e uma venda guardada nele

    def _recusa(self, rota, corpo, frase):
        self.tablet.raise_request_exception = False
        resposta = self.tablet.generic("POST", rota, corpo, content_type="application/json")
        # A resposta inteira: sem ``field``, sem chave nem valor de quem mandou, sem texto de exceção.
        self.assertEqual((resposta.status_code, resposta.json()),
                         (400, {"detail": frase, "errors": {"non_field_errors": [frase]}}), (rota, corpo[:40]))

    def test_a_recusa_tem_frase_fixa_e_nada_se_grava(self):
        recibo = f"/api/v1/backstage/pos/cash/entry/{self.shift.entries.get().pk}/receipt/"
        casos = dict.fromkeys(('{"amount": 1e400}', '{"amount": -1e400}', '{"amount": NaN, "amount": 1}', '{"x": [Infinity]}',
                               r'{"\ud800": 1e400}', '{"code": NaN, "z": ' + FUNDO), NUMERO)
        casos |= dict.fromkeys(('{"code": ' + FUNDO, r'{"\ud800": ', " "), ILEGIVEL)
        for rota, corpo in itertools.product((CAIXA, CUPOM, recibo), casos):
            self._recusa(rota, corpo, casos[corpo])
        self.assertEqual(self.shift.entries.count(), 1)

    def test_a_fila_do_dispositivo_recusa_igual_e_nao_perde_a_venda_guardada(self):
        self.tablet.post(fila.QUEUE_URL, {"revision": 1, "sales": [self.sale]}, format="json")
        guardada = Workstation.objects.get(ref=self.shift.terminal.ref).metadata
        self.assertEqual([s["id"] for e in guardada["offline_queue"].values() for s in e["sales"]], ["off-1"])
        for estacao, status in (("vinculada", 400), ("nenhuma", 409)):
            self.assertEqual(self.tablet.post(fila.QUEUE_URL, {}, format="json").status_code, status, estacao)
            for corpo, frase in (('{"revision":1e400,"sales":[]}', NUMERO), ('{"revision":', ILEGIVEL), ("não é json", ILEGIVEL)):
                self._recusa(fila.QUEUE_URL, corpo, frase)
            self.tablet.cookies.clear()
        self.assertEqual(Workstation.objects.get(ref=self.shift.terminal.ref).metadata, guardada)

    def test_nenhuma_view_troca_a_recusa_do_leitor_por_outra(self):
        for arquivo in Path(fila.__file__).parents[2].rglob("*.py"):
            for no in ast.walk(ast.parse(arquivo.read_text())) if "tests" not in arquivo.parts else ():
                pegos = [ast.unparse(h.type or no) for h in no.handlers] if isinstance(no, ast.Try) else []
                self.assertFalse([pego for pego in pegos if "ParseError" in pego and "ET." not in pego], arquivo)

    def test_le_igual_ao_leitor_de_fabrica_e_nada_que_ele_recusa_passa_a_entrar(self):
        le = lambda leitor, corpo: repr(leitor().parse(io.BytesIO(corpo), "application/json", {}))  # noqa: E731
        for corpo in (b"NaN", b'{"x": {"y": Infinity}, "x": 1}', b'{"x": NaN', b"", b"{'x': 1}", b'{"x": 1,}', b'"\xff"', b"\xef\xbb\xbf{}"):
            self.assertRaises(ParseError, le, JSONParser, corpo)
            self.assertRaises(ParseError, le, DA_CASA, corpo)
        for corpo in (b'{"x": 1.5, "x": 1e308}', b'{"x": 1e-400}', b'{"x": "NaN"}', b"null", b"[" * 900 + b"1.5" + b"]" * 900):
            self.assertEqual(le(DA_CASA, corpo), le(JSONParser, corpo))
