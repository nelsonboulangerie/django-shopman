"""Sem estação de preparo ativa, o pedido não some da cozinha em silêncio (DEV-2026-1263).

Antes o roteamento voltava vazio quando nenhuma estação estava ativa (todas
desligadas no cadastro, ou nenhuma criada): nenhum ticket, nenhum aviso, e o
pedido seguia como se a cozinha soubesse dele. Agora cada item feito na hora
vira o mesmo aviso de "item sem estação" que o roteamento já dava, ligado ao
pedido; e a estação que volta recebe o pedido no próximo envio.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


@pytest.fixture
def pedido_com_cafe():
    from shopman.craftsman.models import ProductionMode, Recipe
    from shopman.offerman.models import Collection, CollectionItem, Product
    from shopman.orderman.models import Order, OrderItem

    from shopman.backstage.models import KDSInstance

    cafes = Collection.objects.create(ref="semestacao-cafes", name="Cafés")
    product = Product.objects.create(sku="CAPPUCCINO-SE", name="Cappuccino", base_price_q=1200)
    CollectionItem.objects.create(collection=cafes, product=product, is_primary=True)
    Recipe.objects.create(
        ref="cappuccino-se", name="Cappuccino", output_sku="CAPPUCCINO-SE", batch_size=Decimal("1"),
        production_mode=ProductionMode.MADE_TO_ORDER,
    )
    # A estação existe, mas está desligada no cadastro: nenhuma estação ativa.
    station = KDSInstance.objects.create(ref="semestacao-cafes", name="Cafés", type="prep", is_active=False)
    station.collections.add(cafes)

    order = Order.objects.create(
        ref="WEB-SEM-ESTACAO-1", channel_ref="web", session_key="sk-sem-estacao-1",
        status=Order.Status.ACCEPTED, total_q=1200,
    )
    OrderItem.objects.create(
        order=order, line_id="1", sku="CAPPUCCINO-SE", name="Cappuccino", qty="1",
        unit_price_q=1200, line_total_q=1200,
    )
    return order, station


def test_sem_estacao_ativa_o_operador_recebe_aviso_ligado_ao_pedido(pedido_com_cafe):
    from shopman.backstage.models import OperatorAlert
    from shopman.shop.services.kds import dispatch

    order, _station = pedido_com_cafe

    tickets = dispatch(order)

    assert tickets == []
    alert = OperatorAlert.objects.filter(type="kds_unrouted_item").first()
    assert alert is not None, "nenhuma estação ativa e nenhum aviso: o pedido sumiu da cozinha em silêncio"
    assert alert.order_ref == order.ref
    assert "Cappuccino" in alert.message
    assert order.ref in alert.message


def test_pedido_do_checkout_e_nomeado_pelo_codigo_do_balcao(pedido_com_cafe):
    """O checkout deixa a Session fechada com a mesma chave: o aviso ainda nomeia o pedido."""
    from shopman.orderman.models import Session

    from shopman.backstage.models import OperatorAlert
    from shopman.shop.services.kds import dispatch

    order, _station = pedido_com_cafe
    Session.objects.create(session_key=order.session_key, channel_ref="web", state="committed")

    assert dispatch(order) == []

    alert = OperatorAlert.objects.filter(type="kds_unrouted_item").first()
    assert alert is not None, "nenhuma estação ativa e nenhum aviso: o pedido sumiu da cozinha em silêncio"
    assert alert.order_ref == order.ref, alert.message
    assert f"do pedido {order.ref}" in alert.message


def test_comanda_aberta_e_nomeada_como_o_balcao_a_chama(pedido_com_cafe):
    from shopman.orderman.models import Session

    from shopman.backstage.models import OperatorAlert
    from shopman.shop.services.kds import fire_lines

    Session.objects.create(
        session_key="sk-comanda-mesa-5", channel_ref="pdv", state="open", handle_type="pos_tab",
        handle_ref="00001007", data={"tab_ref": "00001007", "tab_display": "Mesa 5"},
    )

    fire_lines(
        session_key="sk-comanda-mesa-5",
        lines=[{"line_id": "c1", "sku": "CAPPUCCINO-SE", "name": "Cappuccino", "qty": 1, "notes": "", "meta": {}}],
    )

    alert = OperatorAlert.objects.filter(type="kds_unrouted_item").first()
    assert alert is not None, "nenhuma estação ativa e nenhum aviso: a comanda sumiu da cozinha em silêncio"
    assert "da comanda Mesa 5" in alert.message
    assert alert.order_ref == ""


def test_a_estacao_que_volta_recebe_o_pedido_no_proximo_envio(pedido_com_cafe):
    from shopman.shop.services.kds import dispatch

    order, station = pedido_com_cafe
    assert dispatch(order) == []

    station.is_active = True
    station.save(update_fields=["is_active"])
    tickets = dispatch(order)

    assert [ticket.kds_instance.ref for ticket in tickets] == ["semestacao-cafes"]
    assert [item["sku"] for item in tickets[0].items] == ["CAPPUCCINO-SE"]


def test_venda_de_balcao_sem_feito_na_hora_nao_avisa(pedido_com_cafe):
    """No balcão presencial só o feito na hora vai à cozinha: pão de lote não gera aviso."""
    from shopman.offerman.models import Product

    from shopman.backstage.models import OperatorAlert
    from shopman.shop.services.kds import fire_lines

    order, _station = pedido_com_cafe
    Product.objects.create(sku="PAO-SE", name="Pão", base_price_q=500)

    fire_lines(
        session_key=order.session_key,
        lines=[{"line_id": "p1", "sku": "PAO-SE", "name": "Pão", "qty": 1, "notes": "", "meta": {}}],
        prep_only=True,
    )

    assert not OperatorAlert.objects.filter(type="kds_unrouted_item").exists()


def test_loja_sem_cozinha_cadastrada_nao_avisa(pedido_com_cafe):
    """Nenhuma estação cadastrada é loja que não usa a Cozinha: sem ticket e sem aviso."""
    from shopman.backstage.models import KDSInstance, OperatorAlert
    from shopman.shop.services.kds import dispatch

    order, _station = pedido_com_cafe
    KDSInstance.objects.all().delete()

    assert dispatch(order) == []
    assert not OperatorAlert.objects.filter(type="kds_unrouted_item").exists()
