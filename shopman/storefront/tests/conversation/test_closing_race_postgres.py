"""O "sim" ao mesmo tempo que outra coisa, em duas conexões. O SQLite não tem trava de linha: isto só se prova no Postgres."""

from __future__ import annotations

from dataclasses import replace
from threading import Barrier, Event
from uuid import uuid4

import pytest
from django.db import connection, transaction
from django.utils import timezone
from shopman.orderman.exceptions import InvalidTransition
from shopman.orderman.models import Order, Session
from shopman.payman.service import PaymentService

from shopman.shop.attribute_defaults import ensure_definitions
from shopman.shop.conversational.kernel.contracts import Call
from shopman.shop.models import Conversation
from shopman.shop.services import checkout, customer_orders, operator_orders, order_edit, payment, pix_confirmation
from shopman.shop.services.refusals import OperatorRefusal
from shopman.storefront.concierge import service
from shopman.storefront.conversation import acting, closing
from shopman.storefront.services import account_privacy
from shopman.storefront.tests.conversation.test_acting import _hears, avoid
from shopman.storefront.tests.conversation.test_acting_race_postgres import _at_once
from shopman.storefront.tests.conversation.test_closing import act, answer, look, ordered, ready, stranger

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


# ── cancelar e o dinheiro ────────────────────────────────────────────────────


def _asked_to_cancel(world, *, status="new", paid=False, old=False):
    """Um pedido com o Pix ``g1``, e a pergunta do cancelamento que a pessoa leu. ``old``: o ``g1`` já foi trocado por outro."""
    order = ordered(world)
    intent = PaymentService.create_intent(order.ref, order.total_q, "pix", gateway="mock", gateway_id="g1")
    if old:
        PaymentService.cancel(intent.ref, reason="trocado")
        intent = PaymentService.create_intent(order.ref, order.total_q, "pix", gateway="mock", gateway_id="g2")
    Order.objects.filter(pk=order.pk).update(status=status, data={**order.data, "payment": {**order.data["payment"], "intent_ref": intent.ref}})
    if paid:
        _pays()
    assert act(world, Call("cancel", {"order": order.ref}), slot="m2:1").state == "applied"
    return order, look(world).ask


def _pays():
    pix_confirmation.confirm_pix(txid="g1", e2e_id="e1", amount="50.00")


def _money(order) -> tuple[int, int]:
    """O que entrou e o que voltou, em todas as cobranças do pedido."""
    intents = PaymentService.get_by_order(order.ref)
    return tuple(sum(total(intent.ref) for intent in intents) for total in (PaymentService.captured_total, PaymentService.refunded_total))


def _the_yes_holds(monkeypatch, other: Event, found):
    """O sim para depois de conferir a pergunta e antes de cancelar. ``seen`` guarda o que ``found`` lê nessa hora."""
    checked, seen, real = Event(), [], customer_orders.cancel

    def cancelling(order, **who):
        checked.set()
        other.wait(2)        # com a trava o outro espera do lado de fora, e isto só passa o prazo
        seen.append(found(Order.objects.get(pk=order.pk)))
        return real(order, **who)

    monkeypatch.setattr(customer_orders, "cancel", cancelling)
    return checked, seen


def _first(work, done: Event, released: Event):
    """O outro lado chega antes: fez o que fez, ainda não confirmou no banco, e o sim chega nesse instante."""
    with transaction.atomic():
        result = work()
        done.set()
        released.wait(2)
    return result


@pytest.mark.parametrize("status", ["new", "accepted"])
@pytest.mark.parametrize("old", [False, True], ids=["o Pix da vez", "o Pix do QR antigo"])
@pytest.mark.parametrize("winner", ["o sim", "o Pix"])
def test_the_pix_that_lands_while_the_person_cancels_is_what_she_read_and_never_stays(world, monkeypatch, winner, status, old):
    """O que a pergunta disse do dinheiro é o que há na hora de cancelar, e Pix pago não fica em pedido cancelado."""
    order, ask = _asked_to_cancel(world, status=status, old=old)
    assert "Nada foi cobrado até agora." in ask.block.text
    landed, answered = Event(), Event()
    if winner == "o sim":
        checked, seen = _the_yes_holds(monkeypatch, landed, payment.held_by_order_q)

        def pays():
            checked.wait(20)
            _pays()
            landed.set()

        receipt, _none = _at_once(lambda: answer(world, ask), pays)
        assert receipt.state == "applied" and seen == [0]        # leu "nada foi cobrado", e era verdade ao cancelar
    else:
        step = "_book_pix_outside_charge" if old else "_capture_charge"        # onde o dinheiro entra no livro
        books = getattr(pix_confirmation, step)

        def booking(*args, **more):
            if not old:        # a cobrança da vez fica trancada, e o sim espera por ela
                return _first(lambda: books(*args, **more), landed, answered)
            booked = books(*args, **more)        # o do QR antigo nasce noutra cobrança: já está no livro quando o sim chega
            landed.set()
            answered.wait(20)
            return booked

        monkeypatch.setattr(pix_confirmation, step, booking)

        def yes():
            landed.wait(20)
            receipt = answer(world, ask)
            answered.set()
            return receipt

        receipt, _none = _at_once(yes, _pays)
        order.refresh_from_db()
        assert receipt.state == "refused" and order.status == status and _money(order) == (5000, 0)        # leu "nada foi cobrado": não vale mais
        again = look(world).ask
        assert again.id != ask.id and "devolvemos os R$ 50,00 do seu Pix" in again.block.text.replace("\u00a0", " ")
        assert answer(world, again).state == "applied"
    _pays()        # o provedor repete o aviso: nem segunda entrada, nem segunda devolução
    order.refresh_from_db()
    assert order.status == "cancelled" and _money(order) == (5000, 5000)


@pytest.mark.parametrize("status", ["new", "accepted"])
def test_the_cancel_that_lands_between_the_money_and_the_news_of_it(world, monkeypatch, status):
    """O dinheiro entrou, o pedido ainda não foi avisado, e a pessoa, que já lê "devolvemos", cancela nesse meio."""
    order, _ask = _asked_to_cancel(world, status=status)
    booked, answered, claim = Event(), Event(), pix_confirmation._claim_paid_dispatch

    def claiming(*args):
        booked.set()
        answered.wait(20)
        return claim(*args)

    def yes():
        booked.wait(20)
        ask = look(world).ask
        assert "devolvemos os R$ 50,00 do seu Pix" in ask.block.text.replace("\u00a0", " ")
        receipt = answer(world, ask)
        answered.set()
        return receipt

    monkeypatch.setattr(pix_confirmation, "_claim_paid_dispatch", claiming)
    receipt, _none = _at_once(yes, _pays)
    order.refresh_from_db()
    assert receipt.state == "applied" and order.status == "cancelled" and _money(order) == (5000, 5000)


@pytest.mark.parametrize("winner", ["o sim", "a cozinha"])
def test_the_kitchen_that_starts_while_the_person_cancels_never_cooks_a_cancelled_order(world, monkeypatch, winner):
    order, ask = _asked_to_cancel(world, status="accepted", paid=True)
    assert "devolvemos os R$ 50,00 do seu Pix" in ask.block.text.replace("\u00a0", " ")
    started, answered = Event(), Event()

    def cooks():
        try:
            return operator_orders.advance_order(Order.objects.get(pk=order.pk), actor="cozinha")
        except (OperatorRefusal, InvalidTransition) as error:
            return error

    if winner == "o sim":
        checked, seen = _the_yes_holds(monkeypatch, started, lambda now: now.status)

        def kitchen():
            checked.wait(20)
            result = cooks()
            started.set()
            return result

        receipt, cooked = _at_once(lambda: answer(world, ask), kitchen)
        order.refresh_from_db()
        assert receipt.state == "applied" and seen == ["accepted"] and isinstance(cooked, Exception)
        assert order.status == "cancelled" and _money(order) == (5000, 5000)
        return

    def yes():
        started.wait(20)
        receipt = answer(world, ask)
        answered.set()
        return receipt

    receipt, cooked = _at_once(yes, lambda: _first(cooks, started, answered))
    order.refresh_from_db()
    assert receipt.state == "refused" and cooked == order.status == "preparing" and _money(order) == (5000, 0)
    assert "não pode mais ser cancelado" in look(world).ask.block.text


# ── a equipe assume ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("winner", ["o sim", "a equipe"])
def test_the_team_that_takes_over_while_the_person_says_yes(world, monkeypatch, winner):
    """Pedido que nasce, nasce com a conversa ainda da Concierge, e a equipe o encontra. Depois que ela assume, não nasce."""
    ask = ready(world)
    _hears(world, "sim")
    taken, answered, seen = Event(), Event(), []

    def takes():
        talk = Conversation.objects.get(pk=world.talk.pk)
        return service.mark_handoff(talk, talk.transport_bindings.get(), "Equipe assumiu a conversa")

    if winner == "o sim":
        checked, real = Event(), checkout.process_ops

        def sealing(**order):
            checked.set()
            taken.wait(2)
            seen.append(Conversation.objects.get(pk=world.talk.pk).state)
            return real(**order)

        monkeypatch.setattr(checkout, "process_ops", sealing)

        def team():
            checked.wait(20)
            takes()
            taken.set()

        receipt, _none = _at_once(lambda: answer(world, ask), team)
        talk = Conversation.objects.get(pk=world.talk.pk)
        assert receipt.state == "applied" and seen == ["active"]
        assert talk.state == "handoff" and talk.last_order_ref == Order.objects.get().ref
        assert ask.id in [slot for slot, *_told in talk.flags["receipts"]]        # a equipe não apaga o recibo
        return

    def yes():
        taken.wait(20)
        receipt = answer(world, ask)
        answered.set()
        return receipt

    receipt, _none = _at_once(yes, lambda: _first(takes, taken, answered))
    assert receipt.state == "refused" and not Order.objects.exists() and Session.objects.filter(state="open").count() == 1
    assert Conversation.objects.get(pk=world.talk.pk).state == "handoff"


# ── a equipe escreve na observação ───────────────────────────────────────────


@pytest.mark.parametrize("winner", ["a conversa", "a equipe"])
def test_the_note_of_the_team_survives_an_allergy_told_at_the_same_time(world, monkeypatch, winner):
    order = ordered(world)
    read, wrote, noted = Event(), Event(), closing._noted

    def noting(*args):
        if winner == "a conversa":        # leu o pedido, ainda não gravou: a equipe tenta entrar aqui
            read.set()
            wrote.wait(2)
        return noted(*args)

    monkeypatch.setattr(closing, "_noted", noting)

    def team():
        if winner == "a conversa":
            read.wait(20)
        with transaction.atomic():        # como o Gestor grava: sobre o que está lá, com o pedido na mão
            now = Order.objects.select_for_update().get(pk=order.pk)
            order_edit.edit(now, notes=f"{now.data.get('order_notes') or ''} Alergia a leite".strip(), actor="equipe")
            if winner == "a equipe":
                read.set()
                wrote.wait(2)
        wrote.set()

    def tells():
        if winner == "a equipe":
            read.wait(20)
        return act(world, avoid("castanhas"), slot="m2:1")

    told, _none = _at_once(tells, team)
    order.refresh_from_db()
    assert told.state == "applied"
    assert "Alergia a leite" in order.data["order_notes"] and "castanhas" in order.data["order_notes"]
