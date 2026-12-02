# ruff: noqa: F401, F811
"""Pagar de novo e montar de novo o pedido vencido pelo motor, no ar (OC-12, DEV-2026-136).

O que o caminho de hoje faz pela conversa (``tools.repay_order``, ``tools.repeat_order``), agora pelo motor do
framework: o leitor lê ``pay_again`` (com a forma, quando dita) ou ``repeat_order``; o sítio chama o mesmo serviço
da página do pedido; a resposta é a frase de hoje do desfecho, com o "Acompanhar"; o código Pix vai sozinho na
mensagem seguinte. O pedido vencido sem pagamento não renasce: a Nice oferece remontá-lo, e o "sim" o põe na
sacola com o preço de agora, sem fazer pedido.

Pagamento só de mentira: o Pix do teste é o adaptador falso das configurações de teste.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Order, OrderItem, Session
from shopman.payman import PaymentService
from shopman.payman.models import PaymentIntent

from shopman.shop.models import Shop
from shopman.shop.services import cancellation
from shopman.storefront.concierge import service, tools, turn_framework
from shopman.storefront.tests.test_concierge_engine import (
    CHANNEL,
    CONCIERGE_SETTINGS,
    SKU,
    _binding,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_troca_no_turno import _ScriptedAI, order_on_air

pytestmark = pytest.mark.django_db(transaction=True)  # o executor é a transação de fora (commerce_execute)

PAY_AGAIN = {"act": "pay_again"}


class _Reader(_ScriptedAI):
    """A leitura do roteiro pelo trecho da fala que a IA recebe (a última entre ``<<<`` e ``>>>``).

    A IA lê o texto redigido: "o pix venceu" chega como "o [dado financeiro ou segredo omitido], manda outro".
    O roteiro casa pelo trecho que sobra ("manda outro").
    """

    def create(self, **request):
        content = request["messages"][0]["content"]
        said = content.rsplit("<<<\n", 1)[1].split("\n>>>", 1)[0]
        key = next((key for key in self.script if key in said), said)
        request["messages"] = [{**request["messages"][0], "content": f"<<<\n{key}\n>>>"}]
        return super().create(**request)


def _reads(monkeypatch, script):
    from shopman.storefront.concierge import model_reader

    real = type(model_reader.NiceReader())
    monkeypatch.setattr(model_reader, "NiceReader", lambda: real(client=_Reader(script), model="m",
                                                                 gate=lambda t: ""))


def _say(conversation, text, event_id):
    with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
        _receive(conversation, text, event_id)
        return service.run_turn(conversation.pk, _binding(conversation).pk)


def _order(conversation, payment: dict) -> Order:
    """Um pedido de Pix do cliente da conversa, de dois pães, esperando pagamento."""
    order = Order.objects.create(ref="NB-PAGAR-1", channel_ref=CHANNEL, status="new", total_q=180,
                                 data={"customer_ref": conversation.customer_ref, "payment": payment})
    OrderItem.objects.create(order=order, line_id="l1", sku=SKU, name="Pão Francês", qty=2, unit_price_q=90,
                             line_total_q=180)
    return order


def _engine_turns(monkeypatch):
    """Os turnos pelo motor; a classe "informar" ligada também, como no ar (a cortesia e a limitação)."""
    shop = Shop.load()
    shop.conversational_live_inform = True
    shop.save()
    seen, run = [], turn_framework.run
    monkeypatch.setattr(turn_framework, "run", lambda *a, **k: seen.append(run(*a, **k)) or seen[-1])
    return seen


def test_the_pix_that_was_not_born_is_made_again_and_the_code_comes_alone(order_on_air, outbox, monkeypatch):
    order = _order(order_on_air, {"method": "pix", "error": "gateway fora do ar"})
    said = "manda outro pix"
    _reads(monkeypatch, {"manda outro": [PAY_AGAIN]})
    seen = _engine_turns(monkeypatch)

    _say(order_on_air, said, "pagar-1")

    assert seen[-1] is not None and seen[-1].chosen_moves == ["repay_order"], [(r and r.chosen_moves) for r in seen]
    order.refresh_from_db()
    pix = order.data["payment"]["copy_paste"]
    assert pix, order.data["payment"]
    first = outbox.sent[-2].splitlines()
    assert first[0] == tools.REPAY_DONE["retried"].format(ref=order.ref), outbox.sent
    assert first[-1].startswith("Acompanhar: ") and "/api/" not in outbox.sent[-2]
    assert outbox.sent[-1] == pix  # o código, sozinho, para copiar no WhatsApp
    assert PaymentIntent.objects.filter(order_ref=order.ref, status__in=["pending", "authorized"]).count() == 1


def test_an_expired_pix_is_not_reborn_and_yes_rebuilds_the_bag_without_an_order(order_on_air, outbox, monkeypatch):
    intent = PaymentService.create_intent(order_ref="NB-PAGAR-1", amount_q=180, method="pix")
    order = _order(order_on_air, {"method": "pix", "intent_ref": intent.ref, "copy_paste": "pix-antigo",
                                  "expires_at": (timezone.now() - timedelta(minutes=1)).isoformat()})
    # O prazo de pagar venceu e cancelou o pedido (``handlers/payment_timeout``, ADR-036), antes da fala.
    assert cancellation.cancel(order, reason="payment_timeout", actor="payment.timeout",
                               extra_data={"payment_timeout_at": timezone.now().isoformat()},
                               expected_unpaid_intent_ref=intent.ref)
    said = "o pix venceu, manda outro"
    _reads(monkeypatch, {"manda outro": [PAY_AGAIN], "sim": [{"act": "affirm"}]})
    seen = _engine_turns(monkeypatch)

    _say(order_on_air, said, "pagar-2")

    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED, outbox.sent
    lines = outbox.sent[-1].splitlines()
    expected = f"{tools.REPAY_REFUSED['payment_expired_cancelled']} {tools.OLD_PIX_CODE_WARNING}"
    assert lines[0] == expected.format(ref=order.ref), outbox.sent
    assert lines[1] == tools.REPEAT_OFFER and lines[-1].startswith("Acompanhar: "), outbox.sent
    assert "pix-antigo" not in outbox.sent, "o Pix vencido não se paga"

    _say(order_on_air, "sim", "pagar-3")

    assert seen[-1] is not None and seen[-1].chosen_moves == ["repeat_order"], [(r and r.chosen_moves) for r in seen]
    rebuilt = outbox.sent[-1]
    assert rebuilt.startswith(tools.REPEAT_DONE.format(ref=order.ref)), rebuilt
    assert rebuilt.splitlines()[-1].endswith("“pode fechar”."), rebuilt
    order_on_air.refresh_from_db()
    session = Session.objects.get(session_key=order_on_air.session_key)
    assert [(line["sku"], int(line["qty"])) for line in session.items] == [(SKU, 2)]
    assert Order.objects.count() == 1, "remontar não faz pedido: o pedido novo pede o fechamento de sempre"


def test_yes_without_the_offer_rebuilds_nothing(order_on_air, outbox, monkeypatch):
    _order(order_on_air, {"method": "pix", "expires_at": (timezone.now() - timedelta(minutes=1)).isoformat()})
    _reads(monkeypatch, {"sim": [{"act": "affirm"}]})

    _say(order_on_air, "sim", "pagar-4")

    order_on_air.refresh_from_db()
    sessions = Session.objects.filter(session_key=order_on_air.session_key) if order_on_air.session_key else []
    assert all(not session.items for session in sessions)


@pytest.mark.parametrize(("text", "act", "fields"), [
    ("o pix venceu, manda outro", "pay_again", {"method": "pix"}),
    ("o cartão não passou, quero pagar com pix", "pay_again", {"method": "pix"}),
    ("dá pra tentar pagar de novo?", "pay_again", {}),
    ("monta de novo", "repeat_order", {}),
    ("pode repetir o pedido", "repeat_order", {}),
])
def test_without_the_ai_the_house_rule_reads_paying_again_and_repeating(text, act, fields):
    """Sem a IA, a regra local da casa (as réguas de hoje) não deixa o pedido de pagar ou de remontar cair no vazio."""
    from conversational_commerce.engine.acts import ACTS
    from conversational_commerce.ports import InterpretRequest, ModelRequest

    from shopman.storefront.concierge.ports import LocalReader
    from shopman.storefront.tests.test_concierge_ports import CTX

    request = InterpretRequest(request=ModelRequest(purpose="interpret", data_class="redacted",
                                                    budget={"max_calls": 0, "max_spend": {
                                                        "amount_minor": 0, "currency": "BRL"}}),
                               event_id="evt-1", content_ref=f"text:{text}", allowed_acts=ACTS)
    understanding, _ = LocalReader().interpret(CTX, request)
    assert [(a.act, dict(a.fields)) for a in understanding.acts] == [(act, fields)]


def test_the_card_link_that_stands_comes_again_in_its_own_message(order_on_air, outbox, monkeypatch):
    """O cartão de pé, sem recusa: nada muda, e o link do gateway vem de novo, como na consulta de hoje (X4)."""
    from shopman.storefront.tests.test_concierge_pix_e_cartao_na_conversa import CHECKOUT_URL
    from shopman.storefront.tests.test_concierge_repagamento_na_conversa import _card_order

    order = _order(order_on_air, {"method": "pix"})
    _card_order(order, declined=False)
    _reads(monkeypatch, {"manda o link": [PAY_AGAIN]})
    seen = _engine_turns(monkeypatch)

    _say(order_on_air, "manda o link de novo", "pagar-5")

    assert seen[-1] is not None and seen[-1].chosen_moves == ["repay_order"], [(r and r.chosen_moves) for r in seen]
    assert outbox.sent[-2].splitlines()[-1].startswith("Acompanhar: "), outbox.sent
    assert outbox.sent[-1] == f"Pagar com cartão: {CHECKOUT_URL}", outbox.sent
    assert "/api/" not in "".join(outbox.sent)
