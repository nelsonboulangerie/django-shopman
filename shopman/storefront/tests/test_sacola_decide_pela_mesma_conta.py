"""Quem decide usa a conta de quem lê: a linha da sacola, a mudança de quantidade e a conversa (DEV-2026-1807).

O cenário e o relógio são os de ``test_leitura_igual_a_sacola``: terça, 17/11/2026, 10h.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from django.core.cache import cache

from shopman.storefront.tests.test_leitura_igual_a_sacola import (  # noqa: F401 (a fixture do relógio)
    CARTS,
    SATURDAY,
    SKUS,
    TUESDAY,
    WEDNESDAY,
    _accepts,
    _cart,
    _clock,
    _count,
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


@pytest.mark.parametrize("day", [TUESDAY, WEDNESDAY])
@pytest.mark.parametrize("channel", ["web", "whatsapp"])
def test_a_margem_desconta_uma_vez_quando_a_vitrine_baixa_depois_da_reserva(channel, day):
    """Reservou 5 de 9; a vitrine caiu para 6 com margem 2. No dia dela guarda as 5; em outro dia refaz, e cabem 4."""
    from shopman.stockman.models import Quant

    _shop(channel, margin=2)
    key = _cart(channel, {"QUEIJO": 5}, day)
    _count(Quant.objects.get(sku="QUEIJO"), 6)
    assert _wrong(channel, key) == []
    assert (_menu(channel, key, day)["QUEIJO"], _menu(channel, key, SATURDAY)["QUEIJO"]) == (5, 4)


@pytest.mark.parametrize("cart_name", CARTS)
def test_a_pagina_do_produto_diz_o_mesmo_que_o_cardapio(cart_name):
    from types import SimpleNamespace

    from shopman.storefront.presentation.product_detail import build_product_detail

    _shop("web", margin=0)
    lines, day = CARTS[cart_name]
    key = _cart("web", lines, day)
    today = _menu("web", key, TUESDAY)
    request = SimpleNamespace(session={"cart_session_key": key}, customer=None, user=None, GET={}, COOKIES={}, META={})
    for sku in SKUS:
        page = build_product_detail(sku=sku, channel_ref="web", request=request)
        assert (page.available_qty if page.can_add_to_cart else 0) == today[sku], sku


def test_o_cardapio_nao_consulta_o_banco_por_item_reservado(django_assert_max_num_queries):
    """Outro dia é o caminho mais longo da conta: três linhas reservadas custam o mesmo que uma."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    _shop("web", margin=0)
    one, three = (_cart("web", lines, WEDNESDAY) for lines in ({"QUEIJO": 1}, {"QUEIJO": 1, "BRIOCHE": 1, "PACOTE": 1}))
    _menu("web", one, SATURDAY)  # aquece os caches do processo
    with CaptureQueriesContext(connection) as queries:
        _menu("web", one, SATURDAY)
    with django_assert_max_num_queries(len(queries)):
        _menu("web", three, SATURDAY)


@pytest.mark.parametrize("change", ["nada", "saldo zerado", "lugar fora do canal", "lote sem grau", "lote vencido"])
def test_a_reserva_so_volta_se_o_stockman_ainda_conta_o_saldo(change):
    """A régua de quem vale no dia é ``quants_eligible_for``: a conta da sacola responde igual, reserva a reserva."""
    from shopman.stockman.models import Batch, Quant
    from shopman.stockman.services.scope import quants_eligible_for

    from shopman.shop.models import Channel
    from shopman.shop.policies.promise_expiry_margin import expiry_margin_for_target
    from shopman.shop.services import waitlist
    from shopman.shop.services.session_room import session_room

    _shop("web", margin=0)
    key = _cart("web", {"BRIOCHE": 4, "QUEIJO": 2}, TUESDAY)
    if change == "saldo zerado":
        _count(Quant.objects.get(sku="BRIOCHE", batch="HOJE"), 0)
    elif change == "lugar fora do canal":
        Channel.objects.filter(ref="web").update(config={"stock": {"excluded_positions": ["vitrine"]}})
    elif change == "lote sem grau":
        Batch.objects.filter(ref="HOJE").update(quality_grade_ref="")
    elif change == "lote vencido":
        Batch.objects.filter(ref="HOJE").update(expiry_date=date(2026, 11, 16))
    cache.clear()
    room = session_room(key, channel_ref="web")
    scope = waitlist.scope_kwargs("web")
    scope.pop("safety_margin")
    margin = scope.pop("expiry_margin_days")
    for on in (TUESDAY, WEDNESDAY, SATURDAY):
        for sku in ("BRIOCHE", "QUEIJO"):
            counted = set(quants_eligible_for(
                sku, target_date=on, expiry_margin_days=expiry_margin_for_target(margin, on), **scope,
            ).values_list("pk", flat=True))
            for hold in room._by_sku[sku]:
                assert room._counts(hold, hold.quant, on) is (hold.quant_id in counted), (sku, on)
    [brioche] = room._by_sku["BRIOCHE"]
    assert room._counts(brioche, brioche.quant, TUESDAY) is (change == "nada")


def test_quem_decide_um_item_so_tambem_sabe_das_outras_linhas():
    """Um pacote (2 brioches) vai junto para quarta: dos 10, o avulso pode ter 8. O pacote que não cabe não leva nada."""
    from shopman.offerman.models import Product, ProductComponent
    from shopman.stockman.models import Position, Quant

    from shopman.shop.policies.preorder_date import _lead_time_refusal

    def fits(qty):
        lines = [{"sku": "BRIOCHE", "qty": qty, "name": "BRIOCHE"}]
        return _lead_time_refusal(WEDNESDAY, today=TUESDAY, cart_lines=lines, channel_ref="web", session_key=key) is None

    _shop("web", margin=0)
    jam = Product.objects.create(sku="GELEIA", name="GELEIA", base_price_q=900, is_published=True, is_sellable=True)
    ProductComponent.objects.create(parent=Product.objects.get(sku="PACOTE"), component=jam, qty=1)
    quant = Quant.objects.create(sku="GELEIA", position=Position.objects.get(ref="vitrine"), _quantity=Decimal(5))
    Product.objects.update(metadata={"lead_time_hours": 72})
    key = _cart("web", {"PACOTE": 1, "BRIOCHE": 1}, TUESDAY)
    assert (fits(8), fits(9)) == (True, False)
    _count(quant, 0)
    assert (fits(10), fits(11)) == (True, False)


@pytest.mark.parametrize(("held_for", "says_today"), [(TUESDAY, True), (WEDNESDAY, False)])
@pytest.mark.parametrize("others", [{}, {"BRIOCHE": 1}])
def test_a_promessa_de_hoje_so_conta_o_que_a_sacola_reservou_para_hoje(held_for, says_today, others):
    """Os 9 queijos da vitrine são desta sacola. Reservados para amanhã, a ficha não diz que saem hoje (DEV-2026-1235)."""
    from shopman.stockman.models import Hold

    from shopman.shop.projections.ready_promise import read_promise_facts

    _shop("web", margin=0)
    key = _cart("web", {"QUEIJO": 9, **others}, TUESDAY)
    Hold.objects.filter(sku="QUEIJO").update(target_date=held_for)
    cache.clear()
    assert read_promise_facts(["QUEIJO"], channel_ref="web", session_key=key).today_orderable["QUEIJO"] is says_today


def test_o_proximo_dia_conta_a_reserva_da_propria_sacola():
    """Com 72h de antecedência, amanhã só serve se os 9 queijos que a sacola já segura contarem para ela."""
    from shopman.offerman.models import Product

    from shopman.shop.services import cart

    _shop("web", margin=0)
    Product.objects.update(metadata={"lead_time_hours": 72})
    key = _cart("web", {"QUEIJO": 9}, TUESDAY)
    session = cart.get_open_session(session_key=key, channel_ref="web")
    assert cart._next_day_that_serves(session, channel_ref="web", after=TUESDAY) == WEDNESDAY
