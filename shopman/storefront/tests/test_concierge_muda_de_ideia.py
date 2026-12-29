# ruff: noqa: F401, F811
"""Quem volta atrás é atendido: "tira 1", "mais 1", "tira 1" de novo mexe na sacola de novo (DEV-2026-1792).

O pedido repetido recebia o recibo do primeiro: a sacola não mudava, e a Concierge dizia que sim.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from django.test import override_settings
from shopman.orderman.models import Order, Session

from shopman.shop.models import Shop
from shopman.shop.tests.test_conversational_execute_postgres import world
from shopman.storefront.concierge import service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_troca_no_turno import order_on_air

pytestmark = pytest.mark.django_db(transaction=True)

CLOSING = (("pode fechar", {"act": "place_order"}), ("quarta", {"act": "choose_fulfillment", "day": "wednesday"}),
           ("vou buscar", {"act": "choose_fulfillment", "mode": "pickup"}),
           ("às 15h", {"act": "choose_fulfillment", "time": "15:00"}))


class _AI:
    def __init__(self, act):
        self.act, self.messages = act, self

    def create(self, **request):
        reading = self.act(request) if callable(self.act) else self.act
        blank = {"span": "", "product": "", "qty": 0, "change": "", "day": "", "mode": "", "time": "", "payment": ""}
        body = {"acts": [{**blank, **act} for act in (reading if isinstance(reading, list) else [reading])], "choice": 0}
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(body))])


def _cart(qty, change):
    return {"act": "change_quantity", "product": "pão francês", "qty": qty, "change": change}


def _pay(method):
    return {"act": "choose_payment", "payment": method}


@pytest.fixture
def deliver(order_on_air):
    def receive(text, event_id):
        with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
            return _receive(order_on_air, text, event_id)

    def turn():
        with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
            return service.run_turn(order_on_air.pk, _binding(order_on_air).pk)

    return SimpleNamespace(receive=receive, turn=turn)


@pytest.fixture
def talk(deliver, outbox, monkeypatch):
    from shopman.storefront.concierge import model_reader, profile

    shop = Shop.load()
    for field in profile.SWITCH_FIELD.values():
        setattr(shop, field, True)
    shop.save()
    real, count = type(model_reader.NiceReader()), [0]

    def say(text, act):
        monkeypatch.setattr(model_reader, "NiceReader", lambda: real(client=_AI(act), model="m", gate=lambda t: ""))
        count[0] += 1
        deliver.receive(text, f"volta-atras-{count[0]}")
        deliver.turn()
        return outbox.sent[-1]

    return say


def _units():
    return sum(int(line["qty"]) for line in Session.objects.latest("pk").items)


def test_the_cart_follows_every_change_of_mind(talk):
    talk("quero 2 pão francês", _cart(2, "add"))
    for text, act, expected in (("tira 1 pão francês", _cart(1, "remove"), 1), ("mais 1 pão francês", _cart(1, "add"), 2),
                                ("tira 1 pão francês", _cart(1, "remove"), 1), ("mais 1 pão francês", _cart(1, "add"), 2),
                                ("tira o pão francês", _cart(0, "remove_all"), 0), ("quero 2 pão francês", _cart(2, "add"), 2)):
        said = talk(text, act)
        assert _units() == expected and (not expected or f"{expected} × “Pão Francês”" in said)


def test_the_order_leaves_the_way_the_customer_chose_last(talk):
    talk("quero 2 pão francês", _cart(2, "add"))
    for step in (*CLOSING, ("pix", _pay("pix")), ("melhor quinta", {"act": "choose_fulfillment", "day": "thursday"}),
                 ("às 15h", {"act": "choose_fulfillment", "time": "15:00"})):
        talk(*step)
    day = Session.objects.latest("pk").data["delivery_date"]
    talk("quarta mesmo", {"act": "choose_fulfillment", "day": "wednesday"})
    assert Session.objects.latest("pk").data["delivery_date"] < day
    talk("às 15h", {"act": "choose_fulfillment", "time": "15:00"})
    talk("cartão", _pay("card"))
    said = talk("melhor pix", _pay("pix"))
    assert "Pagamento: Pix" in said and "Posso registrar?" in said
    talk("sim", {"act": "affirm"})
    assert Order.objects.get().data["payment"]["method"] == "pix"


def test_the_same_message_delivered_twice_changes_the_cart_once(talk, deliver, outbox):
    talk("quero 1 pão francês", _cart(1, "add"))
    sent = len(outbox.sent)
    deliver.receive("quero 1 pão francês", "volta-atras-1")
    deliver.turn()
    assert _units() == 1 and len(outbox.sent) == sent


def test_two_messages_together_add_up_with_the_ai_down(talk, deliver):
    def down(request):
        raise ConnectionError("IA fora do ar")

    talk("quero 1 pão francês", _cart(1, "add"))
    deliver.receive("mais 1 pão francês", "volta-atras-junto")
    talk("mais 2 pão francês", down)
    assert _units() == 4


def test_a_crash_after_the_change_does_not_add_again(talk, deliver, order_on_air, monkeypatch):
    """O processo morre depois de a sacola mudar e antes da resposta: a nova tentativa da mesma mensagem não soma."""
    from shopman.shop.conversational.commerce_execute import ShopmanCommerceExecute

    talk("quero 1 pão francês", _cart(1, "add"))
    talk("mais 1", _cart(1, "add"))
    execute = ShopmanCommerceExecute.execute

    def die_after(self, *args):
        execute(self, *args)
        raise SystemExit("processo morto")

    with monkeypatch.context() as patch:
        patch.setattr(ShopmanCommerceExecute, "execute", die_after)
        with pytest.raises(SystemExit):
            talk("mais 1", _cart(1, "add"))
    assert _units() == 3
    type(order_on_air).objects.filter(pk=order_on_air.pk).update(claim_until=None)
    deliver.turn()
    assert _units() == 3


def _read_lines(request):
    said = request["messages"][0]["content"].split("<<<\n", 1)[1].split("\n>>>", 1)[0]
    return [_cart(int(number), "add") for number in re.findall(r"mais (\d+)", said)]


@pytest.mark.parametrize("second", [2, 1], ids=["diferentes", "iguais"])
@pytest.mark.parametrize("when", ["lendo", "mudou"])
def test_two_messages_almost_together_are_both_done(talk, deliver, monkeypatch, second, when):
    """A segunda chega com a primeira sendo lida, ou já na sacola e sem resposta: as duas valem, uma vez cada."""
    from shopman.shop.conversational.commerce_execute import ShopmanCommerceExecute

    talk("quero 1 pão francês", _cart(1, "add"))
    arrived, execute = [], ShopmanCommerceExecute.execute

    def arrive():
        if not arrived:
            arrived.append(deliver.receive(f"mais {second} pão francês", "volta-atras-junto"))

    def read(request):
        if when == "lendo":
            arrive()
        return _read_lines(request)

    def change(self, *args):
        done = execute(self, *args)
        arrive()
        return done

    if when == "mudou":
        monkeypatch.setattr(ShopmanCommerceExecute, "execute", change)
    talk("mais 1 pão francês", read)
    deliver.turn(), deliver.turn()  # o trabalho que a segunda mensagem agendou
    assert _units() == 2 + second


@pytest.mark.parametrize(("said", "change", "quantity"), [
    ([("add", 1), ("add", 2)], "add", "3"), ([("set", 2), ("add", 1)], "set", "3"),
    ([("add", 2), ("remove", 1)], "add", "1"), ([("add", 1), ("remove", 3)], "remove", "2"),
    ([("add", 2), ("set", 5)], "set", "5"), ([("remove_all", 0), ("add", 3)], "set", "3"),
], ids=str)
def test_changes_of_the_same_item_become_one(said, change, quantity):
    from shopman.storefront.concierge import model_reader

    assert hasattr(model_reader, "combined")
    acts = [{"act": "change_quantity", "fields": {"mention": "pão", "change": how, **({"quantity": str(n)} if n else {})}}
            for how, n in said]
    other = {"act": "change_quantity", "fields": {"mention": "brioche", "change": "add", "quantity": "1"}}
    first, second = model_reader.combined([*acts, other])
    assert (first["fields"]["change"], first["fields"]["quantity"]) == (change, quantity) and second == other


def test_the_same_command_is_still_done_once(world):
    """A retentativa do MESMO comando encontra o recibo dele; o pedido registrado segue com a chave de sempre."""
    from shopman.shop.conversational import ledgers

    assert hasattr(ledgers, "DurableReceiptLedger")
    _clock, command = world
    ledger, (_grant, first), (_other, again) = ledgers.DurableReceiptLedger(), command(), command()
    kept = ledger.register(first)
    assert ledger.register(first) is kept and ledger.register(again) is not kept
    assert not {"commit_order", "repeat_order", "cancel_order"} & ledgers.REPEATABLE_ACTIONS
