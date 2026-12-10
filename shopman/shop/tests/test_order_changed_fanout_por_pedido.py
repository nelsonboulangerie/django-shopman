"""O fan-out de ``order_changed`` lê o mesmo canal e a mesma vitrine uma vez por pedido.

O commit emite ``order_changed`` (created) dentro da própria transação; o
receptor ``secure_stock`` chama ``stock.hold``, que recheca a oferta de cada
linha. A leitura do canal e da vitrine era feita por item (o mesmo canal N
vezes), e o custo crescia com o tamanho do pedido (#2355). O aceite mede as
consultas do commit com 1 e com 10 itens: o número de leituras de
``shop_channel`` e ``offerman_listing`` não pode crescer com N.
"""

from __future__ import annotations

import itertools
import re
from unittest import mock

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from shopman.orderman.ids import generate_idempotency_key
from shopman.orderman.models import Session
from shopman.orderman.services import CommitService
from shopman.orderman.tests.commit_support import seal_for

CHANNEL_REF = "qc-fanout"
_REF_CODES = itertools.count(1)


def _fresh_ref_candidate(channel_ref: str, business_day) -> str:
    return f"{channel_ref}-{business_day.strftime('%y%m%d')}-F{next(_REF_CODES):02d}"


def _line(i: int) -> dict:
    return {
        "line_id": f"L{i}",
        "sku": f"FANOUT-SKU-{i}",
        "name": f"Item {i}",
        "qty": 1,
        "unit_price_q": 100,
    }


class OrderChangedFanoutPorPedidoTests(TestCase):
    def setUp(self) -> None:
        from shopman.shop.models import Channel, Shop

        Shop.objects.get_or_create(name="Test Shop", defaults={"brand_name": "Test"})
        Channel.objects.get_or_create(
            ref=CHANNEL_REF,
            defaults={"name": CHANNEL_REF, "is_active": True, "config": {}},
        )

    def _commit_queries(self, items: int) -> list[str]:
        key = f"QC-FANOUT-{items}-{generate_idempotency_key()[:8]}"
        Session.objects.create(
            session_key=key,
            channel_ref=CHANNEL_REF,
            state="open",
            pricing_policy="internal",
            edit_policy="open",
            rev=0,
            items=[_line(i) for i in range(items)],
            data={"payment": {"method": "cash"}},
        )
        with mock.patch("shopman.orderman.ids._order_ref_candidate", side_effect=_fresh_ref_candidate), \
                CaptureQueriesContext(connection) as ctx, self.captureOnCommitCallbacks(execute=True):
            CommitService.commit(
                session_key=key,
                channel_ref=CHANNEL_REF,
                idempotency_key=generate_idempotency_key(),
                seal=seal_for(key, CHANNEL_REF),
                channel_config={},
            )
        return [query["sql"] for query in ctx.captured_queries]

    @staticmethod
    def _count(queries: list[str], table: str) -> int:
        return sum(1 for sql in queries if re.search(rf'FROM "{table}"', sql))

    def test_fanout_nao_le_canal_nem_vitrine_por_item(self) -> None:
        one = self._commit_queries(1)
        ten = self._commit_queries(10)

        # O receptor ``secure_stock`` roda no mesmo commit, com o sinal ligado.
        # A folga de 1 absorve uma leitura de config que não depende de N.
        self.assertLessEqual(
            self._count(ten, "shop_channel"),
            self._count(one, "shop_channel") + 1,
            "o canal foi lido uma vez por item no fan-out de order_changed: "
            f"1 item = {self._count(one, 'shop_channel')} leituras, "
            f"10 itens = {self._count(ten, 'shop_channel')}.",
        )
        self.assertLessEqual(
            self._count(ten, "offerman_listing"),
            self._count(one, "offerman_listing") + 1,
            "a vitrine foi lida uma vez por item no fan-out de order_changed: "
            f"1 item = {self._count(one, 'offerman_listing')} leituras, "
            f"10 itens = {self._count(ten, 'offerman_listing')}.",
        )
        # O custo total ainda cresce com as reservas (uma por item, no Core),
        # mas não com a releitura do canal, da vitrine, do bundle e do catálogo.
        self.assertLessEqual(
            len(ten) - len(one),
            60,
            "o commit de 10 itens voltou a custar muito mais consultas que o de 1: "
            f"{len(one)} contra {len(ten)} (delta {len(ten) - len(one)}).",
        )
