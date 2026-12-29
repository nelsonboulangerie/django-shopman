"""O número lido cabe na sacola e um a mais é recusado, com o saldo contado acima e abaixo das reservas.

Em cada etapa, a sacola segura ``own``, outros seguram ``others`` no mesmo saldo e a contagem o leva
a cada valor. ``beside`` é um segundo saldo da mesma etapa ``(quantidade, reserva de outros)``: o
Stockman decide pela soma dos dois. Cenário e relógio de ``test_leitura_igual_a_sacola``.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.core.cache import cache

from shopman.storefront.tests.test_leitura_igual_a_sacola import (  # noqa: F401 (a fixture do relógio)
    SATURDAY,
    TUESDAY,
    WEDNESDAY,
    _accepts,
    _cart,
    _clock,
    _count,
    _menu,
    _shop,
)

pytestmark = pytest.mark.django_db


def _supply(stage: str, qty: int, held: int = 0):
    from shopman.stockman.models import Hold, Position, Quant
    from shopman.stockman.services.scope import STARTED_BATCH

    where = {
        "pronto": {"position": Position.objects.get(ref="vitrine")},
        "em produção": {"batch": STARTED_BATCH, "target_date": TUESDAY},
        "fornada": {"target_date": WEDNESDAY},
    }[stage]
    if held:
        where["position"] = Position.objects.create(ref="outra", name="Outra", is_saleable=True)
    quant = Quant.objects.create(sku="QUEIJO", _quantity=Decimal(qty), **where)
    if held:
        Hold.objects.create(sku="QUEIJO", quant=quant, quantity=Decimal(held), target_date=quant.target_date or TUESDAY)
    return quant


@pytest.mark.parametrize("beside", [None, (2, 1), (1, 3)], ids=["um saldo", "outro com sobra", "outro estourado"])
@pytest.mark.parametrize(("own", "others"), [(1, 3), (4, 0), (4, 3)])
@pytest.mark.parametrize(("margin", "stage"), [
    (0, "pronto"), (2, "pronto"), (0, "em produção"), (2, "em produção"), (0, "fornada"), (2, "fornada"),
])
def test_o_numero_lido_cabe_e_um_a_mais_nao(stage, margin, own, others, beside):
    from shopman.stockman.models import Hold, Quant

    _shop("web", margin=margin)
    Quant.objects.filter(sku="QUEIJO").delete()
    quant = _supply(stage, 20)
    day = WEDNESDAY if stage == "fornada" else TUESDAY
    key = _cart("web", {"QUEIJO": own}, day)
    if others:
        Hold.objects.create(sku="QUEIJO", quant=quant, quantity=Decimal(others), target_date=day)
    if beside:
        _supply(stage, *beside)
    wrong = []
    for counted in (7, 5, 4, 2, 0):
        _count(quant, counted)
        cache.clear()
        for asked in (TUESDAY, WEDNESDAY, SATURDAY):
            says = _menu("web", key, asked)["QUEIJO"]
            if (says and not _accepts("web", key, "QUEIJO", says, asked)) or _accepts("web", key, "QUEIJO", says + 1, asked):
                wrong.append((counted, asked.isoformat(), says))
    assert wrong == []
