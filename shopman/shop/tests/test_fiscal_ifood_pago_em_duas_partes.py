"""iFood pago em parte no aplicativo e em parte à loja: a NFC-e sai com as duas partes (#6125).

O pedido guarda só a linha que a casa recebe. A soma ficava abaixo da base da nota, a
emissão era retida, e o aviso mandava registrar um pagamento feito ao iFood.
"""

from __future__ import annotations

import pytest
from django.test import override_settings
from shopman.orderman.models import Order

from shopman.shop.services import fiscal, ifood_ingest
from shopman.shop.tests.test_fiscal_intermediary import (
    INTERMEDIARIES,
    _classify,
    _emit_captured,
    _focus_settings,
    cupom,
    ingest_ifood,
)

pytestmark = pytest.mark.django_db


def _split_order(*, house, app_q, order_type="DELIVERY", **ingest):
    """Pedido do iFood entregue pela loja: ``house`` é o que a casa recebe, ``app_q`` o pago no aplicativo."""
    fresh = ingest_ifood(delivered_by="MERCHANT", order_type=order_type, additional_fees=0, sem_documento=True, **ingest)
    # Relido: recém-criado, ``data`` divide dicionários com o ``snapshot``, que é selado.
    order = Order.objects.get(pk=fresh.pk)
    methods = [{"method": name, "type": "OFFLINE", "prepaid": False, "value_q": q, "change_for_q": 0} for name, q in house]
    if app_q:
        methods.append({"method": "CREDIT", "type": "ONLINE", "prepaid": True, "value_q": app_q, "change_for_q": 0})
    payments = {"prepaid_q": app_q, "pending_q": sum(q for _name, q in house), "methods": methods}
    order.data["ifood"]["payments"] = payments
    order.data["payment"] = {
        "method": "external", "gateway": "ifood",
        "status": ifood_ingest.payment_status_from_payload(payments, order.total_q),
        **ifood_ingest._collection_on_delivery({"payments": payments}, {"delivered_by": "MERCHANT"}, "delivery"),
    }
    order.save(update_fields=["data"])
    return order


#: (pedido, as formas da nota em ordem: (código, valor, descrição))
APP = "Pagamento pelo intermediador da venda"
CASES = {
    "dinheiro e aplicativo": (
        {"house": [("CASH", 1000)], "app_q": 2800, "delivery_fee": 800},
        [("01", "10.00", None), ("99", "28.00", APP)],
    ),
    "débito, dinheiro e aplicativo": (
        {"house": [("DEBIT", 500), ("CASH", 1000)], "app_q": 2300, "delivery_fee": 800},
        [("04", "5.00", None), ("01", "10.00", None), ("99", "23.00", APP)],
    ),
    "retirada": (
        {"house": [("CASH", 1000)], "app_q": 2000, "delivery_fee": 0, "order_type": "TAKEOUT"},
        [("01", "10.00", None), ("99", "20.00", APP)],
    ),
    # O cupom do iFood volta no repasse: compõe a base e também chega pela plataforma.
    "dinheiro com cupom do iFood": (
        {"house": [("CASH", 2500)], "app_q": 0, "delivery_fee": 0, "benefits": (cupom("IFOOD", 500),)},
        [("01", "25.00", None), ("99", "5.00", APP)],
    ),
    "tudo em dinheiro": ({"house": [("CASH", 3800)], "app_q": 0, "delivery_fee": 800}, [("01", "38.00", None)]),
    "tudo no aplicativo": ({"house": [], "app_q": 3800, "delivery_fee": 800}, [("99", "38.00", APP)]),
}


def _emitted(order):
    result, sent = _emit_captured(_classify(fiscal.build_emission_payload(order)))
    assert result.success is True, result
    return sent


@override_settings(SHOPMAN_FISCAL_INTERMEDIARIES=INTERMEDIARIES, SHOPMAN_FOCUS_NFE=_focus_settings())
@pytest.mark.parametrize("settled", [False, True], ids=["ainda na rua", "já recebido"])
@pytest.mark.parametrize("scenario", CASES)
def test_a_nota_declara_as_duas_partes_e_fecha_com_a_base(scenario, settled):
    build, forms = CASES[scenario]
    order = _split_order(**build)
    if settled and build["house"]:
        # O acerto (porta ou balcão) marca as linhas da casa como recebidas; o payload do iFood não muda.
        order.data["payment"]["cod_settled_at"] = "2026-12-28T12:00:00+00:00"
        order.data["payment"]["tenders"] = [
            {"method": name.lower(), "amount_q": q, "status": "received"} for name, q in build["house"]
        ]
        order.save(update_fields=["data"])

    assert not fiscal._payment_below_total(fiscal._fiscal_payment(order, order.data), order), "a nota foi retida"
    emission = _classify(fiscal.build_emission_payload(order))
    result, sent = _emit_captured(emission)

    assert result.success is True, result
    assert [(f["forma_pagamento"], f["valor_pagamento"], f.get("descricao_pagamento"))
            for f in sent["formas_pagamento"]] == forms
    assert fiscal._declared_payment_q(emission["payment"]) == fiscal.note_base_q(order)
    assert "valor_desconto" not in sent
    # O pedido não ganha a linha da plataforma: a casa não recebeu esse dinheiro.
    order.refresh_from_db()
    assert all(t["method"] != "external" for t in order.data["payment"].get("tenders") or [])


@override_settings(SHOPMAN_FISCAL_INTERMEDIARIES=INTERMEDIARIES)
def test_sem_prova_do_que_a_casa_recebe_a_nota_segue_retida():
    """O iFood diz que faltam R$ 15,00 e a casa só tem R$ 10,00 em linha: falta pagamento de verdade."""
    order = _split_order(house=[("CASH", 1000)], app_q=2300, delivery_fee=800)
    order.data["ifood"]["payments"]["pending_q"] = 1500

    assert fiscal._payment_below_total(fiscal._fiscal_payment(order, order.data), order) is True
    with pytest.raises(ValueError, match="abaixo da base"):
        fiscal.build_emission_payload(order)
