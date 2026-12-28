"""A contagem do fim do dia vira o estoque (decisão do dono, 28/12/2026).

O sistema dizia 10 pães de forma, quem fechou contou 3, e a Loja abria no dia seguinte
oferecendo os 10. O que falta sai como diferença de contagem, com quem contou e a hora; o
reservado para encomenda não sai.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.stockman.models import Batch, Hold, HoldStatus, Move, Position, Quant
from shopman.stockman.services.movements import StockMovements

from shopman.backstage.models import DayClosing
from shopman.backstage.services.closing import perform_day_closing
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

PAO = "PAO-DE-FORMA"


@pytest.fixture
def vitrine(db):
    Shop.objects.create(name="Loja")
    Product.objects.create(sku=PAO, name="Pão de forma", shelf_life_days=3)
    return Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)


@pytest.fixture
def quem_conta(db):
    return get_user_model().objects.create_user(username="quem-conta", password="x")


def _lote(vitrine, ref: str, quantidade: int, vence_em: int) -> Quant:
    Batch.objects.create(sku=PAO, ref=ref, expiry_date=timezone.localdate() + timedelta(days=vence_em))
    return StockMovements.receive(quantidade, PAO, position=vitrine, batch=ref, reason="fornada")


def _fecha(quem_conta, contou: int) -> dict:
    perform_day_closing(
        user=quem_conta, items=[SimpleNamespace(sku=PAO, name="Pão de forma")],
        quantities_by_sku={PAO: str(contou)}, closing_date=timezone.localdate(),
    )
    return DayClosing.objects.get().data["items"][0]


def _saldos() -> dict[str, Decimal]:
    return dict(Quant.objects.filter(sku=PAO).values_list("batch", "_quantity"))


def test_a_falta_sai_como_diferenca_de_contagem_com_quem_contou(vitrine, quem_conta):
    _lote(vitrine, "ONTEM", 4, 1)
    _lote(vitrine, "HOJE", 6, 2)

    linha = _fecha(quem_conta, 3)

    # Vence antes, sai antes: ficam os 3 mais novos.
    assert _saldos() == {"ONTEM": 0, "HOJE": 3}
    saidas = Move.objects.filter(delta__lt=0).order_by("pk")
    assert {(m.kind, m.reason, m.user) for m in saidas} == {
        (Move.Kind.ADJUST, f"Ajuste: Diferença de contagem no fechamento de {timezone.localdate():%d/%m/%Y}", quem_conta)
    }
    assert (linha["qty_before"], linha.get("qty_adjusted"), linha["qty_kept"], linha["qty_remaining"]) == (10, -7, 3, 0)


def test_o_reservado_para_encomenda_nao_sai(vitrine, quem_conta):
    """O reservado pode já estar na sacola do cliente, fora da vitrine: só o livre se confronta."""
    quant = _lote(vitrine, "HOJE", 10, 2)
    Hold.objects.create(
        sku=PAO, quant=quant, quantity=Decimal("4"), target_date=timezone.localdate(), status=HoldStatus.CONFIRMED,
        metadata={"reference": "order:WEB-7"},
    )

    linha = _fecha(quem_conta, 1)

    assert _saldos() == {"HOJE": 5}
    assert (linha.get("qty_adjusted"), linha["qty_kept"], linha["qty_remaining"]) == (-5, 1, 4)


def test_a_encomenda_ja_separada_nao_vira_falta(vitrine, quem_conta):
    quant = _lote(vitrine, "HOJE", 10, 2)
    Hold.objects.create(
        sku=PAO, quant=quant, quantity=Decimal("4"), target_date=timezone.localdate(), status=HoldStatus.CONFIRMED,
        metadata={"reference": "order:WEB-7"},
    )

    linha = _fecha(quem_conta, 6)

    assert (_saldos(), linha.get("qty_adjusted"), linha["qty_remaining"]) == ({"HOJE": 10}, 0, 4)


def test_a_sobra_entra_no_lote_mais_novo(vitrine, quem_conta):
    _lote(vitrine, "ONTEM", 2, 1)
    _lote(vitrine, "HOJE", 3, 2)

    linha = _fecha(quem_conta, 7)

    assert (_saldos(), linha.get("qty_adjusted"), linha["qty_kept"]) == ({"ONTEM": 2, "HOJE": 5}, 2, 7)
    entrada = Move.objects.get(reason__startswith="Ajuste: Diferença de contagem")
    assert (entrada.delta, entrada.user) == (2, quem_conta)


def test_o_planejado_para_amanha_nao_entra_na_conta(vitrine, quem_conta):
    _lote(vitrine, "HOJE", 5, 2)
    amanha = timezone.localdate() + timedelta(days=1)
    StockMovements.receive(20, PAO, position=vitrine, target_date=amanha, reason="Produção planejada: WO-1")

    linha = _fecha(quem_conta, 5)

    assert (_saldos(), linha["qty_before"], linha.get("qty_adjusted")) == ({"HOJE": 5, "": 20}, 5, 0)
