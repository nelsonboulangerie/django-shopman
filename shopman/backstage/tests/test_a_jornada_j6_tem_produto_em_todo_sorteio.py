"""A jornada J6 do PDV entrega um produto que o pior sorteio do seed não esgota (DEV-2026-2002)."""

from __future__ import annotations

import re
from pathlib import Path

from config.management.commands import seed

ROOT = Path(__file__).resolve().parents[3]
J6 = ROOT / "surfaces/pos-nuxt/tests/e2e-live/j6-receber-e-entregar.live.spec.ts"

#: O seed sorteia 5 pedidos em andamento, de até 3 unidades de cada produto (``_seed_orders``).
WORST_DRAW = 15
#: Cada teste da J6 roda no celular e no balcão.
DEVICES = 2


def test_a_j6_tem_produto_para_todas_as_rodadas_no_pior_sorteio():
    spec = J6.read_text(encoding="utf-8")
    name = re.search(r'PDV_LIVE_J6_PRODUCT \|\| "([^"]+)"', spec)[1]
    catalog = Path(seed.__file__).read_text(encoding="utf-8")
    sku = re.search(rf'\("([A-Z0-9-]+)", "{re.escape(name)}", ', catalog)[1]
    needed = DEVICES * sum(int(qty) for qty in re.findall(r"await orders\(page, (\d+)\)", spec))
    assert needed, "a contagem do que a J6 lança não achou nenhum `orders(page, N)`"
    left = seed.STOCK_VITRINE.get(sku, 0) - WORST_DRAW
    assert left >= needed, f"{name}: no pior sorteio sobram {left}, e as rodadas da J6 pedem até {needed}"
