"""Decisões de catálogo preservam os registros históricos do BI e dos pedidos."""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from shopman.offerman.models import Collection, CollectionItem, Product

pytestmark = pytest.mark.django_db


def _produto_na_prateleira(sku: str, ref: str) -> Product:
    produto = Product.objects.create(sku=sku, name=sku, unit="un", base_price_q=1000)
    colecao = Collection.objects.create(ref=ref, name=ref.title(), is_active=True)
    CollectionItem.objects.create(collection=colecao, product=produto)
    return produto


def test_apagar_remove_o_produto():
    _produto_na_prateleira("PU", "doces")

    call_command("apply_catalog_decisions", "--apply", stdout=None)

    assert not Product.objects.filter(sku="PU").exists()


def test_o_ensaio_preserva_o_produto():
    _produto_na_prateleira("PU", "doces")

    call_command("apply_catalog_decisions", stdout=None)

    assert Product.objects.filter(sku="PU").exists()


def test_a_cream_soda_sai_apagada_mesmo_tendo_saido_em_pedido():
    """Decisão de 24/09. Pré-go-live o pedido é sintético, e o item guarda o SKU como texto."""
    from shopman.orderman.models import Order, OrderItem

    _produto_na_prateleira("CV", "bebidas-geladas")
    pedido = Order.objects.create(ref="PDV-CV", channel_ref="pdv", status="completed", total_q=2100)
    OrderItem.objects.create(
        order=pedido, line_id="L1", sku="CV", name="Cream Soda do dia",
        qty=1, unit_price_q=2100, line_total_q=2100,
    )

    call_command("apply_catalog_decisions", "--apply", stdout=None)

    assert not Product.objects.filter(sku="CV").exists()
    assert OrderItem.objects.filter(sku="CV").exists()


#: O que o Yooga vendeu em 2026 e volta ao balcão (dono, 23/12/2026). A
#: "Maçã metade do preço" do Yooga é de-para da Maçã: segue o MA.
VOLTAM_AO_BALCAO = {
    "MA", "FOC", "FOCP", "BRBBP", "BGGP", "CHA-NAMASTE-KANFA-L70", "CHA-INTIMIDADE-KANFA-L50",
    "GELEIA-LIMAO-STDALFOUR-284", "AZEITE-DEFUMADO-PICANTE-MIRANTE-250",
    "CHURRASQUINHO-PIMENTA-MIRANTE-120", "CREME-PARMESAO-POMERODE-90",
}
#: O seed os cria só no balcão (#5818, #5819): os seis Wewi, da tabela da
#: Mercearia, e os que nascem sem ficha, que o alpha vende no balcão.
O_SEED_POE_NO_BALCAO = {
    "REFRI-GUARANA-WEWI-255", "REFRI-LARANJA-WEWI-255", "REFRI-LEMONSOUR-WEWI-255",
    "TONICA-GINGER-WEWI-255", "TONICA-ORIGINAL-WEWI-255", "TONICA-ROSE-WEWI-255",
    "BAT", "BICH", "BRCH", "BRNT", "BRRSN", "CAFL", "CHA-ACONCHEGO-KANFA-L50", "CHA-ACONCHEGO-KANFA-P50",
    "CHA-CHALOSOFIA-KANFA-P50", "CHA-INTIMIDADE-KANFA-P50", "CHA-INTUICAO-KANFA-L70", "CHA-INTUICAO-KANFA-P50",
    "CHA-MAMA-KANFA-P50", "CHA-NAMASTE-KANFA-P50", "CHA-VITAL-KANFA-P50", "CHLH", "CHOQ", "CN", "COC", "CPBG",
    "CPR", "CRP", "DELI", "FFGO", "FOA", "FOAP", "FOB", "FOBP", "HOD", "ITA", "JO", "KUBB", "MOCHA", "PIT",
    "SFTCH", "SPMC", "URS", "VIEN",
}
#: Ficam fora de todos os canais: o Mini Brie saiu de linha; os outros, como
#: estavam no alpha em 23/12 (os quatro últimos esperam o destino do dono).
FICAM_FORA = {
    "QUEIJO-BRIE-ILEDEFRANCE-25", "CRPQ", "MIB", "PORQ",
    "CHA-MAMA-KANFA-L70", "FFGOP", "HODP", "PIT4",
}


def _grade_do_pdv() -> set[str]:
    """A grade do balcão pelo MESMO leitor que a tela usa."""
    from shopman.backstage.projections.pos import _load_products

    return {p.sku for p in _load_products()}


def test_o_catalogo_do_yooga_volta_so_no_balcao(monkeypatch):
    """Seed inteiro (o reseed) e depois o comando (o banco vivo e o Dia 1).

    Pela regra de 05/11 (GES-10), oculto sai também do PDV: vender só no balcão
    é publicar e pausar os canais remotos. O Mini Brie saiu de linha. Os Wewi
    e os sem ficha nascem do seed assim, sem passar pelo comando.
    """
    from shopman.offerman.service import CatalogService

    monkeypatch.setenv("ADMIN_PASSWORD", "Seed-Balcao-2026!")
    call_command("seed", verbosity=0)
    so_o_seed = _grade_do_pdv()
    assert O_SEED_POE_NO_BALCAO <= so_o_seed, f"o seed não pôs no PDV: {sorted(O_SEED_POE_NO_BALCAO - so_o_seed)}"
    call_command("apply_catalog_decisions", "--apply", stdout=StringIO())

    grade = _grade_do_pdv()
    no_balcao = VOLTAM_AO_BALCAO | O_SEED_POE_NO_BALCAO
    assert no_balcao <= grade, f"fora do PDV: {sorted(no_balcao - grade)}"
    assert not FICAM_FORA & grade, f"no PDV sem decisão: {sorted(FICAM_FORA & grade)}"
    for produto in Product.objects.filter(sku__in=no_balcao):
        for canal in ("web", "ifood", "whatsapp"):
            assert not CatalogService.is_product_published(produto, canal), f"{produto.sku} aparece em {canal}"
            assert not CatalogService.is_product_sellable(produto, canal), f"{produto.sku} vende em {canal}"
    # Os seis Wewi são um cartão só, que abre o sabor, como no alpha.
    assert {p.metadata.get("choice_group") for p in Product.objects.filter(sku__endswith="-WEWI-255")} == {"Wewi"}

    # Rodar de novo não muda nada: o ensaio do Dia 1 tem de dizer "nada a fazer".
    saida = StringIO()
    call_command("apply_catalog_decisions", stdout=saida)
    assert "só no balcão" not in saida.getvalue()


def test_o_produto_sem_celula_no_pdv_ganha_a_dele():
    from shopman.offerman.models import Listing

    Listing.objects.create(ref="pdv", name="PDV")
    Product.objects.create(sku="MA", name="Maçã", unit="un", base_price_q=1300, is_published=False)

    call_command("apply_catalog_decisions", "--apply", stdout=StringIO())

    assert "MA" in _grade_do_pdv()
