"""Duas mensagens ao mesmo tempo, em duas conexões. O SQLite não tem trava de linha: isto só se prova no Postgres."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import close_old_connections, connection, connections
from shopman.orderman.models import Session

from shopman.shop.conversational.kernel.contracts import Call, Party
from shopman.shop.models import Conversation
from shopman.storefront.conversation.acting import ShopStore, _Change

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("service_hours_clock"),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Exige duas conexões independentes no PostgreSQL"),
]


def _together(world, monkeypatch, *asked):
    """Os pedidos partem juntos: cada um já leu a sacola, e só então disputam a trava da conversa."""
    ready, read = Barrier(len(asked)), Conversation.objects.select_for_update

    def after_both_read(*args, **kwargs):
        ready.wait(20)
        return read(*args, **kwargs)

    monkeypatch.setattr(Conversation.objects, "select_for_update", after_both_read)

    def one(call, slot):
        close_old_connections()
        try:
            return ShopStore().act(Party(str(world.talk.pk), "verified", 0), (call,), slot=slot)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(len(asked)) as pool:
        return [done.result(60) for done in [pool.submit(one, *each) for each in asked]]


def _items(world) -> dict[str, int]:
    session = Session.objects.get(session_key=Conversation.objects.get(pk=world.talk.pk).session_key)
    return {line["sku"]: int(line["qty"]) for line in session.items if line["sku"] != "__DELIVERY_FEE__"}


def _slots(world) -> list[str]:
    return sorted(kept[0] for kept in Conversation.objects.get(pk=world.talk.pk).flags["receipts"])


def test_the_same_slot_twice_at_once_changes_once(world, monkeypatch):
    made, real = [], _Change.made
    monkeypatch.setattr(_Change, "made", lambda self: made.append(1) or real(self))
    put = Call("put", {"sku": "PAO", "qty": 5})
    first, second = _together(world, monkeypatch, (put, "m1:1"), (put, "m1:1"))
    assert first == second and first.state == "applied" and len(made) == 1
    assert _items(world) == {"PAO": 5} and _slots(world) == ["m1:1"]


def test_two_messages_at_once_lose_neither_the_change_nor_the_receipt(world, monkeypatch):
    note = Call("note", {"about": "pedido", "text": "sem sacola"})
    done = _together(world, monkeypatch, (Call("put", {"sku": "PAO", "qty": 5}), "m1:1"), (note, "m2:1"))
    assert [receipt.state for receipt in done] == ["applied", "applied"] and _slots(world) == ["m1:1", "m2:1"]
    assert _items(world) == {"PAO": 5} and Session.objects.get(state="open").data["order_notes"] == "sem sacola"


def test_two_quantities_at_once_never_add_up(world, monkeypatch):
    _together(world, monkeypatch, *((Call("put", {"sku": "PAO", "qty": qty}), f"m{qty}:1") for qty in (3, 5)))
    assert _items(world)["PAO"] in (3, 5) and _slots(world) == ["m3:1", "m5:1"]
