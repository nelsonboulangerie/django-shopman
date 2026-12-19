"""O "Estornei na maquininha" decide pelo pedido como ele está agora, não pelo que o PDV leu antes.

A corrida de verdade (edição e estorno em duas conexões) mora em
``test_estorno_na_maquininha_edicao_concorrente.py`` e só roda em PostgreSQL.
Aqui fica a metade determinística, que roda em qualquer banco: o PDV leu o
pedido, uma edição da encomenda entrou e confirmou, e só então o gesto chega.
O gesto trava e relê o pedido (como a edição faz) antes de decidir quanto
estornar; com a leitura antiga, o estorno saía pelo valor que a encomenda já
não tinha.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.shop.services import order_edit
from shopman.shop.services import payment as payment_service
from shopman.shop.tests.test_order_edit import (  # noqa: F401 (fixtures da casa)
    BAGUETE,
    MANAGER,
    _captured,
    _encomenda,
    _noop_sku_validator,
    _plan,
    casa,
    vitrine,
)

pytestmark = pytest.mark.django_db


def test_estornei_depois_de_a_encomenda_voltar_ao_valor_pago_nao_estorna(vitrine):  # noqa: F811
    _plan(BAGUETE, 3, 10, vitrine)
    order = _encomenda("ED-ATUAL", qty=3, payment_data={"method": "credit", "collection": "terminal"})
    intent = _captured(order, 3600, "credit")
    order_edit.edit(order, lines=[{"line_id": "L1", "sku": BAGUETE, "qty": 2}], actor="pos:marina", approved_by=MANAGER)

    lido_pelo_pdv = Order.objects.get(ref="ED-ATUAL")  # a encomenda de R$ 24: a maquininha deve R$ 12
    assert payment_service.card_machine_refund_due(lido_pelo_pdv)[0] == 1200
    # Outro dispositivo devolve o item à encomenda: ela volta a valer os R$ 36 pagos.
    order_edit.edit(
        Order.objects.get(ref="ED-ATUAL"), lines=[{"line_id": "L1", "sku": BAGUETE, "qty": 3}], actor="pos:caio",
    )

    try:
        gravado = payment_service.record_card_machine_refund(
            lido_pelo_pdv, actor="pos:fran", amount_q=1200, approved_by=MANAGER,
        )
    except payment_service.CardMachineRefundChanged:  # a tela mostrou R$ 12 e agora não falta nada
        gravado = 0

    assert (gravado, PaymentService.refunded_total(intent.ref)) == (0, 0), (
        f"o Estornei gravou R$ {gravado / 100:.2f} pelo valor antigo da encomenda, que já vale o que foi pago"
    )
    assert payment_service.balance_due_q(Order.objects.get(ref="ED-ATUAL")) == 0
