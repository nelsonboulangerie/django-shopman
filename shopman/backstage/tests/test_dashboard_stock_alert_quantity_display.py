"""A coluna "Atual" dos alertas de estoque não depende do banco (issue #2356).

`Sum` sobre `Quant._quantity` (DecimalField de 3 casas) devolve `5` no SQLite e
`5.000` no Postgres. O dashboard mostrava a forma crua e a mesma tela mudava de
banco para banco. Este aceite alimenta a projeção com o valor que o Postgres
devolve, sem precisar do Postgres: a prova no banco real é
`test_dashboard_stock_alert_quantity_postgres.py`, no gate `make test-runtime`.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from shopman.stockman.models import StockAlert

from shopman.backstage.projections.dashboard import _stock_alerts


class _FakeQuantQuery:
    def __init__(self, total: Decimal) -> None:
        self._total = total

    def filter(self, **_kwargs):
        return self

    def values(self, *_campos):
        return self

    def annotate(self, **_kwargs):
        return [{"sku": "ATUAL-2356", "position_id": None, "total": self._total}]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("total", "esperado"),
    [
        (Decimal("5.000"), "5"),
        (Decimal("5.500"), "5.5"),
        (Decimal("12.340"), "12.34"),
        (Decimal("0.000"), "0"),
    ],
)
def test_atual_usa_a_menor_forma_decimal(monkeypatch, total, esperado) -> None:
    StockAlert.objects.create(sku="ATUAL-2356", min_quantity=Decimal("100"))
    fake = type("FakeQuant", (), {"objects": _FakeQuantQuery(total)})
    monkeypatch.setattr("shopman.stockman.models.Quant", fake)

    linhas = _stock_alerts()

    assert len(linhas) == 1
    assert linhas[0].current == esperado
