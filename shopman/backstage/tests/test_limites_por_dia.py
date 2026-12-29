"""O limite por item e por dia sai do que a casa vendeu e vale com um toque (n29-mais-de-99)."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission, User
from django.core.cache import cache
from django.utils import timezone
from shopman.craftsman.models import Recipe
from shopman.offerman.models import Product

from shopman.backstage.models import AliasStatus, HistoricalSale, HistoricalSaleItem, ProductAlias
from shopman.backstage.tests.production_grants import grant_production_operator
from shopman.backstage.tests.support import historical_batch

pytestmark = pytest.mark.django_db

URL = "/api/v1/backstage/recipes/limits/"


@pytest.fixture(autouse=True)
def _limpa_a_conta_guardada():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def gerente(client):
    user = grant_production_operator(User.objects.create_user("maysa", password="x", first_name="Maysa", is_staff=True))
    user.user_permissions.add(
        *Permission.objects.filter(codename__in=("change_recipe", "view_recipe"), content_type__app_label="craftsman")
    )
    client.force_login(user)
    return client


def _item(sku, name, *, mode="batch", capacity=None):
    product = Product.objects.create(sku=sku, name=name, base_price_q=1300, is_published=True, is_sellable=True)
    ProductAlias.objects.create(
        source="yooga", external_sku=sku, external_name=name, product=product, status=AliasStatus.CONFIRMED,
    )
    return Recipe.objects.create(
        ref=sku.lower(), name=f"Ficha {name}", output_sku=sku, batch_size=Decimal("12"), production_mode=mode,
        meta={"capacity_per_day": capacity} if capacity else {},
    )


def _vende(sku, quantities, *, month_ago=1, price_q=1300):
    """Uma venda por dia, em dias seguidos, a partir do dia 1 do mês pedido."""
    first = timezone.localdate().replace(day=1)
    for _ in range(month_ago):
        first = (first - timedelta(days=1)).replace(day=1)
    batch = historical_batch("yooga")
    for offset, qty in enumerate(quantities):
        sale = HistoricalSale.objects.create(
            batch=batch, source="yooga", external_id=HistoricalSale.objects.count() + 1, total_q=price_q * qty,
            payment="PIX", occurred_at=timezone.make_aware(datetime.combine(first + timedelta(days=offset), time(10))),
        )
        HistoricalSaleItem.objects.create(
            sale=sale, seq=1, product_name=sku, sku=sku, qty=Decimal(qty), unit_price_q=price_q,
            line_total_q=price_q * qty,
        )


def _tela(client):
    response = client.get(URL)
    assert response.status_code == 200, response.content
    return {item["ref"]: item for item in response.json()["limits"]["items"]}


#: O 5º melhor dia é 80; o dia de 300 é fora da curva e não manda no número.
VENDAS = [300, 95, 90, 85, 80] + [40] * 30


def test_a_sugestao_e_o_quinto_melhor_dia_e_vale_com_um_toque(gerente):
    _item("CRO", "Croissant", capacity=144)
    _vende("CRO", VENDAS, month_ago=3)

    item = _tela(gerente)["cro"]
    assert (item["status"], item["suggested"], item["current_label"]) == ("pending", "80", "Vale hoje: 144 por dia")

    response = gerente.post(f"{URL}cro/", {"limit": "80", "seen": "144"}, content_type="application/json")
    assert response.status_code == 200, response.content
    decided = response.json()["item"]
    assert (decided["status"], decided["current_label"]) == ("decided", "Vale hoje: 80 por dia")
    assert decided["decided_display"].startswith("Decidido por Maysa, ")
    meta = Recipe.objects.get(ref="cro").meta
    assert meta["capacity_per_day"] == "80"
    assert (meta["daily_limit"]["by"], meta["daily_limit"]["suggested"]) == ("maysa", "80")

    undone = gerente.delete(f"{URL}cro/")
    assert undone.status_code == 200, undone.content
    assert Recipe.objects.get(ref="cro").meta == {"capacity_per_day": 144}


def test_pao_da_vespera_mes_corrente_e_mes_parado_ficam_fora_da_conta(gerente):
    _item("CRO", "Croissant", capacity=144)
    _vende("CRO", VENDAS, month_ago=4)
    _vende("CRO", [200] * 6, month_ago=4, price_q=600)  # menos da metade do preço usual
    _vende("CRO", [500], month_ago=1)  # mês com uma venda só: ensaio, não movimento
    _vende("CRO", [500], month_ago=0)
    assert _tela(gerente)["cro"]["suggested"] == "80"


def test_pouca_venda_nao_sugere_e_o_numero_da_ficha_fica_provisorio(gerente):
    _item("PIT", "Pita", capacity=72)
    _vende("PIT", [20] * 12)
    item = _tela(gerente)["pit"]
    assert (item["status"], item["suggested"], item["current"]) == ("learning", None, "72")
    assert item["basis"] == ["A sugestão precisa de 30 dias de venda; ainda há 12."]


def test_item_na_hora_segue_sem_limite_ate_alguem_decidir(gerente):
    """O 3 das fichas "Na hora" veio do cadastro inicial: a tela não o apresenta como limite da casa."""
    _item("CQMO", "Croque Monsieur", mode="made_to_order", capacity=3)
    _vende("CQMO", [9, 8, 8, 7, 7] + [2] * 30, month_ago=3)
    item = _tela(gerente)["cqmo"]
    assert (item["current"], item["suggested"]) == (None, "7")

    kept = gerente.post(f"{URL}cqmo/", {"limit": None, "seen": None}, content_type="application/json").json()["item"]
    assert (kept["status"], kept["current_label"]) == ("decided", "Vale hoje: sem limite")


def test_decisao_sobre_numero_que_ja_mudou_e_recusada(gerente):
    recipe = _item("CRO", "Croissant", capacity=144)
    recipe.meta = {"capacity_per_day": 120}
    recipe.save()
    response = gerente.post(f"{URL}cro/", {"limit": "80", "seen": "144"}, content_type="application/json")
    assert response.status_code == 409, response.content
    assert Recipe.objects.get(ref="cro").meta == {"capacity_per_day": 120}


@pytest.mark.parametrize("body", [{"limit": "0", "seen": "144"}, {"limit": "oi", "seen": "144"}, {"seen": "144"}])
def test_numero_invalido_e_recusado_e_nada_muda(gerente, body):
    _item("CRO", "Croissant", capacity=144)
    response = gerente.post(f"{URL}cro/", body, content_type="application/json")
    assert response.status_code == 400, response.content
    assert Recipe.objects.get(ref="cro").meta == {"capacity_per_day": 144}


def test_quem_so_produz_nao_decide_limite(client):
    _item("CRO", "Croissant", capacity=144)
    client.force_login(grant_production_operator(User.objects.create_user("padeiro", password="x", is_staff=True)))
    assert client.get(URL).status_code == 403
    assert client.post(f"{URL}cro/", {"limit": "80", "seen": "144"}, content_type="application/json").status_code == 403
