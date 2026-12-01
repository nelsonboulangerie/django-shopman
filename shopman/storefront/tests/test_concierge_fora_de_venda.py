# ruff: noqa: F401, F811
"""O produto da casa que existe mas não está à venda: "não está à venda no momento", nunca "não encontrei".

Replay pago no ar (30/11/2026, m2117): "Ainda tem pão champagne e folhado de maçã?" respondeu "Não encontrei
“folhado de maçã” no cardápio". O folhado de maçã é o Chausson (palavras-chave "folhado" e "maçã"), que a
casa despublicou: a leitura no console mostrou ``('CN', 'Chausson', 'NAO publicado', 'vendavel')``. Negar o
que a casa faz é pior que omitir (coordenação). "Não encontrei" fica só para o que a casa não tem.
"""

from __future__ import annotations

import pytest
from django.test import override_settings
from shopman.offerman.models import Product

from shopman.storefront.concierge import intents, service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    _binding,
    _listed,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)

pytestmark = pytest.mark.django_db

ASK = "product_question"


@pytest.fixture
def house(surface):
    for sku, name in (("CPG", "Pain de Campagne"), ("CPR", "Campagne Redondo"), ("FFGO", "Folhado de Frango"),
                      ("CRO", "Croissant")):
        _listed(sku, name, stock="10")
    chausson = Product.objects.create(sku="CN", name="Chausson", base_price_q=1400, is_published=False,
                                      is_sellable=True)
    chausson.keywords.add("chausson", "folhado", "frances", "maca")


def _ask(conversation, outbox, monkeypatch, said: str, reading: list[tuple[str, str, str]]) -> str:
    from shopman.shop.tests.ai_support import configure_ai

    configure_ai("isolated-fixture", model="claude-sonnet-5")
    acts = [intents.Act(act, span=span, product=product, qty=0) for act, span, product in reading]
    monkeypatch.setattr(intents, "read_with_model", lambda text, **kwargs: (acts, 0.0, ""))
    monkeypatch.setattr(intents, "gate", lambda text, **kwargs: intents.GateDecision(False, "jev_unsure"))
    _receive(conversation, said, f"fora-{abs(hash(said))}")
    service.run_turn(conversation.pk, _binding(conversation).pk)
    return "\n\n".join(outbox.sent)


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_an_unpublished_house_product_is_not_for_sale_now(conversation, outbox, house, monkeypatch):
    reply = _ask(conversation, outbox, monkeypatch, "tem folhado de maçã?", [(ASK, "tem folhado de maçã?", "folhado de maçã")])
    assert "“Chausson” (folhado de maçã) não está à venda no momento." in reply, reply
    assert "Não encontrei" not in reply, reply


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_the_m2117_message_answers_both_without_denying_the_chausson(conversation, outbox, house, monkeypatch):
    said = "Boa tarde Tudo bem? Ainda tem pão champagne e folhado de maçã?"
    reply = _ask(conversation, outbox, monkeypatch, said, [
        ("greet", "Boa tarde Tudo bem?", ""), (ASK, "Ainda tem pão champagne e folhado de maçã?", "pão champagne"),
    ])
    assert "Pain de Campagne" in reply and "Campagne Redondo" not in reply, reply
    assert "não está à venda no momento" in reply and "Chausson" in reply, reply
    assert "Não encontrei" not in reply, reply


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_what_the_house_does_not_have_is_still_not_found(conversation, outbox, house, monkeypatch):
    reply = _ask(conversation, outbox, monkeypatch, "tem bolo de cenoura?",
                 [(ASK, "tem bolo de cenoura?", "bolo de cenoura")])
    assert "não está à venda no momento" not in reply, reply
    assert "bolo de cenoura" in reply and ("Não encontrei" in reply or "não tenho essa informação" in reply), reply


def test_a_product_on_the_menu_is_never_called_off_sale(house):
    """O que está no cardápio do canal (à venda ou esgotado) a busca acha e diz "Indisponível"; não é daqui."""
    assert intents._off_sale_named("croissant", channel_ref="whatsapp") is None
    assert intents._off_sale_named("folhado de maçã", channel_ref="whatsapp") == {"sku": "CN", "name": "Chausson"}


# ── Pergunta com N produtos cita os N (replay pago no ar, 30/11/2026, m2117 e m2128) ─────────
#
# No ar o Pain de Campagne estava esgotado: a parte dele saiu com as alternativas e a pergunta "Quer algum?",
# e a do Chausson também. A segunda pergunta apagava a primeira parte, e o pão sumia da resposta. E as
# alternativas ao folhado de maçã vinham de fora da família dele (Jambon-Beurre, Pain Perdu).


def _sold_out(*skus):
    from shopman.offerman.models import ListingItem

    ListingItem.objects.filter(product__sku__in=skus).update(is_sellable=False)


@pytest.fixture
def asked_for_alternatives(monkeypatch):
    from shopman.shop.services import substitutes

    asked: list[str] = []

    def find(sku, **kwargs):
        asked.append(sku)
        return [{"sku": "PERDU", "name": "Pain Perdu"}]

    monkeypatch.setattr(substitutes, "find", find)
    return asked


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_m2117_with_the_bread_sold_out_answers_both_parts(conversation, outbox, house, monkeypatch,
                                                          asked_for_alternatives):
    _listed("PERDU", "Pain Perdu", stock="10")
    _sold_out("CPG", "CPR")
    said = "Boa tarde Tudo bem? Ainda tem pão champagne e folhado de maçã?"
    reply = _ask(conversation, outbox, monkeypatch, said, [
        ("greet", "Boa tarde Tudo bem?", ""), (ASK, "Ainda tem pão champagne e folhado de maçã?", "pão champagne"),
    ])
    # o pão, que sumia, numa frase de conversa e não na ficha do cardápio (coordenação, 30/11/2026)
    assert "“Pain de Campagne” (R$ 12,00) está indisponível hoje." in reply, reply
    assert ": R$ 12,00. Indisponível" not in reply, reply
    assert "“Chausson” (folhado de maçã) não está à venda no momento." in reply, reply
    assert "CN" not in asked_for_alternatives, reply  # ao fora de venda, nada de alternativa de outra família
    assert "Campagne Redondo" not in reply and "Não encontrei" not in reply, reply


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_a_double_question_with_both_sold_out_answers_both(conversation, outbox, house, monkeypatch,
                                                           asked_for_alternatives):
    _listed("PERDU", "Pain Perdu", stock="10")
    _listed("PCHOC", "Pain au Chocolat", stock="10")
    _sold_out("CRO", "PCHOC")
    reply = _ask(conversation, outbox, monkeypatch, "tem croissant e pain au chocolat?",
                 [(ASK, "tem croissant e pain au chocolat?", "croissant e pain au chocolat")])
    assert "“Croissant”" in reply and "“Pain au Chocolat”" in reply, reply
    assert reply.count("?") == 1, reply  # uma pergunta só, no fim


#: (fala, leitura do produto, o que cada parte tem que citar, o que fica esgotado).
DOUBLES = (
    ("tem croissant e pão campagne?", "croissant e pão campagne", ("Croissant", "Pain de Campagne"), ()),
    ("tem croissant e pão campagne?", "croissant e pão campagne", ("Croissant", "Pain de Campagne"), ("CRO",)),
    ("tem croissant e pão campagne?", "croissant e pão campagne", ("Croissant", "Pain de Campagne"), ("CRO", "CPG")),
    ("tem folhado de maçã e croissant?", "folhado de maçã e croissant", ("Chausson", "Croissant"), ("CRO",)),
    ("tem bolo de cenoura e croissant?", "bolo de cenoura e croissant", ("bolo de cenoura", "Croissant"), ()),
)


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
@pytest.mark.parametrize(("said", "product", "cites", "sold_out"), DOUBLES,
                         ids=[f"{d[0][:24]}-{'+'.join(d[3]) or 'tudo'}" for d in DOUBLES])
def test_a_question_with_two_products_cites_both(conversation, outbox, house, monkeypatch, asked_for_alternatives,
                                                 said, product, cites, sold_out):
    """A trava: a resposta a uma pergunta com N produtos cita os N, esteja cada um à venda, esgotado, fora de
    venda ou fora da casa."""
    _listed("PERDU", "Pain Perdu", stock="10")
    _sold_out(*sold_out)
    reply = _ask(conversation, outbox, monkeypatch, said, [(ASK, said, product)])
    for name in cites:
        assert name in reply, reply


def test_compose_keeps_every_part_that_asks():
    """Duas partes que perguntam: as duas ficam, e só a última pergunta chega ao fim."""
    first = intents.PartReply(intents.Act(ASK, span="a"), text="“Pão”: Indisponível\nNo lugar, posso oferecer X. Quer algum?",
                              keeps_question=True)
    second = intents.PartReply(intents.Act(ASK, span="b"), text="“Bolo”: Indisponível\nNo lugar, posso oferecer Y. Quer algum?",
                               keeps_question=True)
    run = intents.Execution(replies=[first, second])
    body = intents.compose(run)
    assert "“Pão”" in body and "“Bolo”" in body, body
    assert body.count("Quer algum?") == 1 and body.rstrip().endswith("Quer algum?"), body


def test_the_full_name_wins_over_a_sold_out_variant_in_the_bag_reading(conversation, house):
    """"e 1 pão de campanha" é o Pain de Campagne mesmo com o Campagne Passas esgotado ao lado na busca (a busca
    agora mantém o esgotado na ordem da relevância, e a leitura não pode empatar por isso)."""
    from shopman.storefront.concierge.eval_battery import leitura_do_cardapio
    from shopman.storefront.concierge.tools import ToolContext

    _listed("CPX", "Campagne Passas & Castanhas", stock="10")
    _sold_out("CPX")

    def context(query: str) -> ToolContext:
        return ToolContext(conversation=conversation, channel_ref=conversation.channel_ref, customer_text=query)

    with leitura_do_cardapio():
        reading = intents.read_cart_item(intents.Act("order", span="e 1 pão de campanha", product="pão de campanha",
                                                     qty=1), conversation=conversation, context=context,
                                         said_before=(), cart_skus=())
    assert [item["sku"] for item in reading.items] == ["CPG"]


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_a_sold_out_item_asked_about_gets_a_sentence_not_the_menu_label(conversation, outbox, house, monkeypatch,
                                                                        asked_for_alternatives):
    """"tem croissant?" esgotado: a frase, sem motivo (R2), e depois as alternativas. Nada de "acabou"."""
    _listed("PERDU", "Pain Perdu", stock="10")
    _sold_out("CRO")
    reply = _ask(conversation, outbox, monkeypatch, "tem croissant?", [(ASK, "tem croissant?", "croissant")])
    assert reply.startswith("“Croissant” (R$ 12,00) está indisponível hoje."), reply
    assert "No lugar, posso oferecer Pain Perdu" in reply and reply.rstrip().endswith("Quer algum?"), reply
    assert "acabou" not in reply.lower() and ": R$ 12,00. Indisponível" not in reply, reply


@pytest.fixture
def next_batch_tomorrow(monkeypatch):
    from datetime import timedelta

    from django.utils import timezone

    from shopman.storefront.concierge import tools

    monkeypatch.setattr(tools, "next_batch_day", lambda ctx, sku, qty, after: timezone.localdate() + timedelta(days=1))


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_a_plain_question_never_offers_the_next_batch(conversation, outbox, house, monkeypatch, next_batch_tomorrow):
    """Dono, 30/11/2026: "O cliente solicitou algo nesse sentido? Se não, não faz sentido oferecer!!!"."""
    _sold_out("CRO")
    reply = _ask(conversation, outbox, monkeypatch, "tem croissant?", [(ASK, "tem croissant?", "croissant")])
    assert "“Croissant” (R$ 12,00) está indisponível hoje." in reply, reply
    assert "A próxima sai" not in reply and "amanhã" not in reply, reply


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
@pytest.mark.parametrize("said", ["quando tem croissant de novo?", "amanhã tem croissant?"])
def test_asking_when_it_is_back_gets_the_next_batch(conversation, outbox, house, monkeypatch, next_batch_tomorrow,
                                                   said):
    _sold_out("CRO")
    reply = _ask(conversation, outbox, monkeypatch, said, [(ASK, said, "croissant")])
    assert "“Croissant” (R$ 12,00) está indisponível hoje. A próxima sai amanhã, " in reply, reply


#: A fala real do m2117 (com as quebras de linha) e leituras em que o pão aparece em duas partes, como o modelo
#: pode dar: o replay pago no ar depois da #3755 (30/11/2026) repetiu a linha do Pain de Campagne.
M2117_LINES = "Boa tarde\nTudo bem?\nAinda tem pão champagne e folhado de maçã?"
TWICE = {
    "trecho-e-inteira": [("greet", "Boa tarde\nTudo bem?", ""), (ASK, "Ainda tem pão champagne", "pão champagne"),
                         (ASK, "Ainda tem pão champagne e folhado de maçã?", "pão champagne e folhado de maçã")],
    "duas-iguais": [("greet", "Boa tarde\nTudo bem?", ""), (ASK, "Ainda tem pão champagne", "pão champagne"),
                    (ASK, "pão champagne", "pão champagne"), (ASK, "folhado de maçã?", "folhado de maçã")],
}


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
@pytest.mark.parametrize("reading", list(TWICE))
def test_the_same_product_in_two_parts_is_said_once(conversation, outbox, house, monkeypatch, asked_for_alternatives,
                                                    reading):
    _listed("PERDU", "Pain Perdu", stock="10")
    _sold_out("CPG", "CPR")
    reply = _ask(conversation, outbox, monkeypatch, M2117_LINES, TWICE[reading])
    assert reply.count("“Pain de Campagne”") == 1, reply
    assert reply.count("“Chausson”") == 1, reply
    assert "\n\n" not in reply, reply  # sem linha vazia entre as partes
