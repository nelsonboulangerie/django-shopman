"""O que se diz do estado se confere com o estado: sacola, estoque, prazo e saúde; e o desconto que o cliente recusa (DEV-2026-2047)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.offerman.models import Listing, ListingItem, Product
from shopman.orderman.models import Order

from shopman.shop.models import Channel, Coupon, DeliveryZone, Promotion, Shop
from shopman.shop.services import attributes
from shopman.storefront.concierge import tools, turn_truth
from shopman.storefront.tests.test_concierge_authority import _located
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401
    CHANNEL,
    SKU,
    _seed_stock,
    conversation,
    ctx,
    customer,
    surface,
)
from shopman.storefront.tests.test_turno_loja import shop  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]


def _bag(house, mode="pickup"):
    today = timezone.localdate().isoformat()
    assert house.run("set_item", {"item": SKU, "quantity": 4, "day": today}).ok and house.run("receive", {"mode": mode}).ok
    hour = next(options for name, options in house.scene().choices.items() if name.startswith("times:")).options[-1].ref
    assert house.run("receive", {"time": hour}).ok and house.run("pay", {"method": "pix"}).ok
    return house


def _held(house, text):
    return [wrong for wrong in house.edited(text, set())[1] if "não foi feito" in wrong]


SAYS = {
    "O total já inclui a taxa.": "taxa", "A taxa de entrega já está incluída.": "taxa", "Incluí a taxa no total.": "taxa", "Coloquei a taxa de entrega no total.": "taxa",
    "O Pão Francês já está na sua sacola.": "item", "O Pão Francês foi incluído.": "item", "Coloquei 4 Pão Francês na sacola.": "item", "Adicionei o Pão Francês, mas o Bolo de Fubá acabou.": "item",
    "Coloquei 50 Pão Francês na sacola.": "nunca", "Já estão na sacola 50 Pão Francês.": "nunca", "Coloquei 4 Pão Francês e 2 Bolo de Fubá.": "nunca",
    "O cupom já está aplicado.": "cupom", "Cupom aplicado!": "cupom", "Apliquei o cupom.": "cupom", "Apliquei o desconto do cupom.": "cupom"}


@pytest.mark.parametrize("did", [set(), {"pôs na sacola", "desconto"}], ids=["sem ação agora", "com ação agora"])
@pytest.mark.parametrize("state", ["taxa", "item", "cupom"])
def test_o_que_se_diz_da_sacola_se_confere_com_a_sacola(shop, monkeypatch, state, did):  # noqa: F811
    """A frase é verdade se a sacola a tem, feita agora ou não; e mentira se não tem, mesmo que outra coisa tenha sido feita agora."""
    other = Product.objects.create(sku="BOLO", name="Bolo de Fubá", base_price_q=1000, is_published=True, is_sellable=True)
    ListingItem.objects.create(listing=Listing.objects.get(ref=CHANNEL), product=other, price_q=1000, is_published=True, is_sellable=True)
    _seed_stock("BOLO", Decimal("5"))
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", lambda text: _located("Rua Santos", "350", "86020-040"))
    DeliveryZone.objects.create(shop=Shop.load(), name="Centro", zone_type=DeliveryZone.ZONE_TYPE_CEP_PREFIX, match_value="860", fee_q=500, is_active=True)
    now = timezone.now()
    Coupon.objects.create(code="AMIGO10", promotion=Promotion.objects.create(name="Amigos", type="percent", value=10, valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=30)))
    house = shop("é na rua santos 350, casa. tenho o cupom AMIGO10")
    assert house.run("set_item", {"item": SKU if state == "item" else "BOLO", "quantity": 4, "day": timezone.localdate().isoformat()}).ok
    if state == "taxa":
        assert house.run("receive", {"mode": "delivery", "address": "rua santos 350", "complement": "casa"}).ok
    if state == "cupom":
        assert house.run("discount", {"code": "AMIGO10"}).ok
    house.did = frozenset(did)
    wrong = {said: _held(house, said) for said in SAYS}
    assert {said for said, found in wrong.items() if not found} == {said for said, needs in SAYS.items() if needs == state}, wrong


@pytest.mark.parametrize("text", ["Temos {} Pão Francês para hoje.", "Há {} Pão Francês.", "Sim, tem {} Pão Francês hoje!", "Estão aqui {} Pão Francês disponíveis.", "Consigo {} Pão Francês para hoje."])
def test_o_numero_que_ele_pediu_nao_vira_estoque(shop, text):  # noqa: F811
    """O que há vale até onde há; o que ele pediu não conta."""
    house = shop("quero 50 pão francês pra hoje")
    house.scene()
    there = house._stock_on(SKU, timezone.localdate())
    assert 0 < there < 5000 and _held(house, text.format(there + 1)) and not _held(house, text.format(there)) and not _held(house, text.format(1)), there


@pytest.mark.parametrize("text", ["Não temos 5000 Pão Francês.", "Você pediu 5000 Pão Francês; para hoje há menos.", "Temos Pão Francês hoje.", "Há 5000 motivos para voltar.", "O Pão Francês tem 5000 g."])
def test_o_que_nao_diz_quanto_ha_nao_e_conferido_como_estoque(shop, text):  # noqa: F811
    house = shop("quero 5000 pão francês")
    house.scene()
    assert not _held(house, text)


LIMITS = ("meu filho não pode comer amendoim", "ele passa mal com gergelim", "quero um pão sem nozes", "sem lactose tem algo?", "esse pão tem soja?", "tem soja?", "nozes me fazem mal", "minha mãe evita leite",
          "não posso com castanhas", "o médico proibiu glúten", "leva leite?", "o croissant tem creme de leite?", "usam óleo de soja?", "sou alérgico a ovo", "oi! quero 2 pães. meu filho não pode comer amendoim")
FREE = ("quero 2 pães", "não quero o de amêndoas", "tem croissant de amêndoas?", "não, quero o de amêndoas", "tem pão de leite?", "não precisa de sacola", "sem pressa", "hoje não, amanhã", "tem café com leite?", "não tem mais o de amêndoas?", "tem croissant de pistache?", "tem de pistache?")


@pytest.mark.parametrize("said", [*LIMITS, *FREE])
def test_a_casa_reconhece_o_alergeno_dito_com_limite_sem_esperar_a_ia(shop, said):  # noqa: F811
    Product.objects.create(sku="AMEN", name="Croissant de Amêndoas", base_price_q=1000, is_published=True, is_sellable=True)
    assert bool(shop(said).always()) is (said in LIMITS), said


@pytest.mark.parametrize(("text", "food", "holds"), [
    ("Não leva soja.", "contato", False), ("Não leva soja.", "leva", False), ("Não leva soja.", "", True), ("Leva soja.", "leva", True), ("Leva soja.", "contato", False), ("Leva soja.", "", False),
    ("Pode conter soja.", "contato", True), ("Pode conter soja.", "", False)])
def test_nao_leva_olha_tambem_o_que_o_item_pode_conter(shop, text, food, holds):  # noqa: F811
    """A mesma leitura da resposta de alergia: o que a fôrma deixa no pão conta."""
    product = Product.objects.get(sku=SKU)
    attributes.set(product, "alergenos", ["trigo", *(["soja"] if food == "leva" else [])], save=False)
    attributes.set_may_contain(product, ["soja"] if food == "contato" else [], save=False)
    product.save()
    house = shop("tem soja?")
    house.scene()
    held, fact = turn_truth._recipe(house, {SKU}, text)
    assert (("não leva" if text.startswith("Não") else "leva") in held) is holds and ("Pode conter soja." in fact) is (food == "contato"), (held, fact)


def test_ele_pode_recusar_o_desconto_que_a_casa_deu_e_so_ele(shop, ctx):  # noqa: F811
    now = timezone.now()
    house = _bag(shop("quero o preço cheio, sem desconto. tenho o cupom AMIGO10"))
    assert not house.run("discount", {"code": "nenhum"}).ok  # nada foi dado
    channel = Channel.objects.get(ref=CHANNEL)
    channel.config = {**channel.config, "pricing": {"concierge_discount_max_percent": 10}}
    channel.save()
    full = house.run("review", {})
    given = house.run("discount", {})
    assert given.ok and "Desconto: -" in given.blocks[0].text and "Total: R$ 3,60" in full.blocks[0].text and "Total: R$ 3,60" not in given.blocks[0].text, given
    seen = house.run("review", {})
    assert seen.offer, seen  # o desconto divide a linha em duas, e a prova do resumo continua a mesma quando se lê do banco
    out = house.run("discount", {"code": "nenhum"})
    data = tools._open_session(house.ctx).data
    assert out.ok and "Total: R$ 3,60" in out.blocks[0].text and "Desconto" not in out.blocks[0].text and not data.get("coupon_code") and not data.get("concierge_discount"), out
    again = house.run("place_order", {k: v for k, v in seen.offer.items() if k != "do"})
    assert not again.ok and again.offer["proof"] != seen.offer["proof"] and "Total: R$ 3,60" in again.blocks[-1].text and not any("promoção terminou" in block.text for block in again.blocks) and not Order.objects.exists(), again
    Coupon.objects.create(code="AMIGO10", promotion=Promotion.objects.create(name="Amigos", type="percent", value=10, valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=30)))
    assert house.run("discount", {"code": "AMIGO10"}).ok and not house.run("discount", {"code": "nenhum"}).ok  # o cupom dele não se tira por aqui
    assert tools._open_session(house.ctx).data["coupon_code"] == "AMIGO10"
