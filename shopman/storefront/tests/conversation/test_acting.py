"""A loja que a conversa muda é a do site: a mesma porta, o mesmo valor, tudo ou nada, e um recibo por vaga."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import connection
from django.test import Client
from django.utils import timezone
from shopman.offerman.models import ListingItem, Product
from shopman.orderman.models import Session
from shopman.stockman.models import Hold

from shopman.shop.conversational.kernel.contracts import Answer, Call, Party
from shopman.shop.models import Conversation, ConversationBinding
from shopman.shop.services import attributes, cep_lookup, geocoding
from shopman.storefront.conversation import reading
from shopman.storefront.conversation.acting import ShopStore
from shopman.storefront.tests.conversation.test_reading import (
    PLANTED,
    _in,
    _money,
    _options,
    _said,
    _table,
)
from shopman.storefront.tests.e2e import _journey as journey

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock", "atlas")]

STREET = {"route": "Rua Goiás", "neighborhood": "Centro", "city": "Londrina", "state_code": "PR", "postal_code": "86010-000"}


@pytest.fixture
def atlas(monkeypatch):
    """O mapa e o CEP de mentira. Chamados com a sacola trancada, reprovam: a trava é um savepoint dentro do teste."""
    asked = []

    def found(kind, answer):
        def call(*args):
            assert not connection.savepoint_ids, f"{kind} com a sacola trancada"
            asked.append((kind, *args))
            return answer(*args)
        return call

    def structured(text):
        if "Lugar Nenhum" in text:
            return None
        number = {"street_number": "45"} if "45" in text else {}
        return geocoding.ReverseGeocodeResult(**{**dict.fromkeys(geocoding.ReverseGeocodeResult.__dataclass_fields__, ""),
                                                 **STREET, **number, "latitude": -23.31, "longitude": -51.16})

    monkeypatch.setattr(geocoding, "forward_geocode_structured", found("texto", structured))
    monkeypatch.setattr(geocoding, "forward_geocode", found("ponto", lambda text: None if "Lugar Nenhum" in text else (-23.31, -51.16)))
    monkeypatch.setattr(geocoding, "reverse_geocode", found("pin", lambda *_point: structured("")))
    monkeypatch.setattr(cep_lookup, "lookup_cep", found("cep", lambda _cep: cep_lookup.CepAddress(
        route=STREET["route"], neighborhood=STREET["neighborhood"], city=STREET["city"], state_code="PR",
        postal_code=STREET["postal_code"], formatted_address="Rua Goiás, Centro, Londrina/PR")))
    return asked


def put(sku, qty, **choices):
    return Call(f"put:{sku}", {"qty": qty, **choices}) if choices else Call("put", {"sku": sku, "qty": qty})


def receive(**said):
    return Call("receive", {**dict.fromkeys(("mode", "day", "time", "place", "pay"), ""), **said})


def avoid(about, whose="da própria pessoa", words="", has="sim"):
    return Call("allergy", {"about": about, "whose": whose, "words": words, "has": has})


def where(text="", number="", complement=""):
    return Call("address", {"text": text, "number": number, "complement": complement})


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
    assert first.state == "applied" and "Pão de campanha: agora são 3." in first.block.text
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
    assert receipt.state == "refused" and "A conversa andou" in receipt.block.text and state(world) == before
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


def test_the_refusal_says_what_is_possible(world):
    much, none = act(world, put("PAO", 500)), act(world, put("FORA", 1))
    assert much.block.text == "Pão de campanha: consigo até 20 unidades. Deixei a sua sacola como estava."
    assert none.block.text == "Torta não está disponível agora. Deixei a sua sacola como estava." and "outro parecido" in none.block.read
    late = act(world, receive(day=_in(400).isoformat()))
    assert "Data máxima" in late.block.text and "Os próximos dias" in late.block.read


# ── prova 3: como as pessoas pedem ───────────────────────────────────────────


def test_swap_one_for_another(world):
    receipt = act(world, put("BOLO", 2), receive(day=_in(1).isoformat()), put("PAO", 0))
    assert receipt.state == "applied" and items(cart(world)) == {"Bolo de fubá": 2}
    assert receipt.block.text.startswith("Saiu: Pão de campanha. Entrou: 2 Bolo de fubá.")


def test_it_is_two_and_not_three(world):
    act(world, put("PAO", 3))
    assert "agora são 2" in act(world, put("PAO", 2), slot="m2:1").block.text and items(cart(world)) == {"Pão de campanha": 2}


def test_tomorrow_without_the_item_that_does_not_go(world):
    journey.seed_product("CAFE", "Café coado", 800, stock_qty=5)
    Product.objects.filter(sku="CAFE").update(shelf_life_days=0)
    act(world, put("CAFE", 1))
    day = receive(day=_in(1).isoformat())
    refused = act(world, day, slot="m2:1")
    assert refused.state == "refused" and "Café coado" in refused.block.text and not cart(world).data.get("delivery_date")
    assert act(world, day, put("BOLO", 1), put("PAO", 0), put("CAFE", 0), slot="m2:1").state == "applied"
    assert items(cart(world)) == {"Bolo de fubá": 1} and cart(world).data["delivery_date"] == _in(1).isoformat()


def test_the_address_is_completed_part_by_part(world, atlas):
    act(world, where("Rua Goiás"))
    assert "falta o número" in _said(look(world), "Entrega da sacola")
    act(world, where(number="45"), slot="m2:1")
    done = act(world, where(complement="apto 12"), slot="m3:1")
    data = cart(world).data
    assert data["delivery_address"] == "Rua Goiás, 45 - apto 12 - Centro, Londrina - PR, CEP 86010-000"
    assert data["delivery_address_structured"]["latitude"] and "Rua Goiás, 45 - apto 12" in done.block.text
    assert "Goiás" not in done.block.read and "Goiás" not in _table(look(world))
    assert [kind for kind, *_ in atlas] == ["texto", "ponto"]        # o complemento não muda o lugar


def test_the_postal_code_alone_is_an_address_to_complete(world, atlas):
    act(world, where("86010-000", number="45"))
    assert cart(world).data["delivery_address"].startswith("Rua Goiás, 45") and atlas[0] == ("cep", "86010-000")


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
    for step, (mine, theirs) in enumerate(gestures):
        if step == 0:        # as duas sacolas começam iguais, com entrega
            journey.checkout_draft(other, structured=structured)
        receipt = act(world, mine, slot=f"m{step}:1")
        theirs()
        site = _money(other.get("/api/v1/storefront/cart/").json()["cart"]["grand_total_display"])
        assert receipt.state == "applied" and f"total {site}" in _said(look(world), "Sacola inteira"), (step, receipt)
        assert f"Total: {site}." in _money(receipt.block.text)


# ── prova 7: nada lá fora com a sacola trancada ──────────────────────────────


def test_the_map_is_asked_before_the_cart_is_locked(world, atlas):
    world.shop.latitude, world.shop.longitude = -23.30, -51.15
    world.shop.save()
    far = {**STREET, "postal_code": "87000-000", "street_number": "1", "formatted_address": "Rua Goiás, 1"}
    session = cart(world)
    session.data = {**session.data, "delivery_address_structured": far}        # do site, fora da zona e sem ponto
    session.save(update_fields=["data"])
    assert act(world, put("PAO", 3)).state == "applied"
    assert cart(world).data["delivery_address_structured"]["latitude"] == -23.31 and [kind for kind, *_ in atlas] == ["ponto"]
    act(world, where("Rua Goiás, 45"), put("PAO", 1), slot="m2:1")
    assert [kind for kind, *_ in atlas] == ["ponto", "texto"]


# ── o resto dos gestos ───────────────────────────────────────────────────────


def test_the_same_item_with_two_choices_is_two_lines(world):
    _options(("creme", 1, {"nata": ["leite"], "fruta": []}), ("extra", 0, {"ovo": ["ovos"]}))
    offer = next(offer for offer in look(world, "product", sku="PAO").offers if offer.ref == "put:PAO")
    assert offer.args["creme"] == {"enum": ["nata", "fruta"]} and offer.args["extra"] == {"enum": ["", "ovo"]}
    act(world, put("PAO", 0))
    assert "Falta escolher creme" in act(world, put("PAO", 1), slot="m2:1").block.text
    act(world, put("PAO", 2, creme="nata", extra="ovo"), put("PAO", 1, creme="fruta", extra=""), slot="m2:1")
    assert sorted(items(cart(world)).values()) == [1, 2]
    assert act(world, put("PAO", 5), slot="m3:1").state == "refused"        # qual dos dois?
    act(world, put("PAO", 0, creme="nata", extra="ovo"), slot="m3:1")
    assert list(items(cart(world)).values()) == [1]
    act(world, put("PAO", 4), slot="m4:1")        # agora só há um, e "ficam 4" fala dele
    assert list(items(cart(world)).values()) == [4]


def test_a_new_day_drops_the_hour_that_it_does_not_have(world):
    now = next(label for label, ref in reading.windows().items() if ref == journey.today_pickup_slot())
    act(world, receive(mode="pickup", day=_in(0).isoformat(), time=now, pay="pix"))
    assert cart(world).data["delivery_time_slot"] == journey.today_pickup_slot() and cart(world).data["payment"] == {"method": "pix"}
    receipt = act(world, receive(day=_in(1).isoformat()), slot="m2:1")
    assert receipt.state == "applied" and not cart(world).data["delivery_time_slot"] and "horário" in receipt.block.text.lower()
    assert "Horários que servem para a sacola" in look(world).read
    refused = act(world, receive(time=now), slot="m3:1")
    assert refused.state == "refused" and "Servem: " in refused.block.read


def test_the_notes_go_where_the_kitchen_and_the_courier_read_them(world):
    act(world, where("Rua Goiás, 45"), Call("note", {"about": "PAO", "text": "Fatiado"}), Call("note", {"about": "pedido", "text": "Sem sacola"}),
        Call("note", {"about": "entrega", "text": "Portão azul"}))
    session = cart(world)
    line = next(line for line in session.items if line["sku"] == "PAO")
    assert line["meta"]["notes"] == "Fatiado" and session.data["order_notes"] == "Sem sacola"
    assert session.data["delivery_address_structured"]["delivery_instructions"] == "Portão azul"
    assert "Portão azul" not in _table(look(world)) and "com observação" in look(world).read
    act(world, Call("note", {"about": "pedido", "text": ""}), slot="m2:1")
    assert not cart(world).data["order_notes"]


def test_an_allergy_told_warns_of_what_is_in_the_cart_and_of_what_comes_after(world):
    attributes.set(Product.objects.get(sku="PAO"), "alergenos", ["trigo"], source="manual", reviewed=True)
    attributes.set(Product.objects.get(sku="BOLO"), "alergenos", ["ovos"], source="manual", reviewed=True)
    told = act(world, avoid("ovos"), assurance="transported")
    assert told.block.text == "Anotei a alergia a ovos."        # a sacola da conta não se abre, nem para avisar
    assert "Pão de campanha: a receita não leva ovos. A cozinha é compartilhada" in act(
        world, avoid("ovos"), slot="m2:1").block.text
    receipt = act(world, receive(day=_in(1).isoformat()), put("BOLO", 1), slot="m3:1")
    assert "Bolo de fubá: leva ovos." in receipt.block.text and receipt.topic == ""
    assert "Na sacola, Bolo de fubá: leva ovos" in look(world).read
    act(world, avoid("ovos", has="não"), slot="m4:1")
    assert "avisou que evita" not in look(world).read
    assert not world.customer.metadata.get("avoids") and "avoids" not in cart(world).data        # nem na conta, nem no pedido


def test_the_allergy_keeps_whose_it_is_and_only_the_words_the_person_wrote(world):
    """No sim, isto vai à observação que a cozinha lê: o que a IA reescreveu não entra."""
    bound = ConversationBinding.objects.create(conversation=world.talk, provider="manychat", account="a", transport_channel="whatsapp",
                                               subject="s", connection_key="k")
    world.talk.messages.create(role="user", kind="inbound", text="Meu filho tem alergia forte a ovo, tá?", binding=bound)
    act(world, avoid("ovos", "de outra pessoa", "Meu filho tem alergia forte a ovo"), avoid("ovos", words="alergia grave a ovos"))
    act(world, avoid("ovos", "de outra pessoa", "Meu filho tem alergia forte a ovo"), slot="m2:1")        # de novo não repete
    noted = Conversation.objects.get(pk=world.talk.pk).flags["avoids"]
    assert sorted((one["about"], one["whose"], one["words"]) for one in noted) == [
        ("ovos", "da própria pessoa", ""), ("ovos", "de outra pessoa", "Meu filho tem alergia forte a ovo")]
    assert "avisou que evita: ovos (da própria pessoa), ovos (de outra pessoa)" in look(world).read
    act(world, avoid("ovos", has="não"), slot="m3:1")
    assert "avisou que evita: ovos (de outra pessoa)" in look(world).read        # tirar a dela não tira a do filho


def test_the_cart_says_from_the_start_in_which_conversation_it_was_born(world):
    Conversation.objects.filter(pk=world.talk.pk).update(session_key="")
    act(world, put("PAO", 1))
    assert cart(world).data["concierge"] == {"conversation_id": world.talk.pk}


def test_an_allergy_is_forgotten_after_a_day_of_silence(world):
    act(world, avoid("ovos"))
    assert "avisou que evita: ovos" in look(world).read
    talk = Conversation.objects.get(pk=world.talk.pk)
    talk.flags["avoids"][0]["at"] = (timezone.now() - timedelta(hours=30)).isoformat()
    talk.save(update_fields=["flags"])
    assert "avisou que evita" not in look(world).read
    bound = ConversationBinding.objects.create(conversation=talk, provider="manychat", account="a", transport_channel="whatsapp", subject="s",
                                               connection_key="k")
    message = talk.messages.create(role="user", kind="inbound", text="oi", binding=bound)
    talk.messages.filter(pk=message.pk).update(created_at=timezone.now() - timedelta(hours=20))
    assert "avisou que evita: ovos" in look(world).read        # a conversa seguiu: nunca houve um dia de silêncio


def test_the_location_answers_the_question_of_the_address(world):
    act(world, receive(mode="pickup"))
    act(world, receive(mode="delivery"), slot="m2:1")
    ask = look(world).ask
    assert ask.kind == "sealed:location" and "localização" in ask.block.text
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
    assert "Rua Secreta, 7" in receipt.block.text and "Secreta" not in receipt.block.read and cart(world).data["saved_address_id"]
    assert next(o for o in look(world, assurance="transported").offers if o.ref == "receive").args["place"] == {"enum": [""]}


def test_the_cart_of_the_site_comes_to_the_conversation(world, settings, atlas):
    settings.SHOPMAN_CONCIERGE = {**getattr(settings, "SHOPMAN_CONCIERGE", {}), "transfer_enabled": True}
    journey.seed_channel("whatsapp", "WhatsApp", config=journey.WEB_CHANNEL_CONFIG)
    listing = journey.seed_listing("whatsapp", "WhatsApp")
    for row in ListingItem.objects.filter(listing__ref="web"):
        ListingItem.objects.create(listing=listing, product=row.product, price_q=row.price_q)
    site = cart(world)
    Conversation.objects.filter(pk=world.talk.pk).update(channel_ref="whatsapp", session_key="")
    assert "bring" not in [offer.ref for offer in look(world, assurance="transported").offers]
    assert "bring" in [offer.ref for offer in look(world).offers]
    refused = act(world, Call("bring", {}), put("FORA", 1))
    assert refused.state == "refused" and Session.objects.get(pk=site.pk).state == "open"        # tudo ou nada nas duas pontas
    receipt = act(world, Call("bring", {}), put("PAO", 3))
    mine = cart(world)
    assert receipt.state == "applied" and items(mine) == {"Pão de campanha": 3} and mine.channel_ref == "whatsapp"
    assert mine.data["customer"]["ref"] == world.customer.ref and Session.objects.get(pk=site.pk).state == "abandoned"
    assert mine.data["concierge"] == {"conversation_id": world.talk.pk}
    assert act(world, Call("bring", {}), slot="m2:1").state == "refused"        # já veio: não há outra a trazer
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "transfer_enabled": False}
    assert "bring" not in [offer.ref for offer in look(world).offers]
