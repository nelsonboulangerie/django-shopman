"""Contrato de projection COMPARTILHADO BE↔FE — o artefato único.

O furo que isto fecha (auditoria de 26/08): o BE travava o que emite em
asserts escritos à mão, e o vitest do Nuxt consumia fixtures TAMBÉM escritas
à mão. Um rename de chave feito "completo" (BE + teste BE + fixture FE, tudo
junto, tudo verde) passava por todos os gates e quebrava só na tela.

O mecanismo: estes testes constroem um cenário canônico determinístico,
serializam a projection real e comparam byte a byte com o snapshot commitado
em ``contracts/projections/*.json``. O MESMO arquivo é importado pelo vitest
do storefront-nuxt (``tests/projectionContracts.test.ts``), que o atribui aos
tipos TS e o atravessa pelas funções de presentation — então mudar o contrato
exige regenerar UM artefato, cujo diff grita no PR, e o FE nunca testa contra
uma forma que o BE não produz mais.

Para regenerar após uma mudança DELIBERADA de contrato:

    SHOPMAN_UPDATE_CONTRACTS=1 pytest shopman/storefront/tests/test_shared_projection_contracts.py

e commite o diff de ``contracts/projections/`` junto com a mudança.

Valores voláteis (datas, horários) são normalizados relativo ao dia do run
(``<today>``/``<tomorrow>``/``<datetime>``) — o contrato trava ESTRUTURA e
valores estáveis, nunca o relógio (uma âncora só, como manda a memória do
dia semeado).
"""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from django.utils import timezone

from shopman.storefront.tests._pickup_slots import PICKUP_SLOTS

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

CONTRACTS_DIR = Path(__file__).resolve().parents[3] / "contracts" / "projections"

_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _scrub(value, *, today: str, tomorrow: str):
    """Normaliza valores presos ao relógio, preservando a estrutura."""
    if isinstance(value, dict):
        return {k: _scrub(v, today=today, tomorrow=tomorrow) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v, today=today, tomorrow=tomorrow) for v in value]
    if isinstance(value, str):
        if _DATETIME_RE.match(value):
            return "<datetime>"
        if _DATE_RE.match(value):
            if value == today:
                return "<today>"
            if value == tomorrow:
                return "<tomorrow>"
            return "<date>"
    return value


def _assert_matches_contract(payload, name: str) -> None:
    today = timezone.localdate()
    scrubbed = _scrub(
        payload, today=str(today), tomorrow=str(today + timedelta(days=1))
    )
    rendered = json.dumps(scrubbed, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    path = CONTRACTS_DIR / f"{name}.json"

    if os.environ.get("SHOPMAN_UPDATE_CONTRACTS") == "1":
        CONTRACTS_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
        pytest.fail(
            f"Contrato {name} regenerado em {path}. Revise o diff, commite junto "
            "com a mudança de contrato, e rode de novo SEM SHOPMAN_UPDATE_CONTRACTS."
        )

    assert path.exists(), (
        f"Contrato {path} não existe. Gere com SHOPMAN_UPDATE_CONTRACTS=1 e commite."
    )
    assert rendered == path.read_text(encoding="utf-8"), (
        f"A projection diverge do contrato compartilhado {name}.json. Se a mudança "
        "de contrato é deliberada, regenere com SHOPMAN_UPDATE_CONTRACTS=1, revise "
        "o diff (o FE consome ESTE arquivo) e commite os dois lados juntos."
    )


#: O relógio do contrato: terça, 17/11/2026, 10h em São Paulo, com a casa aberta.
#: A promessa de quando ("Disponível amanhã, quarta, a partir das 9h") traz o dia
#: da semana e depende da hora; sem relógio fixo o contrato mudaria todo dia.
CONTRACT_NOW = datetime(2026, 11, 17, 13, 0, tzinfo=UTC)


@pytest.fixture
def canonical_catalog(db):
    """O cardápio canônico: um produto por estado de disponibilidade."""
    with patch("django.utils.timezone.now", return_value=CONTRACT_NOW):
        yield _canonical_catalog()


def _canonical_catalog():
    from shopman.offerman.models import (
        Collection,
        CollectionItem,
        Listing,
        ListingItem,
        Product,
    )
    from shopman.stockman.models import Position, PositionKind, Quant

    from shopman.shop.models import Shop

    shop = Shop.load() or Shop.objects.create(
        name="Padaria Contrato", defaults={"pickup_slots": PICKUP_SLOTS}
    )
    # Expediente de segunda a sábado: a promessa precisa de horário para dizer o dia.
    shop.opening_hours = {
        day: {"open": "07:00", "close": "18:00"}
        for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
    }
    shop.save(update_fields=["opening_hours"])
    vitrine, _ = Position.objects.get_or_create(
        ref="vitrine",
        defaults={
            "name": "Vitrine",
            "kind": PositionKind.PHYSICAL,
            "is_saleable": True,
        },
    )
    # A coleção canônica carrega cor e ícone (Collection.metadata), como as do
    # seed: é o que veste o card de produto sem foto, e sem isso o contrato
    # provaria que as chaves existem sem provar que chegam preenchidas ao FE.
    collection = Collection.objects.create(
        ref="paes",
        name="Pães",
        is_active=True,
        metadata={"color": "#B49B7F", "icon": "wheat"},
    )
    listing = Listing.objects.create(ref="web", name="Loja", is_active=True)

    def add_product(sku: str, name: str, price_q: int, *, qty: Decimal | None):
        product = Product.objects.create(sku=sku, name=name, base_price_q=price_q)
        CollectionItem.objects.create(collection=collection, product=product, is_primary=True)
        ListingItem.objects.create(listing=listing, product=product, price_q=price_q)
        if qty is not None:
            Quant.objects.create(sku=sku, position=vitrine, _quantity=qty)
        return product

    add_product("PAO-CONTRATO", "Pão do Contrato", 900, qty=Decimal("12"))
    add_product("CROISSANT-CONTRATO", "Croissant do Contrato", 1200, qty=Decimal("2"))
    # "Últimas" é a % do SKU sobre o dia (#3376): restam 2 de 5, e 100% de 5 = 5 é o limiar do selo.
    Product.objects.filter(sku="CROISSANT-CONTRATO").update(metadata={"running_low_percent": 100})
    from shopman.stockman.models import Move
    from shopman.stockman.services.movements import StockMovements

    croissant = Quant.objects.get(sku="CROISSANT-CONTRATO")
    StockMovements.receive_into(Decimal("3"), croissant, reason="contrato")
    StockMovements.issue(Decimal("3"), croissant, reason="contrato", kind=Move.Kind.SELL)
    # Esgotado é SKU que o ledger conhece com saldo zero. Sem nenhum Quant o
    # SKU é "sem ledger", e a promessa do Stockman não lhe dá teto (#2277).
    add_product("BOLO-CONTRATO", "Bolo do Contrato", 2400, qty=Decimal("0"))

    # Planejado para amanhã: o estado "encomendável" (planned) do cardápio.
    sonho = add_product("SONHO-CONTRATO", "Sonho do Contrato", 800, qty=None)
    Quant.objects.create(
        sku=sonho.sku,
        position=None,
        target_date=timezone.localdate() + timedelta(days=1),
        _quantity=Decimal("30"),
    )
    return collection


def test_storefront_catalog_matches_shared_contract(canonical_catalog):
    from shopman.storefront.api.projections import projection_data
    from shopman.storefront.presentation.catalog import build_catalog

    payload = projection_data(build_catalog(channel_ref="web"))
    _assert_matches_contract(payload, "storefront_catalog")


def test_storefront_catalog_on_a_chosen_day_matches_shared_contract(canonical_catalog):
    """OC-33 B1: o cardápio do dia escolhido (amanhã, quarta). O Sonho fica pronto às 11h.

    A tela da variante B lê ESTE arquivo: o dia escolhido com rótulo e abertura, o
    item disponível desde a abertura sem frase, o que fica depois com "A partir das
    12h" (o primeiro turno depois das 11h) e o esgotado como "Não disponível agora".
    """
    from datetime import timedelta

    from django.core.cache import cache
    from shopman.offerman.models import Product

    from shopman.storefront.api.projections import projection_data
    from shopman.storefront.presentation.catalog import build_catalog

    Product.objects.filter(sku="SONHO-CONTRATO").update(metadata={"ready_from": "11:00"})
    cache.clear()
    tomorrow = timezone.localdate() + timedelta(days=1)
    payload = projection_data(build_catalog(channel_ref="web", target_date=tomorrow))
    _assert_matches_contract(payload, "storefront_catalog_day")


def test_storefront_product_detail_matches_shared_contract(canonical_catalog):
    from shopman.shop.models import Shop
    from shopman.storefront.api.projections import projection_data
    from shopman.storefront.presentation.product_detail import build_product_detail

    # A página do produto nomeia a loja onde se retira (#2652): o contrato traz
    # o objeto, com o endereço montado pela ``Shop``.
    Shop.objects.filter(pk=Shop.load().pk).update(
        route="Rua do Contrato",
        street_number="100",
        neighborhood="Centro",
        city="Londrina",
        state_code="PR",
        postal_code="86000-000",
    )
    from django.core.cache import cache

    cache.clear()
    payload = projection_data(
        build_product_detail(sku="CROISSANT-CONTRATO", channel_ref="web")
    )
    _assert_matches_contract(payload, "storefront_product_detail")


def test_storefront_site_matches_shared_contract(canonical_catalog):
    """A projeção pública do site: busca, cartão de link, negócio e FAQ."""
    from django.core.cache import cache

    from shopman.shop.models import FAQEntry, Shop
    from shopman.storefront.api.projections import projection_data
    from shopman.storefront.constants import STOREFRONT_CHANNEL_REF
    from shopman.storefront.presentation import build_site

    shop = Shop.load()
    Shop.objects.filter(pk=shop.pk).update(
        brand_name="Padaria Contrato",
        tagline="Padaria Artesanal",
        description="Pães de fermentação natural.",
        route="Rua do Contrato",
        street_number="100",
        neighborhood="Centro",
        city="Londrina",
        state_code="PR",
        postal_code="86000-000",
        latitude=Decimal("-23.3348384"),
        longitude=Decimal("-51.1673157"),
        phone="554300000000",
        email="contato@padaria.test",
        social_links=["https://wa.me/554300000000", "https://www.instagram.com/padariacontrato"],
        opening_hours={
            "monday": {"open": "09:00", "close": "18:00"},
            "saturday": {"open": "08:00", "close": "13:00"},
        },
        seo_menu_description="Cardápio do contrato.",
        price_range="$$",
        founding_year=1997,
        facebook_domain_verification="contrato-facebook",
    )
    FAQEntry.objects.create(question="Pergunta do contrato?", answer="Resposta do contrato.", is_published=True)
    cache.clear()
    shop = Shop.objects.get(pk=shop.pk)

    payload = projection_data(build_site(shop=shop, channel_ref=STOREFRONT_CHANNEL_REF))

    _assert_matches_contract(payload, "storefront_site")


def test_storefront_ordering_matches_shared_contract(canonical_catalog):
    """"Dá para pedir?" (OC-04): a home e a sacola vazia dizem o mesmo, na mesma forma.

    O cardápio canônico, terça às 10h com a casa aberta, tem pronto hoje: ``now``.
    O vitest atravessa este arquivo pela frase do topo (``presentation/home.ts``).
    """
    from django.core.cache import cache
    from django.test import Client

    cache.clear()
    client = Client()
    home = client.get("/api/v1/storefront/home/").json()["home"]
    cart = client.get("/api/v1/storefront/cart/").json()["cart"]

    _assert_matches_contract(
        {"home": home["ordering"], "empty_cart": cart["ordering"]}, "storefront_ordering"
    )
