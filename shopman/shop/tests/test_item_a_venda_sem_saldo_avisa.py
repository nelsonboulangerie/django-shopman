"""Item vendido fora do balcão que nunca teve saldo vira um aviso com a lista (DEV-2026-1869)."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone
from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
from shopman.stockman.models import Position, PositionKind, Quant

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.alerts import alert_home
from shopman.shop.models import Channel

pytestmark = pytest.mark.django_db
ALERT = "product_without_stock_control"


@pytest.fixture(autouse=True)
def casa():
    for ref in ("pdv", "web"):
        Channel.objects.create(ref=ref, name=ref, is_active=True)
        Listing.objects.create(ref=ref, name=ref, is_active=True)
    with override_settings(SHOPMAN_POS_CHANNEL_REF="pdv"):
        yield


def a_venda(sku, *canais, **extra):
    product = Product.objects.create(
        sku=sku, name=f"Item {sku}", unit="un", base_price_q=1000, is_published=True, is_sellable=True, **extra
    )
    for ref in canais:
        ListingItem.objects.create(
            listing=Listing.objects.get(ref=ref), product=product, price_q=1000, is_published=True, is_sellable=True
        )
    return product


def com_saldo_zero(sku):
    position, _new = Position.objects.get_or_create(ref="vitrine", defaults={"name": "Vitrine", "kind": PositionKind.PHYSICAL})
    Quant.objects.create(sku=sku, position=position)


def conferir():
    try:
        call_command("check_unstocked_products", stdout=StringIO())
    except CommandError as exc:
        raise AssertionError(f"a conferência dos itens sem saldo não rodou: {exc}") from exc
    return list(OperatorAlert.objects.filter(type=ALERT, resolved_at__isnull=True))


def test_item_da_loja_sem_saldo_vira_um_aviso_com_o_nome_e_o_que_fazer():
    a_venda("TONICA", "pdv", "web")
    a_venda("SUCO", "web")

    [alerta] = conferir()

    assert "2 itens" in alerta.message
    assert "Item SUCO, Item TONICA" in alerta.message
    assert "zero vale" in alerta.message
    assert "TONICA" not in alerta.message.replace("Item TONICA", ""), "o aviso diz o nome, não o código"
    assert alert_home(ALERT) is not None, "o aviso leva a quem resolve"
    assert len(conferir()) == 1, "o ciclo seguinte não repete o aviso"


def test_quem_nao_precisa_de_saldo_fica_de_fora():
    a_venda("CONTADO", "web")
    com_saldo_zero("CONTADO")
    a_venda("SO-BALCAO", "pdv")
    a_venda("CAFE", "web", metadata={"made_to_order": True})
    a_venda("ENCOMENDA", "web", availability_policy="demand_ok")
    desligado = a_venda("PAUSADO", "web")
    Product.objects.filter(pk=desligado.pk).update(is_sellable=False)

    assert conferir() == []


def test_no_pacote_quem_aparece_e_o_componente():
    pacote = a_venda("PACOTE", "web")
    pao = Product.objects.create(sku="PAO", name="Pão avulso", unit="un", base_price_q=500)
    ProductComponent.objects.create(parent=pacote, component=pao, qty=4)

    [alerta] = conferir()

    assert "Pão avulso" in alerta.message
    assert "Item PACOTE" not in alerta.message


def test_o_aviso_encolhe_cresce_e_se_fecha_sozinho():
    a_venda("TONICA", "web")
    a_venda("SUCO", "web")
    conferir()

    com_saldo_zero("SUCO")
    [alerta] = conferir()
    assert "Item SUCO" not in alerta.message and "Item TONICA" in alerta.message

    a_venda("URSINHO", "web")
    [alerta] = conferir()
    assert "Item URSINHO" in alerta.message

    com_saldo_zero("TONICA")
    com_saldo_zero("URSINHO")
    assert conferir() == []


def test_fechado_a_mao_nao_volta_no_mesmo_dia_pelos_mesmos_itens():
    a_venda("TONICA", "web")
    conferir()
    OperatorAlert.objects.filter(type=ALERT).update(resolved_at=timezone.now(), acknowledged=True)

    assert conferir() == []

    a_venda("SUCO", "web")
    [alerta] = conferir()
    assert "Item SUCO" in alerta.message
