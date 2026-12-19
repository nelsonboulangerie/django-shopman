"""O "Estornei na maquininha" trava os intents antes de decidir quanto estornar.

A corrida de verdade (duas conexões, um estorno só no Payman) mora em
``test_estorno_na_maquininha_concorrente.py`` e só roda em PostgreSQL. Aqui fica
a metade determinística, que roda em qualquer banco: a leitura do devido, do
saldo do Payman e do contador de estornos acontece DEPOIS da trava dos intents
da maquininha (a mesma do "Devolvi em dinheiro", ``_lock_payment_intents``).
Enquanto existir leitura antes da trava, o segundo dispositivo decide com um
devido velho.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order
from shopman.payman.models import PaymentIntent, PaymentTransaction

from shopman.shop.handlers.returns import ReturnService
from shopman.shop.services import payment as payment_service
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao

pytestmark = pytest.mark.django_db


def _pedido_que_ficou_mais_barato() -> tuple[_Balcao, Order]:
    """Dois itens no crédito (R$ 24), um devolvido: a maquininha deve R$ 12 e o Payman guarda R$ 24."""
    balcao = _Balcao()
    order = balcao.vender(
        client_request_id="trava-maquininha",
        items=[{"sku": "POS-ITEM", "name": "Item de balcão", "qty": 2, "unit_price_q": 1200}],
    )
    Order.objects.filter(pk=order.pk).update(status=Order.Status.COMPLETED)
    order.refresh_from_db()
    line_id = order.items.first().line_id
    result = ReturnService.initiate_return(order, [{"line_id": line_id, "qty": 1}], reason="defeito", actor="gestor")
    assert result.success, result.error
    order.refresh_from_db()
    ReturnService.process_refund(order, 1200, "return.process", refund_reference=f"return:{order.ref}:0")
    order.refresh_from_db()
    return balcao, order


def test_estornei_na_maquininha_trava_os_intents_antes_de_ler_o_devido(monkeypatch):
    balcao, order = _pedido_que_ficou_mais_barato()
    (intent,) = PaymentIntent.objects.filter(order_ref=order.ref)
    passos: list[str] = []
    travados: list[str] = []
    trava_real = payment_service._lock_payment_intents
    devido_real = payment_service.card_machine_refund_due
    saldo_real = payment_service._payman_refundable_amount
    filtro_real = PaymentTransaction.objects.filter

    def trava(refs):
        refs = list(refs)
        passos.append("trava")
        travados.extend(refs)
        return trava_real(refs)

    def devido(*args, **kwargs):
        passos.append("devido")
        return devido_real(*args, **kwargs)

    def saldo(ref):
        passos.append("saldo")
        return saldo_real(ref)

    def filtro(*args, **kwargs):
        if kwargs.get("type") == "refund" and "intent__ref" in kwargs:
            passos.append("contador")  # a contagem de estornos que monta a chave
        return filtro_real(*args, **kwargs)

    monkeypatch.setattr(payment_service, "_lock_payment_intents", trava)
    monkeypatch.setattr(PaymentTransaction.objects, "filter", filtro)
    monkeypatch.setattr(payment_service, "card_machine_refund_due", devido)
    monkeypatch.setattr(payment_service, "_payman_refundable_amount", saldo)

    gravado = payment_service.record_card_machine_refund(
        order, actor="marina", amount_q=1200, approved_by=balcao.manager,
    )

    assert gravado == 1200
    assert intent.ref in travados, f"o intent da maquininha não foi travado (passos: {passos})"
    assert passos[0] == "trava", f"decidiu quanto estornar antes de travar: {passos}"
    assert {"devido", "saldo", "contador"} <= set(passos[1:]), passos
