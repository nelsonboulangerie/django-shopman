"""A loja que a conversa muda é a do site: a mesma porta, o mesmo valor, tudo ou nada, e um recibo por vaga."""

from __future__ import annotations

import json
import re
from datetime import timedelta
from decimal import Decimal
from itertools import permutations
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from django.db import connection, transaction
from django.test import Client
from django.utils import timezone
from shopman.offerman.models import Collection, ListingItem, Product
from shopman.orderman.models import Session
from shopman.stockman import stock
from shopman.stockman.models import Hold, Quant

from shopman.shop.conversational.kernel.contracts import Answer, Call, Inbound, Party, Profile, Say
from shopman.shop.conversational.kernel.contracts import Conversation as Talk
from shopman.shop.conversational.kernel.turn import turn
from shopman.shop.models import Conversation, ConversationBinding, DeliveryDistanceBand, DeliveryZone
from shopman.shop.policies import checkout_requirements as requirements
from shopman.shop.policies import order_payment, preorder_date, slot_choice
from shopman.shop.policies.checkout_requirements import Requirement
from shopman.shop.services import attributes, cep_lookup, fulfillment_window, geocoding
from shopman.shop.services import cart as carts
from shopman.shop.services.business_calendar import DAY_ORDER
from shopman.shop.services.delivery_fiscal_identity import join_words
from shopman.storefront.conversation import acting, reading
from shopman.storefront.conversation.acting import ShopStore
from shopman.storefront.presentation.cart import build_cart
from shopman.storefront.presentation.promise import PromiseProjection
from shopman.storefront.tests.conversation.test_reading import (
    PLANTED,
    _day,
    _in,
    _money,
    _options,
    _said,
    _table,
)
from shopman.storefront.tests.e2e import _journey as journey

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock", "atlas")]

KITCHEN = "A cozinha é compartilhada, e pode haver contato."
STREET = {"route": "Rua Goiás", "neighborhood": "Centro", "city": "Londrina", "state_code": "PR", "postal_code": "86010-000"}


class _Google:
    """A resposta da rede do mapa, e só ela: a memória e o resto do serviço são os de verdade."""

    def __init__(self, text):
        said = {**STREET, "street_number": "45" if "45" in text else ""}
        lat, lng = -23.31, -51.16
        if "Rua Bahia" in text and "Londrina" not in text:        # sem a cidade, a primeira é a de longe
            said |= {"route": "Rua da Bahia", "neighborhood": "Lourdes", "city": "Belo Horizonte", "state_code": "MG", "postal_code": "30160-011"}
            lat, lng = -19.92, -43.94
        elif "Rua Belo Horizonte" in text and "Londrina" not in text:
            said |= {"route": "Rua Belo Horizonte", "city": "Belo Horizonte", "state_code": "MG", "postal_code": "30000-000"}
        elif text == "Bahia 45":        # o estado, sem rua nem cidade
            said |= dict.fromkeys(("route", "street_number", "neighborhood", "city", "postal_code"), "") | {"state_code": "BA"}
        elif text.startswith("Bahia 45"):
            said |= {"route": "Rua Bahia"}
        elif "Rua Bahia" in text or "Rua Belo Horizonte" in text:
            said |= {"route": text.split(",")[0]}
        elif "perto da praça" in text or "Rua Só De Longe" in text and "Londrina" in text:        # acha a cidade, e nenhuma rua
            said |= {"route": "", "street_number": "", "neighborhood": "", "postal_code": ""}
        elif "Rua Só De Longe" in text:
            said |= {"route": "Rua Só De Longe", "city": "Recife", "state_code": "PE", "postal_code": "50000-000"}
            lat, lng = -8.05, -34.9
        kinds = {"route": "route", "street_number": "street_number", "neighborhood": "sublocality", "city": "locality",
                 "state_code": "administrative_area_level_1", "postal_code": "postal_code"}
        parts = [{"types": [kind], "long_name": said[key], "short_name": said[key]} for key, kind in kinds.items() if said[key]]
        found = [{"address_components": parts, "geometry": {"location": {"lat": lat, "lng": lng}}, "place_id": "p"}]
        self.body = {"status": "OK", "results": [] if "Lugar Nenhum" in text else found}

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        return False

    def read(self):
        return json.dumps(self.body).encode()


@pytest.fixture
def atlas(monkeypatch):
    """O mapa e o CEP de mentira. Chamados com a sacola trancada, reprovam no fim (o serviço engole exceção): dentro do
    teste, a trava é um savepoint."""
    asked, locked = [], []

    def network(request, timeout):
        query = parse_qs(urlparse(request.full_url).query)
        asked.append((query.get("address") or query["latlng"])[0])
        locked.extend(asked[-1:] if connection.savepoint_ids else [])
        if "Mapa Fora" in asked[-1]:
            raise OSError("o mapa caiu")
        return _Google(asked[-1])

    def postal(cep):
        asked.append(cep)
        locked.extend(asked[-1:] if connection.savepoint_ids else [])
        return cep_lookup.CepAddress(route=STREET["route"], neighborhood=STREET["neighborhood"], city=STREET["city"], state_code="PR",
                                     postal_code=STREET["postal_code"], formatted_address="Rua Goiás, Centro, Londrina/PR")

    monkeypatch.setattr(geocoding, "server_api_key", lambda: "de-mentira")
    monkeypatch.setattr(geocoding.urllib.request, "urlopen", network)
    monkeypatch.setattr(cep_lookup, "lookup_cep", postal)
    yield asked
    assert locked == [], "chamada lá fora com a sacola trancada"


def put(sku, qty, **choices):
    return Call(f"put:{sku}", {"total_in_cart": qty, **choices}) if choices else Call("put", {"sku": sku, "total_in_cart": qty})


def receive(**said):
    return Call("receive", {**dict.fromkeys(("mode", "day", "time", "place", "pay"), ""), **said})


def avoid(about, whose="", words=""):
    return Call("allergy", {"about": about, "whose": whose, "words": words})


def forget(noted):
    return Call("forget_allergy", {"noted": noted})


def where(text="", number="", complement="", neighborhood=""):
    return Call("address", {"text": text, "number": number, "neighborhood": neighborhood, "complement": complement})


def act(world, *change, slot="m1:1", assurance="verified", rev=0):
    change = change[0] if isinstance(change[0], Answer) else change
    return ShopStore().act(Party(str(world.talk.pk), assurance, rev), change, slot=slot)


def look(world, ref="", assurance="verified", **args):
    return ShopStore().look(Party(str(world.talk.pk), assurance, 0), ref, args)


def cart(world) -> Session:
    return Session.objects.get(session_key=Conversation.objects.get(pk=world.talk.pk).session_key)


def items(session) -> dict[str, int]:
    return {line["name"]: int(line["qty"]) for line in session.items if line["sku"] != "__DELIVERY_FEE__"}


def state(world) -> tuple:
    session = cart(world)
    holds = sorted(Hold.objects.values_list("pk", "sku", "quantity", "target_date", "status"))
    return session.items, session.data, session.rev, holds, Conversation.objects.get(pk=world.talk.pk).flags


# ── prova 1: uma vaga, uma mudança ───────────────────────────────────────────


def test_the_same_slot_changes_once_and_answers_the_same_receipt(world):
    first = act(world, put("PAO", 3))
    after = state(world)
    assert first.state == "applied" and first.block.text.startswith("Agora são 3 × Pão de campanha, e o total é ")
    assert act(world, put("PAO", 9), slot="m1:1") == first and state(world) == after
    assert act(world, put("PAO", 4), slot="m1:2").state == "applied" and items(cart(world)) == {"Pão de campanha": 4}


def test_a_fall_between_the_change_and_the_receipt_leaves_nothing_behind(world, monkeypatch):
    before = state(world)
    save = Conversation.save

    def falls(self, *args, **kwargs):
        raise RuntimeError("queda")

    monkeypatch.setattr(Conversation, "save", falls)
    assert act(world, put("PAO", 3)).state == "unknown" and state(world) == before
    monkeypatch.setattr(Conversation, "save", save)
    assert act(world, put("PAO", 3)).state == "applied" and items(cart(world)) == {"Pão de campanha": 3}


def test_a_stale_copy_of_the_conversation_does_not_erase_receipts(world, monkeypatch):
    """Quem grava lê ``flags`` de novo, com a conversa trancada: o que outro gravou entre a leitura e a trava fica."""
    act(world, put("PAO", 3))
    real = Conversation.objects.select_for_update

    def another_writer_first(*args, **kwargs):
        fresh = Conversation.objects.get(pk=world.talk.pk)
        Conversation.objects.filter(pk=fresh.pk).update(flags={**fresh.flags, "alerts": {"concierge_handoff": 7}})
        return real(*args, **kwargs)

    monkeypatch.setattr(Conversation.objects, "select_for_update", another_writer_first)
    act(world, put("PAO", 4), slot="m1:2")
    flags = Conversation.objects.get(pk=world.talk.pk).flags
    assert [kept[0] for kept in flags["receipts"]] == ["m1:1", "m1:2"] and flags["alerts"] == {"concierge_handoff": 7}


def test_a_turn_that_read_an_older_conversation_changes_nothing(world):
    before = state(world)
    Conversation.objects.filter(pk=world.talk.pk).update(turn_fence=4)
    receipt = act(world, put("PAO", 3), rev=3)
    assert receipt.state == "refused" and "Algo mudou" in receipt.block.text and state(world) == before
    Conversation.objects.filter(pk=world.talk.pk).update(state=Conversation.State.HANDOFF)
    assert act(world, put("PAO", 3), rev=4).state == "refused" and state(world) == before        # com a equipe, ninguém muda


# ── prova 2: tudo ou nada ────────────────────────────────────────────────────


@pytest.mark.parametrize("last", [
    lambda: put("FORA", 2), lambda: put("PAO", 500), lambda: receive(day=_in(400).isoformat()), lambda: receive(day="sábado"),
    lambda: where("Rua Lugar Nenhum, 1"), lambda: Call("note", {"about": "BOLO", "text": "fatiado"}),
])
def test_when_the_last_change_is_refused_nothing_changed(world, last):
    before = state(world)
    receipt = act(world, put("PAO", 5), Call("note", {"about": "PAO", "text": "bem assado"}), last())
    assert receipt.state == "refused" and receipt.block.text and state(world) == before
    assert act(world, put("PAO", 5)).state == "applied"        # a recusa não ocupou a vaga


def test_the_refusal_of_a_pack_counts_in_packs(world):
    journey.seed_bundle("PAO4", "Pão de campanha (pc. 4un.)", 9000, [(Product.objects.get(sku="PAO"), 4)],
                        collection=Collection.objects.get(ref="paes"))
    assert act(world, put("PAO4", 40)).block.text == "De Pão de campanha (pc. 4un.), consigo até 4 pacotes de 4."        # 20, menos os 2 da sacola


def test_the_refusal_says_what_is_possible(world):
    much, none = act(world, put("PAO", 500)), act(world, put("FORA", 1))
    assert much.block.text == "De Pão de campanha, consigo até 20 unidades."
    assert none.block.text == "Torta não está disponível agora." and "outro parecido" in none.block.read
    assert all("a sacola não mudou" in said.block.read for said in (much, none))        # quem lê isso é a IA
    late = act(world, receive(day=_in(400).isoformat()))
    assert "Data máxima" in late.block.text
    world.shop.defaults = {**(world.shop.defaults or {}), "closed_dates": [{"date": _in(3).isoformat(), "label": "Feriado"}]}
    world.shop.save()
    closed = act(world, receive(day=_in(3).isoformat())).block
    assert "Os próximos dias em que abrimos são " in closed.text and closed.text.endswith("Qual você prefere?") and "Escolha" not in closed.text


@pytest.fixture
def at(monkeypatch, world):
    """O relógio da loja numa hora de hoje: o da grade também, que o ``conftest`` prende às 8h. A loja fecha às 18h, e amanhã é feriado."""
    from shopman.shop.services import business_calendar

    world.shop.opening_hours = {day: {"open": "08:00", "close": "18:00"} for day in DAY_ORDER}
    world.shop.defaults = {**(world.shop.defaults or {}), "closed_dates": [{"date": _in(1).isoformat(), "label": "Feriado"}]}
    world.shop.save()
    slots = business_calendar.delivery_slots_for        # a do ``conftest``, que obedece a quem passa o relógio

    def tell(hour, minute):
        now = timezone.localtime().replace(hour=hour, minute=minute)
        monkeypatch.setattr("django.utils.timezone.now", lambda: now)
        monkeypatch.setattr(business_calendar, "delivery_slots_for", lambda day, *, now=None, shop=None: slots(day, now=now or timezone.now(), shop=shop))
    return tell


@pytest.mark.parametrize("hour, minute, wanted, offers", [(17, 35, 0, (2, 3, 4)), (17, 35, 1, (2, 3, 4)), (15, 10, 1, (0, 2, 3))])
def test_the_days_offered_are_only_the_ones_the_shop_still_takes(world, at, hour, minute, wanted, offers):
    """Treino r19, D1 e D2: "Não há mais horário para hoje. Os próximos dias em que abrimos são quarta, 30/12 (hoje)…". Na E4, às 15h10, hoje serve."""
    at(hour, minute)
    refused = act(world, receive(mode="pickup", day=_in(wanted).isoformat())).block.text
    assert refused.endswith(f"Os próximos dias em que abrimos são {join_words([_day(day) for day in offers])}. Qual você prefere?"), refused


def test_the_day_where_the_item_does_not_fit_is_not_offered_again(world):
    journey.seed_product("BRI", "Brioche", 1500, stock_qty=60, metadata={"ready_from": "15:00"})
    world.shop.defaults = {**(world.shop.defaults or {}), "closed_dates": [{"date": _in(1).isoformat(), "closed": False, "open": "09:00", "close": "13:00"}]}
    world.shop.save()
    act(world, receive(mode="pickup", day=_in(1).isoformat()))
    told = act(world, put("BRI", 1), receive(time="10:30"), slot="m2:1").block.text
    assert f"são {join_words([_day(day) for day in (0, 2, 3)])}. Qual" in told, told


def test_the_item_of_another_day_has_a_way_out(world):
    error = carts.CartDateMismatchError(sku="PAO", requested_qty=1, cart_date=_in(1), item_date=_in(0))
    text = acting._why(SimpleNamespace(cart=cart(world)), error).text
    assert text.startswith("Pão de campanha é para ") and text.endswith("Gostaria de mudar o dia da sacola?")


# ── prova 3: como as pessoas pedem ───────────────────────────────────────────


def test_swap_one_for_another(world):
    receipt = act(world, put("BOLO", 2), receive(day=_in(1).isoformat()), put("PAO", 0))
    assert receipt.state == "applied" and items(cart(world)) == {"Bolo de fubá": 2}
    assert receipt.block.text.startswith("Tirei 2 × Pão de campanha, coloquei 2 × Bolo de fubá. Fica para ")


def test_it_is_two_and_not_three(world):
    act(world, put("PAO", 3))
    assert "Agora são 2 × Pão" in act(world, put("PAO", 2), slot="m2:1").block.text and items(cart(world)) == {"Pão de campanha": 2}


def test_two_more_with_three_in_the_cart_is_five(world):
    """O nome diz que é o total, e a mesa diz quanto já há, também quando a IA acabou de consultar o item."""
    act(world, put("PAO", 3))
    seen = []

    class Script:
        def step(self, table):
            seen.append(table)
            if len(seen) == 1:
                return (Call("product", {"sku": "PAO"}),)
            if len(seen) == 2:
                already = re.search(r"^Na sacola, (\d+) Pão de campanha", "\n".join(table.views), re.M)
                return (Call("put", {"sku": "PAO", "total_in_cart": int(already[1]) + 2}),)
            return Say(("Pronto.",))

    class Shelf:
        def load(self, key):
            return Talk(0, "auto", (Inbound("t1", timezone.now(), "text", "mais 2 pães"),), "", None, "", (), "verified", ())

        def save(self, rev, consumed, out, record):
            assert not record.failures

    turn(str(world.talk.pk), store=ShopStore(), model=Script(), shelf=Shelf(), clock=timezone.now, checks=(), readers=(),
         profile=Profile(max_steps=4, deadline_s=20, settle_s=3, fallback="Tive um tropeço aqui."))
    offers = {offer.ref: offer for offer in seen[1].offers}
    assert offers["put"].args.keys() == {"sku", "total_in_cart"} and "contando os que já estão" in offers["put"].what
    assert items(cart(world)) == {"Pão de campanha": 5} and "Na sacola, 5 Pão de campanha" in "\n".join(seen[2].views)


def test_two_requests_of_the_same_kind_are_one(world):
    """A segunda apagava a primeira, e o recibo dizia que deu certo."""
    act(world, receive(mode="pickup"))
    receipt = act(world, receive(day=_in(1).isoformat()), receive(pay="pix"), slot="m2:1")
    data = cart(world).data
    assert receipt.state == "applied" and data["delivery_date"] == _in(1).isoformat() and data["payment"] == {"method": "pix"}
    act(world, where("Rua Goiás"), slot="m3:1")
    act(world, where(number="45"), where(complement="apto 12"), slot="m4:1")
    assert {"street_number": "45", "complement": "apto 12"}.items() <= cart(world).data["delivery_address_structured"].items()


@pytest.mark.parametrize("change", [
    lambda: (receive(day=_in(1).isoformat()), receive(day=_in(2).isoformat())), lambda: (receive(mode="pickup"), where("Rua Goiás, 45")),
    lambda: (put("PAO", 2),),        # e cinco, no mesmo passo: valia o último
])
def test_two_answers_for_the_same_thing_change_nothing(world, change):
    before = state(world)
    receipt = act(world, *change(), put("PAO", 5))
    assert receipt.state == "refused" and "duas respostas" in receipt.block.text and state(world) == before


def test_tomorrow_without_the_item_that_does_not_go(world):
    journey.seed_product("CAFE", "Café coado", 800, stock_qty=5)
    Product.objects.filter(sku="CAFE").update(shelf_life_days=0)
    act(world, put("CAFE", 1))
    day = receive(day=_in(1).isoformat())
    refused = act(world, day, slot="m2:1")
    assert refused.state == "refused" and "Café coado" in refused.block.text and not cart(world).data.get("delivery_date")
    assert act(world, day, put("BOLO", 1), put("PAO", 0), put("CAFE", 0), slot="m2:1").state == "applied"
    assert items(cart(world)) == {"Bolo de fubá": 1} and cart(world).data["delivery_date"] == _in(1).isoformat()


@pytest.fixture
def few_today(world):
    """Hoje há 20 pães e 20 tortas, amanhã há de sobra, e o café só existe hoje."""
    journey.seed_product("CAFE", "Café coado", 800, stock_qty=5)
    journey.seed_product("TORTA", TART, 4000, stock_qty=20)
    Product.objects.filter(sku__in=("PAO", "TORTA", "CAFE")).update(shelf_life_days=0)        # o de hoje não serve amanhã
    act(world, put("PAO", 0), slot="f0:1")
    for product in Product.objects.filter(sku__in=("PAO", "TORTA")):
        ready = Quant.objects.get(sku=product.sku)
        Quant.objects.filter(pk=ready.pk).update(_quantity=20, _allow_quantity_update=True)
        stock.plan(Decimal("60"), product, _in(1), position=ready.position)
    return world


def _any_order(world, *change):
    """O passo em todas as ordens, cada uma da mesma sacola: o resultado é um só."""
    ends = []
    for at, calls in enumerate(permutations(change)):
        mark = transaction.savepoint()
        receipt = act(world, *calls, slot=f"o{at}:1")
        ends.append((receipt.state, receipt.block.text if receipt.state == "refused" else "", items(cart(world)), cart(world).data.get("delivery_date")))
        transaction.savepoint_rollback(mark)
    assert all(end == ends[0] for end in ends), ends
    return ends[0]


TODAY, TOMORROW = (lambda: receive(day=_in(0).isoformat())), (lambda: receive(day=_in(1).isoformat()))
BREAD, TART = "Pão de campanha", "Torta de limão"


@pytest.mark.parametrize("had, change, left", [
    ((put("PAO", 40), TOMORROW), (TODAY, put("PAO", 2)), {BREAD: 2}),        # "melhor hoje, dois"
    ((put("PAO", 2), TODAY), (TOMORROW, put("PAO", 40)), {BREAD: 40}),        # hoje não daria
    ((put("PAO", 40), TOMORROW), (TODAY, put("PAO", 0), put("TORTA", 3)), {TART: 3}),
    ((put("PAO", 2), put("CAFE", 1), TODAY), (TOMORROW, put("CAFE", 0), put("PAO", 40)), {BREAD: 40}),        # o café não existe amanhã
    ((put("PAO", 40), put("TORTA", 2), TOMORROW), (TODAY, put("PAO", 5), put("TORTA", 20)), {BREAD: 5, TART: 20}),
])
def test_the_new_day_is_checked_with_what_the_cart_will_have(few_today, had, change, left):
    """Ataque de 30/12: com 40 na sacola, "melhor hoje, 2 pães" era recusado pelos 40. O que se confere é o resultado."""
    had, change = ([one() if callable(one) else one for one in calls] for calls in (had, change))
    assert act(few_today, *had).state == "applied"
    state_, said, bag, day = _any_order(few_today, *change)
    wanted = next(call.args["day"] for call in change if call.offer == "receive")
    assert (state_, bag, day) == ("applied", left, wanted), said


@pytest.mark.parametrize("change", [
    (TODAY, put("PAO", 25)), (TODAY, put("PAO", 2), put("TORTA", 21)), (TODAY, put("PAO", 2), put("PAO", 3)),
])
def test_a_step_that_does_not_fit_the_new_day_changes_nothing(few_today, change):
    act(few_today, put("PAO", 40), TOMORROW())
    before = cart(few_today).data.get("delivery_date")
    state_, text, bag, day = _any_order(few_today, *(one() if callable(one) else one for one in change))
    assert (state_, bag, day) == ("refused", {BREAD: 40}, before) and text


def test_the_day_that_has_less_says_how_many(world):
    """Compra r1, c27: "não está disponível para sábado" com 28 no sábado e 30 na sacola."""
    journey.seed_product("GEL", "Geleia", 1500, stock_qty=5)
    Product.objects.filter(sku__in=("PAO", "GEL")).update(shelf_life_days=None)
    act(world, put("PAO", 3), put("GEL", 2))
    act(world, receive(day=_in(1).isoformat()), slot="m2:1")
    before = state(world)
    Quant.objects.filter(sku="PAO").update(_quantity=2, _allow_quantity_update=True)
    refused = act(world, receive(day=_in(2).isoformat()), slot="m3:1")
    say = reading._label(_in(2))
    assert state(world) == before and refused.block.text == (
        f"Para {say}, consigo até 2 Pão de campanha. Gostaria de diminuir a quantidade, seguir para {say}, sem esse item ou deixar a sacola como está?")
    Quant.objects.filter(sku="GEL").update(_quantity=0, _allow_quantity_update=True)
    refused = act(world, receive(day=_in(2).isoformat()), slot="m4:1").block.text
    assert refused.startswith(f"Pão de campanha e Geleia não estão disponíveis na quantidade pedida para {say}. Consigo até 2 Pão de campanha.")


@pytest.mark.parametrize("change", [lambda: where("Rua Lugar Nenhum, 1"), lambda: where(number="45")])
def test_the_house_asks_for_the_address_once_in_a_message(world, change):
    """Compra r1, c23: a recusa pedia o endereço, e a pergunta de pé o pedia de novo."""
    Session.objects.update(data={**cart(world).data, "fulfillment_type": "pickup", "delivery_address_structured": {}})
    refused = act(world, change())
    assert refused.block.text.endswith(f". {reading.WHERE_AGAIN}") and look(world).ask is None        # ninguém mais o pede
    act(world, receive(mode="delivery"), slot="m2:1")
    assert "Pode escrever" not in act(world, change(), slot="m3:1").block.text and look(world).ask        # a pergunta de pé o pede


@pytest.fixture
def in_londrina(world):
    """A cidade e o ponto são os da loja, no cadastro dela."""
    world.shop.city, world.shop.state_code, world.shop.latitude, world.shop.longitude = "Londrina", "PR", -23.3348384, -51.1673157
    world.shop.save()


@pytest.mark.parametrize(("text", "city", "asked"), [
    ("Rua Bahia", "Londrina", ["Rua Bahia", "Rua Bahia, Londrina/PR"]),        # não disse a cidade: é a da loja
    ("Bahia 45", "Londrina", ["Bahia 45", "Bahia 45, Londrina/PR"]),        # o mapa achou o estado
    ("Rua Belo Horizonte", "Londrina", ["Rua Belo Horizonte", "Rua Belo Horizonte, Londrina/PR"]),        # o nome da rua não é a cidade
    ("Rua Bahia, Belo Horizonte", "Belo Horizonte", ["Rua Bahia, Belo Horizonte"]),        # disse: é a que ela disse
    ("Rua Bahia, cep 30160-011", "Belo Horizonte", ["Rua Bahia, cep 30160-011"]),        # o CEP também diz
])
def test_the_street_is_the_one_of_the_city_of_the_shop(world, atlas, in_londrina, text, city, asked):
    act(world, where(text))
    assert cart(world).data["delivery_address_structured"]["city"] == city and atlas == asked


@pytest.mark.parametrize("text", ["perto da praça", "Rua Só De Longe"])
def test_what_has_no_street_here_is_not_an_address(world, in_londrina, text):
    before = state(world)
    refused = act(world, where(text))
    assert refused.block.text.startswith("Não encontrei esse endereço no mapa.") and state(world) == before


def test_the_neighborhood_is_said_once(world, atlas):
    """Compra r1, c25 e c04: sem onde dizer o bairro, a IA o mandou como complemento."""
    act(world, where("Rua Goiás", number="45", complement="centro"))
    data = cart(world).data["delivery_address_structured"]
    assert data["formatted_address"] == "Rua Goiás, 45 - Centro, Londrina - PR, CEP 86010-000" and "complement" not in data
    act(world, where(neighborhood="CENTRO", complement="apto 12"), slot="m2:1")
    assert cart(world).data["delivery_address"] == "Rua Goiás, 45 - apto 12 - Centro, Londrina - PR, CEP 86010-000"
    done = act(world, where(neighborhood="Bela Suíça"), slot="m3:1")
    assert done.block.text.startswith("Anotei o endereço da entrega: bairro Bela Suíça.") and "- Bela Suíça, Londrina" in cart(world).data["delivery_address"]


def test_the_address_is_completed_part_by_part(world, atlas):
    act(world, where("Rua Goiás"))
    root = look(world)        # a rua vale sem o número; o que falta se diz uma vez, e a taxa também
    assert _said(root, "Entrega da sacola").startswith("do endereço, só falta o número") and "dependem do endereço" not in root.read
    act(world, where(number="45"), slot="m2:1")
    done = act(world, where(complement="apto 12"), slot="m3:1")
    data = cart(world).data
    assert data["delivery_address"] == "Rua Goiás, 45 - apto 12 - Centro, Londrina - PR, CEP 86010-000"
    assert data["delivery_address_structured"]["latitude"] and done.block.text == "Anotei o endereço da entrega: apto 12."
    assert "Goiás" not in done.block.read and "Goiás" not in _table(look(world))
    assert len(atlas) == 2        # a rua e o número; o complemento não muda o lugar


@pytest.mark.parametrize("again", [
    {"neighborhood": "centro"}, {"neighborhood": "CÊNTRO"}, {"number": "45", "neighborhood": "centro"}, {"text": "Rua Goiás", "number": "45"},
])
def test_an_address_that_did_not_change_is_not_noted_again(world, atlas, again):
    """Treino, k04: "centro", com o bairro já lá, dava "Anotei o endereço da entrega", e a IA pedia de novo o que já tinha."""
    act(world, where("Rua Goiás", number="45"))
    before = cart(world).data["delivery_address"]
    done = act(world, where(**again), slot="m2:1")
    assert done.block.text == done.block.read == "O endereço já estava assim: nada mudou." and cart(world).data["delivery_address"] == before
    both = act(world, where(**again), put("PAO", 3), slot="m3:1").block.text        # ao lado de uma mudança, só o que é verdade dela
    assert both.startswith("O endereço já estava assim. Agora são 3 × Pão de campanha, e o total é") and "nada mudou" not in both
    act(world, receive(mode="pickup"), slot="m4:1")
    assert "nada mudou" not in act(world, where(**again), slot="m5:1").block.text        # voltou a ser entrega


def test_no_complement_is_an_answer_and_changes_the_address(world, atlas):
    act(world, where("Rua Goiás", number="45"))
    assert "nada mudou" not in act(world, where(complement="sem complemento"), slot="m2:1").block.text
    assert act(world, where(complement="sem complemento"), slot="m3:1").block.text == "O endereço já estava assim: nada mudou."
    assert act(world, where(number="50"), slot="m4:1").block.text.startswith("Anotei o endereço da entrega: número 50.")


def test_the_postal_code_alone_is_an_address_to_complete(world, atlas):
    act(world, where("86010-000", number="45"))
    assert cart(world).data["delivery_address"].startswith("Rua Goiás, 45") and atlas[0] == "86010-000"


@pytest.mark.parametrize("said", ["86010-000", "cep 86010000", "CEP: 86010-000"])
def test_the_postal_code_is_said_once(world, said):
    act(world, where("Rua Goiás, 45"))
    text = act(world, where(said, number="50"), slot="m2:1").block.text
    assert text.startswith("Anotei o endereço da entrega: CEP 86010-000, número 50. ") and text.count("CEP") == 1


def test_a_postal_code_given_as_complement_is_the_postal_code(world):
    said = act(world, where("Rua Goiás, 45", complement="cep 86010-000")).block.text
    data = cart(world).data["delivery_address_structured"]
    assert said.lower().count("cep") == 1 and data["postal_code"] == "86010-000" and "complement" not in data


def test_today_is_a_day_too(world):
    """No site, trocar para hoje tira o dia da sacola e o formulário o manda no envio. Aqui não há formulário."""
    act(world, put("PAO", 1), receive(day=_in(0).isoformat(), mode="pickup"))
    assert cart(world).data["delivery_date"] == _in(0).isoformat()


# ── prova 5: quem não provou o número ────────────────────────────────────────


@pytest.mark.parametrize("assurance", ["anonymous", "transported"])
def test_who_did_not_prove_the_number_never_touches_the_cart_of_the_owner(world, assurance):
    owned = cart(world)
    before = (owned.items, owned.data, owned.rev)
    receipt = act(world, put("PAO", 1), assurance=assurance)
    mine = cart(world)
    assert receipt.state == "applied" and mine.pk != owned.pk and items(mine) == {"Pão de campanha": 1}
    assert not mine.data.get("customer") and not mine.handle_ref
    owned = Session.objects.get(pk=owned.pk)
    assert (owned.items, owned.data, owned.rev, owned.state) == (*before, "open")
    assert "Na sacola, 1 Pão" in look(world, assurance=assurance).read
    assert not any(value in receipt.block.text for value in PLANTED.values())


# ── prova 6: o valor é o do site ─────────────────────────────────────────────


def test_every_gesture_leaves_the_value_of_the_site(world):
    """Outra pessoa, no site, faz os mesmos gestos: a cada um, o total da conversa é o total dela."""
    other = Client()
    journey.authenticate(other, journey.make_customer(first_name="Outra", phone="+5543988887777"))
    journey.set_cart_qty(other, "PAO", 2)
    day = _in(1).isoformat()
    structured = {**STREET, "street_number": "45", "latitude": -23.31, "longitude": -51.16}
    gestures = [
        (put("PAO", 3), lambda: journey.set_cart_qty(other, "PAO", 3)),
        (receive(mode="pickup"), lambda: journey.checkout_draft(other, fulfillment_type="pickup")),
        (receive(day=day), lambda: other.put("/api/v1/cart/day/", {"date": day}, content_type="application/json")),
        (put("BOLO", 2), lambda: journey.set_cart_qty(other, "BOLO", 2)),
        (where("Rua Goiás, 45"), lambda: journey.checkout_draft(other, structured=structured)),
        (put("PAO", 0), lambda: journey.set_cart_qty(other, "PAO", 0)),
    ]
    before = ""
    for step, (mine, theirs) in enumerate(gestures):
        if step == 0:        # as duas sacolas começam iguais, com entrega
            journey.checkout_draft(other, structured=structured)
        receipt = act(world, mine, slot=f"m{step}:1")
        theirs()
        site = _money(other.get("/api/v1/storefront/cart/").json()["cart"]["grand_total_display"])
        assert receipt.state == "applied" and f"total {site}" in _said(look(world), "Sacola inteira"), (step, receipt)
        assert _money(receipt.block.text).count(f"o total é {site}") == (site != before), (step, receipt)        # só quando muda, e uma vez
        before = site


# ── prova 7: nada lá fora com a sacola trancada ──────────────────────────────


def _no_point(world, **where):
    """Um endereço que o site gravou sem ponto no mapa, fora de toda zona, numa loja com o próprio ponto."""
    world.shop.latitude, world.shop.longitude = -23.30, -51.15
    world.shop.formatted_address, world.shop.city, world.shop.state_code = "Rua da Loja, 1", "Londrina", "PR"
    world.shop.save()
    DeliveryDistanceBand.objects.create(shop=world.shop, max_distance_km=10, fee_q=900)
    session = cart(world)
    session.data = {**session.data, "delivery_address_structured": {
        **STREET, "postal_code": "87000-000", "neighborhood": "Longe", "street_number": "1", "formatted_address": "Rua Goiás, 1", **where}}
    session.save(update_fields=["data"])


def test_the_map_is_asked_before_the_cart_is_locked(world, atlas):
    _no_point(world)
    assert act(world, put("PAO", 3)).state == "applied" and atlas == ["Rua Goiás, 1"]
    assert cart(world).data["delivery_fee_q"] == 900        # a faixa da distância, com o mapa perguntado uma vez
    act(world, where("Rua Goiás, 45"), put("PAO", 1), slot="m2:1")
    assert atlas == ["Rua Goiás, 1", "Rua Goiás, 45"]


def test_going_to_pickup_with_another_quantity_never_asks_the_map(world, atlas):
    _no_point(world)
    receipt = act(world, receive(mode="pickup"), put("PAO", 3))
    assert receipt.state == "applied" and atlas == [] and "delivery_fee_q" not in cart(world).data


def test_when_the_map_is_down_the_fee_is_the_one_of_the_site(world, atlas):
    """O site cobra a taxa padrão da cidade da loja; a conversa recusava a mudança inteira."""
    _no_point(world, formatted_address="Rua Mapa Fora, 1")
    world.shop.defaults = {**(world.shop.defaults or {}), "rules": {**((world.shop.defaults or {}).get("rules") or {}), "default_delivery_fee_q": 1100}}
    world.shop.save()
    receipt = act(world, put("PAO", 3))
    assert receipt.state == "applied" and cart(world).data["delivery_fee_q"] == 1100


# ── o resto dos gestos ───────────────────────────────────────────────────────


@pytest.mark.parametrize("bread", [0, 2])
def test_who_says_where_hears_if_the_house_delivers_there(world, atlas, bread):
    """31/12: "vocês entregam na rua Sergipe 500?" só ouvia "Anotei o endereço", e quem escreve não tinha o fato."""
    act(world, put("PAO", bread))
    street = act(world, where("Rua Goiás"), slot="m2:1").block.text
    assert "Entregamos" not in street        # sem o número, ainda não se sabe
    text = _money(act(world, where(number="45"), slot="m3:1").block.text)
    assert text.startswith("Anotei o endereço da entrega: número 45. Entregamos nesse endereço. A taxa de entrega é R$ 6,00."), text
    assert cart(world).data["delivery_fee_q"] == 600        # a conta do site
    assert "Entregamos" not in act(world, where(complement="apto 12"), slot="m4:1").block.text        # é o mesmo lugar


def test_the_fee_that_depends_on_the_cart_waits_for_the_cart(world, atlas):
    world.shop.defaults = {**(world.shop.defaults or {}), "rules": {"free_delivery_above_q": 15000}}
    world.shop.save()
    act(world, put("PAO", 0))
    text = act(world, where("Rua Goiás, 45"), slot="m2:1").block.text
    assert "Entregamos nesse endereço." in text and "taxa" not in text
    assert "a taxa de entrega é R$ 6,00" in _money(act(world, put("PAO", 1), slot="m3:1").block.text).replace("A taxa", "a taxa")


def test_outside_the_area_is_said_with_the_cart_empty_too(world, atlas):
    act(world, put("PAO", 0))
    DeliveryZone.objects.all().delete()
    world.shop.latitude, world.shop.longitude = -23.30, -51.15
    world.shop.save()
    DeliveryDistanceBand.objects.create(shop=world.shop, max_distance_km=1, fee_q=900)
    text = act(world, where("Rua Goiás, 45"), slot="m2:1").block.text
    assert text.startswith("Esse endereço está fora da nossa área de entrega.") and "Anotei" not in text and "Entregamos" not in text


def test_an_ownerless_cart_of_another_conversation_does_not_open(world):
    other = Conversation.objects.create(phone="+5543911112222", channel_ref="web")
    session = cart(world)
    session.data = {**session.data, "customer": {}, "concierge": {"conversation_id": other.pk}}
    session.save(update_fields=["data"])
    assert "Sacola: vazia" in look(world).read
    act(world, put("BOLO", 1), receive(day=_in(1).isoformat()))
    assert cart(world).pk != session.pk and not (Session.objects.get(pk=session.pk).data["customer"])


@pytest.mark.parametrize("field, asks", acting.ASKS.items())
def test_no_order_of_the_screen_reaches_the_conversation(world, field, asks):
    """O que falta sai pelo campo, com qualquer frase do site. O que não vale guarda o motivo e perde a ordem."""
    texts = [text for module in (requirements, slot_choice, order_payment, preorder_date, fulfillment_window)
             for name, text in vars(module).items() if name.isupper() and isinstance(text, str) and text.endswith(".")]
    assert acting.spoken(Requirement(field, requirements.MISSING, "A frase que o site quiser."), {}) == asks
    assert acting.spoken(Requirement(field, requirements.INVALID, "Este horário já passou. Selecione um horário futuro."), {}) == f"Este horário já passou. {asks}"
    said = [acting.spoken(Requirement(field, requirements.INVALID, text), {}) for text in texts]
    assert len(said) > 9 and not [one for one in said if re.search(r"\b(Escolha|Selecione|canal)\b", one)], said


def test_a_day_that_has_passed_asks_for_another_at_the_end(world):
    act(world, receive(mode="pickup", day=_in(1).isoformat()))
    session = cart(world)
    session.data = {**session.data, "delivery_date": _in(-1).isoformat()}
    session.save(update_fields=["data"])
    assert act(world, put("BOLO", 1), slot="m2:1").block.text.endswith("O dia combinado já passou. Para quando você gostaria?")


def test_the_words_of_the_receipt(world, monkeypatch):
    monkeypatch.setattr("shopman.storefront.conversation.acting.conversation_payment_methods", lambda channel: ("card",))
    refused = act(world, receive(pay="pix"), slot="m3:1").block
    assert refused.text == "Como você prefere pagar?" and "próximos dias" not in refused.read        # o problema não é o dia
    monkeypatch.undo()
    gone = act(world, put("SUMIU", 1), slot="m4:1").block
    assert "SUMIU" not in gone.text + gone.read


def test_the_receipt_is_the_difference_and_only_it(world):
    """Uma vez, em frase inteira: o que não mudou não se repete."""
    journey.seed_product("CRO", "Croissant", 1300, stock_qty=60)
    Conversation.objects.filter(pk=world.talk.pk).update(session_key="")
    steps = [
        ([put("PAO", 1), put("CRO", 2)], "Coloquei 1 × Pão de campanha e 2 × Croissant na sua sacola, e o total é R$ 51,00. Previsto para hoje."),
        ([put("CRO", 3)], "Agora são 3 × Croissant, e o total é R$ 64,00."),
        ([put("CRO", 3)], ""),
        ([put("CRO", 1)], "Agora é 1 × Croissant, e o total é R$ 38,00."),
        ([put("CRO", 3)], "Agora são 3 × Croissant, e o total é R$ 64,00."),
        ([receive(mode="pickup")], "Fica para retirada."),
        ([receive(day=_in(1).isoformat())], f"Fica para {reading._label(_in(1))}. Disponível a partir das 9h."),
        ([put("BOLO", 1)], "Coloquei 1 × Bolo de fubá, e o total é R$ 73,60. Também disponível a partir das 9h."),
        ([put("BOLO", 0), receive(pay="pix")], "Tirei 1 × Bolo de fubá. Fica com pagamento Pix, e o total é R$ 64,00."),
        ([put("CRO", 0), put("PAO", 0)], "Tirei 1 × Pão de campanha e 3 × Croissant, e a sua sacola ficou vazia."),
    ]
    for number, (change, said) in enumerate(steps):
        assert _money(act(world, *change, slot=f"m{number}:1").block.text) == said


def test_the_hour_is_said_in_a_sentence_and_the_label_of_the_site_stays(world):
    """Treino r15, 22 conversas: "Fica 15h às 15h30." soava cortado. O resumo segue com o rótulo do site."""
    act(world, put("PAO", 1), receive(mode="pickup", day=_in(0).isoformat()))
    said = [act(world, receive(time="15:00"), slot="m2:1").block.text]
    said.append(act(world, receive(day=_in(1).isoformat()), slot="m3:1").block.text)
    said.append(act(world, receive(day=_in(0).isoformat(), time="15:00", pay="pix"), slot="m5:1").block.text)
    assert said[0] == "Fica das 15h às 15h30." and said[1].startswith(f"Fica para {_day(1)}, a partir das 15h.") and ", das 15h às 15h30, com pagamento Pix" in said[2], said
    assert reading.terms(cart(world).data)[2] == "15h às 15h30"


def test_what_enters_always_says_when(world):
    """A hora do Pão não é a do Croissant: quem entra diz a sua, igual ou não. Quem só muda de quantidade não repete."""
    journey.seed_product("CRO", "Croissant", 1300, stock_qty=60)
    journey.seed_product("BRI", "Brioche", 1500, stock_qty=60, metadata={"ready_from": "12:00"})
    act(world, receive(day=_in(1).isoformat()))
    entered = act(world, put("PAO", 0), put("CRO", 2), slot="m2:1").block.text
    assert entered.startswith("Tirei 2 × Pão de campanha, coloquei 2 × Croissant") and entered.endswith(" Também disponível a partir das 9h.")
    assert "isponível" not in act(world, put("CRO", 3), slot="m3:1").block.text
    assert act(world, put("BRI", 1), slot="m4:1").block.text.endswith(" Disponível a partir das 12h (Brioche).")
    assert act(world, put("PAO", 1), slot="m5:1").block.text.endswith(" Também disponível a partir das 9h (Pão de campanha).")


def test_the_new_day_says_the_hour_that_changed(world):
    journey.seed_product("BRI", "Brioche", 1500, stock_qty=60, metadata={"ready_from": "15:00"})
    world.shop.opening_hours = {**world.shop.opening_hours, DAY_ORDER[_in(2).weekday()]: {"open": "11:00", "close": "19:00"}}
    world.shop.save()
    act(world, receive(day=_in(1).isoformat()))
    assert act(world, receive(day=_in(2).isoformat()), slot="m2:1").block.text == (
        f"Fica para {_day(2)}. Disponível a partir das 12h.")
    act(world, put("BRI", 1), receive(day=_in(1).isoformat()), slot="m3:1")        # com ele, um horário só, e é a casa que o põe
    assert act(world, receive(day=_in(2).isoformat()), slot="m4:1").block.text == f"Fica para {_day(2)}, a partir das 15h."


def test_available_is_said_once_in_the_sentence(world):
    journey.seed_product("CRO", "Croissant", 1300, stock_qty=60)
    journey.seed_product("BRI", "Brioche", 1500, stock_qty=60, metadata={"ready_from": "12:00"})
    act(world, put("PAO", 0), receive(day=_in(1).isoformat()))
    entered = act(world, put("CRO", 1), put("BRI", 1), slot="m2:1").block.text
    assert entered.endswith(" Disponível a partir das 9h (Croissant) e a partir das 12h (Brioche).")


def test_the_day_of_the_item_is_only_left_out_when_it_is_the_day_of_the_cart(world):
    promise = PromiseProjection("batch", "2026-12-31", "09:00", "amanhã, quinta", "Disponível amanhã, quinta, a partir das 9h")
    line = SimpleNamespace(promise=promise, planned_for_notice="")
    assert acting._when(line, {"delivery_date": "2026-12-31"}) == "disponível a partir das 9h"
    assert acting._when(line, {"delivery_date": "2026-12-30"}) == acting._when(line, {}) == "disponível amanhã, quinta, a partir das 9h"


def test_the_item_that_the_new_day_does_not_have_is_named(world):
    Product.objects.filter(sku="BOLO").update(shelf_life_days=0)
    act(world, put("BOLO", 1), receive(day=_in(1).isoformat()))
    before = state(world)
    refused = act(world, receive(day=_in(2).isoformat()), slot="m2:1")
    assert refused.state == "refused" and state(world) == before
    assert refused.block.text.startswith("Bolo de fubá não está disponível para ") and refused.block.text.endswith(
        f". Gostaria de seguir para {reading._label(_in(2))}, sem esse item ou deixar a sacola como está?")


@pytest.mark.parametrize("kind", ["delivery_minimum_q", "minimum_order_q"])
def test_the_table_says_what_counts_for_the_minimum(world, kind):
    """Treino, c14: "total R$ 21,00; faltam R$ 9,00" virou "a sacola está em 21, faltam 9 para 25". A taxa não conta."""
    world.shop.defaults = {**(world.shop.defaults or {}), "rules": {**((world.shop.defaults or {}).get("rules") or {}), kind: 9000}}
    world.shop.save()
    act(world, where("Rua Goiás, 45"))
    page = build_cart(channel_ref=world.talk.channel_ref, session=cart(world))
    short = page.minimum_order_progress or page.delivery_minimum_progress
    counted, fee = 9000 - short.remaining_q, page.grand_total_q - (9000 - short.remaining_q)
    assert fee > 0
    assert _said(look(world), "Pedido mínimo da sacola") == (
        f"contam só os itens, sem taxa nem cupom: {reading._money(counted)} de R$ 90,00; faltam {reading._money(short.remaining_q)}")
    assert "faltam" not in _said(look(world), "Sacola inteira")


def test_outside_the_area_the_cart_is_the_one_of_the_site(world):
    """Não se diz que anotou o que não serve. A sacola guarda o que a do site guarda, com a mesma marca de fora da área."""
    act(world, where("Rua Goiás, 45"))
    DeliveryZone.objects.all().delete()
    world.shop.latitude, world.shop.longitude = -23.30, -51.15
    world.shop.save()
    DeliveryDistanceBand.objects.create(shop=world.shop, max_distance_km=1, fee_q=900)
    text = act(world, where("Rua Goiás, 45", complement="casa 2"), slot="m2:1").block.text
    assert text == "Esse endereço está fora da nossa área de entrega. Gostaria de mandar outro endereço ou prefere a retirada?"
    mine = cart(world)
    other = Client()
    journey.authenticate(other, journey.make_customer(first_name="Outra", phone="+5543988887777"))
    journey.set_cart_qty(other, "PAO", 2)
    journey.checkout_draft(other, structured=mine.data["delivery_address_structured"])
    site = Session.objects.exclude(pk=mine.pk).get(state="open")
    places = [{**one.data["delivery_address_structured"], "is_verified": False} for one in (mine, site)]
    keys = ("fulfillment_type", "delivery_zone_error", "delivery_fee_q", "delivery_distance_km")
    assert site.data["delivery_zone_error"] is True
    assert places[0] == places[1] and [mine.data.get(key) for key in keys] == [site.data.get(key) for key in keys]
    assert "fora da área de entrega" in look(world).read


@pytest.mark.parametrize("made_of, answer", [
    ({"contains": ["leite"]}, "Bolo de fubá leva leite. Se preferir, eu troco, tiro da sacola ou chamo alguém da equipe para ajudar."),
    ({"may": ["leite"]}, "Bolo de fubá pode levar leite. Se preferir, eu troco, tiro da sacola ou chamo alguém da equipe para ajudar."),
    ({}, "Não sei dizer se Bolo de fubá leva leite. Se preferir, eu troco, tiro da sacola ou chamo alguém da equipe para ajudar."),
    ({"contains": ["glúten"]}, "A receita de Bolo de fubá não leva leite. A cozinha é compartilhada, e pode haver contato."),
])
def test_who_avoids_hears_about_the_item_when_it_enters(world, made_of, answer):
    cake = Product.objects.get(sku="BOLO")
    if "contains" in made_of:
        attributes.set(cake, "alergenos", made_of["contains"], source="manual", reviewed=True)
    if "may" in made_of:
        attributes.set_may_contain(cake, made_of["may"])
    act(world, avoid("leite"))
    first = act(world, receive(day=_in(1).isoformat()), put("BOLO", 1), slot="m2:1").block.text
    assert first.endswith(answer) and "Pão de campanha" not in first        # o que já estava, ela já ouviu
    assert "leite" not in act(world, put("BOLO", 2), slot="m3:1").block.text


def test_the_same_item_with_two_choices_is_two_lines(world):
    _options(("creme", 1, {"nata": ["leite"], "fruta": []}), ("extra", 0, {"ovo": ["ovos"]}))
    offer = next(offer for offer in look(world).offers if offer.ref == "put:PAO")
    assert offer.args["creme"] == {"enum": ["nata", "fruta"]} and offer.args["extra"] == {"enum": ["sem extra", "ovo"]}
    act(world, put("PAO", 0))
    act(world, put("PAO", 2, creme="nata", extra="ovo"), put("PAO", 1, creme="fruta", extra="sem extra"), slot="m2:1")
    assert sorted(items(cart(world)).values()) == [1, 2]
    assert act(world, put("PAO", 5), slot="m3:1").state == "refused"        # qual dos dois?
    act(world, put("PAO", 0, creme="nata", extra="ovo"), slot="m3:1")
    assert list(items(cart(world)).values()) == [1]
    act(world, put("PAO", 4, creme="fruta", extra="sem extra"), slot="m4:1")
    assert list(items(cart(world)).values()) == [4]


def test_only_the_choice_that_the_shop_requires_is_asked(world):
    """Treino r16, c28: "com salada ou sem salada?", a quem só pediu o ovo. O adicional é opcional no cadastro; o sabor, não."""
    _options(("creme", 1, {"nata": [], "fruta": []}), ("extra", 0, {"ovo": []}))
    told = next(offer for offer in look(world).offers if offer.ref == "put:PAO").what
    assert told.endswith("Zero tira. extra: só o que a pessoa pediu; o resto fica sem, e não se pergunta.") and "creme" not in told


def test_an_item_with_choices_only_enters_saying_them(world):
    """Treino r16, c28: "um croque monsieur com ovo frito" entrou pelo put sem o ovo, que virou observação: a cozinha lia, e o total não."""
    _options(("adicional", 0, {"ovo": ["ovos"]}))
    act(world, put("PAO", 0))
    offers = {offer.ref: offer for offer in look(world).offers}
    assert "PAO" not in offers["put"].args["sku"]["enum"] and "BOLO" in offers["put"].args["sku"]["enum"]
    assert offers["put:PAO"].args["adicional"] == {"enum": ["sem adicional", "ovo"]} and "put:BOLO" not in offers
    before = state(world)
    refused = act(world, put("PAO", 1), slot="m2:1")
    assert refused.state == "refused" and state(world) == before
    assert refused.block.text == "" and refused.block.read.endswith("put não diz as escolhas deste item. Peça put:PAO, que as diz.")
    act(world, put("PAO", 2, adicional="ovo"), slot="m2:1")
    assert "PAO" in next(offer for offer in look(world).offers if offer.ref == "put").args["sku"]["enum"]        # na sacola: diminui ou tira
    assert act(world, put("PAO", 3), slot="m3:1").state == "refused" and act(world, put("PAO", 1), slot="m3:1").state == "applied"
    assert act(world, put("PAO", 0), slot="m4:1").state == "applied" and "PAO" not in str(items(cart(world)))


def test_each_extra_says_with_or_without_what(world):
    _options(("adicionais", 0, {"ovo": ["ovos"], "salada": []}))
    product = Product.objects.get(sku="PAO")
    group = product.metadata["option_groups"][0]
    group["max"], group["options"][0]["label"], group["options"][1]["label"] = 2, "Ovo frito", "Salada"
    product.save(update_fields=["metadata"])
    offer = next(offer for offer in look(world).offers if offer.ref == "put:PAO")
    assert offer.args["adicionais_ovo"] == {"enum": ["com ovo frito", "sem ovo frito"]}
    assert offer.args["adicionais_salada"] == {"enum": ["com salada", "sem salada"]}
    act(world, put("PAO", 0), put("PAO", 1, adicionais_ovo="com ovo frito", adicionais_salada="sem salada"))
    assert [line.options_summary for line in build_cart(channel_ref="web", session=cart(world)).items] == ["+ Ovo frito"]


EGG, PLAIN = {"adicionais_ovo": "com ovo frito", "adicionais_salada": "sem salada"}, {
    "adicionais_ovo": "sem ovo frito", "adicionais_salada": "sem salada"}
FRIED, BARE = "Pão de campanha (+ Ovo frito)", "Pão de campanha"


def swap(how_many=1, which="", **choices):
    return Call("change:PAO", {**({"which": which} if which else {}), "how_many": how_many, **choices})


def _group(**changes) -> None:
    """O grupo de escolhas do Pão no cadastro, mexido depois."""
    product = Product.objects.get(sku="PAO")
    product.metadata["option_groups"][0] |= changes
    product.save(update_fields=["metadata"])


@pytest.fixture
def eggs(world):
    """Pães com ovo frito na sacola, e o que muda neles."""
    _options(("adicionais", 0, {"ovo": ["ovos"], "salada": []}))
    options = Product.objects.get(sku="PAO").metadata["option_groups"][0]["options"]
    _group(max=2, options=[{**one, "label": label} for one, label in zip(options, ("Ovo frito", "Salada"), strict=True)])
    act(world, put("PAO", 0), slot="e0:1")

    def fill(fried, plain=0, note=""):
        puts = [put("PAO", qty, **which) for qty, which in ((fried, EGG), (plain, PLAIN)) if qty]
        assert act(world, *puts, slot="e1:1").state == "applied"
        if note:
            assert act(world, Call("note", {"about": "PAO", "text": note}), slot="e2:1").state == "applied"
    return fill


def _notes(world) -> dict:
    return {line["name"]: (line.get("meta") or {}).get("notes", "") for line in cart(world).items if line["sku"] == "PAO"}


def test_better_without_the_egg_changes_the_line_and_keeps_the_note(world, eggs):
    eggs(1, note="bem passado")
    offer = next(offer for offer in look(world).offers if offer.ref == "change:PAO")
    assert FRIED in offer.what and [*offer.args] == ["how_many", *EGG] and set(offer.sets) == {*offer.args}
    told = act(world, swap(**PLAIN))
    assert told.block.text.startswith(f"Tirei 1 × {FRIED}, coloquei 1 × {BARE}, e o total é ")
    assert items(cart(world)) == {BARE: 1} and _notes(world) == {BARE: "bem passado"}
    after = state(world)
    assert act(world, swap(**PLAIN)) == told and state(world) == after        # a mesma vaga: o mesmo recibo
    assert act(world, swap(**PLAIN), slot="m2:1").block.read == "Já estava assim: nada mudou." and items(cart(world)) == {BARE: 1}


def test_of_two_equal_only_one_changes_and_the_turn_does_not_take_the_other(world, eggs):
    eggs(2, note="bem passado")
    act(world, swap(1, **PLAIN))
    assert items(cart(world)) == {FRIED: 1, BARE: 1} and _notes(world) == {FRIED: "bem passado", BARE: "bem passado"}
    twins = next(offer for offer in look(world).offers if offer.ref == "change:PAO")
    assert twins.args["which"] == {"enum": ["PAO: + Ovo frito", "PAO: sem escolhas"]} and set(twins.sets) == {*twins.args}        # a ref não muda


def test_the_change_that_meets_an_equal_line_adds_up(world, eggs):
    eggs(2, plain=3)
    assert act(world, swap(2, "PAO: + Ovo frito", **PLAIN)).state == "applied" and items(cart(world)) == {BARE: 5}


def test_two_lines_of_the_same_item_change_in_the_same_step(world, eggs):
    eggs(1, plain=2)
    act(world, swap(1, "PAO: + Ovo frito", **PLAIN), swap(2, "PAO: sem escolhas", **{**EGG, "adicionais_salada": "com salada"}))
    assert items(cart(world)) == {BARE: 1, "Pão de campanha (+ Ovo frito · + Salada)": 2}


@pytest.mark.parametrize("theirs, joined", [("cortado", "cortado; bem passado"), ("bem passado", "bem passado"), ("", "bem passado")])
def test_two_notes_become_one_and_none_is_lost(world, eggs, theirs, joined):
    eggs(1, plain=1)
    act(world, *(Call("note", {"about": about, "text": text}) for about, text in (
        ("PAO: + Ovo frito", "bem passado"), ("PAO: sem escolhas", theirs)) if text), slot="m0:1")
    told = act(world, swap(1, "PAO: + Ovo frito", **PLAIN)).block.text
    assert _notes(world) == {BARE: joined} and items(cart(world)) == {BARE: 2}
    assert (f"Anotei em {BARE}: {joined}." in told) is (";" in joined)        # a que mudou se diz


def test_notes_that_do_not_fit_together_are_refused_and_never_cut(world, eggs):
    eggs(1, plain=1)
    act(world, *(Call("note", {"about": about, "text": letter * 200}) for about, letter in (
        ("PAO: + Ovo frito", "a"), ("PAO: sem escolhas", "b"))), slot="m0:1")
    before = state(world)[0]
    refused = act(world, swap(1, "PAO: + Ovo frito", **PLAIN))
    assert refused.state == "refused" and "observações" in refused.block.text and refused.block.text.endswith("?") and state(world)[0] == before


def test_more_than_there_is_does_not_change(world, eggs):
    eggs(2)
    refused = act(world, swap(3, **PLAIN))
    assert refused.block.text == f"Na sua sacola há 2 × {FRIED}. Quantos você gostaria de mudar?" and items(cart(world)) == {FRIED: 2}


def test_the_last_ones_of_the_shop_also_change(world, eggs):
    """A loja solta antes de pôr: quem tem os últimos não disputa com ela mesma."""
    eggs(20)
    assert act(world, put("PAO", 1, **PLAIN)).state == "refused"
    assert act(world, swap(1, **PLAIN), slot="m2:1").state == "applied" and items(cart(world)) == {FRIED: 19, BARE: 1}


def test_quantity_day_and_change_fit_in_one_step(world, eggs):
    eggs(3)
    act(world, swap(1, **PLAIN), put("PAO", 2), receive(day=_in(1).isoformat()))
    assert items(cart(world)) == {FRIED: 1, BARE: 1} and cart(world).data["delivery_date"] == _in(1).isoformat()


def test_what_gets_smaller_makes_room_for_what_grows_in_any_order(world, eggs):
    """Há 20 pães, todos na sacola com ovo: "cinco com e dez sem" cabe, qualquer que seja o que se pede primeiro."""
    eggs(20)
    assert _any_order(world, put("PAO", 10, **PLAIN), put("PAO", 5, **EGG))[::2] == ("applied", {FRIED: 5, BARE: 10})


def test_a_choice_that_left_the_menu_can_leave_the_cart(world, eggs):
    eggs(2)
    egg, salad = Product.objects.get(sku="PAO").metadata["option_groups"][0]["options"]
    _group(options=[{**egg, "available": False}, salad])
    assert act(world, swap(1, **{**EGG, "adicionais_salada": "com salada"})).block.text == "Ovo frito não está disponível agora."
    assert act(world, swap(1, **PLAIN)).state == "applied" and items(cart(world)) == {FRIED: 1, BARE: 1}
    _group(max=1, options=[salad])        # apagada do cadastro
    assert act(world, swap(1, "PAO: + Ovo frito", adicionais="sem adicionais"), slot="m2:1").state == "applied" and items(cart(world)) == {BARE: 2}


def test_zero_of_what_is_not_there_is_not_said_to_be_done(world, eggs):
    eggs(1)
    before = state(world)[0]
    other = act(world, put("PAO", 0, **PLAIN))
    assert other.state == "refused" and other.block.text == f"Na sua sacola, esse item está assim: {FRIED}. Qual você gostaria de tirar?"
    none = act(world, put("BOLO", 0), slot="m0:1")        # "então tira" com o item só na conversa: o que se pede já é assim
    assert (none.state, none.block.text, none.block.read, none.moved) == ("applied", "", "Já estava assim: nada mudou.", False)
    assert state(world)[0] == before
    assert act(world, put("PAO", 0)).state == "applied" and items(cart(world)) == {}
    assert act(world, put("PAO", 0, **EGG), slot="m2:1").block.read == "Já estava assim: nada mudou."


def test_what_has_no_choices_has_no_change_to_make(world, eggs):
    eggs(1)
    act(world, put("BOLO", 1), receive(day=_in(1).isoformat()), slot="m2:1")
    root = look(world).offers
    assert [offer.ref for offer in root if offer.ref.startswith("change:")] == ["change:PAO"]
    assert "Trocar" not in next(offer for offer in look(world).offers if offer.ref == "put:PAO").what


def test_what_there_is_not_on_another_day_is_said_with_the_day(world):
    """Dito no dia que ela quer: "não está disponível agora" responde outra pergunta."""
    journey.seed_product("CAFE", "Café coado", 800, stock_qty=5)
    Product.objects.filter(sku="CAFE").update(is_sellable=False)
    said = f"Café coado não está disponível para {_day(3)}."
    day = receive(day=_in(3).isoformat())
    assert act(world, put("CAFE", 1), day).block.text == said        # o dia e o item no mesmo passo
    assert act(world, day, slot="m2:1").state == "applied" and act(world, put("CAFE", 1), slot="m3:1").block.text == said
    assert f"não está disponível para {_day(3)}" in _said(look(world, "menu", group="tudo", day=_in(3).isoformat()), f"Café coado, {_day(3)}")
    assert [reading.unavailable(day) for day in (None, _in(0), _in(3))] == [reading.UNAVAILABLE] * 2 + [f"não está disponível para {_day(3)}"]
    act(world, put("PAO", 0), receive(day=_in(0).isoformat()), slot="m4:1")
    assert act(world, put("CAFE", 1)).block.text == "Café coado não está disponível agora."


def loose(offers) -> list:
    """Os argumentos que aceitam um "sim" ou "não" que só a descrição explica."""
    return [(offer.ref, name) for offer in offers for name, rule in offer.args.items()
            if {str(value).strip().casefold() for value in rule.get("enum", ())} & {"sim", "não", "nao", "yes", "no", "true", "false"}]


def test_no_offer_has_a_loose_yes_or_no(world):
    """O valor diz sozinho o que significa: um "não" que só a descrição explica já anotou a alergia ao contrário."""
    test_each_extra_says_with_or_without_what(world)
    act(world, avoid("ovos"), Call("note", {"about": "pedido", "text": "sem sacola"}), slot="m2:1")
    offers = [*look(world).offers, *look(world, "product", sku="PAO").offers]
    assert {"put:PAO", "forget_allergy", "note"} <= {offer.ref for offer in offers}
    assert loose(offers) == []


def _site_picks(world, slot):
    """O horário escolhido na tela do site: a sacola o guarda, e hora dita não há."""
    session = cart(world)
    session.data = {**session.data, "delivery_time_slot": slot}
    session.save(update_fields=["data"])


@pytest.mark.parametrize("day, slot, told", [(0, "10:30-11:00", "10h30 às 11h"), (1, "slot-15", "a partir das 15h")])
def test_the_hour_picked_on_the_site_is_read_and_stays(world, day, slot, told):
    act(world, receive(mode="pickup", day=_in(day).isoformat()))
    _site_picks(world, slot)
    assert told in _said(look(world), "Recebimento da sacola") and "a pessoa" not in _said(look(world), "Recebimento da sacola")
    done = act(world, receive(day=_in(day).isoformat(), pay="pix"), slot="m2:1")
    assert cart(world).data["delivery_time_slot"] == slot and done.block.text == "Fica com pagamento Pix."


def test_a_new_day_drops_the_hour_of_the_site_that_it_does_not_have(world):
    act(world, receive(mode="pickup", day=_in(0).isoformat(), pay="pix"))
    _site_picks(world, journey.today_pickup_slot())
    receipt = act(world, receive(day=_in(1).isoformat()), slot="m2:1")
    assert receipt.state == "applied" and not cart(world).data["delivery_time_slot"] and "horário" in receipt.block.text.lower()
    assert "Horários que servem para a sacola" in look(world).read
    refused = act(world, receive(time="19:00"), slot="m3:1")
    assert refused.block.text == (f"Às 19h não conseguimos: nesse dia fechamos às 19h. Para {_day(1)}, com estes itens, temos: a partir das 9h, "
                                  "a partir das 12h e a partir das 15h. Qual horário você prefere?")
    assert refused.state == "refused" and refused.block.read == f"Recusado, a sacola não mudou: {refused.block.text}"        # a IA sabe o que a pessoa já leu


# ── a hora que a pessoa diz: a IA a repete, e quem acha o horário é a loja ────


def _told(world, hour, day=0, slot="m2:1", **more):
    return act(world, receive(day=_in(day).isoformat(), time=hour, **more), slot=slot)


@pytest.mark.parametrize("day, hour, slot", [
    (0, "15:00", "15:00-15:30"), (0, "15:20", "15:00-15:30"), (0, "18:30", "18:30-19:00"), (1, "15:00", "slot-15"), (1, "9:00", "slot-09"),
    (1, "10:30", "slot-09"), (1, "12:00", "slot-12"), (1, "18:59", "slot-15"),
])
def test_the_shop_finds_the_window_of_the_hour_said(world, day, hour, slot):
    """"Pode ser", depois de "Gostaria a partir das 15h?", chega como 15:00."""
    act(world, receive(mode="pickup"))
    assert _told(world, hour, day).state == "applied" and cart(world).data["delivery_time_slot"] == slot


@pytest.mark.parametrize("day, hour, why", [
    (0, "19:00", ": hoje fechamos às 19h"), (0, "20:30", ": hoje fechamos às 19h"), (0, "07:00", ": hoje abrimos às 8h"), (0, "08:00", ""),
    (1, "19:00", ": nesse dia fechamos às 19h"), (1, "21:00", ": nesse dia fechamos às 19h"), (1, "07:30", ": nesse dia abrimos às 8h"), (1, "08:00", ""),
])
def test_an_hour_outside_the_day_is_refused_with_why_and_the_rest_stays(world, day, hour, why):
    """Treino r19, F3: "às 19h", com a loja fechando às 18h, virou 17h30 com "às 19h" na observação, e ninguém recusou."""
    act(world, receive(mode="pickup"))
    told = _told(world, hour, day, pay="pix")
    said = f"Às {fulfillment_window.format_clock(acting.parse_clock(hour))} não conseguimos{why}. Para {_day(day)}, com estes itens, temos: "
    assert said in told.block.text and told.block.text.endswith(". Qual horário você prefere?"), told.block.text
    data = cart(world).data
    assert (data["delivery_time_slot"], data["payment"], data["delivery_date"]) == ("", {"method": "pix"}, _in(day).isoformat())
    assert not data["delivery_time_said"] and not data.get("order_notes")


@pytest.mark.parametrize("day, says", [(0, "hoje fechamos às 13h"), (1, "nesse dia fechamos às 13h")])
def test_the_closing_hour_is_the_one_of_that_day_with_its_exceptions(world, day, says):
    """O dia de horário especial fecha na hora dele, e não na da semana."""
    world.shop.defaults = {**world.shop.defaults, "closed_dates": [
        {"date": _in(day).isoformat(), "closed": False, "open": "09:00", "close": "13:00", "label": "Véspera"}]}
    world.shop.save()
    act(world, receive(mode="pickup"))
    assert f"Às 15h não conseguimos: {says}." in _told(world, "15:00", day).block.text


def test_the_hour_in_the_break_is_refused_with_the_shifts(world):
    world.shop.opening_hours = {day: {"open": "08:00", "close": "19:00", "breaks": [{"start": "12:00", "end": "13:00"}]} for day in DAY_ORDER}
    world.shop.save()
    act(world, receive(mode="pickup"))
    assert "Às 12h30 não conseguimos: nesse dia atendemos das 8h às 12h e 13h às 19h." in _told(world, "12:30", 1).block.text


@pytest.mark.parametrize("mode, said", [("pickup", "vem às 10h30"), ("delivery", "pediu por volta das 10h30")])
def test_the_exact_hour_is_noted_beside_the_window(world, mode, said):
    act(world, receive(mode=mode, day=_in(1).isoformat()))
    assert act(world, receive(time="10:30"), slot="m2:1").block.text == f"Fica a partir das 9h, e anotei que você {said}."
    assert f"a pessoa {said}" in _said(look(world), "Recebimento da sacola") and not cart(world).data.get("order_notes")
    other = act(world, receive(time="11:00"), slot="m3:1").block.text        # o horário é o mesmo, e a hora não
    assert other == f"Anotei que você {said.replace('10h30', '11h')}."
    assert act(world, receive(time="9:00"), slot="m4:1").state == "applied" and "a pessoa" not in _said(look(world), "Recebimento da sacola")


def test_the_exact_hour_before_the_item_is_ready_is_refused_as_ever(world):
    journey.seed_product("BRI", "Brioche", 1500, stock_qty=60, metadata={"ready_from": "15:00"})
    act(world, receive(mode="pickup", day=_in(1).isoformat()))
    told = act(world, put("BRI", 1), receive(time="10:30"), slot="m2:1")
    only = f"Brioche disponível a partir das 15h. Para {_day(1)}, com estes itens, só temos a partir das 15h. Gostaria desse horário?"
    assert told.block.text.endswith(f". {only}") and told.block.text.count("isponível") == 1, told.block.text        # o recibo do item não o repete
    assert not cart(world).data["delivery_time_slot"] and items(cart(world))["Brioche"] == 1
    assert act(world, receive(time="15:00"), slot="m3:1").block.text == "Fica a partir das 15h."        # "pode ser"


def test_the_receipt_still_says_when_each_item_is_ready_if_they_differ(world):
    """A lista de horários é da sacola inteira: quem está pronto antes, e quem a segura, só o recibo diz."""
    journey.seed_product("BRI", "Brioche", 1500, stock_qty=60, metadata={"ready_from": "15:00"})
    journey.seed_product("CRO", "Croissant", 1200, stock_qty=60)
    told = act(world, put("CRO", 1), put("BRI", 1), receive(mode="pickup", day=_in(1).isoformat(), time="19:00")).block.text
    assert "Disponível a partir das 9h (Pão de campanha e Croissant) e a partir das 15h (Brioche)." in told and told.endswith("Gostaria desse horário?"), told


def test_a_day_where_nothing_fits_asks_the_day_and_not_the_hour(world):
    journey.seed_product("BRI", "Brioche", 1500, stock_qty=60, metadata={"ready_from": "15:00"})
    world.shop.defaults = {**world.shop.defaults, "closed_dates": [{"date": _in(1).isoformat(), "closed": False, "open": "09:00", "close": "13:00"}]}
    world.shop.save()
    act(world, receive(mode="pickup", day=_in(1).isoformat()))
    told = act(world, put("BRI", 1), receive(time="10:30"), slot="m2:1").block.text
    assert told.endswith("Qual você prefere?") and told.count("?") == 1, told


def test_the_hour_said_before_the_day_waits_for_it(world):
    first = act(world, receive(mode="pickup", time="10:30")).block.text
    assert "e anotei que você vem às 10h30." in first and "a pessoa vem às 10h30" in look(world).read
    then = act(world, receive(day=_in(1).isoformat()), slot="m2:1").block.text
    assert cart(world).data["delivery_time_slot"] == "slot-09" and "a partir das 9h, e anotei que você vem às 10h30." in then, then


def test_the_hour_said_before_a_day_that_does_not_have_it_falls_with_why(world):
    act(world, receive(mode="pickup", time="19:00"))
    then = act(world, receive(day=_in(1).isoformat()), slot="m2:1")
    assert then.state == "applied" and "Às 19h não conseguimos: nesse dia fechamos às 19h." in then.block.text
    assert not cart(world).data["delivery_time_slot"] and "a pessoa" not in _said(look(world), "Recebimento da sacola")


def test_the_hour_said_goes_with_the_new_day(world):
    act(world, receive(mode="pickup", day=_in(0).isoformat(), time="15:20"))
    moved = act(world, receive(day=_in(1).isoformat()), slot="m2:1").block.text
    assert cart(world).data["delivery_time_slot"] == "slot-15" and "a partir das 15h, e anotei que você vem às 15h20." in moved, moved
    assert cart(world).data["delivery_time_said"] == {"time": "15:20", "date": _in(1).isoformat(), "slot": "slot-15"}


def test_the_hour_changed_on_the_site_leaves_the_said_one_behind(world):
    act(world, receive(mode="pickup", day=_in(1).isoformat(), time="10:30"))
    _site_picks(world, "slot-15")
    assert "a pessoa" not in _said(look(world), "Recebimento da sacola")
    act(world, receive(day=_in(1).isoformat(), pay="pix"), slot="m2:1")
    assert cart(world).data["delivery_time_slot"] == "slot-15"


def test_who_wants_it_now_gets_the_first_hour_there_is_by_the_clock_of_now(world, at):
    """31/12, na página: a casa ofereceu 15h30, 16h e 16h30, e o "pra já" chegou às 15h00, com as 15h30 já fora. Marcou 16h, sem contar."""
    at(14, 59)
    act(world, receive(mode="pickup", day=_in(0).isoformat()))
    assert "15h30 (até 16h)" in _said(look(world), "Horários que servem para a sacola")
    at(15, 1)
    told = act(world, receive(time="já"), slot="m2:1").block.text
    assert told == "Fica das 16h às 16h30, o mais cedo que conseguimos." and cart(world).data["delivery_time_slot"] == "16:00-16:30"


def test_the_first_hour_is_the_first_where_the_items_are_ready(world):
    journey.seed_product("BRI", "Brioche", 1500, stock_qty=60, metadata={"ready_from": "12:00"})
    told = act(world, put("BRI", 1), receive(mode="pickup", day=_in(1).isoformat(), time="já")).block.text
    assert "a partir das 12h, o mais cedo que conseguimos" in told and cart(world).data["delivery_time_slot"] == "slot-12", told


def test_the_first_hour_of_a_day_where_nothing_fits_says_why(world):
    journey.seed_product("BRI", "Brioche", 1500, stock_qty=60, metadata={"ready_from": "15:00"})
    world.shop.defaults = {**world.shop.defaults, "closed_dates": [{"date": _in(1).isoformat(), "closed": False, "open": "09:00", "close": "13:00"}]}
    world.shop.save()
    act(world, receive(mode="pickup", day=_in(1).isoformat()))
    told = act(world, put("BRI", 1), receive(time="já"), slot="m2:1").block.text
    assert "Brioche disponível a partir das 15h." in told and told.endswith("Qual você prefere?") and not cart(world).data["delivery_time_slot"]


def test_the_first_hour_of_the_large_order_is_the_promise(world, large):
    told = act(world, put("PAO", 16), receive(mode="pickup", day=_in(1).isoformat(), time="já")).block.text
    assert told.endswith(HOURLESS) and "mais cedo" not in told and cart(world).data["delivery_time_slot"] == "no-set-time"


# ── um horário só não é escolha: a casa o põe ────────────────────────────────


@pytest.fixture
def late(world):
    """O Brioche só fica pronto às 15h: com ele na sacola, amanhã tem um horário só."""
    journey.seed_product("BRI", "Brioche", 1500, stock_qty=60, metadata={"ready_from": "15:00"})
    act(world, put("PAO", 0), slot="m0:1")
    return world


def _hour_of(world):
    return cart(world).data.get("delivery_time_slot"), reading.exact(cart(world).data), reading.said_hour(cart(world).data)


def test_the_only_hour_is_put_by_the_house_and_the_receipt_says_it(late):
    """Treino r20, Eh11 e Eh12: "Qual horário você gostaria?", com um só, e a casa não entendia "esse mesmo" nem "sim"."""
    told = act(late, put("BRI", 1), receive(mode="pickup", day=_in(2).isoformat())).block.text
    assert told == f"Coloquei 1 × Brioche na sua sacola. Fica para retirada, {_day(2)}, a partir das 15h, e o total é R$ 15,00."
    assert _hour_of(late) == ("slot-15", "", None) and "a pessoa" not in _said(look(late), "Recebimento da sacola")
    assert not cart(late).data.get("order_notes") and "Horários que servem" not in look(late).read


@pytest.mark.parametrize("calls", [[put("BRI", 1), receive(day=_in(1).isoformat())], [put("BRI", 1), receive(mode="pickup")],
                                   [receive(mode="pickup", day=_in(1).isoformat())]])
def test_without_the_day_the_mode_or_an_item_the_house_puts_no_hour(late, calls):
    session = cart(late)
    session.data = {key: value for key, value in session.data.items() if key != "fulfillment_type"}
    session.save(update_fields=["data"])
    act(late, *calls)
    assert not cart(late).data.get("delivery_time_slot")


def test_the_hour_the_house_put_is_made_again_or_leaves_when_something_changes(late):
    act(late, put("BRI", 1), receive(mode="pickup", day=_in(1).isoformat()))
    assert act(late, receive(day=_in(2).isoformat()), slot="m2:1").block.text == f"Fica para {_day(2)}, a partir das 15h."
    assert act(late, put("PAO", 1), slot="m3:1").block.text == "Coloquei 1 × Pão de campanha, e o total é R$ 40,00."
    less = act(late, put("BRI", 0), slot="m4:1").block.text        # só o pão: três horários servem, e aí é escolha
    assert less.startswith("Tirei 1 × Brioche") and not _hour_of(late)[0] and "Horários que servem para a sacola" in look(late).read
    assert act(late, receive(pay="pix"), put("BRI", 1), slot="m5:1").state == "applied" and _hour_of(late)[0] == "slot-15"
    assert act(late, receive(time="16:00"), slot="m6:1").block.text == "Anotei que você vem às 16h."        # dita, é dela
    act(late, put("BRI", 0), slot="m7:1")
    assert _hour_of(late)[:2] == ("slot-15", "vem às 16h")


def test_the_last_half_hour_of_today_is_put_and_saturday_makes_it_again(late, at):
    """Treino r20, C3: hoje, no fim da tarde, e depois "deixa pra sábado"."""
    at(16, 50)
    told = act(late, put("PAO", 1), receive(mode="pickup", day=_in(0).isoformat())).block.text
    assert f"Fica para retirada, {_day(0)}, das 17h30 às 18h, e o total é" in told and _hour_of(late)[0] == "17:30-18:00"
    told = act(late, put("PAO", 0), put("BRI", 1), receive(day=_in(2).isoformat()), slot="m2:1").block.text
    assert f"Fica para {_day(2)}, a partir das 15h" in told and "?" not in told and _hour_of(late)[0] == "slot-15"


ONLY = "com estes itens, só temos a partir das 15h. Gostaria desse horário?"


def test_the_hour_asked_that_does_not_fit_is_not_changed_in_silence(late):
    asked = act(late, put("BRI", 1), receive(mode="pickup", day=_in(1).isoformat(), time="19:00")).block.text
    assert asked.endswith(ONLY) and not _hour_of(late)[0]
    assert act(late, receive(time="15:00"), slot="m2:1").block.text == "Fica a partir das 15h." and _hour_of(late)[0] == "slot-15"


def test_the_proposal_left_unanswered_is_put_with_the_next_change(late):
    act(late, put("BRI", 1), receive(mode="pickup", day=_in(1).isoformat(), time="19:00"))
    assert "a partir das 15h" in act(late, put("BRI", 2), slot="m2:1").block.text and _hour_of(late)[0] == "slot-15"


@pytest.mark.parametrize("on_site", [True, False])
def test_the_hour_the_person_chose_and_a_new_item_ends_is_asked_again(late, on_site):
    """O que ela disse, a casa pergunta; o que a casa pôs, a casa refaz."""
    act(late, put("PAO", 1), receive(mode="pickup", day=_in(1).isoformat(), time="" if on_site else "10:30"))
    if on_site:
        _site_picks(late, "slot-09")
    told = act(late, put("BRI", 1), slot="m2:1").block.text
    assert told.startswith("Coloquei 1 × Brioche") and told.endswith(f"Brioche disponível a partir das 15h. Para {_day(1)}, {ONLY}")
    assert told.count("?") == 1 and _hour_of(late) == ("", "", None)


def test_with_the_hour_chosen_the_receipt_does_not_say_when_each_item_is_ready(late):
    """Treino r20: "Fica a partir das 12h, e anotei que você vem às 12h30. Também disponível a partir das 9h."."""
    act(late, put("PAO", 2), receive(mode="pickup", day=_in(1).isoformat()))
    assert act(late, receive(time="12:30"), slot="m2:1").block.text == "Fica a partir das 12h, e anotei que você vem às 12h30."
    told = act(late, put("PAO", 0), put("BOLO", 1), slot="m3:1").block.text
    assert told.startswith("Tirei 2 × Pão de campanha, coloquei 1 × Bolo de fubá") and "isponível" not in told, told
    assert "Brioche disponível a partir das 15h." in act(late, put("BRI", 1), slot="m4:1").block.text        # a que a derruba se diz


def test_the_hour_the_house_put_says_which_item_asks_for_it(late):
    told = act(late, put("PAO", 1), put("BRI", 1), receive(mode="pickup", day=_in(1).isoformat())).block.text
    assert ", a partir das 15h, e o total é" in told and told.endswith(". Disponível a partir das 15h (Brioche)."), told
    assert act(late, receive(day=_in(2).isoformat()), slot="m2:1").block.text == f"Fica para {_day(2)}, a partir das 15h."


def test_the_large_order_with_one_hour_has_no_hour_as_before(late, large):
    told = act(late, put("PAO", 16), put("BRI", 1), receive(mode="pickup", day=_in(1).isoformat())).block.text
    assert told.endswith(HOURLESS) and _hour_of(late)[0] == "no-set-time"


def test_an_hour_that_is_not_a_clock_goes_back_to_the_model_and_nothing_enters(world):
    refused = act(world, receive(pay="pix", time="tarde"))
    assert (refused.state, refused.block.text) == ("refused", "") and "HH:MM" in refused.block.read


def test_each_hour_starts_only_one_window(world):
    """Treino, f07 e f13: "14h30 às 15h" e "15h às 15h30" traziam as duas as 15h, e a IA perguntou qual."""
    act(world, receive(mode="pickup", day=_in(0).isoformat()))
    today = _said(look(world), "Horários que servem para a sacola").partition(": ")[2].partition("; ")[0].split(", ")
    assert len(today) > 2 and all(" (até " in label and " às " not in label for label in today)
    assert len({label.split(" (até")[0] for label in today}) == len(today)


def test_the_hours_that_fit_are_read_by_where_they_start(world):
    act(world, put("PAO", 1), receive(mode="pickup", day=_in(0).isoformat()))
    fits = _said(look(world), "Horários que servem para a sacola").split(", ", 1)[1].split(": ", 1)[-1]
    assert "15h (até 15h30)" in fits and " às " not in fits


def test_what_an_hour_of_the_house_means_is_read_with_the_hours(world):
    """31/12: "às 10h30" ouviu que 10h30 não servia, com "a partir das 9h" na lista. A mesa não dizia o que o horário quer dizer."""
    act(world, put("PAO", 1), receive(mode="pickup", day=_in(1).isoformat()))
    assert _said(look(world), "Horários que servem para a sacola").endswith(
        "; o pedido fica pronto quando o horário começa, e a pessoa busca quando quiser depois disso, até a loja fechar")
    act(world, receive(mode="delivery"), slot="m2:1")        # quem espera a entrega não escolhe a que horas ela chega
    assert _said(look(world), "Horários que servem para a sacola").endswith("; a entrega chega depois que o horário começa, e a hora exata não se promete")


@pytest.fixture
def large(monkeypatch):
    """A casa não faria 15 pães num dia sem remanejar a produção: daí para cima o pedido é grande."""
    monkeypatch.setattr("shopman.shop.services.stock.beyond_suggestion", lambda lines, day: bool(
        day and day > _in(0) and sum(qty for sku, qty in lines if sku == "PAO") >= 15))


PROMISE = "Avisamos assim que ficar pronto, dentro do expediente."
HOURLESS = f"Para essa quantidade não marcamos horário. {PROMISE}"


def test_the_large_order_goes_without_an_hour_and_nobody_is_asked(world, large):
    """Treino, f04: pedir que ela aceitasse a única opção que há parava a conversa. Com uma opção só, a loja anota e conta."""
    act(world, put("PAO", 16), receive(mode="pickup"))
    assert not cart(world).data["delivery_time_slot"]        # sem o dia, a casa ainda não sabe se é grande
    told = act(world, receive(day=_in(1).isoformat()), slot="m2:1")
    assert told.block.text.endswith(HOURLESS) and told.block.text.count(HOURLESS) == 1 and "ica sem horário" not in told.block.text
    assert told.topic == "order"        # o resumo, se vier junto, já o conta
    assert cart(world).data["delivery_time_slot"] == "no-set-time"
    assert HOURLESS not in act(world, receive(pay="pix"), slot="m3:1").block.text


@pytest.mark.parametrize("mode", ["pickup", "delivery"])
def test_the_table_says_why_the_large_order_has_no_hour(world, large, mode):
    """Treino, f04: a promessa só vinha como o motivo de ``close``, que não é fonte de fatos, e a revisão não achava em que
    se apoiar."""
    act(world, put("PAO", 2), receive(mode=mode, day=_in(1).isoformat()))
    assert "não marcamos horário" not in look(world).read
    assert "disponível" in _said(look(world), "Na sacola, 2 Pão de campanha")
    act(world, put("PAO", 16), slot="m2:1")
    table = look(world)
    assert _said(table, "Hora desta sacola") == f"p{HOURLESS[1:-1]}" and "Horários que servem" not in table.read
    assert "disponível" not in _said(table, "Na sacola, 16 Pão de campanha") and "sem horário marcado" in _said(table, "Recebimento da sacola")


def test_the_hour_gives_way_to_the_large_order_and_comes_back_with_the_small_one(world, large):
    """A hora marcada sai quando o pedido cresce, e o recibo conta; o "sem horário" sai quando ele diminui ou o dia muda."""
    day, hour = _in(1).isoformat(), "15:00"
    act(world, put("PAO", 2), receive(mode="pickup", day=day, time=hour))
    assert cart(world).data["delivery_time_slot"] == "slot-15"
    more = act(world, put("PAO", 16), slot="m2:1")
    assert more.block.text.endswith(HOURLESS) and not more.topic        # nem o resumo cala que a hora marcada saiu
    less = act(world, put("PAO", 2), slot="m3:1").block.text
    assert not cart(world).data["delivery_time_slot"] and "lista" not in less and "Disponível a partir das " in less        # ela não escolheu hora errada
    assert "Horários que servem para a sacola" in look(world).read
    act(world, put("PAO", 16), slot="m4:1")
    act(world, receive(day=_in(0).isoformat()), slot="m5:1")
    assert not cart(world).data["delivery_time_slot"] and "horário a definir" in look(world).read


def test_the_hour_asked_for_a_large_order_is_answered_and_never_noted(world, large):
    """O item, o dia e a hora no mesmo passo entram, menos a hora. Se ela insiste, nada muda, e a resposta é a mesma."""
    day, hour = _in(1).isoformat(), "15:00"
    told = act(world, put("PAO", 16), receive(mode="pickup", day=day, time=hour))
    assert told.state == "applied" and told.block.text.endswith(HOURLESS) and cart(world).data["delivery_time_slot"] == "no-set-time"
    before = state(world)
    again = act(world, receive(time=hour), slot="m2:1")
    assert (again.state, again.block.text) == ("refused", HOURLESS) and state(world) == before
    both = act(world, receive(time=hour, pay="pix"), slot="m3:1")
    assert (both.block.text, both.topic) == (f"Fica com pagamento Pix. {HOURLESS}", "") and cart(world).data["payment"] == {"method": "pix"}


def _no_good() -> str:
    """A hora de fechar: não serve em dia nenhum."""
    return "19:00"


@pytest.mark.parametrize("more", [
    lambda: [receive(pay="pix", time="?")], lambda: [put("PAO", 1), receive(time="?")], lambda: [where("Rua Goiás, 45"), receive(time="?")],
    lambda: [receive(mode="pickup", time="?")],
])
def test_an_hour_that_does_not_fit_takes_nothing_else_down(world, atlas, more):
    """31/12: "pix", com 9h no mesmo pedido, sumiu, e o turno seguinte mostrava "pagamento a definir". O pão que saía ficou."""
    act(world, receive(mode="delivery", day=_in(1).isoformat()))
    calls = [Call(call.offer, {name: _no_good() if value == "?" else value for name, value in call.args.items()}) for call in more()]
    alone = act(world, receive(time=_no_good()), slot="m2:1")
    done = act(world, *calls, slot="m3:1")
    data, bag = cart(world).data, {item["sku"]: item["qty"] for item in cart(world).items}
    assert done.state == "applied" and not data["delivery_time_slot"], done
    kept = {"pay": (data.get("payment") or {}).get("method") == "pix", "total_in_cart": bag["PAO"] == 1,
            "text": (data.get("delivery_address") or "").startswith("Rua Goiás, 45"), "mode": data["fulfillment_type"] == "pickup"}
    assert all(kept[name] for call in calls for name, value in call.args.items() if value and name in kept), (data, bag)
    assert alone.state == "refused" and "com estes itens, temos: " in done.block.text and not done.block.text.startswith(alone.block.text)
    assert "A hora não entrou" in done.block.read and "a sacola não mudou" not in done.block.read


def test_the_hour_is_checked_against_the_day_that_came_with_it(world):
    act(world, receive(mode="pickup", day=_in(0).isoformat()))
    done = act(world, receive(day=_in(1).isoformat(), time=_no_good()), slot="m2:1")
    assert cart(world).data["delivery_date"] == _in(1).isoformat() and f" Para {_day(1)}, com estes itens, temos: " in done.block.text


def test_an_hour_that_does_not_fit_alone_is_refused_as_ever(world):
    """Só ela, ou ao lado do que já estava assim: nada mudou, e a hora que havia fica."""
    act(world, receive(mode="pickup", day=_in(1).isoformat(), time="15:00", pay="pix"))
    before = state(world)
    assert cart(world).data["delivery_time_slot"]
    for at, change in enumerate((receive(time=_no_good()), receive(time=_no_good(), pay="pix", mode="pickup"))):
        refused = act(world, change, slot=f"m{at + 2}:1")
        assert refused.state == "refused" and refused.block.read.startswith("Recusado, a sacola não mudou: ") and state(world) == before


def test_the_allergy_stays_when_the_hour_does_not_fit(world):
    act(world, receive(mode="pickup", day=_in(1).isoformat()))
    refused = act(world, avoid("ovos"), receive(time=_no_good()), slot="m2:1")
    assert refused.block.text.startswith("Anotei a alergia a ovos.") and "avisou que evita: ovos" in look(world).read
    done = act(world, avoid("leite"), receive(time=_no_good(), pay="pix"), slot="m3:1")
    assert done.state == "applied" and "Anotei a alergia a leite." in done.block.text and "avisou que evita: ovos, leite" in look(world).read


def test_what_the_plan_changed_since_the_cart_was_kept_is_what_the_table_says(world, monkeypatch):
    """O pedido fica grande, ou deixa de ser, sem ninguém mexer na sacola: quem lê não fica com a hora de antes."""
    act(world, put("PAO", 2), receive(mode="pickup", day=_in(1).isoformat(), time="15:00"))
    monkeypatch.setattr("shopman.shop.services.stock.beyond_suggestion", lambda lines, day: True)
    assert "sem horário marcado" in _said(look(world), "Recebimento da sacola")
    assert act(world, receive(pay="pix"), slot="m2:1").block.text == f"Fica com pagamento Pix. {HOURLESS}"
    monkeypatch.setattr("shopman.shop.services.stock.beyond_suggestion", lambda lines, day: False)
    assert "horário a definir" in _said(look(world), "Recebimento da sacola")


@pytest.mark.parametrize("qty, says", [(3, True), (16, False)])
def test_the_receipt_does_not_say_an_hour_the_shop_does_not_set(world, large, qty, says):
    told = act(world, put("PAO", qty), receive(mode="pickup", day=_in(1).isoformat())).block.text
    assert ("Disponível a partir das " in told) is says and ("isponível" in told) is says


def test_the_day_refused_comes_back_to_the_model_with_the_year(world):
    """A IA escreveu 06/01 com o ano que acaba: só com os dois anos à vista ela conserta, e a pessoa não lê o erro que não é dela."""
    meant = _in(3)
    wrong = meant - timedelta(days=365)
    refused = act(world, put("PAO", 3), receive(day=wrong.isoformat()))
    assert refused.state == "refused" and refused.block.text == ""
    assert f"data passada. Recebi {wrong:%d/%m/%Y}, e hoje é {_in(0):%d/%m/%Y}." in refused.block.read
    assert "A pessoa não leu isto" in refused.block.read
    assert act(world, put("PAO", 3), receive(day=meant.isoformat())).state == "applied" and cart(world).data["delivery_date"] == meant.isoformat()


def test_how_to_receive_is_noted_as_soon_as_it_is_said(world):
    told = next(offer for offer in look(world).offers if offer.ref == "receive").what
    assert 'mode se registra assim que a pessoa diz ("pra entregar", "pra retirar"), mesmo sem endereço, dia ou hora, menos a entrega num lugar que a casa não atende. day é' in told
    Conversation.objects.filter(pk=world.talk.pk).update(session_key="")
    said = act(world, put("PAO", 1), receive(mode="delivery"), slot="m2:1")
    assert said.state == "applied" and cart(world).data["fulfillment_type"] == "delivery" and look(world).ask


def test_on_another_day_nothing_is_available_now(world):
    """Item sem fornada planejada no dia da sacola: a hora é a do dia dela, e não a de agora."""
    journey.seed_product("AVULSO", "Ciabatta", 1500, availability_policy="demand_ok")
    Conversation.objects.filter(pk=world.talk.pk).update(session_key="")
    said = act(world, put("AVULSO", 2), receive(day=_in(1).isoformat())).block.text
    assert said.endswith(" Disponível a partir das 9h.")
    assert "disponível agora" not in _said(look(world), "Na sacola")


def test_the_notes_go_where_the_kitchen_and_the_courier_read_them(world):
    act(world, where("Rua Goiás, 45"), Call("note", {"about": "PAO", "text": "Fatiado"}), Call("note", {"about": "pedido", "text": "Sem sacola"}),
        Call("note", {"about": "entrega", "text": "Portão azul"}))
    session = cart(world)
    line = next(line for line in session.items if line["sku"] == "PAO")
    assert line["meta"]["notes"] == "Fatiado" and session.data["order_notes"] == "Sem sacola"
    assert session.data["delivery_address_structured"]["delivery_instructions"] == "Portão azul"
    assert "Portão azul" not in _table(look(world)) and "com observação" in look(world).read


def test_an_empty_note_erases_nothing_and_erasing_is_its_own_offer(world):
    """O vazio mantém nas outras ofertas; aqui apagava."""
    def noted():
        return next((offer.args["noted"]["enum"] for offer in look(world).offers if offer.ref == "forget_note"), None)

    assert noted() is None
    act(world, where("Rua Goiás, 45"), Call("note", {"about": "PAO", "text": "Fatiado"}), Call("note", {"about": "pedido", "text": "Sem sacola"}),
        Call("note", {"about": "entrega", "text": "Portão azul"}))
    every = ["observação do pedido", "observação da entrega", "observação de Pão de campanha"]
    assert noted() == every
    for number, about in enumerate(("pedido", "entrega", "PAO")):
        assert act(world, Call("note", {"about": about, "text": " "}), slot=f"m2:{number}").block.text == ""
    assert noted() == every
    gone = act(world, Call("forget_note", {"noted": every[0]}), Call("forget_note", {"noted": every[2]}), slot="m3:1")
    assert gone.block.text == "Tirei a observação do pedido. Tirei a observação de Pão de campanha." and noted() == [every[1]]
    assert not cart(world).data["order_notes"] and "Fatiado" not in str(cart(world).items)
    late = act(world, Call("forget_note", {"noted": every[0]}), slot="m4:1")        # a mesa era a de antes
    assert late.block.text == "Não encontrei a observação do pedido."
    act(world, Call("forget_note", {"noted": every[1]}), slot="m5:1")
    assert noted() is None and cart(world).data["delivery_address_structured"]["street_number"] == "45"


def test_an_allergy_told_warns_of_what_is_in_the_cart_and_of_what_comes_after(world):
    attributes.set(Product.objects.get(sku="PAO"), "alergenos", ["trigo"], source="manual", reviewed=True)
    attributes.set(Product.objects.get(sku="BOLO"), "alergenos", ["ovos"], source="manual", reviewed=True)
    told = act(world, avoid("ovos"), assurance="transported")
    assert told.block.text == f"Anotei a alergia a ovos. {KITCHEN}"        # a sacola da conta não se abre, nem para avisar
    assert act(world, avoid("ovos"), slot="m2:1").block.text == f"Anotei a alergia a ovos. {KITCHEN} A receita de Pão de campanha não leva ovos."
    receipt = act(world, receive(day=_in(1).isoformat()), put("BOLO", 1), slot="m3:1")
    assert receipt.block.text.endswith("Bolo de fubá leva ovos. Se preferir, eu troco, tiro da sacola ou chamo alguém da equipe para ajudar.") and receipt.topic == ""
    assert "Na sacola, Bolo de fubá: leva ovos" in look(world).read
    act(world, forget("alergia a ovos"), slot="m4:1")
    assert "avisou que evita" not in look(world).read
    assert not world.customer.metadata.get("avoids") and "avoids" not in cart(world).data        # nem na conta, nem no pedido


def _hears(world, text, hours_ago=0):
    bound, _new = ConversationBinding.objects.get_or_create(conversation=world.talk, provider="manychat", account="a",
                                                            transport_channel="whatsapp", subject="s", connection_key="k")
    message = world.talk.messages.create(role="user", kind="inbound", text=text, binding=bound)
    world.talk.messages.filter(pk=message.pk).update(created_at=timezone.now() - timedelta(hours=hours_ago))


def test_the_allergy_keeps_whose_it_is_and_only_the_words_the_person_wrote(world):
    """No sim, isto vai à observação que a cozinha lê: o que a IA reescreveu não entra, nem fala de outro dia."""
    _hears(world, "sou alérgica a soja", hours_ago=60)
    _hears(world, "Meu filho tem alergia forte a ovo, tá?")
    act(world, avoid("ovos", "meu filho", "Meu filho tem alergia forte a ovo"), avoid("ovos", words="alergia grave a ovos"),
        avoid("soja", words="sou alérgica a soja"))
    act(world, avoid("ovos", "meu filho", "Meu filho tem alergia forte a ovo"), slot="m2:1")        # de novo não repete
    noted = Conversation.objects.get(pk=world.talk.pk).flags["avoids"]
    assert sorted((one["about"], one["whose"], one["words"]) for one in noted) == [
        ("ovos", "", ""), ("ovos", "meu filho", "Meu filho tem alergia forte a ovo"), ("soja", "", "")]


def test_the_allergy_of_one_person_is_not_the_one_of_another(world):
    act(world, avoid("ovos", "minha filha"), avoid("ovos", "meu filho"), avoid("ovos"))
    act(world, forget("alergia a ovos (meu filho)"), slot="m2:1")
    assert "avisou que evita: ovos (minha filha), ovos" in look(world).read
    late = act(world, forget("alergia a ovos (meu filho)"), slot="m3:1")        # a mesa era a de antes
    assert late.block.text == "Não havia aviso de alergia a ovos (meu filho)."


def test_who_warns_hears_about_the_kitchen_once(world):
    """A casa diz, sem depender de a IA lembrar; e a IA lê que já foi dito, também quando o resto se recusa."""
    attributes.set(Product.objects.get(sku="PAO"), "alergenos", ["trigo"], source="manual", reviewed=True)
    done = act(world, avoid("soja"), avoid("ovos", "meu filho"), put("PAO", 3)).block
    refused = act(world, avoid("leite"), put("FORA", 1), slot="m2:1").block
    for block in (done, refused):
        assert block.text.count("cozinha") == block.read.count("cozinha") == 1 and KITCHEN in block.text
        assert f"{reading.SAYS}: {reading.CONTACT}." in block.read
    assert refused.text.startswith(f"Anotei a alergia a leite. {KITCHEN}") and "Recusado" in refused.read
    assert act(world, forget("alergia a soja"), slot="m3:1").block.text == "Tirei a alergia a soja."


def test_a_notice_cannot_be_taken_for_its_opposite(world):
    """"Tenho alergia a soja. A ciabatta tem soja?" saiu com ``has: "não"``: um sim ou não que não diz de quê."""
    def offers():
        return {offer.ref: offer.args for offer in look(world).offers}

    assert offers()["allergy"].keys() == {"about", "whose", "words"} and "forget_allergy" not in offers()
    act(world, avoid("soja"), avoid("ovos", "meu filho"), avoid("sem glúten"))
    assert offers()["forget_allergy"] == {"noted": {"enum": ["alergia a soja", "alergia a ovos (meu filho)", "restrição: sem glúten"]}}
    receipt = act(world, forget("alergia a soja"), avoid("leite"), slot="m2:1").block.text
    assert receipt.startswith("Tirei a alergia a soja. Anotei a alergia a leite.")
    assert offers()["forget_allergy"]["noted"]["enum"] == ["alergia a ovos (meu filho)", "restrição: sem glúten", "alergia a leite"]


@pytest.mark.parametrize("other", [lambda: put("FORA", 1), lambda: where("Rua Lugar Nenhum, 1")])
def test_the_allergy_stays_when_the_rest_is_refused(world, other):
    """É um fato sobre a pessoa, não uma mudança na sacola."""
    before = state(world)[:4]
    receipt = act(world, avoid("ovos"), put("PAO", 5), other())
    assert receipt.state == "refused" and receipt.block.text.startswith("Anotei a alergia a ovos.") and state(world)[:4] == before
    assert "avisou que evita: ovos" in look(world).read and "receipts" not in Conversation.objects.get(pk=world.talk.pk).flags


def test_two_choices_with_the_same_name_are_two_choices(world):
    """O cadastro aceita: a referência é que distingue. A segunda linha escondia o alérgeno da primeira."""
    _options(("creme", 1, {"nata": ["leite"], "vegetal": []}))
    product = Product.objects.get(sku="PAO")
    for option in product.metadata["option_groups"][0]["options"]:
        option["label"] = "Creme"
    product.save(update_fields=["metadata"])
    offer = next(offer for offer in look(world).offers if offer.ref == "put:PAO")
    first, second = offer.args["creme"]["enum"]
    act(world, put("PAO", 0))
    assert act(world, put("PAO", 1, creme=first), put("PAO", 2, creme=second), avoid("leite"), slot="m2:1").state == "applied"
    lines = reading.lines_of(cart(world))
    assert sorted(line["qty"] for line in lines.values()) == [1, 2]
    assert [answer for _name, _about, answer in reading.suits(lines.values(), ["leite"])].count("contains") == 1


def test_the_cart_says_from_the_start_in_which_conversation_it_was_born(world):
    Conversation.objects.filter(pk=world.talk.pk).update(session_key="")
    act(world, put("PAO", 1))
    assert cart(world).data["concierge"] == {"conversation_id": world.talk.pk}


def test_an_allergy_is_forgotten_after_a_day_of_silence(world):
    _hears(world, "tenho alergia a ovo", hours_ago=30)
    act(world, avoid("ovos"))
    talk = Conversation.objects.get(pk=world.talk.pk)
    talk.flags["avoids"][0]["at"] = (timezone.now() - timedelta(hours=30)).isoformat()
    talk.save(update_fields=["flags"])
    assert "avisou que evita" not in look(world).read
    _hears(world, "oi", hours_ago=15)
    assert "avisou que evita: ovos" in look(world).read        # a conversa seguiu: nunca houve um dia de silêncio


def test_the_location_answers_the_question_of_the_address(world):
    act(world, receive(mode="pickup"))
    act(world, receive(mode="delivery"), slot="m2:1")
    ask = look(world).ask
    assert ask.kind == "sealed:location" and "localização" in ask.block.text
    _hears(world, ask.block.text)
    world.talk.messages.update(role="assistant")
    again = look(world).ask
    assert again.id == ask.id and again.block.text == reading.WHERE_AGAIN and again.block.read == ask.block.read
    point = {"latitude": -23.31, "longitude": -51.16}
    assert act(world, Answer("location:outra", point, ("m3",)), slot="m3").state == "refused"
    done = act(world, Answer(ask.id, point, ("m3",)), slot="m3")
    data = cart(world).data["delivery_address_structured"]
    assert done.state == "applied" and data["coordinates_source"] == "pin" and not data.get("street_number")
    assert look(world).ask is None and "Goiás" not in done.block.read


def test_a_saved_address_is_chosen_by_its_nickname_and_the_street_is_only_for_the_person(world):
    journey.seed_address(world.customer, label="home", formatted_address="Rua Secreta, 7", route="Rua Secreta", street_number="7",
                         neighborhood="Centro", city="Londrina", state_code="PR", postal_code="86010-000")
    act(world, receive(mode="pickup"))
    act(world, receive(mode="delivery"), slot="m2:1")
    root = look(world)
    assert "Rua Secreta, 7" in root.ask.block.text and "Secreta" not in _table(root) + root.ask.block.read
    names = next(offer for offer in root.offers if offer.ref == "receive").args["place"]["enum"]
    receipt = act(world, receive(place=names[1]), slot="m3:1")
    assert cart(world).data["saved_address_id"] and cart(world).data["delivery_address"].startswith("Rua Secreta, 7")
    more = act(world, where(number="9", complement="apto 2"), slot="m4:1")
    assert cart(world).data["delivery_address_structured"]["street_number"] == "9"
    kept = json.dumps(Conversation.objects.get(pk=world.talk.pk).flags, ensure_ascii=False)
    assert "Secreta" not in receipt.block.text + receipt.block.read + more.block.text + more.block.read + kept        # nem no recibo guardado
    assert f"Anotei o endereço da entrega: {names[1]}." in receipt.block.text
    assert "Anotei o endereço da entrega: número 9, apto 2." in more.block.text
    assert next(o for o in look(world, assurance="transported").offers if o.ref == "receive").args["place"] == {"enum": [""]}


def _brings(world):
    return next(Call("bring", {"cart": offer.args["cart"]["enum"][0]}) for offer in look(world).offers if offer.ref == "bring")


def test_the_cart_of_the_site_comes_to_the_conversation(world, settings, atlas):
    settings.SHOPMAN_CONCIERGE = {**getattr(settings, "SHOPMAN_CONCIERGE", {}), "transfer_enabled": True}
    journey.seed_channel("whatsapp", "WhatsApp", config=journey.WEB_CHANNEL_CONFIG)
    listing = journey.seed_listing("whatsapp", "WhatsApp")
    for row in ListingItem.objects.filter(listing__ref="web"):
        ListingItem.objects.create(listing=listing, product=row.product, price_q=row.price_q)
    site = cart(world)
    Conversation.objects.filter(pk=world.talk.pk).update(channel_ref="whatsapp", session_key="")
    assert "bring" not in [offer.ref for offer in look(world, assurance="transported").offers]
    seen = _brings(world)
    journey.set_cart_qty(world.client, "PAO", 1)        # mudou no site entre a mesa e o pedido
    moved = act(world, seen)
    assert moved.state == "refused" and "sacola do site mudou" in moved.block.text and _brings(world) != seen
    refused = act(world, _brings(world), put("FORA", 1))
    assert refused.state == "refused" and Session.objects.get(pk=site.pk).state == "open"        # tudo ou nada nas duas pontas
    _session, theirs = carts.add_item(session_key=None, channel_ref="whatsapp", origin_channel="whatsapp", sku="PAO", qty=1, unit_price_q=100)
    Session.objects.filter(session_key=theirs).update(handle_type="phone", handle_ref=world.customer.phone)        # de outra conversa
    brought = _brings(world)
    receipt = act(world, brought, put("PAO", 3))
    mine = cart(world)
    assert receipt.state == "applied" and items(mine) == {"Pão de campanha": 3} and mine.channel_ref == "whatsapp"
    assert mine.data["customer"]["ref"] == world.customer.ref and Session.objects.get(pk=site.pk).state == "abandoned"
    assert mine.data["concierge"] == {"conversation_id": world.talk.pk}
    assert mine.session_key != theirs and Session.objects.get(session_key=theirs).state == "open"
    assert act(world, brought, slot="m2:1").state == "refused"        # já veio: não há outra a trazer
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "transfer_enabled": False}
    assert "bring" not in [offer.ref for offer in look(world).offers]


# ── no turno, o que se fez não se refaz ──────────────────────────────────────


def talks(world, said, *steps):
    """Um turno do núcleo sobre a loja de verdade, com a IA de roteiro: o que saiu, os estados e o que ela leu por último."""
    left, read, kept = [*steps, Say(("Certo.",))], [], []

    class Script:
        def step(self, table):
            read.append(table)
            return left.pop(0)

    class Shelf:
        def load(self, key):
            return Talk(0, "auto", tuple(Inbound(f"{said[0]}{at}", timezone.now(), "text", one) for at, one in enumerate(said)),
                        "", None, "", (), "verified", ())

        def save(self, rev, consumed, out, record):
            assert not record.failures and not record.reasons, record
            kept.append(("\n".join(out.parts), [state for _slot, state in record.acts]))

    turn(str(world.talk.pk), store=ShopStore(), model=Script(), shelf=Shelf(), clock=timezone.now, checks=(), readers=(),
         profile=Profile(max_steps=6, deadline_s=60, settle_s=3, fallback="Tive um tropeço aqui."))
    return *kept[0], read[-1].results


@pytest.mark.parametrize("said, had, asked, again", [("mais um", 2, 3, 4), ("mais 2", 3, 5, 7)])
def test_one_more_is_one_more_once(world, said, had, asked, again):
    act(world, put("PAO", had), slot="m0:1")
    heard, states, read = talks(world, [said], (put("PAO", asked),), (put("PAO", again),))
    assert items(cart(world)) == {"Pão de campanha": asked} and states == ["applied"]
    assert f"Agora são {asked} × Pão de campanha" in heard and "repetido" in read[-1]


def test_the_address_in_pieces_is_noted_once(world):
    act(world, where("Rua Goiás"), slot="m0:1")
    heard, states, _ = talks(world, ["número 500, centro", "cep 86010-000"], (where(number="500", neighborhood="Centro"),),
                             (where(number="500", complement="sem complemento"),), (where("cep 86010-000", number="500"),))
    kept = cart(world).data["delivery_address_structured"]
    assert states == ["applied"] and heard.count("Anotei o endereço") == 1
    assert (kept["route"], kept["street_number"], kept["postal_code"]) == ("Rua Goiás", "500", "86010-000")


def test_delivery_that_becomes_pickup_is_said_once(world):
    act(world, where("Rua Goiás", number="45", complement="sem complemento"), slot="m0:1")
    pickup = receive(mode="pickup")
    heard, states, _ = talks(world, ["melhor eu retirar"], (pickup,), (pickup,), (receive(mode="pickup", day=_in(0).isoformat()),))
    assert states == ["applied"] and heard.lower().count("para retirada") == 1 and cart(world).data["fulfillment_type"] == "pickup"


def test_each_allergy_and_each_note_is_one_thing(world):
    act(world, put("BOLO", 1), receive(day=_in(1).isoformat()), slot="m0:1")
    bread, cake = (Call("note", {"about": about, "text": text}) for about, text in (("PAO", "bem assado"), ("BOLO", "sem açúcar em cima")))
    heard, states, _ = talks(world, ["sou alérgica a ovos e soja, e meu filho a ovos"], (avoid("ovos"),), (avoid("soja"),),
                             (avoid("ovos", "meu filho"),), (bread,), (cake,))
    assert states == ["applied"] * 5 and all(one in heard for one in ("bem assado", "sem açúcar em cima", "soja", "(meu filho)"))
    assert len(Conversation.objects.get(pk=world.talk.pk).flags["avoids"]) == 3
    _, states, read = talks(world, ["bem assado"], (bread,), (Call("note", {"about": "PAO", "text": "bem moreno"}),), (avoid("ovos"),),
                            (avoid("ovos", words="sou alérgica a ovos"),))
    assert states == ["applied", "applied"] and "repetido" in read[-1]


def test_each_choice_of_the_same_item_is_one_thing(world):
    _options(("creme", 0, {"nata": ["leite"]}))
    act(world, put("PAO", 0), slot="m0:1")
    plain, cream = put("PAO", 1, creme="sem creme"), put("PAO", 1, creme="nata")
    _, states, _ = talks(world, ["um puro e um com nata"], (Call("product", {"sku": "PAO"}),), (plain,), (cream,), (put("PAO", 2, creme="nata"),))
    assert states == ["applied", "applied"] and [line["qty"] for line in reading.lines_of(cart(world)).values()] == [1, 1]


def test_the_limit_is_said_and_never_that_nothing_entered(world):
    Conversation.objects.filter(pk=world.talk.pk).update(session_key="")
    heard, states, _ = talks(world, ["30 pães"], (put("PAO", 30),), (put("PAO", 18),))
    assert states == ["refused", "applied"] and heard.startswith("De Pão de campanha, consigo até ") and "Coloquei 18 × Pão de campanha" in heard
    assert "não coloquei" not in heard


def test_every_offer_that_changes_says_what_it_is_about(world):
    """Oferta nova passa por aqui: o que não é resultado é o alvo, e o alvo feito não se refaz no turno."""
    _options(("creme", 0, {"nata": ["leite"]}))
    act(world, avoid("ovos"), Call("note", {"about": "PAO", "text": "bem assado"}), slot="m0:1")
    offers = [*look(world).offers, *look(world, "product", sku="PAO").offers]
    about = {offer.ref: [name for name in offer.args if name not in offer.sets] for offer in offers if offer.kind == "act"}
    assert about == {"put": ["sku"], "put:PAO": ["creme"], "receive": [], "address": [], "note": ["about"], "forget_note": ["noted"],
                     "change:PAO": [],
                     "allergy": ["about", "whose"], "forget_allergy": ["noted"]}
    assert all(set(offer.sets) <= set(offer.args) for offer in offers)
