"""O PDV só oferece ``Corrigir fundo`` enquanto o servidor ainda aceita (DEV-2026-1983)."""

from __future__ import annotations

import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from rest_framework.test import APIClient
from shopman.cashman import services as cash
from shopman.cashman.models import Shift
from shopman.doorman.models import PinCredential

from shopman.backstage.services import pos as pos_service
from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.shop.models import Channel, Shop

URL = "/api/v1/backstage/pos/cash/float-correction/"


class CorrigirFundoNaTelaTests(TestCase):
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

    def _corrige(self, valor="150,00", motivo="Digitei errado", pin="4321", chave="", **mostrado):
        client = APIClient()
        client.force_authenticate(self.fran)
        bind_station(client, self.shift.terminal.ref)
        corpo = {"amount": valor, "reason": motivo, "client_request_id": chave or f"pos-cash:{uuid.uuid4().hex}"}
        corpo |= {"shift_id": self.shift.pk, "previous_q": 150000} | mostrado
        if pin:
            corpo["manager_approval"] = {"username": "gerente", "pin": pin}
        return client.post(URL, corpo, format="json")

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

    def test_entrada_de_caixa_tambem_tira_o_botao_e_nao_muda_o_fundo(self):
        cash.record("cash_in", shift=self.shift, operator=self.fran, amount_q=500)

        self.assertEqual(self._fundo_na_tela(), (150000, "Já houve entrada ou saída de dinheiro", "fran"))
