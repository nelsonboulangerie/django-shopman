# ruff: noqa: F401, F811
"""Com a IA da leitura fora do ar, a Concierge ainda vende (DEV-2026-1767).

A regra local só classificava o assunto da fala: "pode fechar" (a frase que a própria Nice ensina), "quarta", "vou
retirar", "15h", "pix" e "sim" viravam "não entendi", e na segunda a conversa ia para a equipe. Nenhum pedido nascia.
"""

from __future__ import annotations

import pytest
from django.test import override_settings
from shopman.orderman.models import Order, Session

from shopman.shop.models import Shop
from shopman.storefront.concierge import order_closing, service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_troca_no_turno import order_on_air

pytestmark = pytest.mark.django_db(transaction=True)

UNREAD = "Desculpe, não entendi bem."


@pytest.fixture
def talk(order_on_air, outbox, monkeypatch):
    """Fala a fala, sem cliente de IA nenhum. Devolve o que saiu na última."""
    from shopman.storefront.concierge import model_reader, profile

    shop = Shop.load()
    for field in profile.SWITCH_FIELD.values():
        setattr(shop, field, True)
    shop.save()
    monkeypatch.setattr(model_reader, "build_client", lambda: (None, ""))
    monkeypatch.setattr(model_reader, "NiceReader", type(model_reader.NiceReader()))
    count = [0]

    def say(*texts):
        for text in texts:
            before = len(outbox.sent)
            count[0] += 1
            with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
                _receive(order_on_air, text, f"sem-ia-{count[0]}")
                service.run_turn(order_on_air.pk, _binding(order_on_air).pk)
            order_on_air.refresh_from_db()
        return outbox.sent[before:]

    return say


@pytest.mark.parametrize("talks", [
    ("quero 2 pão francês", "pode fechar", "quarta", "vou retirar", "às 15h", "pix"),
    ("quanto custa o pão francês?", "me vê 2", "só isso", "na quarta-feira", "retirada", "15h", "no pix"),
    ("quero 2 pão francês", "fecha", "quarta às 15h, vou buscar", "pode ser pix"),
])
def test_the_whole_sale_without_the_model(talk, talks):
    assert talk(*talks)[0].endswith("Posso registrar?")
    assert not Order.objects.exists()
    said = talk("sim")
    order = Order.objects.get()
    assert said[0].startswith(f"Pedido {order.ref} registrado.")
    assert order.data["delivery_time_slot"] == "slot-15" and order.data["payment"]["method"] == "pix"


@pytest.mark.parametrize(("text", "answer"), [
    ("não", "Tudo bem, fica sem pedido por agora."), ("deixa pra lá", "Tudo bem, fica sem pedido por agora."),
    ("não quero mais", "Tudo bem, fica sem pedido por agora."),
    ("ok", "2 × “Pão Francês”"), ("só isso", "2 × “Pão Francês”"), ("no cartão", "2 × “Pão Francês”"),
    ("às 12h", "2 × “Pão Francês”"),
])
def test_only_a_clear_yes_places_the_order(talk, text, answer):
    talk("quero 2 pão francês", "pode fechar", "quarta", "vou retirar", "às 15h", "pix")
    assert talk(text)[0].startswith(answer)
    assert not Order.objects.exists()


def test_the_change_at_the_summary_shows_the_new_terms(talk):
    talk("quero 2 pão francês", "pode fechar", "quarta", "vou retirar", "às 15h", "pix")
    assert "às 12h" in talk("às 12h")[0]
    assert "Cartão (link seguro)" in talk("no cartão")[0]


@pytest.mark.parametrize("text", ["que horas vocês fecham?", "aceita pix?", "quanto custa o pão francês?"])
def test_a_question_in_the_middle_is_not_taken_as_an_answer(talk, text):
    talk("quero 2 pão francês", "pode fechar")
    talk(text)
    data = Session.objects.get().data
    assert not {"delivery_date", "payment"} & {key for key, value in data.items() if value}


def test_another_product_in_the_answer_is_an_order(talk):
    """ "Quarta, e mais 3 pão francês": o produto nunca se perde por causa do dia."""
    talk("quero 2 pão francês", "pode fechar")
    talk("mais 3 pão francês para quarta")
    assert [int(line["qty"]) for line in Session.objects.get().items] == [5]


def test_cancelling_and_asking_for_the_order(talk):
    talk("quero 2 pão francês", "pode fechar", "quarta", "vou retirar", "às 15h", "pix", "sim")
    order = Order.objects.get()
    assert talk("cadê meu pedido?")[0].startswith(f"Pedido {order.ref}")
    assert talk("manda outro pix")[-1] == order.data["payment"]["copy_paste"]
    assert talk("quero cancelar meu pedido")[0].startswith(f"Cancelo o pedido {order.ref}")
    assert talk("sim")[0].startswith(f"Pronto, cancelei o pedido {order.ref}")


@pytest.mark.parametrize(("text", "day"), [
    ("sexta", "2026-12-04"), ("na sexta-feira", "2026-12-04"), ("pra sábado", "2026-12-05"), ("segunda", "2026-12-07"),
    ("terça", "2026-12-08"), ("quarta", "2026-12-02"), ("domingo", "2026-12-06"), ("a segunda opção", ""),
    ("amanhã", "2026-12-03"), ("04/12", "2026-12-04"), ("vou retirar", ""),
])
def test_the_day_of_the_week_is_the_next_one(text, day):
    """Quarta, 2 de dezembro: o próximo dia com o nome dito; o de hoje é hoje (#3513)."""
    from datetime import date

    assert order_closing._parse_day(order_closing._fold(text), date(2026, 12, 2)) == day
