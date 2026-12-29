"""O teste da entrega com cartão compra um pão que o sorteio do seed não toca (DEV-2026-1775)."""

from __future__ import annotations

import ast
from pathlib import Path

from config.management.commands.seed import STOCK_VITRINE

E2E = Path(__file__).parent / "e2e" / "test_storefront_e2e.py"


def test_o_pao_da_entrega_fica_fora_do_sorteio_e_cabe_na_vitrine():
    """O seed reserva, por sorteio, só o que tem 15 ou mais na vitrine (``_seed_orders``)."""
    valores = {
        alvo.id: no.value.value
        for no in ast.parse(E2E.read_text(encoding="utf-8")).body
        if isinstance(no, ast.Assign) and isinstance(no.value, ast.Constant)
        for alvo in no.targets
        if isinstance(alvo, ast.Name)
    }
    sku = valores.get("DAY_ONE_SKU")
    assert sku, "a entrega compra o primeiro pão do cardápio, que o seed pode esgotar"
    assert valores["DAY_ONE_QTY"] <= STOCK_VITRINE[sku] < 15
