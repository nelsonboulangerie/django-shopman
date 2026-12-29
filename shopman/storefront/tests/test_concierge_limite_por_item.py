"""A Concierge aceita até o que a loja aceita no dia: o limite aprovado do item, sem teto próprio (DEV-2026-2067).

Antes ela parava em 99 e, sem IA, lia "150" como quantidade nenhuma e "1.200" como 1.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from shopman.craftsman.models import ProductionMode, Recipe
from shopman.orderman.models import Session

from shopman.storefront.concierge import local_reader, model_reader, order_addition, tools
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    SKU,
    _tomorrow,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_order_addition import _order
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]


@pytest.fixture
def limite(surface):  # noqa: F811
    """Pão Francês em lote, com 150 por dia aprovados em "Limites por dia" e nenhum dia planejado."""
    Recipe.objects.create(
        ref="ficha-pao", name="Pão Francês", output_sku=SKU, batch_size=Decimal("1"), is_active=True,
        production_mode=ProductionMode.BATCH, meta={"capacity_per_day": 150, "daily_limit_approved": True},
    )


def _na_sacola() -> list[int]:
    return [int(Decimal(str(item["qty"]))) for bag in Session.objects.filter(state="open") for item in bag.items]


def test_na_conversa_cabe_o_limite_do_dia_e_acima_dele_ela_diz_quantos(talk, limite):  # noqa: F811
    pede = lambda qty: do(("set_item", {"item": SKU, "quantity": qty, "day": _tomorrow()}), enough=False)  # noqa: E731
    talk("quero 151 pães amanhã", pede(151), say("Não há tudo isso. Seriam quantos?"))
    assert _na_sacola() == [] and f'"quantity@{_tomorrow()}": "150"' in talk.asked[-1]["messages"][0]["content"]

    talk("então 150", pede(150), say("Anotado. Entrega ou retirada?"))
    assert _na_sacola() == [150]


def test_a_ferramenta_da_sacola_usa_a_trava_e_a_conta_da_loja(ctx, limite):  # noqa: F811
    assert tools.set_item(ctx, SKU, 1000)["error"] == "invalid_qty"
    from shopman.shop.services import availability

    for qty in (150, 151):
        loja = availability.check(SKU, Decimal(qty), channel_ref=ctx.channel_ref, target_date=date.fromisoformat(_tomorrow()))
        assert loja["ok"] is (qty == 150)


def test_acrescentar_ao_pedido_conta_o_que_ele_ja_tem(ctx, customer, limite):  # noqa: F811
    order = _order("NB-LIM-1", customer.ref, offset=1, qty=20)
    mais = lambda qty: order_addition.propose(ctx.conversation, order_ref=order.ref, additions=[{"sku": SKU, "qty": qty}])  # noqa: E731

    assert mais(131).code == "refused"
    pergunta = mais(130)
    assert pergunta.code == "asked" and "130 Pão Francês" in pergunta.text
    assert order_addition.apply(ctx.conversation, pergunta.pending).code == "added"


@pytest.mark.parametrize(("fala", "quantos"), [
    ("quero 12 croissants", 12), ("quero 150 croissants", 150), ("quero 1200 croissants", 1200), ("quero 1.200 croissants", 1200),
    ("quero dois croissants", 2), ("150", 150), ("quero croissants as 15h", 0),
    ("quero o pedido 1234", 0), ("quero croissant na Rua Belo Horizonte 900", 0), ("quero suco de 300 ml", 0),
])
def test_sem_ia_o_numero_dito_se_le_inteiro(fala, quantos):
    assert local_reader._qty(fala) == quantos


def test_com_ia_o_numero_grande_nao_vira_um():
    """"mais 1200" era lido como nenhum número, e "nenhum" somava 1."""
    raw = '{"acts": [{"act": "change_quantity", "span": "mais 1200 croissants", "product": "croissants", "qty": 1200, "change": "add"}]}'
    [lido] = model_reader.parse(raw, "mais 1200 croissants", ("change_quantity",))
    assert model_reader.cart_fields(lido)["quantity"] == "1200"
