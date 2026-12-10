"""A coluna "Atual" dos alertas de estoque no Postgres real (issue #2356).

O `Sum` de `Quant._quantity` no Postgres devolve `Decimal("5.000")`; no SQLite
devolve `5`. A projeção precisa mostrar a mesma coisa nos dois. Este arquivo é a
prova no banco da CI (`make test-runtime`, job PostgreSQL + Redis), listado em
`scripts/run_runtime_tests.py`.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.db import connection
from shopman.stockman.models import Position, Quant, StockAlert

from shopman.backstage.projections.dashboard import _stock_alerts

requires_postgres = pytest.mark.skipif(
    connection.vendor != "postgresql", reason="O defeito só aparece no Postgres"
)

pytestmark = [pytest.mark.django_db, requires_postgres]


def _linha(sku: str):
    return next(linha for linha in _stock_alerts() if linha.sku == sku)


def test_atual_inteiro_nao_ganha_tres_casas_no_postgres() -> None:
    position = Position.objects.create(ref="pg-2356-int", name="Balcão")
    StockAlert.objects.create(sku="PG-2356-INT", position=position, min_quantity=Decimal("10"))
    Quant.objects.create(sku="PG-2356-INT", position=position, _quantity=Decimal("5"))

    assert _linha("PG-2356-INT").current == "5"


def test_atual_fracionario_mantem_as_casas_significativas_no_postgres() -> None:
    position = Position.objects.create(ref="pg-2356-frac", name="Balcão")
    StockAlert.objects.create(sku="PG-2356-FRAC", position=position, min_quantity=Decimal("10"))
    Quant.objects.create(sku="PG-2356-FRAC", position=position, _quantity=Decimal("5.500"))

    assert _linha("PG-2356-FRAC").current == "5.5"
