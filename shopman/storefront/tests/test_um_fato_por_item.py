"""Um fato só por item: o selo e a linha da promessa nunca se contradizem (DEV-2026-1235).

O cliente fantasma viu, em seis rodadas (05 a 15/12) e quatro produtos, a mesma
tela dizer duas coisas: o selo "Lista de espera" no topo e "Disponível hoje na
Nelson Boulangerie" logo abaixo do preço. Os dois casos medidos aqui:

- **fornada de hoje ainda sem pronto** (Pain au Chocolat, 15/12): nada na
  prateleira, a fornada de hoje no forno, a hora de pronto já passou. A
  promessa é de hoje (desde #5074, "a partir de" quando o lote fecha, nunca
  "agora" sem vitrine); a disponibilidade dizia ``planned_ok``, e o selo antigo
  sobrava.
- **reserva de outro dia contada como hoje** (Tabatière, 05/12): a cliente põe
  na sacola a fornada de segunda; a reserva DELA, que é de segunda, entrava na
  conta do "dá para hoje?" e a ficha passava a dizer "Disponível hoje".

A trava em massa fica no fim: todo estado de vitrine, em todo relógio, pela API
como a loja lê, com o par (disponibilidade, promessa) dentro do conjunto que
não se contradiz.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from shopman.storefront.tests._pickup_slots import PICKUP_SLOTS

SP = ZoneInfo("America/Sao_Paulo")
# Terça, 15/12/2026, 15h46: a hora da rodada do fantasma, casa aberta até 18h.
TUESDAY_AFTERNOON = datetime(2026, 12, 15, 15, 46, tzinfo=SP)


def _frozen(at: datetime):
    return patch("django.utils.timezone.now", return_value=at.astimezone(ZoneInfo("UTC")))


def _world():
    from shopman.offerman.models import Listing
    from shopman.stockman.models import Position, PositionKind

    from shopman.shop.models import Channel, Shop

    shop = Shop.load() or Shop.objects.create(name="Casa", defaults={"pickup_slots": PICKUP_SLOTS})
    shop.opening_hours = {
        day: {"open": "07:00", "close": "18:00"}
        for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
    }
    shop.save(update_fields=["opening_hours"])
    Channel.objects.filter(ref="web").update(config={"waitlist": {"enabled": True, "horizon_days": 3}})
    vitrine, _ = Position.objects.get_or_create(
        ref="vitrine",
        defaults={"name": "Vitrine", "kind": PositionKind.PHYSICAL, "is_saleable": True},
    )
    listing, _ = Listing.objects.get_or_create(ref="web", defaults={"name": "Loja", "is_active": True})
    return vitrine, listing


def _product(listing, sku: str, *, ready_from: str | None = None):
    from shopman.offerman.models import ListingItem, Product

    product = Product.objects.create(
        sku=sku, name=sku.title(), base_price_q=600, is_published=True, is_sellable=True,
        metadata={"ready_from": ready_from} if ready_from else {},
    )
    ListingItem.objects.create(listing=listing, product=product, price_q=600)
    return product


def _menu_item(client, sku: str) -> dict:
    menu = client.get("/api/v1/storefront/menu/").json()["catalog"]
    [item] = [item for item in menu["items"] if item["sku"] == sku]
    return item


def _detail(client, sku: str) -> dict:
    return client.get(f"/api/v1/storefront/products/{sku}/").json()["product"]


@pytest.mark.django_db
@pytest.mark.channels("web")
def test_fornada_de_hoje_sem_pronto_com_a_hora_passada_nao_e_lista_de_espera():
    """PCHOC, 15/12: a promessa é de hoje, a partir de quando o lote fecha; o selo não pode dizer fila."""
    from django.core.cache import cache
    from django.test import Client
    from django.utils import timezone
    from shopman.craftsman.models import Recipe, WorkOrder
    from shopman.stockman import stock
    from shopman.stockman.services.scope import STARTED_BATCH

    cache.clear()
    with _frozen(TUESDAY_AFTERNOON):
        vitrine, listing = _world()
        _product(listing, "PCHOC", ready_from="07:00")
        # O lote de hoje no forno desde 15h, e o ritmo medido ontem: 90 min.
        recipe = Recipe.objects.create(ref="pchoc", name="Pchoc", output_sku="PCHOC", batch_size=Decimal("10"))
        start = TUESDAY_AFTERNOON.replace(hour=15, minute=0)
        WorkOrder.objects.create(
            recipe=recipe, output_sku="PCHOC", quantity=Decimal("10"), finished=Decimal("10"),
            status=WorkOrder.Status.FINISHED, target_date=start.date() - timedelta(days=1),
            started_at=start - timedelta(days=1), finished_at=start - timedelta(days=1) + timedelta(minutes=90),
        )
        WorkOrder.objects.create(
            recipe=recipe, output_sku="PCHOC", quantity=Decimal("10"),
            status=WorkOrder.Status.STARTED, target_date=start.date(), started_at=start,
        )
        # A prateleira acabou; a fornada de hoje está no forno (saldo planejado
        # com o marcador ``started``) e a de amanhã já está planejada.
        stock.receive(
            Decimal("10"), sku="PCHOC", position=vitrine, batch=STARTED_BATCH,
            target_date=timezone.localdate(), reason="fornada de hoje no forno",
        )
        stock.receive(
            Decimal("10"), sku="PCHOC", position=vitrine,
            target_date=timezone.localdate() + timedelta(days=1), reason="fornada de amanhã",
        )
        client = Client()
        card, detail = _menu_item(client, "PCHOC"), _detail(client, "PCHOC")

    for projection in (card, detail):
        assert projection["promise"]["text"] == "Disponível a partir das 16h30"
        assert projection["promise"]["day_label"] == "hoje"
        assert projection["availability"] == "available", projection["availability_label"]


@pytest.mark.django_db
@pytest.mark.channels("web")
def test_a_reserva_de_outro_dia_nao_vira_disponivel_hoje():
    """TABAT, 05/12: depois de "Encomendar para amanhã", a ficha seguia dizendo amanhã."""
    from django.core.cache import cache
    from django.test import Client
    from django.utils import timezone
    from shopman.stockman import stock

    cache.clear()
    with _frozen(TUESDAY_AFTERNOON):
        vitrine, listing = _world()
        _product(listing, "TABAT", ready_from="15:00")
        stock.receive(
            Decimal("10"), sku="TABAT", position=vitrine,
            target_date=timezone.localdate() + timedelta(days=1), reason="fornada de amanhã",
        )
        client = Client()
        before = _detail(client, "TABAT")["promise"]
        resp = client.put(
            "/api/v1/cart/skus/TABAT/", data=json.dumps({"qty": 1}), content_type="application/json",
        )
        assert resp.status_code in (200, 201), resp.content[:400]
        after_detail, after_card = _detail(client, "TABAT"), _menu_item(client, "TABAT")

    assert before["day_label"] == "amanhã, quarta"
    for projection in (after_detail, after_card):
        assert projection["promise"]["day_label"] == "amanhã, quarta", projection["promise"]


# ── a trava em massa: todo estado, todo relógio, card × ficha × sacola ──────

#: Um SKU por estado de disponibilidade que a loja conhece. O estado nasce pelas
#: mesmas funções do seed (``apply_storefront_state``) quando o seed tem o estado;
#: os outros, pelo mesmo ``stock.receive`` que a produção usa.
STATES = {
    "PRONTO": "pronto na prateleira",
    "ULTIMAS": "últimas unidades",
    "TARDE": "pronto na prateleira, mas só a partir das 17h",
    "AMANHA": "sem pronto, fornada de amanhã planejada",
    "FORNO": "sem pronto, fornada de hoje no forno e a de amanhã planejada",
    "ESGOTADO": "esgotado, sem plano",
    "PAUSADO": "pausado pelo operador",
}

MASS_CLOCKS = {
    "manha": datetime(2026, 12, 15, 10, 0, tzinfo=SP),
    "tarde": TUESDAY_AFTERNOON,
    "fechada": datetime(2026, 12, 15, 19, 0, tzinfo=SP),
    "domingo": datetime(2026, 12, 20, 10, 0, tzinfo=SP),
}


def _all_states_world():
    from django.utils import timezone
    from shopman.stockman import stock
    from shopman.stockman.services.scope import STARTED_BATCH

    from config.management.commands.seed import apply_storefront_state

    vitrine, listing = _world()
    today = timezone.localdate()
    for sku in STATES:
        ready_from = {"TARDE": "17:00", "AMANHA": "15:00", "FORNO": "07:00"}.get(sku)
        _product(listing, sku, ready_from=ready_from)
        if sku in ("PRONTO", "TARDE", "ULTIMAS"):
            stock.receive(Decimal("20"), sku=sku, position=vitrine, reason="prateleira")
    apply_storefront_state("low_stock", "ULTIMAS", vitrine=vitrine)
    apply_storefront_state("planned", "AMANHA", vitrine=vitrine)
    apply_storefront_state("sold_out", "ESGOTADO", vitrine=vitrine)
    apply_storefront_state("paused", "PAUSADO", vitrine=vitrine)
    stock.receive(
        Decimal("10"), sku="FORNO", position=vitrine, batch=STARTED_BATCH,
        target_date=today, reason="fornada de hoje no forno",
    )
    stock.receive(
        Decimal("10"), sku="FORNO", position=vitrine,
        target_date=today + timedelta(days=1), reason="fornada de amanhã",
    )


def two_facts(projection: dict) -> list[str]:
    """O que a tela diria de contraditório sobre UM item, lido da projection.

    O selo do card e da ficha sai de ``availability`` (+ promessa, ``tileBadge``);
    a linha da loja ("Disponível hoje na ...", ``pickupStoreLines``) e o botão
    ("Adicionar" × "Encomendar para amanhã") saem da promessa. Os pares abaixo
    são os que dizem duas coisas ao mesmo tempo.
    """
    availability = projection["availability"]
    promise = projection.get("promise")
    today = promise is not None and promise["day_label"] == "hoje"
    problems = []
    if availability == "planned_ok" and today:
        problems.append(f"selo '{projection['availability_label']}' com a promessa de hoje ({promise['text']})")
    if availability == "unavailable" and promise is not None:
        problems.append(f"'Indisponível' com a promessa '{promise['text']}'")
    if promise is not None and not projection["can_add_to_cart"]:
        problems.append(f"promessa '{promise['text']}' sem o botão de pôr na sacola")
    return problems


def _cart_line(client, sku: str) -> dict | None:
    resp = client.put(f"/api/v1/cart/skus/{sku}/", data=json.dumps({"qty": 1}), content_type="application/json")
    if resp.status_code not in (200, 201):
        return None
    cart = client.get("/api/v1/storefront/cart/").json()["cart"]
    lines = [item for item in cart["items"] if item["sku"] == sku]
    return lines[0] if lines else None


@pytest.mark.django_db
@pytest.mark.channels("web")
@pytest.mark.parametrize("moment", list(MASS_CLOCKS))
def test_nenhum_item_diz_dois_estados_em_nenhuma_tela(moment):
    """A trava em massa (DEV-2026-1235): todo estado × todo relógio, sem produto a produto.

    Para cada SKU: o card do cardápio (que a busca também lê) e a ficha dizem o
    mesmo estado e a mesma promessa, e nenhum dos dois diz dois estados; a linha
    da sacola repete o dia da promessa e só fala de fila quando não há promessa.
    """
    from django.core.cache import cache
    from django.test import Client

    cache.clear()
    problems: dict[str, list[str]] = {}
    with _frozen(MASS_CLOCKS[moment]):
        _all_states_world()
        client = Client()
        menu = client.get("/api/v1/storefront/menu/").json()["catalog"]
        cards = {item["sku"]: item for item in menu["items"]}
        for sku in STATES:
            card, detail = cards[sku], _detail(client, sku)
            found = [f"card: {p}" for p in two_facts(card)] + [f"ficha: {p}" for p in two_facts(detail)]
            for key in ("availability", "promise", "can_add_to_cart"):
                if card.get(key) != detail.get(key):
                    found.append(f"card e ficha divergem em {key}: {card.get(key)!r} × {detail.get(key)!r}")
            if card["can_add_to_cart"]:
                line = _cart_line(Client(), sku)
                if line is None:
                    found.append("o card oferece, a sacola recusa")
                else:
                    if line.get("waitlist_notice") and line.get("promise"):
                        found.append(f"sacola: fila ('{line['waitlist_notice']}') com a promessa '{line['promise']['text']}'")
                    line_day = (line.get("promise") or {}).get("date")
                    card_day = (card.get("promise") or {}).get("date")
                    if line_day != card_day:
                        found.append(f"sacola diz o dia {line_day}, o card diz {card_day}")
            if found:
                problems[f"{sku} ({STATES[sku]})"] = found

    assert not problems, json.dumps(problems, ensure_ascii=False, indent=2)


# ── a linha da sacola: fila só sem promessa ────────────────────────────────


def test_a_linha_em_espera_fala_de_fila_so_sem_promessa():
    """Sem promessa a fila é dita; com dia e hora, não (absorve DEV-2026-237)."""
    from shopman.storefront.presentation.cart import _present_line
    from shopman.storefront.presentation.promise import PromiseProjection
    from shopman.storefront.tests.test_ready_promise import _cart_line

    notice = "Envie o pedido para garantir a sua prioridade."
    waiting = _cart_line(is_awaiting_confirmation=True, planned_for_date="2026-12-16")
    promise = PromiseProjection("batch", "2026-12-16", "15:00", "amanhã, quarta", "Disponível amanhã, quarta, a partir das 15h")

    def said(line, line_promise) -> str:
        with patch("shopman.storefront.presentation.cart._line_promise", return_value=line_promise):
            try:
                item = _present_line(line, {}, waitlist_notice=notice)
            except TypeError as exc:  # a sacola antiga não sabia o aviso por linha
                raise AssertionError(f"a linha da sacola não recebe o aviso de fila: {exc}") from exc
        return getattr(item, "waitlist_notice", None)

    assert said(waiting, None) == notice
    assert said(waiting, promise) == ""
    assert said(_cart_line(), None) == ""
