"""A recusa do kit diz quantos KITS dá para levar, não quantos pães sobraram (DEV-2026-1658).

Kit de 2 pães com 4 em estoque: pedir 3 respondia "4 unidades disponíveis", e o botão
"Usar 4" era recusado de novo. E o kit com componente fora da vitrine (a embalagem) entrava
na sacola, mas não aumentava.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.utils import timezone
from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
from shopman.stockman import stock
from shopman.stockman.models import Hold, Position, Quant

from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db

KIT = "KIT"


@pytest.fixture(autouse=True)
def _limite_de_tentativas_zerado():
    """As muitas idas à sacola daqui não gastam o limite dos testes vizinhos."""
    cache.clear()
    yield
    cache.clear()


def _casa(composicao: dict[str, tuple[str, str]], *, na_vitrine: bool = True, unidade: str = "un") -> None:
    """``{componente: (quanto vai no kit, quanto há em estoque)}``."""
    Shop.objects.create(name="Loja", brand_name="Loja")
    Channel.objects.create(ref="web", name="web", is_active=True, config={"stock": {"safety_margin": 0}})
    listing = Listing.objects.create(ref="web", name="web", is_active=True)
    vitrine = Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)
    kit, *partes = (
        Product.objects.create(sku=sku, name=sku, unit=unidade, base_price_q=2000, is_published=True, is_sellable=True)
        for sku in (KIT, *composicao)
    )
    ListingItem.objects.create(listing=listing, product=kit, price_q=2000)
    for parte, (leva, tem) in zip(partes, composicao.values(), strict=True):
        if na_vitrine:
            ListingItem.objects.create(listing=listing, product=parte, price_q=2000)
        ProductComponent.objects.create(parent=kit, component=parte, qty=Decimal(leva))
        if Decimal(tem):  # sem entrada nenhuma, o item não tem estoque contado
            stock.receive(quantity=Decimal(tem), sku=parte.sku, position=vitrine, reason="teste")


def _poe(client, qty: int, sku: str = KIT, **corpo):
    return client.put(f"/api/v1/cart/skus/{sku}/", data={"qty": qty, **corpo}, content_type="application/json")


@pytest.mark.parametrize(("composicao", "kits"), [
    ({"PAO": ("2", "4")}, 2),
    ({"PAO": ("4", "6")}, 1),
    ({"PAO": ("2", "1")}, 0),
    ({"PAO": ("0.5", "0.8")}, 1),
    # Dois componentes: limita o primeiro, limita o segundo, empatam.
    ({"PAO": ("2", "4"), "GELEIA": ("1", "9")}, 2),
    ({"PAO": ("2", "9"), "GELEIA": ("1", "3")}, 3),
    ({"PAO": ("2", "5"), "GELEIA": ("3", "7")}, 2),
])
def test_cada_pedido_de_kit_diz_quantos_kits_cabem(client, composicao, kits):
    from shopman.shop.services import availability

    _casa(composicao)
    for tinha in range(kits + 1):
        for pede in range(1, kits + 3):
            caso = (composicao, tinha, pede)
            Hold.objects.all().delete()
            client.delete("/api/v1/cart/")
            client.cookies.clear()

            assert not tinha or _poe(client, tinha).status_code == 200, caso
            resposta = _poe(client, pede)
            assert (resposta.status_code == 200) is (pede <= kits), (caso, resposta.json())
            if pede > kits:
                body = resposta.json()
                diz = {0: "Não está disponível agora."}.get(kits, f"Estoque disponível agora: {kits} unidade")
                assert body["detail"].startswith(diz), (caso, body["detail"])
                usar = [a["payload_schema"]["properties"]["qty"]["const"] for a in body["actions"] if a["ref"] == "set_available_qty"]
                assert usar == ([kits] if kits > tinha else []), (caso, usar)
    Hold.objects.all().delete()
    for pede in range(1, kits + 3):
        got = availability.decide(KIT, Decimal(pede), channel_ref="web")
        assert (got["approved"], got["available_qty"], got["orderable_ceiling"]) == (pede <= kits, kits, kits), (composicao, pede)


PAUSAS = {
    "pausado na casa": lambda: Product.objects.filter(sku="PAO").update(is_sellable=False),
    "pausado no canal": lambda: ListingItem.objects.filter(product__sku="PAO").update(is_sellable=False),
    "kit pausado na casa": lambda: Product.objects.filter(sku=KIT).update(is_sellable=False),
    "kit pausado no canal": lambda: ListingItem.objects.filter(product__sku=KIT).update(is_sellable=False),
}


def _fornada_amanha():
    vitrine, amanha = Position.objects.get(ref="vitrine"), timezone.localdate() + timedelta(days=1)
    return Quant.objects.create(sku="PAO", position=vitrine, target_date=amanha, _quantity=Decimal("4")).target_date


@pytest.mark.parametrize("tinha", [0, 1])
@pytest.mark.parametrize(("situacao", "na_vitrine"), [
    ("falta", True), ("falta", False), ("falta, com fornada amanhã", True), ("falta, com fornada amanhã", False),
    ("pausado na casa", True), ("pausado na casa", False), ("pausado no canal", True),
    ("kit pausado na casa", True), ("kit pausado na casa", False),
    ("kit pausado no canal", True),
])
def test_cada_recusa_do_kit_diz_numero_motivo_e_aviso(client, situacao, na_vitrine, tinha):
    """O primeiro kit e o aumento respondem igual, com o componente dentro ou fora da vitrine."""
    _casa({"PAO": ("2", "4")}, na_vitrine=na_vitrine)
    assert not tinha or _poe(client, tinha).status_code == 200
    if "fornada" in situacao:
        _fornada_amanha()
    PAUSAS.get(situacao, lambda: None)()
    body = _poe(client, 3).json()
    avisa = "notify_when_available" in [a["ref"] for a in body["actions"]]
    # Pausado, a sacola fica com o que já segura; a falta soma o que ainda está livre.
    esperado = (tinha, "paused", True, False) if situacao in PAUSAS else (2, "insufficient_supply", False, True)
    assert (body["available_qty"], body["error_code"], body["is_paused"], avisa) == esperado


FORA_DE_VENDA = {
    "pausado na casa": lambda sku: Product.objects.filter(sku=sku).update(is_sellable=False),
    "fora do ar na casa": lambda sku: Product.objects.filter(sku=sku).update(is_published=False),
    "pausado no canal": lambda sku: ListingItem.objects.filter(product__sku=sku).update(is_sellable=False),
}


@pytest.mark.parametrize("tem", ["9", "0"], ids=["com estoque contado", "sem estoque contado"])
@pytest.mark.parametrize("saiu", FORA_DE_VENDA)
@pytest.mark.parametrize(("na_sacola", "quem_saiu"), [(KIT, KIT), ("PAO", "PAO"), (KIT, "PAO")])
def test_o_que_saiu_de_venda_diminui_e_sai_da_sacola_mas_nao_entra_nem_cresce(client, na_sacola, quem_saiu, saiu, tem):
    """Pela porta da loja, igual para o pacote, o item avulso e o pacote com um item dentro que saiu."""
    _casa({"PAO": ("1", tem)})
    client.raise_request_exception = False  # quebrar também é resposta errada, e aparece como 500
    assert _poe(client, 3, na_sacola).status_code == 200
    FORA_DE_VENDA[saiu](quem_saiu)

    # Tinha 3: aumenta (não), diminui (sim), volta aos 3 (não), tira (sim), põe de novo (não).
    respostas = [_poe(client, qty, na_sacola) for qty in (4, 2, 3, 0, 1)]

    assert [r.status_code for r in respostas] == [409, 200, 409, 200, 409]
    assert {r.json()["error_code"] for r in respostas if r.status_code == 409} == {"paused"}
    assert not Hold.objects.filter(status="pending").exists()


SABOR = [{"ref": "sabor", "label": "Sabor", "min": 1, "max": 1, "options": [{"ref": "cafe", "label": "Café", "price_q": 0}]}]


@pytest.mark.parametrize(("saiu", "listado"), [
    *((saiu, True) for saiu in FORA_DE_VENDA), ("pausado na casa", False), ("fora do ar na casa", False),
])
@pytest.mark.parametrize(("sku", "quem_saiu"), [(KIT, KIT), ("PAO", "PAO"), (KIT, "PAO")])
def test_saber_se_esta_a_venda_vem_antes_de_qualquer_outra_pergunta(client, sku, quem_saiu, saiu, listado):
    """Os cenários do revisor: a escolha obrigatória, a vitrine e o dia só se perguntam do que está à venda."""
    from shopman.shop.services import availability

    _casa({"PAO": ("1", "9"), "BOLO": ("1", "9")})
    assert {_poe(client, 1, "BOLO").status_code, _poe(client, 1, sku).status_code} == {200}
    FORA_DE_VENDA[saiu](quem_saiu)
    Product.objects.filter(sku=sku).update(metadata={"option_groups": SABOR})
    if not listado:
        ListingItem.objects.filter(product__sku=quem_saiu).delete()
    amanha = (timezone.localdate() + timedelta(days=1)).isoformat()

    recusas = [_poe(client, 2, sku), _poe(client, 2, sku, date=amanha)]
    assert _poe(client, 0, sku).status_code == 200
    recusas += [_poe(client, 1, sku), _poe(client, 1, sku, date=amanha)]
    linha = {"sku": sku, "qty": 1, "options": []}
    recusas.append(client.post("/api/v1/cart/lines/", data=linha, content_type="application/json"))

    assert [(r.status_code, r.json().get("error_code")) for r in recusas] == [(409, "paused")] * 5
    assert availability.check(sku, Decimal("1"), channel_ref="web")["error_code"] == "paused"


@pytest.mark.parametrize("na_vitrine", [True, False])
@pytest.mark.parametrize("tinha", [0, 1])
def test_a_encomenda_do_kit_acima_da_fornada_diz_que_e_planejada(na_vitrine, tinha):
    from shopman.shop.services import availability

    _casa({"PAO": ("2", "0.001")}, na_vitrine=na_vitrine)
    amanha = _fornada_amanha()
    for qty in (tinha, 3):
        got = availability.reconcile(KIT, Decimal(qty), session_key="s", channel_ref="web", target_date=amanha)
    assert (got["available_qty"], got["error_code"], got.get("is_planned")) == (2 - tinha, "insufficient_supply", True)


def test_o_kit_com_componente_fora_da_vitrine_aumenta_na_sacola(client):
    """Também com o estoque do componente repartido em dois lugares."""
    _casa({"EMBALAGEM": ("2", "3")}, na_vitrine=False)
    balcao = Position.objects.create(ref="balcao", name="Balcão", is_saleable=True)
    stock.receive(quantity=Decimal("3"), sku="EMBALAGEM", position=balcao, reason="teste")
    assert [_poe(client, qty).status_code for qty in (1, 2, 3, 4)] == [200, 200, 200, 409]
    assert sum(Hold.objects.filter(status="pending").values_list("quantity", flat=True)) == 6


def test_o_kit_vendido_por_peso_conta_a_fracao():
    from shopman.shop.services import availability

    _casa({"MASSA": ("0.5", "1")}, unidade="kg")
    assert availability.reconcile(KIT, Decimal("0.5"), session_key="s", channel_ref="web")["ok"]
    assert availability.session_line_held_qty("s", KIT) == Decimal("0.5")
    aprovado, recusado = (availability.check(KIT, Decimal(qty), channel_ref="web") for qty in ("0.5", "2"))
    assert (aprovado["ok"], recusado["ok"]) == (True, False)
    assert aprovado["available_qty"] == aprovado["orderable_ceiling"] == recusado["available_qty"] == Decimal("1.5")
    assert availability.reconcile(KIT, Decimal("3"), session_key="s", channel_ref="web")["available_qty"] == Decimal("1.5")
