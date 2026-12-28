"""Perguntar o preço ou se tem recebe resposta da Concierge, e não a equipe (DEV-2026-1747, #3943).

- "Quanto custa X?" ia inteiro à equipe, porque nenhuma frase aprovada respondia. O dono deu a frase em 28/12/2026,
  e ela vale também para "tem X?".
- O feito na hora (sem estoque contado), perguntado depois do último horário do dia, virava pergunta à equipe.
"""

from __future__ import annotations

from datetime import time
from decimal import Decimal

import pytest
from django.test import override_settings
from django.utils import timezone

from shopman.shop.models import Conversation, Shop
from shopman.shop.projections import ready_promise
from shopman.storefront.concierge import service
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    _seed_stock,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_mudanca_no_pedido import order_class_on  # noqa: F401 (fixture)
from shopman.storefront.tests.test_concierge_troca_no_turno import _wednesday, order_on_air  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)

BREAD = "“Pão Francês” (R$ 0,90) está disponível hoje."
#: Num item só, a frase do dono, palavra por palavra.
ASK_BREAD = "Tem, sim. “Pão Francês” R$ 0,90 cada. Quantas unidades você gostaria?"


def _product(sku, name, policy, stock=None):
    from shopman.offerman.models import Listing, ListingItem, Product

    product = Product.objects.create(sku=sku, name=name, base_price_q=1500, is_published=True, is_sellable=True,
                                     availability_policy=policy)
    for listing in Listing.objects.all():
        ListingItem.objects.create(listing=listing, product=product, price_q=1500, is_published=True,
                                   is_sellable=True)
    if stock is not None:
        from shopman.stockman import stock as ledger
        from shopman.stockman.models import Quant

        _seed_stock(sku, Decimal("1"))
        if not stock:
            ledger.issue(Decimal("1"), Quant.objects.get(sku=sku), reason="acabou")


@pytest.fixture
def ask(conversation, outbox, order_class_on, monkeypatch):  # noqa: F811
    """Uma fala que pergunta por ``names`` com o ato ``act``, de dia ou depois do último horário."""
    Shop.objects.update(conversational_live_handoff=True)
    _product("CAP", "Cappuccino", "demand_ok")
    _product("BRI", "Brioche", "stock_only", stock=0)

    def run(act, *names, night=False):
        today = timezone.localdate()
        grid = (time(0), time(23, 59))
        monkeypatch.setattr(ready_promise, "_read_grid",
                            lambda day, *, now: () if night and day == today else grid)
        order_class_on["acts"] = [{"act": act, "span": name, "product": name, "qty": 0, "change": "", "day": "",
                                   "mode": "", "time": "", "payment": ""} for name in names]
        with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
            _receive(conversation, " e ".join(names), "preco-1")
            service.run_turn(conversation.pk, _binding(conversation).pk)
        assert Conversation.objects.get(pk=conversation.pk).state == Conversation.State.ACTIVE, outbox.sent
        return outbox.sent[-1]

    return run


@pytest.mark.parametrize("act", ["ask_price", "ask_item"])
@pytest.mark.parametrize(("names", "said"), [
    (["Pão Francês"], ASK_BREAD),
    (["Brioche"], "“Brioche” não está disponível agora."),
    (["Pão Francês", "Brioche"], f"{BREAD}\n\n“Brioche” não está disponível agora."),
    (["coxinha"], "Não temos “coxinha” no cardápio."),
], ids=["tem", "acabou", "dois", "fora do cardapio"])
def test_the_price_question_gets_the_item_answer(ask, act, names, said):
    assert ask(act, *names) == said


@pytest.mark.parametrize("act", ["ask_price", "ask_item"])
def test_made_to_order_is_answered_by_day_and_after_the_last_slot(ask, act):
    assert ask(act, "Cappuccino").startswith("Tem, sim. “Cappuccino” R$ 15,00 cada.")


@pytest.mark.parametrize("act", ["ask_price", "ask_item"])
def test_what_is_sold_by_weight_is_only_for_the_counter(ask, act):
    """O preço dele é o do quilo: a Concierge não diz "cada". Quem o tira do WhatsApp é o Catálogo."""
    from shopman.offerman.models import Product

    from shopman.shop.services.sku_records import withdraw_from_remote_channels

    _product("QUE", "Queijo Brie", "stock_only", stock=1)
    cheese = Product.objects.get(sku="QUE")
    cheese.unit = "kg"
    cheese.save()
    assert "whatsapp" in withdraw_from_remote_channels(cheese)
    assert ask(act, "Queijo Brie") == "“Queijo Brie” não está disponível agora."


def test_a_pack_goes_by_its_name_to_the_summary_with_the_total(conversation, outbox, order_on_air, monkeypatch):  # noqa: F811
    """"Quantas?" de um pacote é quantos pacotes: antes do "sim", o resumo mostra o nome do pacote e o total."""
    import json

    from shopman.orderman.models import Order, Session

    from shopman.storefront.concierge import model_reader
    from shopman.storefront.tests.test_concierge_model_reader import FakeAI

    Shop.objects.update(conversational_live_inform=True)
    pack = "Pão para Hot Dog (pc. 4un.)"
    _product("HOT4", pack, "stock_only", stock=1)
    _seed_stock("HOT4", Decimal("9"))
    acts, real = [], type(model_reader.NiceReader())
    monkeypatch.setattr(model_reader, "NiceReader",
                        lambda: real(client=FakeAI(raw=json.dumps({"acts": acts})), model="m", gate=lambda t: ""))
    blank = {"product": "", "qty": 0, "change": "", "day": "", "mode": "", "time": "", "payment": ""}
    for number, (text, act) in enumerate((
        ("tem pão para hot dog?", {"act": "ask_item", "product": "pão para hot dog"}),
        ("2", {"act": "change_quantity", "qty": 2, "change": "add"}),
        ("pix", {"act": "choose_payment", "payment": "pix"}),
        ("pode fechar", {"act": "place_order"}),
    )):
        acts[:] = [{**blank, "span": text, **act}]
        with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
            _receive(conversation, text, f"pacote-{number}")
            service.run_turn(conversation.pk, _binding(conversation).pk)
        if number == 0:
            assert outbox.sent == [f"Tem, sim. “{pack}” R$ 15,00 cada. Quantas unidades você gostaria?"]
        if number == 1:  # a retirada já combinada: o teste é do resumo
            cart = Session.objects.get(state="open")
            cart.data = {**cart.data, "fulfillment_type": "pickup", "delivery_date": _wednesday().isoformat(),
                         "delivery_time_slot": "slot-15"}
            cart.save(update_fields=["data"])
    assert f"2 × “{pack}”: R$ 30,00" in outbox.sent[-1] and "Total: R$ 30,00" in outbox.sent[-1], outbox.sent
    assert not Order.objects.exists()


@pytest.mark.parametrize("act", ["ask_price", "ask_item"])
@pytest.mark.parametrize(("names", "said"), [
    (["Cappuccino"], "“Cappuccino” não está disponível agora."),
    (["Pão Francês"], ASK_BREAD),
    (["Pão Francês", "Cappuccino"], f"{BREAD}\n\n“Cappuccino” não está disponível agora."),
], ids=["feito na hora", "em maos", "os dois"])
def test_after_the_last_slot_nothing_becomes_a_question_to_the_team(ask, act, names, said):
    assert ask(act, *names, night=True) == said


@pytest.mark.parametrize("text", [
    "quanto custa pão francês?", "quanto custa o pão francês?", "quanto é o pão francês?", "qual o preço do pão francês?",
    "qual é o valor do pão francês?", "pão francês quanto custa?", "quanto está o pão francês hoje?",
    "preço do pão francês", "queria saber quanto custa o pão francês", "tem pão francês?",
    "tem pão francês? quanto custa?", "gostaria de saber o preço do pão francês",
])
def test_without_the_model_the_price_question_gets_the_same_answer(conversation, outbox, order_class_on, monkeypatch,  # noqa: F811
                                                                  text):
    """Com a IA fora, vale a regra local: o nome do produto sai limpo da pergunta."""
    from shopman.storefront.concierge import model_reader

    monkeypatch.setattr(model_reader, "build_client", lambda: (None, ""))
    monkeypatch.setattr(model_reader, "NiceReader", type(model_reader.NiceReader()))
    with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
        _receive(conversation, text, "preco-local")
        service.run_turn(conversation.pk, _binding(conversation).pk)
    assert outbox.sent == [ASK_BREAD]


def test_when_the_stock_cannot_be_read_the_question_goes_to_the_team(ask, monkeypatch):
    """Não saber nunca vira "não está disponível agora"."""
    from shopman.shop.conversational.commerce_read import ShopmanCommerceRead

    monkeypatch.setattr(ShopmanCommerceRead, "_stock_reading", lambda *a, **k: None)
    assert ask("ask_price", "Cappuccino", night=True).startswith("Já deixei a pergunta com a equipe")


@pytest.mark.django_db
@pytest.mark.parametrize("text", ["qual o preço?", "quanto custa?", "quanto custa o pão francês?", "quero saber o preço"])
def test_the_local_reader_never_returns_an_act_outside_the_allowed_ones(text):
    from conversational_commerce.ports import InterpretRequest, ModelRequest, TrustedContext

    from shopman.storefront.concierge.ports import LocalReader

    request = InterpretRequest(
        request=ModelRequest(purpose="interpret", data_class="redacted",
                             budget={"max_calls": 0, "max_spend": {"amount_minor": 0, "currency": "BRL"}}),
        event_id="evt-1", content_ref=f"text:{text}", allowed_acts=("change_quantity",))
    understanding, _ = LocalReader().interpret(
        TrustedContext(tenant="t", environment="test", subject="conversation:1"), request)
    assert {act.act for act in understanding.acts} == {"unknown"}
