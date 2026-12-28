"""O cartão e o Pix recebidos fora da venda entram no esperado do fechamento às cegas.

A encomenda paga no débito na retirada passa na maquininha do turno. O fechamento
só conhecia os intents das vendas: quem digitava o relatório certo gerava "sobra"
no aviso ao dono, e uma falta do mesmo tamanho ficava escondida.
"""

from __future__ import annotations

import pytest
from shopman.guestman.models import Customer
from shopman.orderman.models import Order

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.cash_session import _shift_reading
from shopman.backstage.services import cash_noncash
from shopman.shop.services import house_account, operator_orders
from shopman.shop.tests.test_pos_cash_ledger import _Counter

pytestmark = pytest.mark.django_db


@pytest.fixture
def counter():
    return _Counter()


def _order(ref: str, *, fulfillment: str, method: str = "cash", total_q: int = 8000) -> Order:
    return Order.objects.create(
        ref=ref, channel_ref="pdv", status="ready" if fulfillment == "pickup" else "dispatched", total_q=total_q,
        data={"fulfillment_type": fulfillment, "payment": {
            "method": method, "collection": "on_delivery", "amount_q": total_q,
            "tenders": [{"method": method, "amount_q": total_q, "collection": "on_delivery", "status": "pending"}],
        }},
    )


def _receive(counter, order: Order, tenders=None) -> None:
    operator_orders.settle_delivery_cash(order, cash_shift=counter.shift, actor="pos:marina", tenders=tenders)


def _by_method(counter) -> dict[str, int]:
    return {row.method: row.amount_q for row in _shift_reading(counter.shift).sales_by_method}


def test_relatorio_certo_da_maquininha_nao_vira_sobra_com_encomenda_paga_no_debito(counter):
    _receive(counter, _order("RET-1", fulfillment="pickup"), [{"method": "debit", "amount_q": 8000}])

    cash_noncash.record_count(
        counter.shift, actor=counter.operator, count=cash_noncash.parse_count({"card": ["80,00"], "pix": "0"}),
    )

    row = cash_noncash.last_count(counter.shift).payload["methods"]["card"]
    assert (row["expected_q"], row["difference_q"], row["within"]) == (8000, 0, True)
    assert not OperatorAlert.objects.filter(type="noncash_out_of_tolerance").exists()


def test_a_falta_do_tamanho_da_encomenda_aparece_para_o_dono(counter):
    """O cartão da encomenda não chegou à maquininha: antes, esperado zero e nenhum aviso."""
    _receive(counter, _order("RET-2", fulfillment="pickup"), [{"method": "credit", "amount_q": 8000}])

    cash_noncash.record_count(
        counter.shift, actor=counter.operator, count=cash_noncash.parse_count({"card": [], "pix": "0"}),
    )

    alert = OperatorAlert.objects.filter(type="noncash_out_of_tolerance").first()
    assert alert is not None
    assert "falta de R$ 80,00" in alert.message


def test_entrega_paga_no_cartao_na_porta_conta_no_turno_de_quem_acertou(counter):
    _receive(counter, _order("ENT-1", fulfillment="delivery", method="credit"))

    assert cash_noncash.expected_by_method(counter.shift) == {"card": 8000, "pix": 0}
    assert _by_method(counter) == {"credit": 8000}


def test_retirada_em_tres_formas_separa_a_gaveta_do_cartao_e_do_pix(counter):
    _receive(counter, _order("RET-3", fulfillment="pickup"), [
        {"method": "cash", "amount_q": 1000},
        {"method": "credit", "amount_q": 5000},
        {"method": "pix", "amount_q": 2000, "pix_confirmed": True},
    ])

    assert cash_noncash.expected_by_method(counter.shift) == {"card": 5000, "pix": 2000}
    assert _by_method(counter) == {"cash": 1000, "credit": 5000, "pix": 2000}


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
        counter.shift, operator=counter.operator, source="handoff", intents={"debit:0": "PI-1"}, order_ref="RET-9",
    )

    note = counter.shift.entries.get(kind="note")
    assert (note.amount_q, note.order_ref, note.payload["event"]) == (0, "RET-9", "noncash_received")
    assert note.payload["intents"] == {"debit:0": "PI-1"}
