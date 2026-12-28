"""O filtro de canal de Vendas recorta também os cancelados."""

from __future__ import annotations

import pytest
from django.utils import timezone
from shopman.orderman.models import Order, Session
from shopman.orderman.services.commit import CommitService
from shopman.orderman.tests.commit_support import seal_for

from shopman.backstage.projections.bi_sales import build_bi_sales
from shopman.shop.models import Channel
from shopman.shop.services import cancellation
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao

pytestmark = pytest.mark.django_db


def _pedido_da_loja(key: str) -> Order:
    session_key = f"S-{key}"
    Session.objects.create(
        session_key=session_key, channel_ref="web", state="open", rev=1, data={"payment": {"method": "cash"}},
        items=[{"line_id": "L1", "sku": "POS-ITEM", "name": "Item", "qty": 1, "unit_price_q": 1200}],
    )
    CommitService.commit(
        session_key=session_key, channel_ref="web", idempotency_key=f"K-{key}",
        seal=seal_for(session_key, "web"), channel_config={},
    )
    return Order.objects.get(session_key=session_key)


def _cancela(order: Order) -> None:
    cancellation.cancel(order, reason="cliente desistiu", actor="gestor")
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED


def test_cada_canal_mostra_so_os_seus_cancelados_e_a_soma_e_a_da_casa():
    balcao = _Balcao()
    Channel.objects.create(ref="web", name="Loja online", is_active=True, config={"stock": {"check_on_commit": False}})
    balcao.vender(client_request_id="fica", payment_method="credit")
    _pedido_da_loja("fica")
    for n in range(2):
        _cancela(balcao.vender(client_request_id=f"cai-{n}", payment_method="credit"))
    _cancela(_pedido_da_loja("cai"))
    hoje = timezone.localdate()

    cancelados = {
        canal: build_bi_sales(date_from=hoje, date_to=hoje, channel=canal).cancelled_total
        for canal in ("", "pdv", "web")
    }

    assert cancelados == {"": 3, "pdv": 2, "web": 1}
