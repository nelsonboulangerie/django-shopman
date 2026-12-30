"""Duas mensagens ao mesmo tempo, em duas conexões. O SQLite não tem trava de linha: isto só se prova no Postgres."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from django.db import close_old_connections, connection, connections
from shopman.orderman.models import Session

from shopman.shop.attribute_defaults import ensure_definitions
from shopman.shop.conversational.kernel.contracts import Call, Party
from shopman.shop.models import Conversation
from shopman.shop.services import account
from shopman.storefront.concierge import inbound_sweep
from shopman.storefront.conversation.acting import ShopStore, _Asked, _Change
from shopman.storefront.tests.conversation.test_reading import _options

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("service_hours_clock"),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Exige duas conexões independentes no PostgreSQL"),
]


@pytest.fixture(autouse=True)
def _the_attributes_of_the_house(db):
    """O registro nasce numa migração, e o caso anterior esvaziou o banco: sem ele, ler a alergia falha."""
    ensure_definitions()


def _alone(work):
    """Numa linha de execução com a sua conexão."""
    close_old_connections()
    try:
        return work()
    finally:
        connections.close_all()


def _at_once(*works):
    with ThreadPoolExecutor(len(works)) as pool:
        return [done.result(60) for done in [pool.submit(_alone, work) for work in works]]


def _together(world, monkeypatch, *asked, assurance="verified"):
    """Os pedidos partem juntos: cada um já leu a sacola, e só então disputam as travas."""
    ready, locate = Barrier(len(asked)), _Asked.locate

    def after_both_read(self, page):
        locate(self, page)
        ready.wait(20)

    monkeypatch.setattr(_Asked, "locate", after_both_read)
    return _at_once(*(lambda call=call, slot=slot: ShopStore().act(Party(str(world.talk.pk), assurance, 0), (call,), slot=slot)
                      for call, slot in asked))


def _items(world) -> dict[str, int]:
    session = Session.objects.get(session_key=Conversation.objects.get(pk=world.talk.pk).session_key)
    return {line["sku"]: int(line["qty"]) for line in session.items if line["sku"] != "__DELIVERY_FEE__"}


def _slots(world) -> list[str]:
    return sorted(kept[0] for kept in Conversation.objects.get(pk=world.talk.pk).flags["receipts"])


def test_the_same_slot_twice_at_once_changes_once(world, monkeypatch):
    made, real = [], _Change.made
    monkeypatch.setattr(_Change, "made", lambda self: made.append(1) or real(self))
    put = Call("put", {"sku": "PAO", "total_in_cart": 5})
    first, second = _together(world, monkeypatch, (put, "m1:1"), (put, "m1:1"))
    assert first == second and first.state == "applied" and len(made) == 1
    assert _items(world) == {"PAO": 5} and _slots(world) == ["m1:1"]


def test_two_messages_at_once_lose_neither_the_change_nor_the_receipt(world, monkeypatch):
    note = Call("note", {"about": "pedido", "text": "sem sacola"})
    done = _together(world, monkeypatch, (Call("put", {"sku": "PAO", "total_in_cart": 5}), "m1:1"), (note, "m2:1"))
    assert [receipt.state for receipt in done] == ["applied", "applied"] and _slots(world) == ["m1:1", "m2:1"]
    assert _items(world) == {"PAO": 5} and Session.objects.get(state="open").data["order_notes"] == "sem sacola"


def test_two_quantities_at_once_never_add_up(world, monkeypatch):
    _together(world, monkeypatch, *((Call("put", {"sku": "PAO", "total_in_cart": qty}), f"m{qty}:1") for qty in (3, 5)))
    assert _items(world)["PAO"] in (3, 5) and _slots(world) == ["m3:1", "m5:1"]


@pytest.mark.parametrize("slots", [("m1:1", "m1:1"), ("m1:1", "m2:1")])
def test_two_changes_of_the_same_line_at_once_never_change_both(world, monkeypatch, slots):
    """Dois com ovo, e "um sem ovo" chega duas vezes. Na mesma vaga, um recibo; em duas, a segunda não acha mais uma linha só."""
    _options(("adicional", 0, {"ovo": ["ovos"]}))
    who = Party(str(world.talk.pk), "verified", 0)
    ShopStore().act(who, (Call("put", {"sku": "PAO", "total_in_cart": 0}), Call("put:PAO", {"total_in_cart": 2, "adicional": "ovo"})), slot="m0:1")
    swap = Call("change:PAO", {"how_many": 1, "adicional": "sem adicional"})
    first, second = _together(world, monkeypatch, *((swap, slot) for slot in slots))
    assert sorted((first.state, second.state)) == (["applied", "applied"] if len({*slots}) == 1 else ["applied", "refused"])
    session = Session.objects.get(state="open")
    assert {line["name"]: int(line["qty"]) for line in session.items if line["sku"] == "PAO"} == {"Pão de campanha": 1, "Pão de campanha (+ ovo)": 1}


def test_two_first_messages_of_someone_unknown_open_one_cart(world, monkeypatch):
    """Sem conta não há cliente a trancar: quem segura é a conversa."""
    Session.objects.all().delete()
    Conversation.objects.filter(pk=world.talk.pk).update(customer_ref="", session_key="")
    done = _together(world, monkeypatch, *((Call("put", {"sku": "PAO", "total_in_cart": qty}), f"m{qty}:1") for qty in (3, 5)), assurance="anonymous")
    assert [receipt.state for receipt in done] == ["applied", "applied"] and _slots(world) == ["m3:1", "m5:1"]
    assert Session.objects.filter(state="open").count() == 1 and _items(world)["PAO"] in (3, 5)


@pytest.mark.parametrize("winner", ["a mudança", "a exclusão"])
def test_deleting_the_account_at_the_same_time_never_deadlocks(world, monkeypatch, winner):
    """A exclusão tranca o cliente e depois apaga a conversa. Quem tranca na ordem contrária espera por ela para sempre."""
    changing, deleting = Event(), Event()
    real, revoke = _Change._own, account.hashlib.sha256

    def holding(self):
        changing.set()
        deleting.wait(2)        # com a ordem certa a exclusão espera do lado de fora, e isto só passa o prazo
        return real(self)

    def locked(*args):        # a primeira coisa que a exclusão faz com o cliente trancado
        deleting.set()
        if winner == "a exclusão":
            changing.wait(2)
            changing.set()        # espera uma vez só: a exclusão passa por aqui muitas vezes
        return revoke(*args)

    monkeypatch.setattr(_Change, "_own", holding)
    monkeypatch.setattr(account.hashlib, "sha256", locked)

    def change():
        if winner == "a exclusão":
            deleting.wait(20)
        return ShopStore().act(Party(str(world.talk.pk), "verified", 0), (Call("put", {"sku": "PAO", "total_in_cart": 5}),), slot="m1:1")

    def delete():
        if winner == "a mudança":
            changing.wait(20)
        return account.anonymize_customer(world.customer)

    receipt, gone = _at_once(change, delete)
    assert receipt.state == ("applied" if winner == "a mudança" else "refused") and gone[0] == world.customer.ref
    assert not Conversation.objects.filter(pk=world.talk.pk).exists()
    assert not Session.objects.filter(state="open", data__customer__ref=world.customer.ref).exists()


def test_the_sweep_of_the_minutes_erases_neither_the_receipt_nor_the_allergy(world, monkeypatch):
    """A varredura do ManyChat segue viva com a Concierge antiga desligada, e grava nas mesmas marcas da conversa."""
    changing, marked, real = Event(), Event(), _Change._tell

    def holding(self, *was_and_is):
        changing.set()
        marked.wait(2)        # sem trava a varredura já leu as marcas de antes; com ela, espera, e isto só passa o prazo
        return real(self, *was_and_is)

    monkeypatch.setattr(_Change, "_tell", holding)
    allergy = Call("allergy", {"about": "ovos", "whose": "", "words": ""})

    def sweep():
        changing.wait(20)
        inbound_sweep._mark(world.talk, checked_at="agora")
        marked.set()

    receipt, _none = _at_once(
        lambda: ShopStore().act(Party(str(world.talk.pk), "verified", 0), (Call("put", {"sku": "PAO", "total_in_cart": 5}), allergy), slot="m1:1"), sweep)
    flags = Conversation.objects.get(pk=world.talk.pk).flags
    assert receipt.state == "applied" and _slots(world) == ["m1:1"] and [one["about"] for one in flags["avoids"]] == ["ovos"]
    assert flags["inbound_sweep"] == {"checked_at": "agora"}
