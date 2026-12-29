"""O limite por item e por dia sai do que a casa vendeu e vale com um toque (n29-mais-de-99)."""

from __future__ import annotations

import json
import random
from datetime import timedelta

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission, User
from django.core.cache import cache
from django.test import Client
from django.utils import timezone
from shopman.craftsman.models import Recipe
from shopman.offerman.models import Product

from shopman.backstage.models import AliasStatus, HistoricalSale, HistoricalSaleItem, ProductAlias
from shopman.backstage.tests.production_grants import grant_production_operator
from shopman.backstage.tests.support import historical_batch

pytestmark = pytest.mark.django_db

URL, SHEETS = "/api/v1/backstage/recipes/limits/", "/api/v1/backstage/recipes/sheets/"
#: O 5º melhor dia é 80; o dia de 300 é fora da curva e não manda no número.
VENDAS = [300, 95, 90, 85, 80] + [40] * 25


def _entra(username, *perms):
    user = User.objects.create_user(username, password="x", first_name=username.capitalize(), is_staff=True)
    grant_production_operator(user).user_permissions.add(*Permission.objects.filter(codename__in=perms))
    client = Client()
    client.force_login(user)
    return client


maysa, bruno = (pytest.fixture(lambda db, nome=nome: _entra(nome, "change_recipe"), name=nome) for nome in ("maysa", "bruno"))


def _item(*, mode="batch", capacity=144):
    cache.clear()  # a conta das vendas fica guardada por uma hora
    croissant = Product.objects.create(sku="CRO", name="Croissant", base_price_q=1300, is_published=True, is_sellable=True)
    alias = {"source": "yooga", "external_sku": "CRO", "external_name": "CRO", "status": AliasStatus.CONFIRMED}
    ProductAlias.objects.create(product=croissant, **alias)
    ficha = {"ref": "cro", "name": "Ficha", "output_sku": "CRO", "batch_size": 12, "production_mode": mode}
    Recipe.objects.create(**ficha, meta={"capacity_per_day": capacity})


def _vende(quantities, *, month_ago=3, price_q=1300, start=0):
    """Uma venda por dia, a partir do dia ``start`` do mês pedido; do 21º em diante, no mês seguinte."""
    for day, qty in enumerate(quantities, start):
        moment = timezone.localtime().replace(day=1, hour=10)
        for _ in range(month_ago - day // 20):
            moment = (moment - timedelta(days=1)).replace(day=1)
        sale = HistoricalSale.objects.create(
            batch=historical_batch("yooga"), source="yooga", external_id=HistoricalSale.objects.count() + 1, payment="PIX",
            total_q=int(price_q * qty), occurred_at=moment + timedelta(days=day % 20),
        )
        HistoricalSaleItem.objects.create(
            sale=sale, seq=1, product_name="CRO", sku="CRO", qty=qty, unit_price_q=price_q, line_total_q=int(price_q * qty),
        )


def _tela(client):
    response = client.get(URL)
    assert response.status_code == 200, response.content
    return {item["ref"]: item for item in response.json()["limits"]["items"]}


def _decide(client, limit, seen, *, status=200):
    response = client.post(f"{URL}cro/", {"limit": limit, "seen": seen}, content_type="application/json")
    assert response.status_code == status, response.content
    return response.json().get("item")


def _desfaz(client, seen):
    return client.delete(f"{URL}cro/", {"seen": seen}, content_type="application/json")


def _ficha(client, verbo, caminho="cro/", **campos):
    revision = client.get(f"{SHEETS}cro/").json()["sheet"]["revision"]
    response = getattr(client, verbo)(
        f"{SHEETS}{caminho}", {"expectedRevision": revision, **campos}, content_type="application/json",
        HTTP_IDEMPOTENCY_KEY=campos.get("name", "-"),
    )
    assert response.status_code in (200, 201), response.content
    return response.json().get("sheet")


def _linhas(ref="cro"):
    """O histórico do limite: ``(linha, quem, de, para, sugestão)``, da mais antiga à mais nova."""
    rows = LogEntry.objects.filter(object_id=str(Recipe.objects.get(ref=ref).pk), content_type__model="recipe").order_by("pk")
    facts = [(row.pk, json.loads(row.change_message)) for row in rows]
    return [(pk, fact["by"], fact["from"], fact["to"], fact["basis"]["suggested"]) for pk, fact in facts]


def test_a_sugestao_e_o_quinto_melhor_dia_vale_com_um_toque_e_se_desfaz(maysa):
    _item()
    _vende(VENDAS)
    _vende([200], start=30, price_q=600)  # o dia que só teve pão da véspera não entra na conta
    _vende([500], month_ago=1)  # mês com uma venda só: ensaio, não movimento
    _vende([500], month_ago=0)  # o mês corrente fica fora
    item = _tela(maysa)["cro"]
    assert (item["status"], item["suggested"], item["current_label"]) == ("pending", "80", "Vale hoje: 144 por dia")
    assert item["basis"][0] == "Em 5 dias dos últimos 12 meses de movimento vendemos 80 ou mais."
    assert item["basis"][1].endswith("Contado de 30 dias com venda.")
    decided = _decide(maysa, "80", item["seen"])
    assert (decided["status"], decided["current_label"]) == ("decided", "Vale hoje: 80 por dia")
    assert decided["decided_display"].startswith("Decidido por Maysa, ")
    undone = _desfaz(maysa, "80").json()["item"]
    assert undone["status"] == "pending" and undone["decided_display"].startswith("Desfeito por Maysa, ")
    assert Recipe.objects.get(ref="cro").meta == {"capacity_per_day": 144}
    linhas = _linhas()
    assert [linha[1:] for linha in linhas] == [("maysa", 144, "80", "80"), ("maysa", "80", 144, "80")]
    User.objects.get(username="maysa").delete()
    assert _linhas() == linhas, "a conta sai, e o que ela decidiu fica, com o nome dela"


@pytest.mark.parametrize("vendas, titulo, estado, depois", [
    ([301] + [1] * 29, "Sem sugestão: vendas irregulares", "pending", "decided"),
    ([1.1] + [1] * 29, "Sem sugestão: vendas irregulares", "pending", "decided"),  # a média exata passa do 5º dia
    ([20] * 12, "Ainda sem sugestão", "learning", "learning"),
])
def test_venda_irregular_ou_pouca_nao_sugere(maysa, vendas, titulo, estado, depois):
    _item()
    _vende(vendas)
    item = _tela(maysa)["cro"]
    assert (item["status"], item["suggested"], item["headline"]) == (estado, None, titulo)
    assert not any("ou mais" in line for line in item["basis"])
    Product.objects.filter(sku="CRO").update(is_active=False)
    assert "cro" not in _tela(maysa)  # saiu de venda: some da lista, mas quem decide recebe como ficou
    item = _decide(maysa, "80", "144")
    assert (item["status"], item["current"], item["on_sale"]) == (depois, "80", False)


def test_na_hora_segue_sem_limite_ate_alguem_decidir_mas_confere_o_numero_cru(maysa):
    _item(mode="made_to_order", capacity=3)
    _vende([9, 8, 8, 7, 7] + [2] * 25)
    item = _tela(maysa)["cro"]
    assert (item["current"], item["seen"], item["suggested"]) == (None, "3", "7")
    _decide(maysa, "5", None, status=409)
    kept = _decide(maysa, None, "3")
    assert (kept["status"], kept["current_label"]) == ("decided", "Vale hoje: sem limite")
    assert _desfaz(maysa, "").json()["item"]["current"] is None
    assert Recipe.objects.get(ref="cro").meta == {"capacity_per_day": 3}


def test_so_se_muda_e_so_se_desfaz_o_numero_que_a_pessoa_viu(maysa, bruno):
    _item()
    _decide(maysa, "80", "144")
    _decide(bruno, "90", "80")
    _decide(maysa, "85", "80", status=409)
    cega = maysa.patch(f"{SHEETS}cro/", {"capacityPerDay": "95"}, content_type="application/json", HTTP_IDEMPOTENCY_KEY="s")
    assert cega.status_code == 409  # a ficha sem revisão: ninguém viu o número
    assert [_desfaz(maysa, seen).status_code for seen in ("80", "90")] == [409, 409]  # a última decisão é do Bruno
    assert _desfaz(bruno, "90").status_code == 200
    assert [linha[1:4] for linha in _linhas()] == [("maysa", 144, "80"), ("bruno", "80", "90"), ("bruno", "90", "80")]


def test_a_ficha_muda_pela_mesma_porta_e_a_copia_nasce_sem_historico(maysa, bruno):
    _item(mode="made_to_order")
    _ficha(maysa, "patch", name="Outro nome", capacityPerDay="144")
    assert _linhas() == []  # salvou a ficha sem mexer no número
    _ficha(maysa, "patch", capacityPerDay="90")
    assert [linha[1:4] for linha in _linhas()] == [("maysa", 144, "90")]
    item = _tela(maysa)["cro"]  # "Na hora" com o número escolhido na ficha já não é "sem limite"
    assert item["decided_display"].startswith("Mudado na ficha por Maysa, ") and item["current"] == "90"
    _decide(maysa, "80", "90")
    Product.objects.create(sku="PIT", name="Pita", base_price_q=1300, is_published=True, is_sellable=True)
    copia = _ficha(bruno, "post", "cro/duplicate/", name="Outra", output_sku="PIT")["ref"]
    Recipe.objects.filter(ref=copia).update(is_active=True)
    item = _tela(maysa)[copia]
    assert (item["decided_display"], item["current"], _linhas(copia)) == ("", None, [])


@pytest.mark.parametrize("semente", range(4))
def test_em_qualquer_sequencia_o_historico_so_cresce_e_a_ultima_linha_e_o_que_vale(maysa, bruno, semente):
    sorte = random.Random(semente)
    _item()
    linhas, valor, visto = [], 144, "144"
    for passo in range(25):
        quem, numero = sorte.choice((maysa, bruno)), sorte.choice(("60", "80", "2.5", None))
        # Uma em cada quatro vezes a tela está velha: a pessoa manda um número que não é o de agora.
        velha, gesto, mudou = sorte.random() < 0.25, sorte.choice(("decide", "ficha", "desfaz", "copia")), False
        mandado = "999" if velha else visto
        if gesto == "decide":
            mudou = _decide(quem, numero, mandado, status=409 if velha else 200) is not None
        elif gesto == "ficha":
            mudou = _ficha(quem, "patch", capacityPerDay=numero) and (numero or "") != visto
        elif gesto == "desfaz" and _desfaz(quem, mandado).status_code == 200:
            mudou, numero = True, linhas[-1][2]
        elif gesto == "copia":
            copia = _ficha(quem, "post", "cro/duplicate/", name=f"Copia {passo}")["ref"]
            assert (_linhas(copia), Recipe.objects.get(ref=copia).meta.get("capacity_per_day")) == ([], valor)
        antes, linhas = linhas, _linhas()
        assert linhas[:len(antes)] == antes and len(linhas) == len(antes) + mudou
        if mudou:
            assert linhas[-1][2:4] == (valor, numero)
            valor, visto = numero, "" if numero is None else str(numero)
        assert Recipe.objects.get(ref="cro").meta.get("capacity_per_day") == valor


def test_numero_que_nao_se_le_e_recusado_e_quem_so_produz_nao_decide(maysa):
    _item()
    _vende([1.119] * 30)
    assert _tela(maysa)["cro"]["suggested"] == "1.11"  # a sugestão já nasce no formato que o campo aceita
    for limite in ("0", "oi", "1.000", "2,555", "-3", True):
        _decide(maysa, limite, "144", status=400)
    padeiro = _entra("padeiro")
    assert padeiro.get(URL).status_code == 403
    _decide(padeiro, "80", "144", status=403)
    assert Recipe.objects.get(ref="cro").meta == {"capacity_per_day": 144}
    assert _decide(maysa, "1.11", "144")["current"] == "1.11"
