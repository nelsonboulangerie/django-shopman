"""A fronteira do tenant sobre a similaridade do Core: doce não substitui salgado.

O Offerman sabe o que se PARECE com o quê (palavra-chave, coleção, gramatura,
preço de tabela). Quem decide o que a casa pode oferecer no lugar é o
orquestrador — e a fronteira que ele aplica é declarada em
``suggestion.substitute.must_match``, não escrita em código.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product

from shopman.shop.models import Channel, RuleConfig
from shopman.shop.services import attributes, substitutes

pytestmark = pytest.mark.django_db

CHANNEL = "web"


@pytest.fixture(autouse=True)
def _fresh_caches():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def loja():
    Channel.objects.get_or_create(ref=CHANNEL, defaults={"name": "Web"})
    return Listing.objects.create(ref=CHANNEL, name="Web", is_active=True)


def _product(sku, name, *, listing, sabor=None, price_q=1000):
    product = Product.objects.create(
        sku=sku, name=name, base_price_q=price_q,
        is_published=True, is_sellable=True, availability_policy="demand_ok",
    )
    ListingItem.objects.create(
        listing=listing, product=product, price_q=price_q,
        is_published=True, is_sellable=True,
    )
    if sabor is not None:
        attributes.set(product, "sabor", sabor)
    return product


def _in(collection_ref, *products):
    collection, _ = Collection.objects.get_or_create(
        ref=collection_ref, defaults={"name": collection_ref},
    )
    for i, p in enumerate(products):
        CollectionItem.objects.create(
            collection=collection, product=p, sort_order=i, is_primary=True,
        )


def _find(sku):
    return [r["sku"] for r in substitutes.find(sku, qty=Decimal("1"), channel=CHANNEL)]


# --- a fronteira ------------------------------------------------------------


def test_a_sweet_is_not_replaced_by_a_savoury(loja):
    doce = _product("MAD", "Madeleine", listing=loja, sabor="doce")
    outro_doce = _product("FIN", "Financier", listing=loja, sabor="doce")
    salgado = _product("QQ", "Queijo quente", listing=loja, sabor="salgado")
    _in("doces", doce, outro_doce, salgado)

    found = _find("MAD")

    assert "FIN" in found
    assert "QQ" not in found, "salgado atravessou a fronteira do doce"


def test_a_drink_never_replaces_a_bread(loja):
    """Pão por pão, nunca suco (D-043, #3766): a natureza é fronteira da regra semeada (0144).

    O replay de 30/11 ofereceu um suco no lugar do Pain de Campagne esgotado. Mesmo na mesma
    coleção e na mesma faixa de preço, bebida não substitui comida.
    """
    campagne = _product("CAMP", "Pain de Campagne", listing=loja, sabor="neutro")
    tradition = _product("TRAD", "Baguete Tradition", listing=loja, sabor="neutro")
    suco = _product("SUCO", "Suco de laranja", listing=loja)
    for product, natureza in ((campagne, "comida"), (tradition, "comida"), (suco, "bebida")):
        attributes.set(product, "natureza", natureza)
    _in("paes", campagne, tradition, suco)

    found = _find("CAMP")

    assert "TRAD" in found
    assert "SUCO" not in found, "bebida atravessou a fronteira da comida"


def test_absence_of_data_is_not_divergence(loja):
    """Produto sem sabor cadastrado NÃO perde o direito de substituir.

    Cortá-lo recriaria, uma camada acima, o defeito que o refino do Core acabou
    de remover: exigir um dado curado para o produto ter substituto.
    """
    doce = _product("MAD", "Madeleine", listing=loja, sabor="doce")
    sem_sabor = _product("SEM", "Sem sabor cadastrado", listing=loja)
    _in("doces", doce, sem_sabor)

    assert "SEM" in _find("MAD")


def test_a_pricing_failure_does_not_leak_the_product_base_price(loja, monkeypatch):
    """Falha técnica de preço fecha a oferta em vez de inventar preço-base."""
    from shopman.offerman.service import CatalogService

    reference = _product("MAD", "Madeleine", listing=loja)
    substitute = _product("FIN", "Financier", listing=loja)
    _in("doces", reference, substitute)

    def fail(*_args, **_kwargs):
        raise RuntimeError("offerman indisponível")

    monkeypatch.setattr(CatalogService, "unit_prices", fail)

    assert substitutes.find("MAD", qty=Decimal("1"), channel=CHANNEL) == []


def test_a_reference_without_the_attribute_filters_nothing(loja):
    sem_sabor = _product("REF", "Referencia sem sabor", listing=loja)
    salgado = _product("QQ", "Queijo quente", listing=loja, sabor="salgado")
    _in("doces", sem_sabor, salgado)

    assert "QQ" in _find("REF")


# --- a regra manda ----------------------------------------------------------


def test_turning_the_rule_off_removes_the_boundary(loja):
    """A fronteira é configuração, não código."""
    RuleConfig.objects.filter(ref="suggestion.substitute").update(enabled=False)

    doce = _product("MAD", "Madeleine", listing=loja, sabor="doce")
    salgado = _product("QQ", "Queijo quente", listing=loja, sabor="salgado")
    _in("doces", doce, salgado)

    assert "QQ" in _find("MAD")


def test_the_rule_is_enabled_by_the_migration():
    """A 0030 cadastrou desligada; a 0031 liga, porque agora alguém a lê."""
    rule = RuleConfig.objects.get(ref="suggestion.substitute")
    assert rule.enabled is True


def test_an_empty_must_match_filters_nothing(loja):
    rule = RuleConfig.objects.get(ref="suggestion.substitute")
    rule.params = {**rule.params, "must_match": []}
    rule.save()

    doce = _product("MAD", "Madeleine", listing=loja, sabor="doce")
    salgado = _product("QQ", "Queijo quente", listing=loja, sabor="salgado")
    _in("doces", doce, salgado)

    assert "QQ" in _find("MAD")


def test_a_rule_naming_an_attribute_that_vanished_does_not_silence_substitutes(loja):
    """Atributo saiu do registro depois de a regra citá-lo.

    A regra perdeu o sentido; cortar por ela seria pior que não cortar — o
    cliente veria "sem substituto" por causa de uma configuração órfã.
    """
    from shopman.shop.models import AttributeDefinition

    AttributeDefinition.objects.filter(ref="sabor").update(is_active=False)
    attributes.invalidate_cache()

    doce = _product("MAD", "Madeleine", listing=loja)
    outro = _product("FIN", "Financier", listing=loja)
    _in("doces", doce, outro)

    assert "FIN" in _find("MAD")


# --- a armadilha que o alpha pegou -----------------------------------------


def test_a_migration_style_update_must_not_leave_the_rule_cache_stale(loja):
    """Mudar `RuleConfig` por `.update()` não dispara signal — e o cache mente.

    Foi assim que a 0031 ligou `suggestion.substitute` no alpha e a fronteira de
    sabor ficou **inerte por uma hora**, sem nada no log: o banco tinha a regra
    ligada e `get_rule_params` respondia o estado anterior.

    Este teste reproduz a armadilha e prova que `forget_rules_cache()` — o que
    toda migração que mexe em RuleConfig precisa chamar — a fecha.
    """
    from shopman.shop.rules.engine import forget_rules_cache, get_rule_params

    doce = _product("MAD", "Madeleine", listing=loja, sabor="doce")
    salgado = _product("QQ", "Queijo quente", listing=loja, sabor="salgado")
    _in("doces", doce, salgado)

    # Cache quente com a regra DESLIGADA, como um pod vivo teria.
    RuleConfig.objects.filter(ref="suggestion.substitute").update(enabled=False)
    forget_rules_cache()
    assert get_rule_params("suggestion.substitute") == {}
    assert "QQ" in _find("MAD")

    # Agora a "migração": muda o banco por update, sem signal e sem invalidar.
    RuleConfig.objects.filter(ref="suggestion.substitute").update(enabled=True)
    assert get_rule_params("suggestion.substitute") == {}, (
        "o cache deveria estar velho aqui — é exatamente a armadilha"
    )
    assert "QQ" in _find("MAD"), "fronteira inerte, como no alpha"

    # E o que a migração tem de fazer no fim.
    forget_rules_cache()
    assert get_rule_params("suggestion.substitute")["must_match"] == ["sabor", "natureza"]
    assert "QQ" not in _find("MAD")


def test_the_substitute_carries_the_menu_price_with_the_promotion(loja):
    """Beta 05/11 (LOJA-06): o sheet de limite oferecia pelo preço de lista, e o
    cardápio, na mesma hora, cobrava a Semana do Pão."""
    from datetime import timedelta

    from django.utils import timezone

    from shopman.shop.models import Promotion

    reference = _product("TRADI", "Baguette de Tradition", listing=loja, price_q=1600)
    fendu = _product("FENDU", "Fendu", listing=loja, price_q=600)
    _in("paes", reference, fendu)
    now = timezone.now()
    Promotion.objects.create(
        ref="semana-do-pao", name="Semana do Pão", type=Promotion.PERCENT, value=15,
        skus=["FENDU"], is_active=True,
        valid_from=now - timedelta(hours=1), valid_until=now + timedelta(hours=1),
    )

    found = {r["sku"]: r for r in substitutes.find("TRADI", qty=Decimal("1"), channel=CHANNEL)}

    assert found["FENDU"]["price_q"] == 510
    assert found["FENDU"]["price_display"] == "R$ 5,10"

