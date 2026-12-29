"""As regras da casa pela conversa nova: dia fechado, fora da área, dinheiro e a situação do pedido, com a loja de verdade."""
from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order, Session

from shopman.shop.models import DeliveryZone, Shop
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    SKU,
    _tomorrow,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import _ready, do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import chat  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]


def _closed(how):
    """Um dia em que a loja não abre: o domingo da semana, ou um feriado do calendário dela."""
    store, day = Shop.load(), timezone.localdate() + timedelta(days=1)
    if how == "domingo":
        while day.weekday() != 6:
            day += timedelta(days=1)
        store.opening_hours = {name: hours for name, hours in store.opening_hours.items() if name != "sunday"}
    else:
        store.defaults = {**(store.defaults or {}), "closed_dates": [{"date": day.isoformat(), "label": "Feriado"}]}
    store.save()
    return day.isoformat()


@pytest.mark.parametrize("how", ["domingo", "feriado"])
@pytest.mark.parametrize("mode", ["pickup", "delivery"])
def test_em_dia_de_loja_fechada_nada_se_combina_e_a_ia_ouve_a_recusa(talk, how, mode):  # noqa: F811
    day = _closed(how)
    [told] = talk("4 pães nesse dia", do(("set_item", {"item": SKU, "quantity": 4, "day": day}), ("receive", {"mode": mode, "day": day}), enough=False),
                  say("Nesse dia a loja não abre. Quer para outro?"))
    assert told == "Nesse dia a loja não abre. Quer para outro?" and "NÃO feito" in talk.asked[-1]["messages"][0]["content"]
    assert day not in {str((bag.data or {}).get("delivery_date")) for bag in Session.objects.all()}
    assert not any(bag.items for bag in Session.objects.all())


def test_endereco_fora_da_area_e_recusado_e_nao_se_registra(chat, monkeypatch):  # noqa: F811
    from shopman.shop.services import geocoding
    from shopman.storefront.tests.test_concierge_authority import _located

    monkeypatch.setattr(geocoding, "forward_geocode_structured", lambda text: _located("Rua Longe", "10", "01310-100"))
    DeliveryZone.objects.create(shop=Shop.load(), name="Longe", zone_type=DeliveryZone.ZONE_TYPE_CEP_PREFIX, match_value="013", mode="exclude", is_active=True)
    day = _tomorrow()
    said = chat("4 pães amanhã, entrega na Rua Longe, 10, sem complemento, pix",
                do(("set_item", {"item": SKU, "quantity": 4, "day": day}), ("receive", {"mode": "delivery", "time": "15:00", "street": "[endereço 1]",
                    "complement": "sem complemento"}), ("pay", {"method": "pix"}), ("review", {}), enough=False),
                say("Esse endereço está fora da área de entrega. Seria para retirada?"))
    assert "Posso registrar?" not in "\n".join(said) and "fora da área de entrega" in chat.asked[-1]["messages"][0]["content"]
    chat("pode registrar", do(("place_order", {}), enough=False), say("Falta combinar a entrega."), say("Falta combinar a entrega."))
    assert not Order.objects.exists()


def test_dinheiro_nao_se_oferece_nem_se_grava(talk):  # noqa: F811
    talk("4 pães amanhã às 15h, retiro e pago em dinheiro", do(("set_item", {"item": SKU, "quantity": 4, "day": _tomorrow()}),
         ("pay", {"method": "cash"}), enough=False), say("Por aqui o pagamento é por Pix ou cartão."))
    assert "cash" not in talk.asked[0]["system"][0]["text"] and "cash" not in talk.asked[0]["messages"][0]["content"]
    assert not any((bag.data or {}).get("payment") for bag in Session.objects.all())


def test_a_situacao_do_pedido_e_a_da_pagina_dele(talk):  # noqa: F811
    from shopman.storefront.presentation.order_tracking import build_order_tracking

    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    talk("sim", do(("place_order", {})))
    order = Order.objects.get()
    [told] = talk("cadê meu pedido?", say("Seu pedido está registrado, e falta só o pagamento."))
    page = build_order_tracking(order).promise
    screen = talk.asked[-1]["messages"][0]["content"]
    assert page.title and f"A página dele diz: {page.title}." in screen and "Situação: registrado. Pagamento: aguardando" in screen
    assert told == "Seu pedido está registrado, e falta só o pagamento."
