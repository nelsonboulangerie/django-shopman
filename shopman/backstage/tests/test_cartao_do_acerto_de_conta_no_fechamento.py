"""O cartão e o Pix do acerto da conta da casa entram no esperado do fechamento às cegas.

O cliente acerta a conta no débito e o cartão passa na maquininha do turno, mas o
fechamento só conhecia os intents das vendas: o relatório certo virava "sobra".
"""

from __future__ import annotations

import pytest
from shopman.guestman.models import Customer

from shopman.backstage.services import cash_noncash
from shopman.shop.services import house_account
from shopman.shop.tests.test_pos_cash_ledger import _Counter

pytestmark = pytest.mark.django_db


@pytest.fixture
def counter():
    return _Counter()


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ("debit", {"card": 1200, "pix": 0}),
        ("pix", {"card": 0, "pix": 1200}),
        ("cash", {"card": 0, "pix": 0}),
        ("external", {"card": 0, "pix": 0}),
    ],
)
def test_acerto_da_conta_da_casa_conta_so_o_cartao_e_o_pix(counter, method, expected):
    Customer.objects.create(ref="CLI-ANA", first_name="Ana", phone="+5543999990001", metadata={"house_account": True})
    counter.close(client_request_id="c-1", payment_method="account", customer_ref="CLI-ANA")

    house_account.settle_account("CLI-ANA", 1200, method, shift=counter.shift, actor=counter.operator)

    assert cash_noncash.expected_by_method(counter.shift) == expected


def test_a_nota_guarda_quais_recebimentos_sao_do_turno(counter):
    from shopman.shop.services import noncash_receipts

    noncash_receipts.record(
        counter.shift, operator=counter.operator, source="house_account", intents={"account:V-9": "PI-1"},
    )

    note = counter.shift.entries.get(kind="note")
    assert (note.amount_q, note.payload["event"]) == (0, "noncash_received")
    assert note.payload["intents"] == {"account:V-9": "PI-1"}
