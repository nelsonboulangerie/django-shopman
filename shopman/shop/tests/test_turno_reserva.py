# ruff: noqa: F811 - as fixtures vêm de outro arquivo
"""O que a loja diz quando não deixa a IA falar (DEV-2026-2074): a mesma reserva não sai duas vezes seguidas."""
from shopman.shop.tests.test_turno_da_conversa import PUT, t, talk  # noqa: F401 - fixtures

LIE, PAID = {"say": "Está pago!"}, '{"pedido": "nada", "pagamento": "recebido"}'


def test_a_mesma_reserva_duas_vezes_seguidas_vira_uma_pessoa(talk):
    first = talk.say("e aí, caiu?", LIE, LIE, claims=[PAID, PAID])
    assert first.parts == ["Ainda não recebemos o pagamento."] and not first.handoff
    again = talk.say("mas caiu ou não?", LIE, LIE, claims=[PAID, PAID])
    assert again.handoff and not again.parts and again.house == ["Chamei uma pessoa."] and again.trace["fallback"] == "person"
