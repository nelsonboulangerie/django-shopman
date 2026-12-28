"""Quem decide usa a conta de quem lê: a linha da sacola, a mudança de quantidade e a conversa (DEV-2026-1807).

O cenário e o relógio são os de ``test_leitura_igual_a_sacola``: terça, 17/11/2026, 10h.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from shopman.storefront.tests.test_leitura_igual_a_sacola import (  # noqa: F401 (a fixture do relógio)
    CARTS,
    TUESDAY,
    WEDNESDAY,
    _accepts,
    _cart,
    _clock,
    _menu,
    _shop,
    _wrong,
)

pytestmark = pytest.mark.django_db


def _plan_wednesday(brioches: int) -> None:
    from shopman.stockman import stock
    from shopman.stockman.models import Quant

    stock.adjust(Quant.objects.get(sku="BRIOCHE", target_date=WEDNESDAY), Decimal(brioches), reason="plano")


def _two_lots_today() -> None:
    """Os 7 brioches de hoje em dois lotes, 3 e 4: três pacotes de 2 pedem os dois."""
    from shopman.stockman import stock
    from shopman.stockman.models import Batch, Position, Quant

    Batch.objects.create(ref="HOJE-2", sku="BRIOCHE", production_date=TUESDAY, quality_grade_ref="standard")
    stock.adjust(Quant.objects.get(sku="BRIOCHE", batch="HOJE"), Decimal(3), reason="lote um")
    Quant.objects.create(
        sku="BRIOCHE", position=Position.objects.get(ref="vitrine"), batch="HOJE-2", _quantity=Decimal(4),
    )


@pytest.mark.parametrize("cart_name", CARTS)
@pytest.mark.parametrize("channel", ["web", "whatsapp"])
def test_a_linha_da_sacola_diz_o_que_o_cardapio_do_dia_diz(channel, cart_name):
    from shopman.shop.projections.cart import build_cart

    _shop(channel, margin=0)
    lines, day = CARTS[cart_name]
    key = _cart(channel, lines, day)
    says = _menu(channel, key, day)
    for line in build_cart(key, channel).lines:
        assert (line.is_available, line.available_qty) == (True, says[line.sku]), line.sku


@pytest.mark.parametrize("channel", ["web", "whatsapp", "pdv"])
@pytest.mark.parametrize("held", [0, 1, 3])
def test_o_pacote_cabe_com_o_componente_em_dois_lotes(channel, held):
    from shopman.stockman.models import Hold

    from shopman.shop.services import cart

    _shop(channel, margin=0)
    _two_lots_today()
    assert _accepts(channel, _cart(channel, {}, TUESDAY), "PACOTE", 3, TUESDAY), "três pacotes pedem os dois lotes"
    key = _cart(channel, {"PACOTE": held} if held else {}, TUESDAY)
    assert _menu(channel, key, TUESDAY)["PACOTE"] == 3
    assert _wrong(channel, key) == []
    if held == 3:  # diminuir solta o que sobra dos dois lotes
        [line] = cart.get_open_session(session_key=key, channel_ref=channel).items
        cart.update_qty(session_key=key, channel_ref=channel, line_id=line["line_id"], sku="PACOTE", qty=1)
        assert sum(Hold.objects.active().values_list("quantity", flat=True)) == 2


@pytest.mark.parametrize(
    ("planned", "sku", "has", "asks", "most"),
    [(16, "BRIOCHE", 8, 11, 16), (20, "BRIOCHE", 12, 15, 20), (16, "PACOTE", 3, 5, 8)],
)
class TestAumentarOQueJaEstaNaSacola:
    """Mudar a quantidade pede só a diferença: de 16 planejadas, 8 viram 11; de 20, 12 viram 15.

    A margem do canal (2) sai do pronto, e não da fornada futura: as 16 e as 20 cabem inteiras.
    """

    @pytest.mark.parametrize("channel", ["web", "whatsapp", "pdv"])
    def test_na_sacola(self, channel, planned, sku, has, asks, most):
        _shop(channel, margin=2)
        _plan_wednesday(planned)
        key = _cart(channel, {sku: has}, WEDNESDAY)
        assert _menu(channel, key, WEDNESDAY)[sku] == most
        assert [_accepts(channel, key, sku, qty, WEDNESDAY) for qty in (asks, most, most + 1)] == [True, True, False]

    def test_na_conversa(self, planned, sku, has, asks, most):
        from shopman.shop.models import Conversation
        from shopman.shop.services import cart
        from shopman.storefront.concierge import tools

        _shop("whatsapp", margin=2)
        _plan_wednesday(planned)
        key = _cart("whatsapp", {sku: has}, WEDNESDAY)
        ctx = tools.ToolContext(
            conversation=Conversation.objects.create(phone="+5543999990000", channel_ref="whatsapp", session_key=key),
            channel_ref="whatsapp",
        )
        for qty, fits in ((asks, True), (most, True), (most + 1, False), (1, True)):
            # Sem a guarda de autoridade da conversa, que tem testes próprios.
            assert bool(tools.set_item.__wrapped__(ctx, sku, qty).get("ok")) is fits, qty
        [line] = cart.get_open_session(session_key=key, channel_ref="whatsapp").items
        assert line["qty"] == 1


@pytest.mark.parametrize(("sku", "holds", "fits"), [("BRIOCHE", 8, 10), ("PACOTE", 4, 5)])
def test_a_antecedencia_conta_a_reserva_da_propria_sacola(sku, holds, fits):
    """Item que pede 72h só passa para amanhã com fornada: a que a sacola já segura é dela, no pacote também."""
    from shopman.offerman.models import Product

    from shopman.shop.policies.preorder_date import _lead_time_refusal

    _shop("web", margin=0)
    Product.objects.update(metadata={"lead_time_hours": 72})
    key = _cart("web", {sku: holds}, WEDNESDAY)
    refused = [
        _lead_time_refusal(
            WEDNESDAY, today=TUESDAY, cart_lines=[{"sku": sku, "qty": qty}], channel_ref="web", session_key=key,
        ) is not None
        for qty in (holds, fits, fits + 1)
    ]
    assert refused == [False, False, True]
