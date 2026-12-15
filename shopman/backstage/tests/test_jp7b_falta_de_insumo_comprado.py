"""J-P7b: a falta de insumo nascendo de um insumo comprado, com a entrada pelo Compras (#3661).

A J-P7 do navegador cria a falta pelo gesto da Cozinha, com a massa feita na casa.
Aqui a falta nasce do Compras: o Dono conta a manteiga na tela "Contar estoque"
(a mesma API da tela), o estoque fica abaixo do que o lote pede, e a Cozinha, ao
abrir o lote, lê a falta desse insumo pelo nome, na medida da bancada, com a saída
de quem não opera o Compras ("Solicitar ao Compras"); a Gerente, que opera o
Compras, lê "Pedir no Compras" com o endereço do Compras. A solicitação da Cozinha
aparece no "Comprar".

Tudo pelos caminhos reais: posições como as da casa (``deposito`` para insumo,
``massa`` para o que está em produção, ``vitrine`` para a venda), a contagem pela
API do Compras, a guarda pelo ``INVENTORY_BACKEND`` e as recusas pela API.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from shopman.buyman.models import Material
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem, WorkOrder
from shopman.stockman import stock
from shopman.stockman.models import Move, Position, PositionKind

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.purchase import build_purchase
from shopman.shop.services.receiving_position import receiving_position

pytestmark = pytest.mark.django_db

BUTTER = "INS-MANTEIGA-JP7B"
COMPRAS = "https://compras.jp7b.test"


def _backstage(codename: str) -> Permission:
    return Permission.objects.get(content_type=ContentType.objects.get_for_model(DayClosing), codename=codename)


@pytest.fixture
def casa(db, settings):
    """As posições da casa: o insumo comprado entra no depósito, nunca na massa."""
    from shopman.shop.models import Shop

    settings.SHOPMAN_SURFACE_URLS = {"purchase": COMPRAS}
    Shop.objects.get_or_create(name="Loja J-P7b")
    Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)
    Position.objects.create(ref="deposito", name="Depósito", kind=PositionKind.PHYSICAL, is_saleable=False)
    return Position.objects.create(
        ref="massa", name="Massa", kind=PositionKind.PHYSICAL, is_saleable=False, is_default=True
    )


@pytest.fixture
def ficha(casa):
    """Croissant: 1 kg de manteiga por 10."""
    recipe = Recipe.objects.create(
        ref="croissant-jp7b", name="Croissant J-P7b", output_sku="CROISSANT-JP7B", batch_size=Decimal("10")
    )
    RecipeItem.objects.create(recipe=recipe, input_sku=BUTTER, quantity=Decimal("1"), unit="kg")
    return recipe


@pytest.fixture
def manteiga(casa):
    """Insumo comprado, recebido onde o Compras o guarda."""
    material = Material.objects.create(sku=BUTTER, name="Manteiga", unit="kg")
    position = receiving_position(BUTTER)
    assert position.ref == "deposito"
    stock.receive(Decimal("5"), BUTTER, position=position, reason="Recebimento", kind=Move.Kind.BUY)
    return material


@pytest.fixture
def cozinha(db):
    """Opera a produção e NÃO opera o Compras."""
    from shopman.backstage.tests.production_grants import grant_production_operator

    user = User.objects.create_user("diofer-jp7b", password="pw", is_staff=True, first_name="Diofer")
    return grant_production_operator(user)


@pytest.fixture
def gerente(db):
    """Opera a produção e o Compras, como o grupo Gerente da casa (sem contar estoque)."""
    from shopman.backstage.tests.production_grants import grant_production_operator

    user = User.objects.create_user("joyce-jp7b", password="pw", is_staff=True, first_name="Joyce")
    user.user_permissions.add(_backstage("operate_purchase"))
    return grant_production_operator(User.objects.get(pk=user.pk))


@pytest.fixture
def dono(db):
    """Conta o estoque no Compras: ``operate_purchase`` e ``audit_stock`` (grupos Gerente e Dono)."""
    user = User.objects.create_user("dono-jp7b", password="pw", is_staff=True, first_name="Dono")
    user.user_permissions.add(_backstage("operate_purchase"), _backstage("audit_stock"))
    return user


def _contar(client, dono, quantity: str) -> None:
    """O Dono lança a contagem na tela do Compras: o que contou no físico, com o motivo."""
    client.force_login(dono)
    board = client.get(reverse("api-backstage-purchase-count")).json()["count"]
    [linha] = [item for item in board["items"] if item["sku"] == BUTTER]
    assert linha["systemQty"] == 5.0
    response = client.post(
        reverse("api-backstage-purchase-count-confirm"),
        {"counts": [{"materialSku": BUTTER, "countedQty": quantity, "reason": "Quebra no depósito"}]},
        content_type="application/json",
    )
    assert response.status_code == 200, response.json()
    [contado] = [item for item in response.json()["count"]["items"] if item["sku"] == BUTTER]
    assert contado["systemQty"] == float(quantity.replace(",", "."))


def _projected_body(projection: dict, action: dict, **fields) -> dict:
    return {
        **fields,
        "projection_generated_at": projection["generated_at"],
        "source_revision": projection["source_revision"],
        "fresh_until": projection["fresh_until"],
        "contract_version": projection["contract_version"],
        "action_ref": action["ref"],
        "action_proof": action["proof"],
    }


def _abrir(client, user, work_order, *, key: str):
    client.force_login(user)
    board = client.get(reverse("api-backstage-production")).json()["board"]
    action = next(item for item in board["actions"] if item["ref"] == f"start:{work_order.pk}")
    body = _projected_body(board, action, quantity="10", expected_rev=action["expected_rev"], idempotency_key=key)
    url = reverse("api-backstage-wo-start", args=[work_order.pk])
    return url, body, client.post(url, body, content_type="application/json")


def test_a_contagem_do_compras_faz_a_falta_que_a_cozinha_le_ao_abrir(client, ficha, manteiga, cozinha, dono):
    work_order = craft.plan(ficha, 10, date=date.today(), position_ref="massa")
    _contar(client, dono, "0,7")

    url, body, aviso = _abrir(client, cozinha, work_order, key="start-jp7b-cozinha")

    assert aviso.status_code == 409, aviso.json()
    error = aviso.json()["error"]
    assert error["stage"] == "start"
    [falta] = error["missing"]
    assert falta["name"] == "Manteiga"
    assert falta["shortage_display"] == "300 g"
    assert falta["produced_here"] is False
    kinds = {item["kind"]: item for item in error["possibilities"]}
    # Quem não opera o Compras deixa a solicitação; o link seria um beco para ela.
    assert "purchase" not in kinds
    assert kinds["request_purchase"]["label"] == "Solicitar ao Compras"
    assert kinds["confirm"]["label"] == "Abrir assim mesmo"

    pedido = client.post(
        reverse("api-backstage-production-purchase-request"),
        {"purchase_request_proof": kinds["request_purchase"]["proof"]},
        content_type="application/json",
    )
    assert pedido.status_code == 200, pedido.json()
    comprar = next(item for item in build_purchase().materials if item.sku == BUTTER)
    assert len(comprar.internalRequests) == 1, "a solicitação da Cozinha não chegou ao Comprar"

    # O aviso não trava: a Cozinha abre assim mesmo.
    aberto = client.post(
        url, {**body, "material_shortage_proof": kinds["confirm"]["proof"]}, content_type="application/json"
    )
    assert aberto.status_code == 200, aberto.json()
    work_order.refresh_from_db()
    assert work_order.status == WorkOrder.Status.STARTED


def test_quem_opera_o_compras_le_pedir_no_compras_com_o_endereco(client, ficha, manteiga, gerente, dono):
    work_order = craft.plan(ficha, 10, date=date.today(), position_ref="massa")
    _contar(client, dono, "0,7")

    _url, _body, aviso = _abrir(client, gerente, work_order, key="start-jp7b-gerente")

    assert aviso.status_code == 409, aviso.json()
    error = aviso.json()["error"]
    assert error["missing"][0]["name"] == "Manteiga"
    kinds = {item["kind"]: item for item in error["possibilities"]}
    assert kinds["purchase"]["label"] == "Pedir no Compras"
    assert kinds["purchase"]["href"].startswith(COMPRAS)
    assert "request_purchase" not in kinds


def test_com_o_contado_que_cobre_o_lote_a_abertura_nao_avisa(client, ficha, manteiga, cozinha, dono):
    """A contagem que cobre o lote não inventa falta: a régua do Compras é a da guarda."""
    work_order = craft.plan(ficha, 10, date=date.today(), position_ref="massa")
    _contar(client, dono, "1")

    _url, _body, aberto = _abrir(client, cozinha, work_order, key="start-jp7b-cobre")

    assert aberto.status_code == 200, aberto.json()
