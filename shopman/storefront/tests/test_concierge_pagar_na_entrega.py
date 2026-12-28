# ruff: noqa: F401, F811
""" "Posso pagar na entrega?" pergunta do pagamento, não da entrega (DEV-2026-1774, #3747).

A pergunta frequente se escolhia pela contagem de palavras: "entrega" valia tanto quanto "pagar", e o empate ia para a
entrega. O cliente que queria saber como paga ouvia "Sim. Fazemos entrega...".
"""

from __future__ import annotations

import pytest

from shopman.storefront.presentation.public_information import search_public_faq
from shopman.storefront.tests.test_concierge_faq_eval import faqs, house_faqs, surface

pytestmark = pytest.mark.django_db


def _first(query, items=None):
    return next(iter(search_public_faq(query, channel_ref="whatsapp", items=items))).ref


@pytest.mark.parametrize("query", [
    "posso pagar na entrega?", "dá pra pagar na entrega?", "pagamento na entrega", "entrega aceita cartão?",
    "na entrega aceita dinheiro?", "aceita pix na retirada?", "pagar quando chegar", "quais formas de pagamento?",
])
def test_who_asks_about_paying_hears_about_paying(house_faqs, query):
    assert _first(query) == "payment"


@pytest.mark.parametrize("query", [
    "vocês entregam?", "quanto custa a entrega?", "qual o valor da entrega?", "pago a entrega?",
    "quanto pago de entrega?", "taxa de entrega",
])
def test_the_delivery_question_stays_with_delivery(house_faqs, query):
    assert _first(query) == "delivery"


def test_the_loyalty_card_is_not_a_way_of_paying(house_faqs):
    from shopman.storefront.presentation.public_information import FAQItemProjection

    items = (FAQItemProjection(ref="payment", question="Como posso pagar?", answer="Pix e cartão."),
             FAQItemProjection(ref="curated-fidelidade", question="Vocês têm programa de fidelidade?", answer="Sim."))
    assert _first("tem cartão fidelidade?", items) == "curated-fidelidade"


def test_the_curated_payment_question_wins_too(house_faqs):
    """No ar, sem as formas na configuração do canal, quem responde é a curada do pagamento."""
    from shopman.storefront.presentation.public_information import FAQItemProjection

    items = (FAQItemProjection(ref="delivery", question="Vocês fazem entrega?", answer="Sim, na região."),
             FAQItemProjection(ref="curated-quais-formas", question="Quais formas de pagamento vocês aceitam?",
                               answer="Pix e cartão."))
    assert _first("posso pagar na entrega?", items) == "curated-quais-formas"
