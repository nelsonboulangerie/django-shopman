"""O "sim" ao mesmo tempo que outra coisa, em duas conexões. O SQLite não tem trava de linha: isto só se prova no Postgres."""

from __future__ import annotations

from dataclasses import replace
from threading import Barrier, Event
from uuid import uuid4

import pytest
from django.db import connection
from django.utils import timezone
from shopman.orderman.models import Order, Session

from shopman.shop.attribute_defaults import ensure_definitions
from shopman.shop.models import Conversation
from shopman.storefront.conversation import acting, closing
from shopman.storefront.services import account_privacy
from shopman.storefront.tests.conversation.test_acting_race_postgres import _at_once
from shopman.storefront.tests.conversation.test_closing import answer, ready, stranger

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("service_hours_clock"),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Exige duas conexões independentes no PostgreSQL"),
]


@pytest.fixture(autouse=True)
def _reference():
    """O teste transacional anterior apaga o que a migração semeou."""
    ensure_definitions()


def _both_read_first(monkeypatch):
    """Cada sim já leu a conversa e a pergunta de pé, e só então disputam as travas."""
    both, lock = Barrier(2), acting.lock_active_customer

    def after_both_read(**who):
        both.wait(20)
        return lock(**who)

    monkeypatch.setattr(acting, "lock_active_customer", after_both_read)


def test_the_same_yes_twice_at_once_makes_one_order_and_one_receipt(world, monkeypatch):
    ask = ready(world)
    _both_read_first(monkeypatch)
    first, second = _at_once(lambda: answer(world, ask), lambda: answer(world, ask))
    assert first == second and first.state == "applied" and Order.objects.get().ref in first.block.text
    kept = Conversation.objects.get(pk=world.talk.pk).flags["receipts"]
    assert [slot for slot, *_told in kept].count(ask.id) == 1 and not Session.objects.filter(state="open").exists()


def test_two_different_yeses_at_once_never_make_two_orders(world, monkeypatch):
    """A pergunta velha e a nova, respondidas juntas: uma fecha; a outra ouve o pedido que nasceu ou a recusa."""
    ask = ready(world)
    _both_read_first(monkeypatch)
    old = replace(ask, id=f"{ask.id}9")
    done, late = _at_once(lambda: answer(world, ask), lambda: answer(world, old))
    if done.state == "applied":
        assert Order.objects.count() == 1 and (late.state == "refused" or late.block.text == done.block.text)
    else:        # a velha chegou antes, foi recusada, e a pergunta mudou de id
        assert late.state == "refused" and not Order.objects.exists()


@pytest.mark.parametrize("proven", [True, False], ids=["provou o número", "não provou"])
@pytest.mark.parametrize("winner", ["o sim", "a exclusão"])
def test_a_yes_while_the_account_is_deleted_never_deadlocks(world, monkeypatch, winner, proven):
    """A exclusão do site tranca o cliente e depois a conversa. O envio tranca o cliente do telefone, mesmo de quem não o provou."""
    who = {} if proven else {"assurance": "anonymous"}
    ask = ready(world) if proven else stranger(world)
    if not proven:
        Conversation.objects.filter(pk=world.talk.pk).update(phone=world.customer.phone)
    closing_now, deleting = Event(), Event()
    real, settle = closing._Desk.answer, account_privacy._settle_storefront_records

    def holding(self, change):
        closing_now.set()
        deleting.wait(2)        # com a ordem certa a exclusão espera do lado de fora, e isto só passa o prazo
        return real(self, change)

    def locked(customer):        # o primeiro efeito da exclusão, com o cliente trancado e o pedido em andamento já conferido
        deleting.set()
        if winner == "a exclusão":
            closing_now.wait(2)
        return settle(customer)

    monkeypatch.setattr(closing._Desk, "answer", holding)
    monkeypatch.setattr(account_privacy, "_settle_storefront_records", locked)

    def yes():
        if winner == "a exclusão":
            deleting.wait(20)
        return answer(world, ask, **who)

    def delete():
        if winner == "o sim":
            closing_now.wait(20)
        try:
            return account_privacy.delete_account(customer=world.customer, idempotency_key=str(uuid4()), authorized_at=timezone.now())
        except account_privacy.AccountDeletionBlocked as error:
            return error

    receipt, gone = _at_once(yes, delete)
    active, talk = type(world.customer).objects.get(pk=world.customer.pk).is_active, Conversation.objects.filter(pk=world.talk.pk)
    if winner == "a exclusão":
        assert (receipt.state, Order.objects.count(), active) == ("refused", 0, False), (receipt, gone)
        assert talk.exists() is not proven        # o telefone sozinho não prova de quem é a conversa: é a regra da exclusão
        return
    assert receipt.state == "applied" and Order.objects.count() == 1
    if proven:        # pedido em andamento segura a exclusão, como no site
        assert isinstance(gone, account_privacy.AccountDeletionBlocked) and active and talk.exists()
