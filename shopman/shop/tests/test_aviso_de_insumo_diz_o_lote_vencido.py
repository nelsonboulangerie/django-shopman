"""#5847: com saldo só em lote vencido, o aviso de insumo que faltou na venda diz isso.

A venda não tira de lote vencido. O aviso dizia "faltou, conte", e contar não muda o
vencimento do lote: o gesto pedido não resolvia.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.stockman import stock
from shopman.stockman.models import Batch, Position

from shopman.shop.tests.test_aviso_de_insumo_na_venda_fecha import (  # noqa: F401
    _abertos,
    _ficha,
    _vende,
    casa,
    deposito,
)

pytestmark = pytest.mark.django_db


def test_saldo_so_em_lote_vencido_diz_desde_quando_e_o_que_fazer(deposito):  # noqa: F811
    vitrine = Position.objects.create(ref="vitrine-insumo", name="Vitrine", is_saleable=True)
    oldest = timezone.localdate() - timedelta(days=10)
    for ref, expiry, position in (("VELHO", oldest, vitrine), ("NOVO", oldest + timedelta(days=8), deposito)):
        Batch.objects.create(ref=ref, sku="LEITE", expiry_date=expiry)
        stock.receive(quantity=Decimal("450"), sku="LEITE", position=position, reason="Compra", batch=ref)
    _ficha("CAP", "LEITE")

    _vende("INS-7", "CAP")

    message = _abertos().get().message
    assert f"900 g em lote vencido desde {oldest:%d/%m}" in message
    assert "Lance no Compras a compra" in message
    assert "—" not in message


def test_sem_lote_vencido_o_aviso_pede_a_contagem():
    _ficha("CAP", "LEITE")
    _vende("INS-8", "CAP")

    message = _abertos().get().message
    assert "Conte o LEITE" in message
    assert "vencido" not in message


def test_lote_que_vence_hoje_ainda_sai_e_nao_conta_como_vencido(deposito):  # noqa: F811
    Batch.objects.create(ref="HOJE", sku="LEITE", expiry_date=timezone.localdate())
    stock.receive(quantity=Decimal("100"), sku="LEITE", position=deposito, reason="Compra", batch="HOJE")
    _ficha("CAP", "LEITE")

    _vende("INS-9", "CAP")

    message = _abertos().get().message
    assert "saíram 100 g" in message
    assert "vencido" not in message
