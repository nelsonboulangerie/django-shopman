"""O rateio do desconto na NFC-e: nenhum item leva mais desconto do que vale (TFISC, 28/12/2026).

O desconto da nota (o cupom da loja no iFood) é rateado pelos itens, e a sobra do
arredondamento ia inteira para o último. Se o último era o brinde (R$ 0,00) ou um item de
centavos, ele saía com desconto maior que o preço. O dublê é só o POST da Focus.
"""

from __future__ import annotations

from itertools import product
from unittest.mock import patch

import pytest
from django.test import override_settings

from shopman.shop.adapters import fiscal_focusnfe

FISCAL = {
    "ncm": "19059090", "cfop": "5102", "icms_origem": "0", "icms_situacao_tributaria": "102",
    "pis_situacao_tributaria": "99", "cofins_situacao_tributaria": "99",
}


def _sent(prices: list[int], discount_q: int) -> dict:
    captured: dict = {}

    def fake_request(method, path, payload, config):
        captured.update(payload)
        return {"status": "autorizado", "chave_nfe": "KEY"}

    items = [
        {"sku": f"ITEM-{idx}", "name": f"Item {idx}", "qty": "1", "unit_price_q": price, "total_q": price, "fiscal": FISCAL}
        for idx, price in enumerate(prices)
    ]
    with (
        override_settings(SHOPMAN_FOCUS_NFE={"token": "teste", "cnpj_emitente": "11222333000181"}),
        patch.object(fiscal_focusnfe, "_request", side_effect=fake_request),
    ):
        result = fiscal_focusnfe.FocusNFeBackend().emit(
            reference="ORD-RATEIO", items=items, payment={"method": "external", "amount_q": sum(prices) - discount_q},
        )
    assert result.success, result.error_message
    return captured


def _cents(value) -> int:
    return round(float(value or 0) * 100)


@pytest.mark.parametrize(
    ("prices", "discount_q"),
    [
        ([500, 500, 0], 101),  # o brinde por último
        ([1000, 1000, 1000, 1], 200),  # o item de um centavo por último
        ([333] * 11 + [5], 1000),  # a sobra de onze arredondamentos num item de cinco centavos
    ],
)
def test_nenhum_item_leva_mais_desconto_do_que_vale(prices, discount_q):
    sent = _sent(prices, discount_q)

    gross = [_cents(item["valor_bruto"]) for item in sent["items"]]
    shares = [_cents(item.get("valor_desconto")) for item in sent["items"]]
    assert [share for share, price in zip(shares, gross, strict=True) if share > price] == []
    assert sum(shares) == discount_q == _cents(sent["valor_desconto"])


def test_o_rateio_fecha_no_centavo_em_toda_combinacao_pequena():
    """Todo desconto possível sobre três itens de 0 a 7 centavos, pagamento sempre acima de zero."""
    wrong = []
    for prices in product((0, 1, 3, 7), repeat=3):
        for discount_q in range(1, sum(prices)):
            items = [{"valor_bruto": f"{price / 100:.2f}"} for price in prices]
            fiscal_focusnfe._apportion_over_items(items, discount_q, field="valor_desconto")
            shares = [_cents(item.get("valor_desconto")) for item in items]
            if sum(shares) != discount_q or any(s > p for s, p in zip(shares, prices, strict=True)):
                wrong.append((prices, discount_q, shares))
    assert wrong == []


def test_taxa_sobre_itens_sem_valor_ainda_fecha():
    items = [{"valor_bruto": "0.00"}, {"valor_bruto": "0.00"}]
    fiscal_focusnfe._apportion_over_items(items, 701, field="valor_frete")
    assert sum(_cents(item.get("valor_frete")) for item in items) == 701
