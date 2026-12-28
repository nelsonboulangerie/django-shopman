"""A "Sobra no fim do dia" do B.I. é o que quem fechou contou na vitrine, e não a diferença da contagem."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.stockman import Position
from shopman.stockman.services.movements import StockMovements

from shopman.backstage.projections.bi_explore import build_bi_explore
from shopman.backstage.services.closing import perform_day_closing
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db


def _fecha(vitrine: dict[str, int], contagens: dict[str, int], *, validade: int) -> dict[str, float]:
    Shop.objects.create(name="Loja")
    loja = Position.objects.create(ref="loja", name="Loja", is_saleable=True)
    for sku, qty in vitrine.items():
        Product.objects.create(sku=sku, name=sku, shelf_life_days=validade)
        StockMovements.receive(quantity=qty, sku=sku, position=loja, reason="fornada")
    perform_day_closing(
        user=get_user_model().objects.create_user("quem-fecha", password="x"),
        items=[SimpleNamespace(sku=sku) for sku in contagens],
        quantities_by_sku={sku: str(qty) for sku, qty in contagens.items()},
    )
    hoje = timezone.localdate()
    report = build_bi_explore(metric="leftover", by="sku", date_from=hoje, date_to=hoje)
    return {row.key: row.value for row in report.rows}


def test_a_contagem_certa_mostra_a_sobra_inteira_e_a_errada_so_o_contado():
    contagens = {"CERTA": 12, "FALTOU": 9, "PASSOU": 15, "NADA": 0}
    sobra = _fecha(dict.fromkeys(contagens, 12), contagens, validade=2)

    # Contou 9 de 12: a sobra é 9, e não os 3 que ninguém contou. Contou 15: vale o que havia.
    assert sobra == {"CERTA": 12.0, "FALTOU": 9.0, "PASSOU": 12.0}


def test_a_sobra_que_vira_perda_no_fechamento_tambem_e_sobra():
    assert _fecha({"DO-DIA": 5}, {"DO-DIA": 5}, validade=0) == {"DO-DIA": 5.0}
