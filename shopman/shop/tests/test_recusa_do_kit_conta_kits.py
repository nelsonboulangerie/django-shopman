"""A recusa do kit diz quantos KITS dá para levar, não quantos pães sobraram (DEV-2026-1658).

Kit de 2 pães com 4 em estoque: pedir 3 respondia "4 unidades disponíveis", e o botão
"Usar 4" era recusado de novo. Os componentes aqui não estão na vitrine: com um kit na
sacola, passar para 2 também era recusado.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
from shopman.stockman import stock
from shopman.stockman.models import Hold, Position

from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db

KIT = "KIT"


def _casa(composicao: dict[str, tuple[str, str]]) -> None:
    """``{componente: (quanto vai no kit, quanto há em estoque)}``."""
    Shop.objects.create(name="Loja", brand_name="Loja")
    Channel.objects.create(ref="web", name="web", is_active=True, config={"stock": {"safety_margin": 0}})
    listing = Listing.objects.create(ref="web", name="web", is_active=True)
    vitrine = Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)
    kit, *partes = (
        Product.objects.create(sku=sku, name=sku, unit="un", base_price_q=2000, is_published=True, is_sellable=True)
        for sku in (KIT, *composicao)
    )
    ListingItem.objects.create(listing=listing, product=kit, price_q=2000)
    for parte, (leva, tem) in zip(partes, composicao.values(), strict=True):
        ProductComponent.objects.create(parent=kit, component=parte, qty=Decimal(leva))
        stock.receive(quantity=Decimal(tem), sku=parte.sku, position=vitrine, reason="teste")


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

            def poe(qty):
                return client.put(f"/api/v1/cart/skus/{KIT}/", data={"qty": qty}, content_type="application/json")  # noqa: B023

            assert not tinha or poe(tinha).status_code == 200, caso
            resposta = poe(pede)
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
