# ruff: noqa: F401, F811
"""A Concierge não se despede nem diz "Combinado" quando nada aconteceu (DEV-2026-1763).

Dois jeitos de o cliente sair achando que resolveu, sem ter resolvido:

- com a sacola montada, "Quer mais alguma coisa?" e o cliente responde "não" ou "só isso": a resposta era
  "Nós que agradecemos! Qualquer coisa, é só chamar.", e o pedido nunca nascia;
- com o pedido feito, "remarca para quinta" ou "quero pagar com cartão": a resposta era "Combinado: ...", e o pedido
  continuava como estava, porque o combinado ia para uma sacola vazia.
"""

from __future__ import annotations

import pytest
from django.test import override_settings
from shopman.orderman.models import Order, Session

from shopman.storefront.concierge import service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_troca_no_turno import _ScriptedAI, _wednesday, order_on_air

pytestmark = pytest.mark.django_db(transaction=True)

LIMIT = "Isso eu não consigo fazer por aqui. Quer que eu chame alguém da equipe?"
CART = "Quer mais alguma coisa?"
WHEN = "Para quando é o pedido?"


def _act(act, **fields):
    return {"act": act, **fields}


BUY = _act("change_quantity", product="pão francês", qty=2, change="add")


@pytest.fixture
def talk(order_on_air, outbox, monkeypatch):
    """Fala a fala, com a leitura da IA roteirizada. Devolve a última resposta."""
    from shopman.shop.models import Shop
    from shopman.storefront.concierge import model_reader, profile

    shop = Shop.load()
    for field in profile.SWITCH_FIELD.values():
        setattr(shop, field, True)
    shop.save()
    real = type(model_reader.NiceReader())
    count = [0]

    def say(text, *acts):
        monkeypatch.setattr(model_reader, "NiceReader",
                            lambda: real(client=_ScriptedAI({text: list(acts)}), model="m", gate=lambda t: ""))
        count[0] += 1
        with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
            _receive(order_on_air, text, f"fala-{count[0]}")
            service.run_turn(order_on_air.pk, _binding(order_on_air).pk)
        order_on_air.refresh_from_db()
        return outbox.sent[-1]

    return say


@pytest.fixture
def placed(order_on_air):
    return Order.objects.create(ref="ORD-FEITO", channel_ref="whatsapp", status="confirmed", total_q=180,
                                handle_type="phone", handle_ref=order_on_air.phone,
                                data={"customer": {"ref": order_on_air.customer_ref, "phone": order_on_air.phone}})


CLOSE, DAY = ("pode fechar", _act("place_order")), ("quarta", _act("choose_fulfillment", day="wednesday"))
MODE, TIME = ("vou buscar", _act("choose_fulfillment", mode="pickup")), ("às 15h", _act("choose_fulfillment", time="15:00"))
PIX = ("pix", _act("choose_payment", payment="pix"))
#: O que a Nice deixou no ar, com a sacola montada: as falas que levam até ali e o próximo passo do fechamento.
WAITING = {
    "quer mais": ([], WHEN),
    "a sacola de agora": ([("o que tem na sacola?", _act("ask_order"))], WHEN),
    "quantas unidades": ([("tem pão francês?", _act("ask_item", product="pão francês"))], WHEN),
    "não temos": ([("tem pizza?", _act("ask_item", product="pizza"))], WHEN),
    "combinado o dia": ([DAY], "Você vai retirar"),
    "chamar a equipe": ([("quarta às 3h", _act("choose_fulfillment", day="wednesday", time="03:00"))], WHEN),
    "qual dia": ([CLOSE], WHEN),
    "retirada ou entrega": ([CLOSE, DAY], "Você vai retirar"),
    "qual horário": ([CLOSE, DAY, MODE], "Qual horário"),
    "qual pagamento": ([CLOSE, DAY, MODE, TIME], "Como você prefere pagar?"),
    "qual endereço": ([CLOSE, DAY, ("entrega", _act("choose_fulfillment", mode="delivery"))], "Qual é o endereço"),
}


@pytest.mark.parametrize("waiting", WAITING)
@pytest.mark.parametrize(("text", "read_as"), [("não", "deny"), ("só isso", "affirm"), ("não, obrigado", "thank")])
def test_done_choosing_always_leads_to_closing(talk, waiting, text, read_as):
    """A resposta curta de quem terminou de escolher nunca vira despedida, seja qual for a pergunta no ar."""
    before, following = WAITING[waiting]
    talk("quero 2 pão francês", BUY)
    for said, act in before:
        talk(said, act)
    assert talk(text, _act(read_as)).startswith(following)


@pytest.mark.parametrize(("text", "read_as"), [
    ("é só", "deny"), ("é só isso, obrigada", "thank"), ("não, só isso mesmo", "deny"), ("mais nada", "deny"),
    ("por enquanto é só", "unknown"), ("isso", "affirm"), ("pode fechar", "place_order"),
])
def test_every_way_of_saying_it(talk, text, read_as):
    talk("quero 2 pão francês", BUY)
    assert talk(text, _act(read_as)).startswith(WHEN)


@pytest.mark.parametrize("text", ["deixa pra lá", "não quero mais"])
def test_giving_up_is_still_giving_up(talk, text):
    talk("quero 2 pão francês", BUY)
    assert talk(text, _act("deny")).startswith("Nós que agradecemos!")
    talk(*CLOSE)
    assert talk(text, _act("deny")).startswith("Tudo bem, fica sem pedido por agora.")


@pytest.mark.parametrize(("text", "read_as", "answer"), [
    ("não", "deny", "Tudo bem, fica sem pedido por agora. Os itens continuam na sacola"),
    ("só isso", "affirm", "2 × “Pão Francês”"),
    ("pode fechar", "place_order", "2 × “Pão Francês”"),
])
def test_the_summary_only_places_the_order_with_a_yes(talk, text, read_as, answer):
    talk("quero 2 pão francês", BUY)
    for said, act in (CLOSE, DAY, MODE, TIME):
        talk(said, act)
    assert "Posso registrar?" in talk(*PIX)
    assert talk(text, _act(read_as)).startswith(answer)
    assert not Order.objects.exists()


def test_after_declining_a_second_no_does_not_reopen_the_closing(talk):
    talk("quero 2 pão francês", BUY)
    talk(*CLOSE)
    talk("deixa pra lá", _act("deny"))
    assert not talk("não", _act("deny")).startswith(WHEN)


CHANGES = [
    ("remarca para quinta às 12h", _act("choose_fulfillment", day="thursday", time="12:00")),
    ("pode ser quinta?", _act("choose_fulfillment", day="thursday")),
    ("quero que entregue", _act("choose_fulfillment", mode="delivery")),
    ("quero pagar com cartão", _act("choose_payment", payment="card")),
]


@pytest.mark.parametrize(("text", "act"), CHANGES)
def test_a_change_to_the_placed_order_is_never_agreed_without_changing_it(talk, placed, text, act):
    assert talk(text, act) == LIMIT
    assert not any((session.data or {}).keys() & {"delivery_date", "fulfillment_type", "payment"}
                   for session in Session.objects.all())


def test_a_new_address_for_the_placed_order_is_not_agreed_either(talk, placed):
    assert "Combinado" not in talk("entrega na Rua Sergipe, 500, Centro", _act("give_address"))


def test_rescheduling_the_placed_order_does_not_move_the_new_cart(talk, placed):
    """Com pedido feito E sacola nova, "remarca" é do pedido: a sacola não muda no lugar dele."""
    talk("quero 2 pão francês", BUY)
    assert talk(*CHANGES[0]) == LIMIT
    assert not Session.objects.get().data.get("delivery_date")


@pytest.mark.parametrize(("text", "act", "path", "value"), [
    ("quarta", DAY[1], "delivery_date", _wednesday().isoformat()),
    ("vou buscar", MODE[1], "fulfillment_type", "pickup"),
    ("entrega", _act("choose_fulfillment", mode="delivery"), "fulfillment_type", "delivery"),
    ("pix", PIX[1], "payment", {"method": "pix"}),
])
def test_what_is_agreed_is_written(talk, text, act, path, value):
    talk("quero 2 pão francês", BUY)
    assert talk(text, act).startswith("Combinado: ")
    assert Session.objects.get().data[path] == value


def test_who_has_an_order_can_still_buy_for_another_day(talk, placed):
    said = talk("quero 2 pão francês para quinta", BUY, _act("choose_fulfillment", day="thursday"))
    assert said.startswith("Combinado: para ") and CART in said


def test_who_has_no_order_can_say_the_day_first(talk):
    assert talk("é para quinta", _act("choose_fulfillment", day="thursday")).startswith("Combinado: para ")
