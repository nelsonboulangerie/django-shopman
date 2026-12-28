"""iFood pago em parte no aplicativo e em parte à loja: a NFC-e sai com as duas partes (#6125).

O pedido guarda só a linha que a casa recebe. A soma ficava abaixo da base da nota, a
emissão era retida, e o aviso mandava registrar um pagamento feito ao iFood.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.test import override_settings
from shopman.orderman.models import Order

from shopman.shop.services import fiscal, ifood_orders
from shopman.shop.tests.test_fiscal_intermediary import (
    INTERMEDIARIES,
    _classify,
    _emit_captured,
    _focus_settings,
    cupom,
    ingest_ifood,
)

pytestmark = pytest.mark.django_db


def _split_order(*, house, app_q, pending_q=None, delivered_by="MERCHANT", additional_fees=0, **ingest):
    """Pedido que entra pela ingestão de verdade: ``house`` se paga à loja, ``app_q`` foi pago no aplicativo."""
    methods = [{"method": name, "type": "OFFLINE", "prepaid": False, "value": q / 100} for name, q in house]
    if app_q:
        methods.append({"method": "CREDIT", "type": "ONLINE", "prepaid": True, "value": app_q / 100})
    pending_q = sum(q for _name, q in house) if pending_q is None else pending_q
    payments = {"prepaid": app_q / 100, "pending": pending_q / 100, "methods": methods}
    map_order = ifood_orders.map_order
    with patch.object(ifood_orders, "map_order", lambda raw: map_order({**raw, "payments": payments})):
        fresh = ingest_ifood(delivered_by=delivered_by, additional_fees=additional_fees, sem_documento=True, **ingest)
    # Relido: recém-criado, ``data`` divide dicionários com o ``snapshot``, que é selado.
    return Order.objects.get(pk=fresh.pk)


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
    "retirada no débito com taxa de serviço": (
        # A taxa é do iFood: a loja a recebe junto e ela não entra na nota.
        {"house": [("DEBIT", 3099)], "app_q": 0, "delivery_fee": 0, "additional_fees": 99, "order_type": "TAKEOUT"},
        [("04", "30.00", None)],
    ),
    # O cupom do iFood volta no repasse: compõe a base e também chega pela plataforma.
    "dinheiro com cupom do iFood": (
        {"house": [("CASH", 2500)], "app_q": 0, "delivery_fee": 0, "benefits": (cupom("IFOOD", 500),)},
        [("01", "25.00", None), ("99", "5.00", APP)],
    ),
    "tudo em dinheiro": ({"house": [("CASH", 3800)], "app_q": 0, "delivery_fee": 800}, [("01", "38.00", None)]),
    # Quem recebe na porta é o entregador do iFood: para a casa, chega tudo pela plataforma.
    "dinheiro na porta com entrega do iFood": (
        {"house": [("CASH", 1000)], "app_q": 2800, "delivery_fee": 800, "delivered_by": "IFOOD"}, [("99", "30.00", APP)],
    ),
    "tudo no aplicativo": ({"house": [], "app_q": 3800, "delivery_fee": 800}, [("99", "38.00", APP)]),
}


@override_settings(SHOPMAN_FISCAL_INTERMEDIARIES=INTERMEDIARIES, SHOPMAN_FOCUS_NFE=_focus_settings())
@pytest.mark.parametrize("settled", [False, True], ids=["ainda na rua", "já recebido"])
@pytest.mark.parametrize("scenario", CASES)
def test_a_nota_declara_as_duas_partes_e_fecha_com_a_base(scenario, settled):
    build, forms = CASES[scenario]
    order = _split_order(**build)
    if settled and build["house"] and build.get("delivered_by") != "IFOOD":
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


#: (o pedido, quanto a nota consegue provar)
UNPROVEN = {
    # O iFood diz que faltam R$ 15,00 e a casa só tem R$ 10,00 em linha.
    "as linhas não somam": ({"house": [("CASH", 1000)], "app_q": 2300, "pending_q": 1500}, 3300),
    "entrega de antes das linhas": ({"house": [("CASH", 1000)], "app_q": 2800}, 2800),
    "vale-refeição e aplicativo": ({"house": [("MEAL_VOUCHER", 1000)], "app_q": 2800}, 2800),
    "tudo no vale-refeição": ({"house": [("MEAL_VOUCHER", 3800)], "app_q": 0}, 0),
}


@override_settings(SHOPMAN_FISCAL_INTERMEDIARIES=INTERMEDIARIES)
@pytest.mark.parametrize("scenario", UNPROVEN)
def test_sem_prova_do_que_a_casa_recebe_a_nota_segue_retida(scenario):
    """Falta pagamento de verdade: a nota nunca declara o total como pago no iFood."""
    build, proven_q = UNPROVEN[scenario]
    order = _split_order(**build, delivery_fee=800)
    if scenario == "entrega de antes das linhas":
        order.data["payment"] = {"method": "external", "gateway": "ifood", "status": "pending"}
    note_payment = fiscal._fiscal_payment(order, order.data)

    assert fiscal._payment_below_total(note_payment, order) is True
    assert fiscal._declared_payment_q(note_payment) == proven_q, "o aviso diz quanto está provado"
    with pytest.raises(ValueError, match="abaixo da base"):
        fiscal.build_emission_payload(order)
