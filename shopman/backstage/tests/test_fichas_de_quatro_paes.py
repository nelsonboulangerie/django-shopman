"""Os quatro pães ganham a ficha do seed no banco vivo, e nenhuma venda se perde."""

from __future__ import annotations

import ast
import pathlib
from decimal import Decimal
from importlib import import_module

import pytest
from django.apps import apps
from django.conf import settings
from django.db.migrations.loader import MigrationLoader
from django.utils import timezone
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.offerman.models import AvailabilityPolicy, Listing, ListingItem, Product
from shopman.orderman.exceptions import ValidationError
from shopman.orderman.models import Order
from shopman.stockman import stock
from shopman.stockman.models import Hold, Move, Position, PositionKind, Quant

from shopman.backstage.projections.pos import build_pos_schedule
from shopman.shop.models import Channel
from shopman.shop.services import availability
from shopman.shop.services import stock as stock_service
from shopman.shop.services.pos_intent import PosIntentError
from shopman.shop.tests import test_preorder_closed_store_commit as preorder
from shopman.shop.tests.test_pos_encomenda_sem_plano import (  # noqa: F401
    _cache_limpo,
    _dia,
    _encomenda,
    _fechar,
    _payload,
)
from shopman.shop.tests.test_pos_scheduled_order import balcao  # noqa: F401

FOUR = ("BRBB", "FENDU", "HOL", "TABAT")
DOUGHS = ("MASSA-BRIOCHE", "MASSA-BUTTER", "MASSA-TRADICAO")

pytestmark = pytest.mark.django_db


def migration():
    found = [
        name for app, name in MigrationLoader(None).disk_migrations
        if app == "backstage" and name.endswith("fichas_de_quatro_paes_no_banco_vivo")
    ]
    assert found, "o banco vivo não recebe a ficha dos quatro pães"
    return import_module(f"shopman.backstage.migrations.{found[0]}")


@pytest.fixture
def alpha(balcao):  # noqa: F811
    """O banco vivo antes: as massas têm ficha, os quatro pães não. Dez de cada na vitrine."""
    listing = Listing.objects.create(ref="pdv", name="PDV", is_active=True)
    window = Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)
    for sku in DOUGHS:
        Recipe.objects.create(ref=sku.lower(), name=sku, output_sku=sku, batch_size=1000, meta={"output_unit": "g"})
    for sku in FOUR:
        product = Product.objects.create(
            sku=sku, name=f"Pão {sku}", unit="un", base_price_q=700, is_published=True, is_sellable=True,
            shelf_life_days=1, availability_policy=AvailabilityPolicy.PLANNED_OK,
        )
        ListingItem.objects.create(listing=listing, product=product, price_q=700)
        stock.receive(quantity=Decimal("10"), sku=sku, position=window, target_date=None, reason="vitrine de hoje")
    return balcao


def seed_recipes() -> dict[str, tuple]:
    tree = ast.parse((pathlib.Path(settings.BASE_DIR) / "config/management/commands/seed.py").read_text("utf-8"))
    rows = next(
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "recipes_data"
    )
    found = {}
    for row in rows.elts:
        fields = {key.value: value for key, value in zip(row.keys, row.values, strict=True)}
        sku = fields["output_sku"].value
        if sku in FOUR:
            [line] = fields["items"].elts
            found[sku] = (fields["ref"].value, fields["name"].value, line.elts[0].value, int(line.elts[1].args[0].value))
    return found


def line(sku: str, qty: int) -> list[dict]:
    return [{"sku": sku, "name": f"Pão {sku}", "qty": qty, "unit_price_q": 700}]


def test_cria_a_ficha_do_seed_e_so_ela(alpha):
    before = list(Recipe.objects.order_by("pk").values())
    products = list(Product.objects.order_by("pk").values())

    migration().forwards(apps, None)
    migration().forwards(apps, None)

    created = Recipe.objects.exclude(output_sku__in=DOUGHS)
    lines = {item.recipe.output_sku: item for item in RecipeItem.objects.select_related("recipe")}
    assert {
        r.output_sku: (r.ref, r.name, lines[r.output_sku].input_sku, int(lines[r.output_sku].quantity)) for r in created
    } == seed_recipes()
    for recipe in created:
        recipe.full_clean()
        lines[recipe.output_sku].full_clean()
        assert (recipe.production_mode, recipe.is_active) == ("batch", True)
    assert list(Recipe.objects.filter(output_sku__in=DOUGHS).order_by("pk").values()) == before
    assert list(Product.objects.order_by("pk").values()) == products


@pytest.mark.parametrize("active", [True, False])
def test_nunca_sobrescreve_ficha_que_existe(alpha, active):
    Recipe.objects.create(ref="fendu-da-casa", name="Rascunho", output_sku="FENDU", batch_size=1, is_active=active)
    before = list(Recipe.objects.filter(output_sku="FENDU").values())

    migration().forwards(apps, None)

    assert list(Recipe.objects.filter(output_sku="FENDU").values()) == before


@pytest.mark.parametrize("sku", FOUR)
@pytest.mark.parametrize("qty", [3, 12])
def test_a_venda_do_dia_no_pdv_segue_igual_sem_lote_planejado(alpha, sku, qty):
    """Três com dez na vitrine, e doze, mais do que há: antes e depois da ficha, o mesmo resultado."""
    operator, shift = alpha

    def sell(key: str) -> tuple:
        moves, balance = Move.objects.count(), sum(q.quantity for q in Quant.objects.filter(sku=sku))
        try:
            result = _fechar(operator, _payload(shift, client_request_id=key, items=line(sku, qty)))
        except PosIntentError as refusal:
            return ("recusa", refusal.code)
        order = Order.objects.get(ref=result.order_ref)
        left = sum(q.quantity for q in Quant.objects.filter(sku=sku))
        outcome = (order.status, order.total_q, len(order.data.get("hold_ids") or []), balance - left,
                   Move.objects.count() - moves, build_pos_schedule(skus=[sku])["unplanned_skus"])
        Hold.objects.all().delete()
        stock.receive(
            quantity=Decimal(balance - left), sku=sku, position=Position.objects.get(ref="vitrine"),
            target_date=None, reason="volta ao começo",
        ) if balance != left else None
        return outcome

    without = sell("antes")
    migration().forwards(apps, None)

    assert sell("depois") == without
    assert stock_service.proposed_ceiling_on([sku], timezone.localdate()) == {}, "o teto não vale para hoje"


@pytest.mark.parametrize("sku", FOUR)
def test_a_encomenda_no_pdv_ganha_o_teto_dos_outros_paes(alpha, sku):
    """Sem ficha a grade mostra "sem saldo", mas o fechamento aceita qualquer quantidade."""
    operator, shift = alpha
    schedule = build_pos_schedule(delivery_date=_dia().isoformat(), skus=[sku])
    assert (sku in schedule["sold_out_skus"], schedule["unplanned_skus"]) == (True, [])
    assert _fechar(operator, _encomenda(shift, line(sku, 37), client_request_id="sem-ficha")).order_ref
    Hold.objects.all().delete()

    migration().forwards(apps, None)

    schedule = build_pos_schedule(delivery_date=_dia().isoformat(), skus=[sku])
    assert (sku in schedule["sold_out_skus"], sku in schedule["unplanned_skus"]) == (False, True), "vira pedido à Produção"
    assert stock_service.proposed_ceiling_on([sku], _dia())[sku]["ceiling_qty"] == Decimal("36")

    with pytest.raises(PosIntentError) as refusal:
        _fechar(operator, _encomenda(shift, line(sku, 37), client_request_id="acima"))
    assert refusal.value.code == "preorder_over_proposed"
    result = _fechar(operator, _encomenda(shift, line(sku, 36), client_request_id="no-teto"))
    assert Order.objects.filter(ref=result.order_ref).exists()


@pytest.mark.parametrize("channel_ref", ["web", "whatsapp"])
def test_a_encomenda_na_loja_segue_igual_ate_o_teto(alpha, channel_ref, monkeypatch):
    """Hoje a vitrine responde o mesmo antes e depois. No dia sem plano, com a ficha, ela passa a
    dizer o teto que o envio aceita (dono, 29/12/2026: "sem planejamento, quantidades grandes são
    possiveis", DEV-2026-2039); sem ficha não havia lote a pedir, e ela dizia que não tem."""
    monkeypatch.setattr(preorder, "SKU", "FENDU")
    Channel.objects.create(ref=channel_ref, name=channel_ref, is_active=True, config={})

    def shelf(day, qty="5") -> dict:
        return availability.check("FENDU", Decimal(qty), channel_ref=channel_ref, target_date=day)

    def order(key: str, qty: int) -> str:
        preorder._open_session(channel_ref, key, _dia(), qty=qty)
        try:
            preorder._commit(key, channel_ref, f"K-{key}")
        except ValidationError as refusal:
            return refusal.code
        Hold.objects.all().delete()
        return "aceita"

    today = shelf(timezone.localdate())
    assert not shelf(_dia())["ok"]
    assert order("ANTES", 37) == "aceita"
    migration().forwards(apps, None)

    assert shelf(timezone.localdate()) == today
    assert (shelf(_dia(), "36")["ok"], shelf(_dia(), "37")["ok"]) == (True, False)
    assert (order("ACIMA", 37), order("NO-TETO", 36)) == ("insufficient_supply", "aceita")


def test_o_melon_iced_sando_descreve_o_melonpan_e_texto_curado_fica(alpha):
    texts = migration().MELSA
    melsa = Product.objects.create(sku="MELSA", name="Melon Iced Sando", base_price_q=2200, **{f: v[0] for f, v in texts.items()})

    migration().forwards(apps, None)

    melsa.refresh_from_db()
    assert (melsa.short_description, melsa.ingredients_text) == (
        "Melonpan com uma bola de sorvete de creme",
        "Melonpan da casa e sorvete de creme. CONTÉM: glúten, leite e ovos.",
    )
    Product.objects.filter(pk=melsa.pk).update(short_description="Texto da casa")
    migration().forwards(apps, None)
    melsa.refresh_from_db()
    assert melsa.short_description == "Texto da casa"
