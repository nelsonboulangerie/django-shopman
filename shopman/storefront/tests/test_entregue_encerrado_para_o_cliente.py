"""O pedido entregue já se encerrou para o cliente, mesmo à espera do entregador (DEV-2026-1724, #6028).

Desde o DEV-2026-1720 a entrega com cobrança na porta fica em "Entregue" até o entregador
voltar. Essa espera é da loja: o cliente já recebeu, pode pedir de novo, e o que ele pede
mudar ou cancelar é o outro pedido, o que ainda está em andamento.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from shopman.orderman.contrib.refs.types import ORDER_REF
from shopman.orderman.ids import generate_order_ref
from shopman.orderman.models import Order, OrderItem

from shopman.shop.projections import order_tracking
from shopman.shop.projections.customer import history_summaries_for_customer
from shopman.shop.services import customer_orders, operator_orders
from shopman.storefront.concierge import answer_reading, cancellation, order_addition, order_amendment
from shopman.storefront.concierge.order_changes import NiceOrderChanges
from shopman.storefront.concierge.ports import subject_of
from shopman.storefront.presentation.account import order_history_for_customer
from shopman.storefront.tests.test_concierge_cancellation import placed  # noqa: F401 (fixture)
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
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


@pytest.fixture
def delivered(customer):  # noqa: F811
    order = _order(customer, "NB-261226-A11", "delivered")
    assert operator_orders.waits_for_courier(order), "o entregador ainda deve o dinheiro da porta"
    return order


@pytest.fixture
def in_progress(delivered, customer):  # noqa: F811
    return _order(customer, "NB-261227-B22", "new")


def _change(conversation, action, said=""):  # noqa: F811
    conversation._commercial_authority = True
    changes = NiceOrderChanges(conversation)
    changes.said = said
    return changes.find(SimpleNamespace(subject=subject_of(conversation.pk)), action, {})


def _amend(conversation, text, *, order_ref=""):  # noqa: F811
    return order_amendment.propose(conversation, order_amendment.read(text), text=text, order_ref=order_ref)


# ── as três leituras, com um pedido entregue ao lado de outro em andamento ────────────────


def test_cancelling_means_the_order_in_progress(conversation, delivered, in_progress):  # noqa: F811
    found = _change(conversation, "cancel_order")
    assert getattr(found, "order_ref", found) == in_progress.ref


def test_amending_means_the_order_in_progress(conversation, delivered, in_progress):  # noqa: F811
    result = _amend(conversation, ADDRESS)
    assert (result.code, result.order_ref) == ("ask", in_progress.ref), result.lead


def test_the_order_page_offers_to_order_again(surface, delivered, in_progress):  # noqa: F811
    def page(order):
        data = order_tracking.build_tracking(order)
        return "reorder" in {action.ref for action in data.actions}, data.is_active

    assert page(delivered) == (True, False)
    assert page(in_progress) == (False, True)


# ── o que não pode mudar ──────────────────────────────────────────────────────────────────


def test_a_cited_delivered_order_answers_for_itself(conversation, delivered, in_progress):  # noqa: F811
    # Citado pelo número, o entregue diz por que não muda; a mudança não cai no outro pedido.
    result = _amend(conversation, f"{ADDRESS} do pedido {delivered.ref}")
    assert (result.code, result.order_ref) == ("refused", delivered.ref)
    assert "já foi entregue" in result.lead


def test_two_orders_in_progress_still_ask_which_one(conversation, delivered, in_progress, customer):  # noqa: F811
    other = _order(customer, "NB-261227-C33", "accepted")
    result = _amend(conversation, ADDRESS)
    assert result.code == "many_orders"
    assert other.ref in result.lead and in_progress.ref in result.lead and delivered.ref not in result.lead
    assert _change(conversation, "cancel_order") == "not_found"


def test_the_store_still_waits_for_the_courier(delivered):
    from shopman.backstage.projections.order_queue import ACTIVE_STATUSES as BOARD_STATUSES

    assert delivered.status in BOARD_STATUSES
    assert operator_orders.advance_block(delivered) != operator_orders.AdvanceBlock.NONE


# ── a classe: cada leitura do cliente diz o mesmo, em cada estado ─────────────────────────


@pytest.mark.parametrize("status", Order.Status.values)
def test_every_customer_reading_agrees(conversation, customer, status):  # noqa: F811
    order = _order(customer, "NB-261227-D44", status)
    page = order_tracking.build_tracking(order)
    readings = {
        "página do pedido": page.is_active,
        "consulta curta da página": not order_tracking.build_tracking_status(order).is_terminal,
        "pedir de novo na página": "reorder" not in {action.ref for action in page.actions},
        "Conta": order_history_for_customer(customer_ref=customer.ref)[0]["is_active"],
        "filtro de pedidos ativos": bool(
            history_summaries_for_customer(customer_ref=customer.ref, filter_param="ativos")),
        "home": customer_orders.active_order_count_for_customer(customer_ref=customer.ref) == 1,
        "Concierge, escolha do pedido": cancellation.target_order(conversation) == order,
        "Concierge, fatos da conversa": answer_reading.load_facts(conversation).open_order is not None,
    }
    expected = status in customer_orders.ACTIVE_STATUSES
    assert readings == dict.fromkeys(readings, expected)


# ── o número citado escolhe o pedido, nunca outro no lugar ───────────────────────────────

NOT_FOUND = "Não achei pedido seu por aqui."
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
def orders(conversation, customer):  # noqa: F811
    """O antigo fica fora dos dez últimos, e só um pedido dela está em andamento."""
    _order(customer, CITED["meu, encerrado e antigo"], "completed")
    for n in range(10):
        _order(customer, f"NB-261101-H{n}0", "completed")
    _order(customer, CITED["meu, encerrado"], "delivered")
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
    found = _change(conversation, action, f"mexe no meu pedido {CITED[case]}")
    if case in NOT_MINE | MINE_CLOSED:
        assert found == "not_found"
    else:
        assert getattr(found, "order_ref" if action == "cancel_order" else "reason", found) == orders.ref


@pytest.mark.parametrize("case", CITED)
def test_a_ready_ref_never_cancels_another_order(conversation, orders, case):  # noqa: F811
    conversation._commercial_authority = True
    found = cancellation.self_cancellable(conversation, order_ref=CITED[case])
    assert found == (orders if case in {"meu, em andamento", "nenhum número"} else None)


# ── cada formato que existe, e o jeito de digitar ────────────────────────────────────────

REAL = [
    "BIV-260813-0", "PDV-260813-A10", "WEB-260813-A11", "WHATSAPP-260813-A12", "IFOOD-260919-4994", "NB-261003-M63",
    "CONTA-260923-002FORMA", "PDV2-261003-Z99", "LOJA-2-261003-K11", "LOJA_2-261003-K12",
]
TYPED = [
    *((ref, ref) for ref in REAL),
    *(("NB-261003-M63", typed) for typed in (
        "nb-261003-m63", "NB\u2013261003\u2013M63", "NB \u2014 261003 \u2014 M63", "NB 261003 M63", "nb 261003 m63",
        "261003-M63", "261003 m63", "261003/M63", "NB261003M63", "*NB-261003-M63*")),
    *(("BIV-260813-0", typed) for typed in ("biv\u2013260813\u20130", "BIV 260813 0", "biv 260813-0", "BIV-260813 0")),
    *(("IFOOD-260919-4994", typed) for typed in ("IFOOD 260919 4994", "ifood \u2014 260919 \u2014 4994")),
    ("IFOOD-260919-4994", "ifood 260919 4994, para entrega 261227 10h"),
    ("CONTA-260923-002FORMA", "conta 260923 002forma"),
    ("LOJA-2-261003-K11", "loja 2 261003 k11"),
]
NOT_A_NUMBER = [
    "CEP 86050-270", "CEP 86050270", "meu telefone é 43 99999-0001", "43999990001", "+55 (43) 99999 0001", "n123",
    "rua das Flores, 261 apto a10", "dia 261003", "dia 26 12 10h", "26/12 às 10h30",
    "tel 999991 2345", "nb 999991 2345", "entrega 261227 10h", "dia 261227 14h", "para 261227 2 pessoas",
]


def _gestures(conversation, monkeypatch, said):  # noqa: F811
    """O pedido em que cada gesto mexeria, ou a recusa: alterar, cancelar e acrescentar."""
    monkeypatch.setattr(order_addition, "propose", lambda _conversation, *, order_ref, additions: (
        order_addition.Outcome("refused", "", order_ref, reason=order_ref)))
    amended = _amend(conversation, f"{ADDRESS} do pedido, {said}")
    cancelled = _change(conversation, "cancel_order", f"cancela o pedido {said}")
    added = _change(conversation, "amend_order", f"põe mais um no pedido {said}")
    return (
        NOT_FOUND if (amended.code, amended.lead) == ("no_order", NOT_FOUND) else amended.order_ref,
        getattr(cancelled, "order_ref", cancelled),
        getattr(added, "reason", added),
    )


@pytest.mark.parametrize(("ref", "typed"), TYPED)
def test_every_real_number_is_recognised(conversation, customer, in_progress, monkeypatch, ref, typed):  # noqa: F811
    order = _order(SimpleNamespace(ref="OUTRA-PESSOA"), ref, "new")
    assert _gestures(conversation, monkeypatch, typed) == (NOT_FOUND, "not_found", "not_found"), "de outra pessoa"

    order.data["customer_ref"] = order.data["customer"]["ref"] = customer.ref
    order.save(update_fields=["data"])
    assert _gestures(conversation, monkeypatch, typed) == (ref, ref, ref), "meu, em andamento"

    Order.objects.filter(pk=order.pk).update(status="completed")
    assert _gestures(conversation, monkeypatch, typed) == (ref, "not_found", "not_found"), "meu, encerrado"


@pytest.mark.parametrize("ref", REAL)
def test_a_ready_short_code_finds_any_ending(conversation, customer, in_progress, ref):  # noqa: F811
    _order(customer, ref, "new")
    assert _amend(conversation, ADDRESS, order_ref=ref.rsplit("-", 1)[-1].lower()).order_ref == ref


@pytest.mark.parametrize("said", NOT_A_NUMBER)
def test_other_numbers_are_not_an_order(conversation, in_progress, monkeypatch, said):  # noqa: F811
    assert _gestures(conversation, monkeypatch, said) == (in_progress.ref,) * 3


@pytest.mark.parametrize("prefix", ["WEB", "X1", "9A", "PDV2", "LOJA-2", "LOJA_2", "A-", "A" * 64])
def test_the_pattern_follows_the_official_order_ref(conversation, in_progress, prefix):  # noqa: F811
    ref = generate_order_ref(channel_ref=prefix)
    assert re.match(ORDER_REF.validator, ref), "o prefixo precisa ser válido no formato oficial"
    for said in (ref, ref.lower(), f"quero cancelar o {ref}."):
        assert _change(conversation, "cancel_order", said) == "not_found", said


@pytest.mark.django_db(transaction=True)
def test_the_live_turn_does_not_offer_to_cancel_another_order(placed, conversation, outbox, order_class_on):  # noqa: F811
    _turn(conversation, order_class_on, "cancel_order", "quero cancelar o pedido NB-261003-Z99", "cit-1")
    assert outbox.sent and placed.ref not in " ".join(outbox.sent), outbox.sent
