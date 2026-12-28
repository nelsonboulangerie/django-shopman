"""O acerto da conta da casa recebe só o valor que fecha em vendas inteiras.

Com vendas de R$ 12,00 e R$ 24,00 em aberto, receber R$ 30,00 baixava R$ 12,00 e a
tela dizia "Acerto de R$ 30,00 recebido": sobravam R$ 18,00 no caixa, e o cliente
saía achando que tinha pago.
"""

from __future__ import annotations

import pytest
from shopman.cashman import services as cash
from shopman.guestman.models import Customer
from shopman.payman.models import PaymentIntent

from shopman.backstage.services import pos as pos_service
from shopman.backstage.services.exceptions import POSError
from shopman.shop.services import house_account
from shopman.shop.tests.test_pos_cash_ledger import _Counter

pytestmark = pytest.mark.django_db


@pytest.fixture
def counter():
    counter = _Counter()
    Customer.objects.create(ref="CLI-ANA", first_name="Ana", phone="+5543999990001", metadata={"house_account": True})
    for index, qty in enumerate((1, 2, 1)):
        counter.close(
            client_request_id=f"c-{index}", payment_method="account", customer_ref="CLI-ANA",
            items=[{"sku": "PAO", "name": "Pão", "qty": qty, "unit_price_q": 1200}],
        )
    return counter


def _settle(counter, amount: str, method: str = "cash"):
    return pos_service.settle_account(
        operator=counter.operator, customer_ref="CLI-ANA", amount_raw=amount, method=method,
    )


@pytest.mark.parametrize(
    ("amount", "says"),
    [
        ("30,00", "Receba R$ 12,00 ou R$ 36,00."),
        ("10,00", "Receba R$ 12,00."),
        ("50,00", "O valor passa do que o cliente deve. Receba R$ 48,00."),
    ],
)
def test_valor_que_nao_fecha_nao_baixa_nada_e_diz_quanto_receber(counter, amount, says):
    refusal = ""
    try:
        _settle(counter, amount)
    except POSError as exc:
        refusal = str(exc)

    assert says in refusal
    assert house_account.balance_q("CLI-ANA") == 4800
    assert cash.balance(counter.shift) == 10000


def test_o_valor_errado_no_cartao_e_recusado_antes_da_assinatura_do_gerente(counter):
    with pytest.raises(POSError, match="R\\$ 12,00 ou R\\$ 36,00"):
        _settle(counter, "30,00", "debit")


def test_o_valor_que_fecha_baixa_as_mais_antigas(counter):
    settlement = _settle(counter, "36,00")

    assert (settlement.settled_q, settlement.remaining_q) == (3600, 1200)
    assert cash.balance(counter.shift) == 13600
    assert PaymentIntent.objects.filter(method="account", status="authorized").count() == 1
