"""O PDV só oferece ``Corrigir fundo`` enquanto o servidor ainda aceita (DEV-2026-1983)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient
from shopman.cashman import services as cash

from shopman.backstage.tests import test_corrigir_fundo as servidor
from shopman.backstage.tests.pos_test_runtime import bind_station


class CorrigirFundoNaTelaTests(TestCase):
    # O mesmo caixa aberto e o mesmo pedido do teste do servidor, sem repetir os testes dele.
    setUp, _pessoa, _corrige = (getattr(servidor.CorrigirFundoTests, nome) for nome in ("setUp", "_pessoa", "_corrige"))

    def _fundo_na_tela(self):
        client = APIClient()
        client.force_authenticate(self.fran)
        bind_station(client, self.shift.terminal.ref)
        caixa = client.get("/api/v1/backstage/pos/").json()["pos"]["cash_runtime"]
        return tuple(caixa.get(campo) for campo in ("float_q", "float_lock", "opened_by_name"))

    def test_a_tela_recebe_o_fundo_ate_a_primeira_venda(self):
        self.assertEqual(self._fundo_na_tela(), (150000, "", "fran"))
        self.assertEqual(self._corrige().status_code, 200)
        self.assertEqual(self._fundo_na_tela(), (15000, "", "fran"))

        # A venda no Pix não mexe na gaveta (efeito zero) e também tira o botão.
        cash.record("sale", shift=self.shift, operator=self.fran, amount_q=0, order_ref="PDV-1")

        self.assertEqual(self._fundo_na_tela(), (15000, "Já houve venda", "fran"))

    def test_as_recusas_que_a_tela_trata_sao_as_do_servidor(self):
        recusas = {
            "PIN errado": self._corrige(pin="9999"),
            "caixa trocado": self._corrige(shift=self.shift.pk + 1),
            "fundo já corrigido": self._corrige(previous_q=20000),
        }
        with mock.patch("shopman.backstage.services.cash_float.correct", side_effect=RuntimeError):
            recusas["falha do sistema"] = self._corrige()
        cash.record("sale", shift=self.shift, operator=self.fran, amount_q=0, order_ref="PDV-1")
        recusas["venda registrada"] = self._corrige()

        gravadas = Path(__file__).parents[3] / "surfaces/pos-nuxt/tests/fixtures/correcao-do-fundo-recusas.json"
        self.assertEqual({nome: {"status": r.status_code, "data": r.json()} for nome, r in recusas.items()}, json.loads(gravadas.read_text()))

    def test_entrada_de_caixa_tambem_tira_o_botao_e_nao_muda_o_fundo(self):
        cash.record("cash_in", shift=self.shift, operator=self.fran, amount_q=500)

        self.assertEqual(self._fundo_na_tela(), (150000, "Já houve entrada ou saída de dinheiro", "fran"))
