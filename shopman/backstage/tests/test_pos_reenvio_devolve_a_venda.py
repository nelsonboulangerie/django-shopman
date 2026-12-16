"""O reenvio de uma venda que já fechou devolve o pedido, qualquer que seja a régua de agora.

A resposta da venda se perde (rede caiu, aba recarregou) e a tela segura a trava
contra cobrança dupla até conferir. A conferência é o reenvio do mesmo corpo, com a
mesma ``client_request_id``. As réguas da venda NOVA (preço no catálogo, data da
encomenda, turno aberto, carimbo do gerente) rodavam antes de a chave ser lida: se
qualquer uma mudou depois do fechamento, o reenvio era recusado, a tela lia "nada
foi fechado" de uma venda que fechou, e o operador ficava preso na trava.
"""

from __future__ import annotations

import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from shopman.cashman import services as cash
from shopman.cashman.models import Shift, Terminal
from shopman.offerman.models import Listing, ListingItem, Product
from shopman.orderman.models import Order

from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.shop.models import Channel, Shop
from shopman.shop.services.pos_intent import POS_SALE_INTENT_VERSION

CLOSE_URL = "/api/v1/backstage/pos/sale/close/"


class POSReplayReturnsTheClosedSaleTests(TestCase):
    def setUp(self) -> None:
        super().setUp()
        Shop.objects.create(name="Test Shop", brand_name="Test")
        Channel.objects.create(
            ref="pdv",
            name="PDV",
            is_active=True,
            config={"payment": {"method": "cash", "timing": "external"}},
        )
        self.product = Product.objects.create(
            sku="POS-REENVIO", name="Pão do reenvio", base_price_q=1200, is_published=True, is_sellable=True,
        )
        listing = Listing.objects.create(ref="pdv", name="PDV", is_active=True)
        self.listing_item = ListingItem.objects.create(
            listing=listing, product=self.product, price_q=1200, is_published=True, is_sellable=True,
        )
        self.operator = get_user_model().objects.create_user(username="pos-reenvio", password="x", is_staff=True)
        self.operator.user_permissions.add(
            Permission.objects.get(content_type=ContentType.objects.get_for_model(Shift), codename="operate_pos"),
        )
        self.client.force_login(self.operator)
        terminal = Terminal.default()
        bind_station(self.client, terminal.ref)
        self.shift = cash.open_shift(operator=self.operator, terminal=terminal, float_q=0)

    def _close(self, client_request_id: str = "pos-reenvio-001"):
        payload = {
            "intent_version": POS_SALE_INTENT_VERSION,
            "items": [{"sku": "POS-REENVIO", "name": "Pão do reenvio", "qty": 1, "unit_price_q": 1200}],
            "fulfillment_type": "pickup",
            "payment_method": "cash",
            "payment_collection": "terminal",
            "expected_total_q": 1200,
            "client_request_id": client_request_id,
        }
        return self.client.post(CLOSE_URL, data=json.dumps(payload), content_type="application/json")

    def _assert_replay_returns(self, first) -> None:
        self.assertEqual(first.status_code, 200, first.content)
        retry = self._close()
        self.assertEqual(retry.status_code, 200, retry.content)
        self.assertTrue(retry.json()["ok"])
        self.assertEqual(retry.json()["order_ref"], first.json()["order_ref"])
        self.assertEqual(Order.objects.count(), 1)

    def test_preco_tirado_do_catalogo_depois_da_venda_nao_recusa_o_reenvio(self) -> None:
        first = self._close()
        self.listing_item.delete()
        Product.objects.filter(pk=self.product.pk).update(base_price_q=0)

        self._assert_replay_returns(first)

    def test_caixa_fechado_depois_da_venda_nao_recusa_o_reenvio(self) -> None:
        first = self._close()
        cash.close_shift(self.shift, counted_q=1200, actor=self.operator)

        self._assert_replay_returns(first)

    def test_regua_da_venda_nova_que_mudou_depois_nao_recusa_o_reenvio(self) -> None:
        """A data que passou, o carimbo já gasto: qualquer régua da venda nova."""
        from shopman.shop.services.pos import OperatorRefusal

        first = self._close()
        with mock.patch(
            "shopman.shop.services.pos._validate_schedule",
            side_effect=OperatorRefusal("A data combinada já passou. Escolha hoje ou uma data futura."),
        ):
            self._assert_replay_returns(first)

    def test_chave_mais_longa_que_128_tambem_devolve_a_venda(self) -> None:
        """O parse corta a chave em 128; a leitura do reenvio corta igual."""
        key = "k" * 130
        first = self._close(client_request_id=key)
        self.assertEqual(first.status_code, 200, first.content)
        self.listing_item.delete()
        Product.objects.filter(pk=self.product.pk).update(base_price_q=0)

        retry = self._close(client_request_id=key)

        self.assertEqual(retry.status_code, 200, retry.content)
        self.assertEqual(retry.json()["order_ref"], first.json()["order_ref"])
        self.assertEqual(Order.objects.count(), 1)

    def test_venda_nova_sem_caixa_aberto_segue_recusada(self) -> None:
        cash.close_shift(self.shift, counted_q=0, actor=self.operator)

        response = self._close(client_request_id="pos-reenvio-sem-caixa")

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json()["error"]["code"], "cash_shift_required")
        self.assertTrue(response.json()["error"]["recovery"])
        self.assertFalse(Order.objects.exists())

    def test_venda_nova_sem_preco_segue_recusada(self) -> None:
        self.listing_item.delete()
        Product.objects.filter(pk=self.product.pk).update(base_price_q=0)

        response = self._close(client_request_id="pos-reenvio-sem-preco")

        self.assertGreaterEqual(response.status_code, 400, response.content)
        self.assertFalse(Order.objects.exists())
