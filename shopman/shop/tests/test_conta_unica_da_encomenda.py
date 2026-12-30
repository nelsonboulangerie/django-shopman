"""Dia sem plano: leitura, sacola e pedido dizem o mesmo número, até o limite aprovado.

Dono, 29/12/2026: "sem planejamento, quantidades grandes são possiveis" e "Aceito o limite
por item como na prévia" (DEV-2026-2039).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.craftsman.models import ProductionMode, Recipe
from shopman.offerman.models import AvailabilityPolicy, Listing, ListingItem, Product, ProductComponent
from shopman.orderman.exceptions import ValidationError
from shopman.orderman.models import Order, Session
from shopman.stockman.models import Hold

from shopman.shop.models import Channel
from shopman.shop.projections import catalog_context
from shopman.shop.services import availability, order_edit
from shopman.shop.services import cart as cart_service
from shopman.shop.services import stock as stock_service
from shopman.shop.services.pos_intent import PosIntentError
from shopman.shop.tests._payment import with_payment
from shopman.shop.tests.test_lote_produzido_fecha import _dia as _amanha
from shopman.shop.tests.test_lote_produzido_fecha import casa, joyce  # noqa: F401
from shopman.shop.tests.test_pos_encomenda_sem_plano import (  # noqa: F401
    _cache_limpo,
    _croissants,
    _dia,
    _encomenda,
    _fechar,
    _plano,
    grade,
)
from shopman.shop.tests.test_pos_scheduled_order import balcao  # noqa: F401
from shopman.shop.tests.test_preorder_closed_store_commit import _commit
from shopman.shop.tests.test_teto_proposto_dia_sem_plano import _prometer, _sugestao

pytestmark = pytest.mark.django_db


def _aprovar(sku: str, limite: int | None) -> None:
    """O que "Limites por dia" grava quando o gerente ou o dono decide."""
    recipe = Recipe.objects.get(output_sku=sku)
    recipe.meta = {**recipe.meta, "capacity_per_day": limite, "daily_limit_approved": True}
    recipe.save(update_fields=["meta"])


@pytest.fixture
def loja(grade, monkeypatch):  # noqa: F811
    """A Loja sobre a grade do PDV: Croissant com limite 85 e sugestão de 40 para o dia."""
    Channel.objects.create(ref="web", name="Loja", is_active=True, config={})
    listing = Listing.objects.create(ref="web", name="Loja", is_active=True)
    for sku in ("CR", "BF"):
        product = Product.objects.get(sku=sku)
        ListingItem.objects.create(listing=listing, product=product, price_q=product.base_price_q)
    _aprovar("CR", 85)
    _sugestao(monkeypatch, {"CR": 40, "BF": 40})
    return grade


def _leitura(sku: str, day) -> int | None:
    raw = catalog_context.availability_for_skus([sku], channel_ref="web", target_date=day)[sku]
    return catalog_context.orderable_ceiling(raw, can_add=True)


def _sacola(qty: int, *, sku: str = "CR", key: str | None = None, day=None):
    return cart_service.add_item(
        session_key=key, channel_ref="web", origin_channel="web", sku=sku, qty=qty, unit_price_q=900,
        name="Croissant", chosen_date=day or _dia(),
    )


def _enviar(qty: int, *, sku: str = "CR", key: str = "ENVIO") -> Order:
    Session.objects.create(
        session_key=key, channel_ref="web", state="open", rev=1,
        items=[{"line_id": "L1", "sku": sku, "name": sku, "qty": qty, "unit_price_q": 900}],
        data=with_payment("web", {"delivery_date": _dia().isoformat()}),
    )
    return Order.objects.get(ref=_commit(key, "web", f"KEY-{key}").order_ref)


def _recusa(acao):
    """``None`` quando aceitou; na recusa, quanto a sacola ofereceu ou o código dela."""
    try:
        acao()
    except cart_service.CartUnavailableError as exc:
        return exc.available_qty
    except (PosIntentError, ValidationError, order_edit.EditRefused) as exc:
        return exc.code
    return None


def _aceita(acao):
    recusa, saida = None, None
    try:
        saida = acao()
    except (cart_service.CartUnavailableError, PosIntentError, ValidationError) as exc:
        recusa = exc
    assert recusa is None, f"devia aceitar, e recusou: {recusa!r}"
    return saida


def test_no_dia_sem_plano_todos_dizem_o_limite_aprovado_menos_o_prometido(loja):
    _prometer("CR", 10, _dia())

    assert stock_service.proposed_ceiling_on(["CR"], _dia())["CR"]["ceiling_qty"] == 75
    assert _leitura("CR", _dia()) == 75
    assert availability.check("CR", Decimal("75"), channel_ref="web", target_date=_dia())["ok"]
    assert availability.check("CR", Decimal("76"), channel_ref="web", target_date=_dia())["available_qty"] == 75
    assert _recusa(lambda: _sacola(76)) == 75
    assert _recusa(lambda: _enviar(76, key="PASSA")) == "insufficient_supply"
    assert _recusa(lambda: _fechar(loja[0], _encomenda(loja[1], _croissants(76)))) == "preorder_over_proposed"
    _aceita(lambda: _enviar(75, key="CABE"))


def test_item_sem_aprovacao_segue_na_conta_de_antes(loja):
    """A Baguette tem 144 na ficha, que é provisório: vale a sugestão, 40."""
    assert _leitura("BF", _dia()) == 40


def test_limite_aprovado_nao_mexe_no_dia_planejado(loja):
    _plano("42", sku="CR")

    assert _leitura("CR", _dia()) == 42
    assert availability.check("CR", Decimal("43"), channel_ref="web", target_date=_dia())["ok"] is False


def test_aprovado_sem_limite_nao_recusa_nada(loja):
    _aprovar("CR", None)

    assert _leitura("CR", _dia()) is None
    session, _key = _aceita(lambda: _sacola(400))
    assert Decimal(str(session.items[0]["qty"])) == 400
    _aceita(lambda: _enviar(400))


def test_limite_zero_e_zero_e_nao_sem_limite(loja):
    _aprovar("CR", 0)

    assert _leitura("CR", _dia()) == 0
    assert _recusa(lambda: _enviar(1)) == "insufficient_supply"


def test_no_pdv_o_combo_conta_no_limite_do_item(loja):
    kit = Product.objects.create(sku="KIT", name="Caixa", base_price_q=8000, is_published=True, is_sellable=True)
    ProductComponent.objects.create(parent=kit, component=Product.objects.get(sku="CR"), qty=Decimal("10"))
    ListingItem.objects.create(listing=Listing.objects.get(ref="pdv"), product=kit, price_q=8000)
    caixas = {**_croissants(8)[0], "sku": "KIT", "name": "Caixa", "unit_price_q": 8000}

    passa = _encomenda(loja[1], [*_croissants(6), caixas])
    assert _recusa(lambda: _fechar(loja[0], passa)) == "preorder_over_proposed"
    _aceita(lambda: _fechar(loja[0], _encomenda(loja[1], [*_croissants(5), caixas])))


def test_o_lote_ja_produzido_aparece_na_loja_com_o_que_tem_livre(casa):  # noqa: F811
    """O livre do lote, nunca o limite do dia sem plano: a mais, ninguém vende (DEV-2026-2033)."""
    casa.produz(casa.planeja(42, _amanha()))
    assert _leitura("CR", _amanha()) == 42
    casa.pdv(casa.pedido(10, _amanha()))
    assert _leitura("CR", _amanha()) == 32


def test_hoje_e_a_leitura_sem_dia_escolhido_nao_mudam(loja):
    """Dia sem plano só abre para quem escolheu o dia: ninguém lê "disponível amanhã" sem lote."""
    for day in (timezone.localdate(), None):
        raw = catalog_context.availability_for_skus(["CR"], channel_ref="web", target_date=day)["CR"]
        assert not raw.get("without_plan")
        assert catalog_context.orderable_ceiling(raw, can_add=True) < 85


def test_antecedencia_e_canal_sem_encomenda_seguem_valendo(loja):
    Product.objects.filter(sku="CR").update(metadata={"lead_time_hours": 24 * 20})
    assert _leitura("CR", _dia()) == 0
    Product.objects.filter(sku="CR").update(metadata={})
    Channel.objects.filter(ref="web").update(config={"stock": {"preorder": False}})
    assert _leitura("CR", _dia()) == 0


# ── A sacola do dia sem plano ────────────────────────────────────────────────


def test_a_sacola_aceita_sem_prender_nada_e_soma_os_toques(loja):
    _session, key = _aceita(lambda: _sacola(60))

    assert _recusa(lambda: _sacola(30, key=key)) == 25
    session, _key = _aceita(lambda: _sacola(25, key=key))

    cardapio = catalog_context.orderable_for_skus(["CR"], channel_ref="web", session_key=key, target_date=_dia())["CR"]
    assert catalog_context.orderable_ceiling(cardapio, can_add=True) == 85, "o total que a linha pode ter"
    assert Decimal(str(session.items[0]["qty"])) == 85
    assert not Hold.objects.filter(metadata__reference=key).exists(), "sacola largada não segura o limite do dia"


def test_mudar_a_quantidade_confere_o_total(loja):
    session, key = _aceita(lambda: _sacola(60))
    line = session.items[0]["line_id"]

    def muda(qty):
        return cart_service.update_qty(session_key=key, channel_ref="web", line_id=line, qty=qty)

    _aceita(lambda: muda(85))
    assert _recusa(lambda: muda(86)) == 85


def test_a_sacola_do_dia_sem_plano_tambem_e_de_um_dia_so(loja):
    _session, key = _aceita(lambda: _sacola(20))

    with pytest.raises(cart_service.CartDateMismatchError) as exc:
        _sacola(1, sku="BF", key=key, day=_dia() + timedelta(days=1))

    assert exc.value.cart_date == _dia()


# ── "Na hora" ────────────────────────────────────────────────────────────────


@pytest.fixture
def croque(loja):
    Product.objects.create(
        sku="CQMO", name="Croque Monsieur", base_price_q=900, is_published=True, is_sellable=True,
        availability_policy=AvailabilityPolicy.DEMAND_OK,
    )
    for ref in ("web", "pdv"):
        ListingItem.objects.create(
            listing=Listing.objects.get(ref=ref), product=Product.objects.get(sku="CQMO"), price_q=900,
        )
    Recipe.objects.create(
        ref="ficha-cqmo", name="CQMO", output_sku="CQMO", batch_size=Decimal("1"), is_active=True,
        production_mode=ProductionMode.MADE_TO_ORDER, meta={"capacity_per_day": 3},
    )
    _prometer("CQMO", 1, _dia())  # o Stockman passa a conhecer o item
    from shopman.stockman import stock
    from shopman.stockman.models import Position

    stock.receive(quantity=Decimal("1"), sku="CQMO", position=Position.objects.get(ref="loja"), reason="t")
    return loja


def test_na_hora_sem_decisao_segue_livre(croque):
    """O 3 da ficha veio do cadastro inicial, e ninguém o aprovou."""
    assert _leitura("CQMO", _dia()) is None
    assert _enviar(20, sku="CQMO").ref


def test_na_hora_com_limite_aprovado_vale_em_todos(croque):
    _aprovar("CQMO", 7)

    assert _leitura("CQMO", _dia()) == 6
    assert _recusa(lambda: _sacola(7, sku="CQMO")) == 6
    assert _recusa(lambda: _enviar(7, sku="CQMO", key="PASSA")) == "insufficient_supply"
    no_pdv = _encomenda(croque[1], [{**_croissants(7)[0], "sku": "CQMO"}])
    assert _recusa(lambda: _fechar(croque[0], no_pdv)) == "preorder_over_proposed"
    session, key = _aceita(lambda: _sacola(6, sku="CQMO"))
    line = session.items[0]["line_id"]
    assert _recusa(lambda: cart_service.update_qty(session_key=key, channel_ref="web", line_id=line, qty=9)) == 6
    _aceita(lambda: _enviar(6, sku="CQMO", key="CABE"))


def test_na_hora_a_encomenda_editada_tambem_para_no_limite(croque):
    """O acréscimo passa pela mesma pergunta do pedido novo: com 1 prometido e limite 7, cabem 6."""
    _aprovar("CQMO", 7)
    order = _aceita(lambda: _enviar(4, sku="CQMO"))

    def muda(qty):
        return order_edit.edit(order, lines=[{"line_id": "L1", "sku": "CQMO", "qty": qty}], actor="pos:marina")

    assert _recusa(lambda: muda(7)) is not None
    _aceita(lambda: muda(6))
