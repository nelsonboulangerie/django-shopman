"""De qual pedido o cliente fala: o número citado escolhe, e nunca outro no lugar (DEV-2026-1731, #6040).

Número que não é de pedido do cliente recebe "não achei", igual para inexistente e de outra pessoa, em cada gesto.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from shopman.orderman.contrib.refs.types import ORDER_REF
from shopman.orderman.ids import generate_order_ref
from shopman.orderman.models import Order, OrderItem

from shopman.storefront.concierge import cancellation, order_addition, order_amendment
from shopman.storefront.concierge.order_changes import NiceOrderChanges
from shopman.storefront.concierge.ports import subject_of
from shopman.storefront.tests.test_concierge_cancellation import placed  # noqa: F401 (fixture)
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
    _claim_conversation,
    _create_inbound,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_mudanca_no_pedido import _turn, order_class_on  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db

ADDRESS = "quero mudar o endereço"


def _order(customer, ref, status):  # noqa: F811
    order = Order.objects.create(ref=ref, channel_ref="whatsapp", status=status, total_q=2900, data={
        "customer_ref": customer.ref, "customer": {"name": "Ana", "ref": customer.ref},
        "fulfillment_type": "delivery", "payment": {"method": "cash", "collection": "on_delivery"},
    })
    OrderItem.objects.create(
        order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=2900, line_total_q=2900)
    return order


def _change(conversation, action, said="", *, confirmed=True):  # noqa: F811
    conversation._commercial_authority = confirmed
    changes = NiceOrderChanges(conversation)
    changes.said = said
    return changes.find(SimpleNamespace(subject=subject_of(conversation.pk)), action, {})


def _amend(conversation, text, *, order_ref=""):  # noqa: F811
    _create_inbound(conversation, text, str(uuid4()))
    return order_amendment.propose(_claim_conversation(conversation), order_amendment.read(text), text=text, order_ref=order_ref)


def _said(found):
    """O pedido em que cancelar ou acrescentar mexeria, ou o que a Nice diz no lugar."""
    return getattr(found, "order_ref", None) or getattr(found, "reason", None) or found


def _over(ref):
    return f"O pedido {ref} já foi concluído."


NOT_FOUND = "Não achei pedido seu por aqui."
MISSING = "Não achei esse pedido entre os seus pedidos."
CITED = {
    "de outra pessoa": "NB-261003-Z99",
    "de outra pessoa, com o fim igual ao meu": "NB-261003-B22",
    "inexistente": "NB-250101-X77",
    "meu, encerrado": "NB-261226-A11",
    "meu, encerrado e antigo": "NB-250601-V10",
    "meu, em andamento": "NB-261227-B22",
    "nenhum número": "",
    "código curto que não é pedido": "n123",
}
MINE_CLOSED = {"meu, encerrado", "meu, encerrado e antigo"}
NOT_MINE = {"de outra pessoa", "de outra pessoa, com o fim igual ao meu", "inexistente"}


@pytest.fixture
def in_progress(customer):  # noqa: F811
    return _order(customer, "NB-261227-B22", "new")


@pytest.fixture
def orders(conversation, customer):  # noqa: F811
    _order(customer, CITED["meu, encerrado e antigo"], "completed")
    for n in range(10):
        _order(customer, f"NB-261101-H{n}0", "completed")
    _order(customer, CITED["meu, encerrado"], "completed")
    stranger = SimpleNamespace(ref="OUTRA-PESSOA")
    for case in ("de outra pessoa", "de outra pessoa, com o fim igual ao meu"):
        _order(stranger, CITED[case], "new")
    return _order(customer, CITED["meu, em andamento"], "new")


@pytest.mark.parametrize(("case", "ready"), [
    *((case, False) for case in CITED),
    *((case, True) for case in CITED if "-" in CITED[case]),
])
def test_amending_answers_for_the_cited_number(conversation, orders, case, ready):  # noqa: F811
    cited = CITED[case]
    result = _amend(conversation, ADDRESS if ready else f"{ADDRESS} {cited}", order_ref=cited if ready else "")
    got = (result.code, result.order_ref)
    if case in NOT_MINE:
        assert (*got, result.lead) == ("no_order", "", NOT_FOUND)
    elif case in MINE_CLOSED:
        assert got == ("refused", cited)
    else:
        assert got == ("ask", orders.ref)


@pytest.mark.parametrize("action", ["cancel_order", "amend_order"], ids=["cancelar", "acrescentar"])
@pytest.mark.parametrize("case", CITED)
def test_cancelling_and_adding_answer_for_the_cited_number(conversation, orders, monkeypatch, action, case):  # noqa: F811
    # O acréscimo diz em qual pedido ia mexer; a cotação do item não é o que se prova aqui.
    monkeypatch.setattr(order_addition, "propose", lambda _conversation, *, order_ref, additions: (
        order_addition.Outcome("refused", "", order_ref, reason=order_ref)))
    found = _said(_change(conversation, action, f"mexe no meu pedido {CITED[case]}"))
    assert found == (MISSING if case in NOT_MINE else _over(CITED[case]) if case in MINE_CLOSED else orders.ref)


@pytest.mark.parametrize("case", CITED)
def test_a_ready_ref_never_cancels_another_order(conversation, orders, case):  # noqa: F811
    conversation._commercial_authority = True
    found = cancellation.self_cancellable(conversation, order_ref=CITED[case])
    assert found == (orders if case in {"meu, em andamento", "nenhum número"} else None)


# ── cada formato que existe, e o jeito de digitar ────────────────────────────────────────

REAL = [
    "BIV-260813-0", "PDV-260813-A10", "WEB-260813-A11", "WHATSAPP-260813-A12", "IFOOD-260919-4994", "NB-261003-M63",
    "CONTA-260923-002FORMA", "PDV2-261003-Z99", "9A-260919-4994", "LOJA-2-261003-K11", "LOJA_2-261003-0",
]


def _typed(ref):
    """O número como está gravado e digitado: minúscula, travessão, e espaço num hífen ou nos dois."""
    prefix, day, code = ref.rsplit("-", 2)
    dash = "\u2013"
    return [
        ref, ref.lower(), f"*{ref}*", dash.join((prefix, day, code)), f"{prefix} \u2014 {day} \u2014 {code}",
        f"{prefix} {day} {code}", f"{prefix} {day} {code}".lower(), f"{prefix} {day}-{code}", f"{prefix}-{day} {code}",
    ]


TYPED = [
    *((ref, typed) for ref in REAL for typed in _typed(ref)),
    *(("NB-261003-M63", typed) for typed in (
        "261003-M63", "261003 m63", "261003/M63", "NB261003M63", "NB  -  261003  -  M63")),
    *(("LOJA-2-261003-7", typed) for typed in ("loja 2 261003 7", "Loja_2 261003 7")),
    ("LOJA_2-261003-K12", "loja 2 261003 k12"),
    ("IFOOD-260919-4994", "ifood 260919 4994, para entrega 261227 10h"),
    ("9A-260919-4994", "para 261227, 9a 260919 4994"),
]
NOT_A_NUMBER = [
    "CEP 86050-270", "CEP 86050270", "meu telefone é 43 99999-0001", "43999990001", "+55 (43) 99999 0001", "n123",
    "rua das Flores, 261 apto a10", "dia 261003", "dia 26 12 10h", "26/12 às 10h30",
    "tel 999991 2345", "entrega 261227 10h", "dia 261227 14h", "para 261227 2 pessoas",
]
#: O prefixo existe e o resto não é de pedido nenhum: "não achei", a falha segura.
MISTYPED = ["ifood 260230 4994", "whatsapp 991123 4567", "nb 999991 2345", "9A 260919 0"]


def _gestures(conversation, monkeypatch, said):  # noqa: F811
    """O pedido em que cada gesto mexeria, ou a recusa: alterar, cancelar e acrescentar."""
    monkeypatch.setattr(order_addition, "propose", lambda _conversation, *, order_ref, additions: (
        order_addition.Outcome("refused", "", order_ref, reason=order_ref)))
    amended = _amend(conversation, f"{ADDRESS} do pedido, {said}")
    cancelled = _change(conversation, "cancel_order", f"cancela o pedido {said}")
    added = _change(conversation, "amend_order", f"põe mais um no pedido {said}")
    return (
        NOT_FOUND if (amended.code, amended.lead) == ("no_order", NOT_FOUND) else amended.order_ref,
        _said(cancelled),
        _said(added),
    )


@pytest.mark.parametrize(("ref", "typed"), TYPED)
def test_every_real_number_is_recognised(conversation, customer, in_progress, monkeypatch, ref, typed):  # noqa: F811
    order = _order(SimpleNamespace(ref="OUTRA-PESSOA"), ref, "new")
    assert _gestures(conversation, monkeypatch, typed) == (NOT_FOUND, MISSING, MISSING), "de outra pessoa"
    order.data["customer_ref"] = order.data["customer"]["ref"] = customer.ref
    order.save(update_fields=["data"])
    assert _gestures(conversation, monkeypatch, typed) == (ref, ref, ref), "meu, em andamento"
    Order.objects.filter(pk=order.pk).update(status="completed")
    assert _gestures(conversation, monkeypatch, typed) == (ref, _over(ref), _over(ref)), "meu, encerrado"


@pytest.mark.parametrize("ref", REAL)
def test_a_ready_short_code_finds_any_ending(conversation, customer, in_progress, ref):  # noqa: F811
    _order(customer, ref, "new")
    assert _amend(conversation, ADDRESS, order_ref=ref.rsplit("-", 1)[-1].lower()).order_ref == ref


@pytest.mark.parametrize("said", NOT_A_NUMBER)
def test_other_numbers_are_not_an_order(conversation, in_progress, monkeypatch, said):  # noqa: F811
    assert _gestures(conversation, monkeypatch, said) == (in_progress.ref,) * 3


@pytest.mark.parametrize("said", MISTYPED)
def test_a_known_prefix_with_a_wrong_number_is_not_found(conversation, in_progress, monkeypatch, said):  # noqa: F811
    for ref in REAL:
        _order(SimpleNamespace(ref="OUTRA-PESSOA"), ref, "new")
    assert _gestures(conversation, monkeypatch, said) == (NOT_FOUND, MISSING, MISSING)


@pytest.mark.parametrize("ending", [None, "4994", "0", "002FORMA"])
@pytest.mark.parametrize("prefix", ["WEB", "X1", "9A", "43", "PDV2", "LOJA-2", "LOJA_2", "A-", "A" * 40])
def test_the_pattern_follows_the_official_order_ref(conversation, customer, in_progress, prefix, ending):  # noqa: F811
    ref = generate_order_ref(channel_ref=prefix)
    assert re.match(ORDER_REF.validator, ref), "o prefixo precisa ser válido no formato oficial"
    ref = f"{ref.rsplit('-', 1)[0]}-{ending}" if ending else ref
    order = _order(SimpleNamespace(ref="OUTRA-PESSOA"), ref, "new")
    for said in _typed(ref):
        assert _said(_change(conversation, "cancel_order", f"cancela o {said}.")) == MISSING, said
    order.data["customer_ref"] = order.data["customer"]["ref"] = customer.ref
    order.save(update_fields=["data"])
    for said in _typed(ref):
        assert _said(_change(conversation, "cancel_order", f"cancela o {said}.")) == ref, said


@pytest.mark.parametrize(("said", "lookups"), [
    ("cancela meu pedido", 0), ("cancela o NB-261003-M63", 0), ("cancela o 261003 M63", 1),
    ("cancela o ifood 260919 4994", 1), ("entrega 261227 10h, ifood 260919 4994 ou biv 260813 0", 1),
])
def test_the_prefix_is_looked_up_once_and_only_when_needed(conversation, in_progress, said, lookups):  # noqa: F811
    with CaptureQueriesContext(connection) as queries:
        _change(conversation, "cancel_order", said)
    assert len([q for q in queries if "prefix_index" in q["sql"]]) == lookups


@pytest.mark.parametrize("mine", [*_typed("NB-261227-B22"), "b22"])
def test_his_number_wins_over_one_that_is_not_his(conversation, in_progress, monkeypatch, mine):  # noqa: F811
    _order(SimpleNamespace(ref="OUTRA-PESSOA"), "NB-261003-Z99", "new")
    for said in (f"NB-261003-Z99 ou o {mine}", f"{mine} ou o 261003 z99", f"nb 250101 x77 ou {mine}"):
        assert _gestures(conversation, monkeypatch, said) == (in_progress.ref,) * 3, said


def test_no_number_and_no_order_in_progress_answers_about_the_newest(conversation, customer, monkeypatch):  # noqa: F811
    assert _gestures(conversation, monkeypatch, "de ontem") == (NOT_FOUND, "not_found", "not_found")
    for ref in ("NB-261001-A11", "NB-261002-B22"):
        _order(customer, ref, "completed")
        assert _gestures(conversation, monkeypatch, "de ontem") == (ref, _over(ref), _over(ref))


# ── por mais pedidos que ele tenha ─────────────────────────────────────────────────────

def _many_closed(customer):  # noqa: F811
    for n in range(25):  # mais que o maior corte que existia (20)
        _order(customer, f"NB-261228-C{n:02d}", "completed")


def test_an_old_order_in_progress_is_reached_by_every_gesture(conversation, customer, monkeypatch):  # noqa: F811
    from shopman.storefront.concierge import effect_authority, effect_site

    old = _order(customer, "NB-261001-K11", "new")
    _many_closed(customer)
    for said in ("cancela meu pedido", f"cancela o {old.ref}", "cancela o k11"):
        assert _said(_change(conversation, "cancel_order", said)) == old.ref, said
    outcome = order_addition.propose(conversation, order_ref=old.ref, additions=[{"sku": "PAO", "qty": 1}])
    assert outcome.reason != MISSING
    assert _amend(conversation, ADDRESS).order_ref == old.ref

    monkeypatch.setattr(effect_authority, "lock_turn_authority", lambda *args, **options: None)
    monkeypatch.setattr(effect_site, "_current_epoch", lambda *args: 0)
    site = effect_site.ConciergeEffectSite(SimpleNamespace(conversation=conversation, channel_ref="whatsapp"))
    command = SimpleNamespace(action="cancel_order", targets=(old.ref,))
    assert old.ref in site.lock(None, command).versions


def test_two_in_progress_and_no_number_asks_which(conversation, customer):  # noqa: F811
    first, second = _order(customer, "NB-261001-A11", "new"), _order(customer, "NB-261002-B22", "new")
    _many_closed(customer)
    result = _amend(conversation, ADDRESS)
    assert _change(conversation, "cancel_order", "cancela meu pedido", confirmed=False) == "not_found"
    assert result.code == "many_orders" and first.ref in result.lead and second.ref in result.lead
    for action in ("cancel_order", "amend_order"):
        said = _said(_change(conversation, action, "mexe no meu pedido"))
        assert first.ref in said and second.ref in said and "número" in said, said
        assert _said(_change(conversation, "cancel_order", f"cancela o {second.ref}")) == second.ref


@pytest.mark.parametrize("typed", _typed("WEB-261003-A11") + ["web261003a11", "web261003 a11"])
def test_same_day_and_code_in_another_channel_is_another_order(conversation, customer, typed):  # noqa: F811
    _order(customer, "NB-261003-A11", "new")
    _order(SimpleNamespace(ref="OUTRA-PESSOA"), "WEB-261003-A11", "new")
    assert _said(_change(conversation, "cancel_order", f"cancela o pedido {typed}")) == MISSING
    assert _amend(conversation, f"{ADDRESS} do pedido {typed}").lead == NOT_FOUND


def test_delivered_waiting_for_the_courier_is_over_for_the_customer(conversation, customer):  # noqa: F811
    _order(customer, "NB-261001-A11", "delivered")
    going = _order(customer, "NB-261002-B22", "new")
    assert _said(_change(conversation, "cancel_order", "cancela meu pedido")) == going.ref
    assert _amend(conversation, ADDRESS).order_ref == going.ref
    assert _said(_change(conversation, "cancel_order", "cancela o NB-261001-A11")) == (
        "O pedido NB-261001-A11 já foi entregue.")


@pytest.mark.django_db(transaction=True)
def test_the_live_turn_does_not_offer_to_cancel_another_order(placed, conversation, outbox, order_class_on):  # noqa: F811
    _turn(conversation, order_class_on, "cancel_order", "quero cancelar o pedido NB-261003-Z99", "cit-1")
    assert outbox.sent and placed.ref not in " ".join(outbox.sent), outbox.sent
