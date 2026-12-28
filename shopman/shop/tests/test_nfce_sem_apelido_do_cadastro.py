"""O apelido que o cadastro inventa não vai para a nota como nome do consumidor.

Quem dá só o telefone ou o CPF vira "Cliente 4477" ou "Cliente Doc 6789" no cadastro. O
papel já escondia o segundo, mas o XML ia para a SEFAZ com os dois.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order, OrderItem

from shopman.shop.adapters.fiscal_focusnfe import _customer_fields
from shopman.shop.services import fiscal

pytestmark = pytest.mark.django_db

CPF = "52998224725"


def _order(name: str, **data) -> Order:
    order = Order.objects.create(
        ref="APELIDO", channel_ref="pdv", status="completed", total_q=1000,
        data={
            "origin_channel": "pos", "fulfillment_type": "pickup", "customer": {"name": name},
            "fiscal": {"tax_id": CPF}, "payment": {"method": "cash", "amount_q": 1000}, **data,
        },
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=1000, line_total_q=1000)
    return order


def _recipient(order: Order) -> dict:
    return _customer_fields(fiscal.build_emission_payload(order)["customer"])


@pytest.mark.parametrize("nickname", ["Cliente 4477", "Cliente Doc 4725", "Cliente ana.silva", "Cliente"])
def test_a_nota_do_balcao_fala_pelo_cpf_e_nao_pelo_apelido(nickname):
    recipient = _recipient(_order(nickname))

    assert "nome_destinatario" not in recipient
    assert recipient["cpf_destinatario"] == CPF


def test_nome_de_gente_continua_na_nota():
    assert _recipient(_order("Ana Clientela"))["nome_destinatario"] == "Ana Clientela"


def test_o_papel_usa_a_mesma_regua():
    from shopman.shop.views.fiscal_danfe import _consumer_name

    assert _consumer_name({"customer": {"name": "Cliente 4477"}}) == ""
    assert _consumer_name({"customer": {"name": "Ana Clientela"}}) == "Ana Clientela"


def test_a_entrega_a_domicilio_segue_com_nome():
    """Ali a DANFE exige o nome, e a nota sem ele não foi provada na SEFAZ."""
    order = _order("Cliente 4477", fulfillment_type="delivery", delivery_address_structured={"route": "Rua A"})

    assert _recipient(order)["nome_destinatario"] == "Cliente 4477"
