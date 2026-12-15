"""Presente com "Sem preços no papel": nenhum papel da casa leva valor (#4181, Achado 2).

A Loja promete ao cliente "A etiqueta e o cartão saem sem preços", e
``docs/reference/data-schemas.md`` registra ``gift_hide_values`` como "tirar os
preços dos papéis da casa (etiqueta, vias, cartão)". A regra tem UM dono, o
filtro de valores do registro das vias (``order_documents._values_are_hidden``),
com o piso dele: com cobrança na porta, o valor a cobrar e o troco continuam.

Antes, só ``documents_for`` perguntava ao filtro, e o compositor não: a Via
Pedido, que viaja grampeada na sacola, saía com o preço de cada item e o TOTAL
num presente com a marca ligada.

O teste percorre o REGISTRO, e não uma lista escrita à mão: toda via sujeita ao
filtro de valores, em toda rota que a compõe, é impressa pelo caminho de
verdade (a rota do Gestor) e lida inteira. Via nova sujeita ao filtro entra
aqui sozinha.
"""

from __future__ import annotations

import base64

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from shopman.orderman.models import Order, OrderItem

from shopman.backstage.services import order_documents as vias
from shopman.backstage.services.receipt_escpos import ENCODING, order_ticket
from shopman.shop.models import Shop

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


@pytest.fixture
def shop(db):
    return Shop.objects.get_or_create(name="Nelson Boulangerie")[0]


@pytest.fixture
def gestor(db, shop):
    """Quem cuida da fila: staff + ``shop.manage_orders``, a permissão da Via Pedido."""
    user = User.objects.create_user("gestor-presente", password="pw", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(
            content_type=ContentType.objects.get(app_label="shop", model="shop"),
            codename="manage_orders",
        )
    )
    return user


def _presente(ref: str, *, hide_values: bool = True, **data_extra) -> Order:
    """Presente da Loja: entrega para outra pessoa, já pago, com economia no snapshot."""
    data = {
        "fulfillment_type": "delivery",
        "customer": {"name": "Ana Ribeiro", "phone": "(43) 99911-2233"},
        "delivery_address": "Rua das Flores, 123",
        "payment": {"method": "pix", "status": "captured"},
        "is_gift": True,
        "recipient": {"name": "Bia", "phone": "(43) 98888-7777"},
        "gift_message": "Feliz aniversário!",
    }
    if hide_values:
        data["gift_hide_values"] = True
    data.update(data_extra)
    order = Order.objects.create(
        ref=ref,
        channel_ref="web",
        status="accepted",
        total_q=3600,
        data=data,
        snapshot={"pricing": {"discount": {"savings": {"message": "Hoje economizou R$ 3,00 por ser da Equipe"}}}},
    )
    OrderItem.objects.create(
        order=order, line_id="1", sku="PAO-001", name="Pão de fermentação natural",
        qty=2, unit_price_q=1800, line_total_q=3600,
    )
    return order


def _rotas_sujeitas_ao_filtro_de_valores() -> list[str]:
    """Toda rota que compõe uma via sujeita ao filtro de valores, lida do registro."""
    rotas: list[str] = []
    for documento in vias.DOCUMENTS:
        if vias.FILTER_VALUES not in documento.filters:
            continue
        for rota in (documento.route_name, *documento.filtered_route_names.values()):
            if rota and rota not in rotas:
                rotas.append(rota)
    return rotas


def _imprime(client, rota: str, order: Order) -> str:
    resposta = client.post(reverse(rota, args=[order.ref]))
    assert resposta.status_code == 200, resposta.content
    return base64.b64decode(resposta.json()["payload_b64"]).decode(ENCODING, "replace")


def test_o_registro_declara_vias_com_papel_sujeitas_ao_filtro_de_valores():
    """Sem rota nenhuma o teste abaixo passaria vazio: a cobertura é provada."""
    assert _rotas_sujeitas_ao_filtro_de_valores() == [
        "api-backstage-order-ticket-escpos",
        "api-backstage-order-courier-ticket-escpos",
    ]


@pytest.mark.parametrize("rota", _rotas_sujeitas_ao_filtro_de_valores())
@pytest.mark.parametrize("fulfillment_type", ["delivery", "pickup"])
def test_presente_sem_precos_nao_leva_valor_em_papel_nenhum_da_casa(client, gestor, rota, fulfillment_type):
    order = _presente(f"ORD-PRES-{fulfillment_type}-{rota[-20:]}", fulfillment_type=fulfillment_type)
    assert vias.FILTERS_BY_KEY[vias.FILTER_VALUES].resolve(order) is True
    client.force_login(gestor)

    papel = _imprime(client, rota, order)

    assert "R$" not in papel, f"{rota} imprimiu valor num presente sem preços"
    assert "36,00" not in papel
    assert "18,00" not in papel
    assert "TOTAL" not in papel
    # O que se separa e se confere continua: quantidade e produto.
    assert "2 x Pão de fermentação natural" in papel


def test_a_via_pedido_diz_que_os_precos_ficaram_de_fora(shop):
    """A ausência é DITA: sem a frase, quem segura o papel acha que a impressora falhou."""
    papel = order_ticket(_presente("ORD-PRES-FRASE")).decode(ENCODING, "replace")

    assert "Presente: sem preços neste papel." in papel


def test_presente_que_nao_pediu_sem_precos_continua_com_valores(shop):
    """Contraprova: a marca é do cliente; sem ela, o papel é o de sempre."""
    papel = order_ticket(_presente("ORD-PRES-COM-VALOR", hide_values=False)).decode(ENCODING, "replace")

    assert "TOTAL R$ 36,00" in papel
    assert "Hoje economizou R$ 3,00" in papel
    assert "sem preços" not in papel


def test_o_piso_do_filtro_vale_no_papel_cobranca_na_porta_mostra_o_valor(shop):
    """O que se cobra na porta é instrução, não valor do presente. Quem decide é o
    filtro (o mesmo do registro), não o papel."""
    order = _presente(
        "ORD-PRES-PISO",
        payment={"method": "cash", "status": "pending", "collection": "on_delivery", "change_for_q": 5000},
    )
    assert vias.FILTERS_BY_KEY[vias.FILTER_VALUES].resolve(order) is False

    papel = order_ticket(order).decode(ENCODING, "replace")

    assert "COBRAR NA ENTREGA" in papel
    assert "R$ 36,00" in papel
    assert "Troco para" in papel and "R$ 50,00" in papel
    assert "Levar de troco" in papel and "R$ 14,00" in papel
