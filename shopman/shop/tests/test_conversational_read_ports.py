"""A porta de leitura do comércio sobre o Shopman, pela suíte de conformidade do framework (N4).

O que estes testes seguram:

- a checagem de forma da porta do framework (``run_checks("commerce_read", ...)``) passa com
  o arnês do Shopman: fato com fonte, promessa, cotação selada que confere o hash, escassez
  ``Unavailable`` e cliente alheio recusado;
- K04: a fonte que falha vira ``Unknown``, nunca o valor velho;
- ``promise()`` devolve o pronto, o esperado e o planejado separados, e o que se pode
  prometer como decisão à parte (K27: "pode prometer" não é "há unidade separada");
- autorização por objeto: sacola, cliente e pedido só do sujeito do contexto.
"""

from __future__ import annotations

from datetime import date, time
from unittest import mock

import pytest
from conversational_commerce.contracts import Known, Quantity, Unknown
from conversational_commerce.contracts.common import Unavailable
from conversational_commerce.ports import PortError, TrustedContext
from conversational_commerce.testing.conformance import conformance
from conversational_commerce.testing.conformance.harness import HarnessEnv, run_checks
from conversational_commerce.testing.fakes.clock import FakeClock
from shopman.offerman.models import Product
from shopman.orderman.models import Session

from shopman.shop.conversational.commerce_read import DenyAll, ShopmanCommerceRead
from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db

CHANNEL = "whatsapp"
SKU = "PAO-TESTE"
CTX = TrustedContext(tenant="nelson-boulangerie", environment="test", subject="conversation:1")


class Owns:
    """A posse de teste: a conversa 1 tem a sacola ``sess-1`` e o cliente ``cust-1``."""

    def __init__(self, cart="sess-1", customer="cust-1", orders=()):
        self._cart, self._customer, self._orders = cart, customer, set(orders)

    def cart(self, ctx):
        return self._cart if ctx.subject == CTX.subject else None

    def new_cart(self, ctx):
        return None

    def customer(self, ctx):
        return self._customer if ctx.subject == CTX.subject else None

    def owns_order(self, ctx, ref):
        return ctx.subject == CTX.subject and ref in self._orders


@pytest.fixture
def shop():
    Shop.objects.create(
        name="Nelson Boulangerie",
        defaults={
            "pickup_slots": [
                {"ref": "slot-09", "label": "A partir das 9h", "starts_at": "09:00"},
                {"ref": "slot-12", "label": "A partir das 12h", "starts_at": "12:00"},
                {"ref": "slot-15", "label": "A partir das 15h", "starts_at": "15:00"},
            ]
        },
    )
    Channel.objects.create(ref=CHANNEL, name="WhatsApp", config={})
    Product.objects.create(sku=SKU, name="Pão de teste", base_price_q=450, is_published=True, is_sellable=True)
    Session.objects.create(session_key="sess-1", channel_ref=CHANNEL,
                           items=[{"sku": SKU, "qty": 2, "unit_price_q": 450}])


def port(**kwargs) -> ShopmanCommerceRead:
    return ShopmanCommerceRead(channel_ref=CHANNEL, ownership=kwargs.pop("ownership", Owns()), **kwargs)


def test_the_framework_shape_check_passes_on_the_shopman_harness(shop):
    clock = FakeClock()
    env = HarnessEnv(ctx=CTX, clock=clock, item_ref=SKU, cart_ref="sess-1", other_subject="cust-2", currency="BRL",
                     mention="pão de teste")
    assert run_checks("commerce_read", port(), env) == []


@conformance("K04", invariants=("N21",), scope="core")
def test_k04_a_failing_source_is_unknown_never_the_old_value(shop):
    reader = port()
    first = reader.read_item(CTX, SKU)
    assert isinstance(first, Known) and first.value["price_minor"] == 450 and first.source == "offerman:whatsapp"
    with mock.patch("shopman.shop.services.display_prices.resolve_prices", side_effect=RuntimeError("fora")):
        failed = reader.read_item(CTX, SKU)
    assert failed == Unknown(reason="source_failed")
    assert reader.read_item(CTX, "NAO-EXISTE") == Unknown(reason="not_found")
    with mock.patch("shopman.shop.services.availability.decide", side_effect=RuntimeError("fora")):
        reading = reader.promise(CTX, SKU, Quantity(value="1", unit="unit"), "2026-11-19T12:00:00.000000Z")
    assert {reading.factual, reading.expected, reading.planned, reading.promisable} == {
        Unknown(reason="source_failed")}


def test_every_known_fact_has_source_and_validity(shop):
    fact = port(fact_validity_seconds=120).read_item(CTX, SKU)
    assert fact.source and fact.valid_until > fact.observed_at


def test_promise_keeps_the_four_readings_apart(shop):
    stock = {"approved": True, "sku": SKU, "requested_qty": 1, "available_qty": 3, "orderable_ceiling": 8,
             "is_tracked": True, "reason_code": None, "target_date": None, "source": "stock.promise_decision"}
    decision = mock.Mock(available=3, expected=5, planned=8, available_qty=3)
    reader = port()
    with mock.patch("shopman.shop.services.availability.decide", return_value=stock), \
            mock.patch.object(ShopmanCommerceRead, "_stock_reading", return_value=decision):
        reading = reader.promise(CTX, SKU, Quantity(value="1", unit="unit"), "2026-11-19T12:00:00.000000Z")
    assert (reading.factual.value, reading.expected.value, reading.planned.value) == ("3", "5", "8")
    # O contrato do pacote: cabe ou não cabe (``Known(bool)``); o porquê fica no sistema de registro.
    assert reading.promisable.value is True
    assert {reading.factual.source, reading.expected.source, reading.planned.source} == {
        "stockman:ready", "stockman:expected", "stockman:planned"}


@pytest.mark.parametrize(("when", "expected"), [
    ("2026-11-19T12:00:00.000000Z", "15:00"),  # 9h na casa: a fornada das 15h ainda não saiu
    ("2026-11-19T19:00:00.000000Z", None),  # 16h: já saiu, está em mãos
])
def test_promise_says_from_what_hour_like_the_shop(shop, when, expected):
    """Estoque zero agora e fornada às 15h: a hora da Loja ("Disponível a partir das 15h"), nunca "hoje" (#3792)."""
    from django.utils import timezone

    from shopman.shop.projections import ready_promise

    stock = {"approved": True, "sku": SKU, "available_qty": 6, "is_tracked": True,
             "source": "stock.promise_decision"}
    today = date(2026, 11, 19)
    grid = tuple(time(hour, minute) for hour in range(9, 19) for minute in (0, 30))

    def facts(skus, *, channel_ref, now):
        return ready_promise.PromiseFacts(now=now, today=today, today_orderable={SKU: True},
                                          ready_at={SKU: time(15)}, _grids={today: grid})

    with mock.patch("shopman.shop.services.availability.decide", return_value=stock), \
            mock.patch.object(ShopmanCommerceRead, "_stock_reading", return_value=None), \
            mock.patch.object(ready_promise, "read_promise_facts", side_effect=facts), \
            timezone.override("America/Sao_Paulo"):
        reading = port().promise(CTX, SKU, Quantity(value="1", unit="unit"), when)
    assert isinstance(reading.available_from, Known) and reading.available_from.value == expected


def test_substitutes_are_the_shop_engine_only_what_can_be_ordered(shop):
    """A alternativa ao indisponível é o motor de substitutos da loja (D-043): só o que cabe agora, com o preço."""
    Product.objects.create(sku="TRAD", name="Baguete Tradition", base_price_q=1200, unit="unit",
                           is_published=True, is_sellable=True)
    rows = [{"sku": "TRAD", "name": "Baguete Tradition", "price_q": 1200, "can_order": True},
            {"sku": "SEM", "name": "Sem estoque", "price_q": 900, "can_order": False}]
    with mock.patch("shopman.shop.services.substitutes.find", return_value=rows) as find:
        found = port().substitutes(CTX, SKU)
    assert find.call_args.kwargs["channel"] == CHANNEL
    assert [(item.ref, item.price.amount_minor) for item in found] == [("TRAD", 1200)]


def test_a_substitute_alike_only_in_size_is_not_offered(shop):
    """Bateria, 02/12: o Croissant Mini oculto e, sem croissant com estoque, a geleia "mini" (só o tamanho em comum)
    não é alternativa; o que o Core acha pela espécie, ou pela coleção sem palavra em comum, segue."""
    crp = Product.objects.create(sku="CRP", name="Croissant Mini", base_price_q=700, is_published=False)
    crp.keywords.add("croissant", "mini", "folhado")
    jam = Product.objects.create(sku="GEL", name="Geleia (mini)", base_price_q=1600, is_published=True)
    jam.keywords.add("geleia", "mini")
    pain = Product.objects.create(sku="PAC", name="Pain au Chocolat", base_price_q=1400, is_published=True)
    pain.keywords.add("croissant", "folhado", "chocolate")
    Product.objects.create(sku="BOLO", name="Bolo do dia", base_price_q=900, is_published=True)
    rows = [{"sku": sku, "name": sku, "price_q": 100, "can_order": True} for sku in ("GEL", "PAC", "BOLO")]
    with mock.patch("shopman.shop.services.substitutes.find", return_value=rows):
        assert [item.ref for item in port().substitutes(CTX, "CRP")] == ["PAC", "BOLO"]


def test_substitutes_source_failure_is_a_port_error(shop):
    with mock.patch("shopman.shop.services.substitutes.find", side_effect=RuntimeError("fora")), \
            pytest.raises(PortError):
        port().substitutes(CTX, SKU)


def test_promise_without_ledger_is_unknown_never_unlimited(shop):
    """``available_qty=None`` no Stockman é "sem ledger": não se sabe, nunca "ilimitado"."""
    stock = {"approved": True, "sku": SKU, "available_qty": None, "orderable_ceiling": None, "is_tracked": False,
             "source": "stock.promise_decision"}
    decision = mock.Mock(available=0, expected=0, planned=0, available_qty=None)
    # Com horário hoje, cabe; sem horário hoje e sem nada em mãos, não cabe agora (#3943).
    for grid, fits in (((time(9), time(18)), True), ((), False)):
        with mock.patch("shopman.shop.services.availability.decide", return_value=stock), \
                mock.patch.object(ShopmanCommerceRead, "_stock_reading", return_value=decision), \
                mock.patch("shopman.shop.projections.ready_promise._read_grid",
                           side_effect=lambda day, *, now, grid=grid: grid if day == date(2026, 11, 19) else (time(9),)):
            reading = port().promise(CTX, SKU, Quantity(value="1", unit="unit"), "2026-11-19T12:00:00.000000Z")
        assert {reading.factual, reading.expected, reading.planned} == {Unknown(reason="not_supported")}
        assert isinstance(reading.promisable, Known) and reading.promisable.value is fits
        assert (reading.available_from == Unknown(reason="not_supported")) is not fits


def test_after_the_last_slot_what_the_stock_failed_to_say_is_not_unavailable(shop):
    """A leitura do estoque caiu: "não sei" nunca vira "indisponível", nem depois do último horário."""
    stock = {"approved": True, "sku": SKU, "available_qty": 3, "is_tracked": True, "source": "stock.promise_decision"}
    for reading, fits in ((None, True), (mock.Mock(available=3, expected=3, planned=0, available_qty=3), True),
                          (mock.Mock(available=0, expected=3, planned=0, available_qty=3), False)):
        with mock.patch("shopman.shop.services.availability.decide", return_value=stock), \
                mock.patch.object(ShopmanCommerceRead, "_stock_reading", return_value=reading), \
                mock.patch.object(ShopmanCommerceRead, "_available_from", return_value="not_today"):
            promise = port().promise(CTX, SKU, Quantity(value="1", unit="unit"), "2026-11-19T12:00:00.000000Z")
        assert promise.promisable.value is fits


def test_quote_seals_the_subject_cart_only(shop):
    terms = port().quote(CTX, "sess-1")
    assert terms.total.amount_minor == 900 and terms.items[0].ref == SKU and terms.hash
    assert terms.recipient.subject_ref == CTX.subject
    stranger = TrustedContext(tenant=CTX.tenant, environment="test", subject="conversation:2")
    for ctx, cart in ((stranger, "sess-1"), (CTX, "sess-2")):
        with pytest.raises(PortError) as refused:
            port().quote(ctx, cart)
        assert refused.value.code.value == "object_forbidden"


def test_quote_carries_the_day_and_the_window_of_the_cart(shop):
    """Passo 3 do pedido pelo motor: os termos dizem o dia e a janela combinados, não só o modo."""
    from datetime import datetime

    from django.utils import timezone

    Session.objects.filter(session_key="sess-1").update(
        data={"fulfillment_type": "pickup", "delivery_date": "2026-11-24", "delivery_time_slot": "slot-15"})
    terms = port().quote(CTX, "sess-1")
    start = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.get_current_timezone())
    assert terms.fulfillment.mode == "pickup"
    assert terms.fulfillment.window_start == start.astimezone(timezone.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    assert terms.fulfillment.window_end is None  # "a partir das 15h" não tem fim
    day_and_window = {c.code: c.value for c in terms.conditions if c.code.startswith("fulfillment_")}
    assert day_and_window == {"fulfillment_date": "2026-11-24", "fulfillment_window": "slot-15"}


def test_quote_without_a_day_has_no_window(shop):
    terms = port().quote(CTX, "sess-1")
    assert terms.fulfillment.window_start is None
    assert not [c for c in terms.conditions if c.code.startswith("fulfillment_")]


def test_customer_and_order_are_the_subject_only(shop):
    reader = port(ownership=Owns(orders=("ORD-1",)))
    assert reader.read_customer(CTX, "cust-1").value == {"ref": "cust-1"}  # só a referência sai (P17)
    for call in (lambda: reader.read_customer(CTX, "cust-2"), lambda: reader.read_order(CTX, "ORD-9")):
        with pytest.raises(PortError) as refused:
            call()
        assert refused.value.code.value == "object_forbidden"
    assert reader.read_order(CTX, "ORD-1") == Unknown(reason="not_found")


def test_without_ownership_nothing_personal_is_read(shop):
    reader = ShopmanCommerceRead(channel_ref=CHANNEL)
    assert isinstance(reader.ownership, DenyAll)
    with pytest.raises(PortError):
        reader.quote(CTX, "sess-1")


def test_declared_but_unsupported_operations_answer_honestly(shop):
    reader = port()
    assert set(reader.capabilities().unsupported) == {"knowledge", "safety", "scarcity", "quote_change",
                                                      "cart_elsewhere"}
    assert reader.knowledge(CTX, "anything") == ()
    assert isinstance(reader.scarcity(CTX, SKU), Unavailable)
    assert reader.read_policy(CTX, "returns") == Unknown(reason="not_found")


class Answers:
    """A fonte de teste das perguntas frequentes: o que a superfície publicou, por assunto."""

    def __init__(self, found=(), fails=False):
        self.found, self.fails, self.asked = tuple(found), fails, []

    def answers(self, query, *, channel_ref, limit):
        self.asked.append((query, channel_ref, limit))
        if self.fails:
            raise RuntimeError("fonte fora")
        return self.found[:limit]


def test_knowledge_cites_the_published_answer_with_its_source(shop):
    source = Answers([("curated-tem-estacionamento", "Não temos estacionamento próprio."), ("contact", "")])
    reader = ShopmanCommerceRead(channel_ref=CHANNEL, knowledge_source=source)
    assert "knowledge" not in reader.capabilities().unsupported
    facts = reader.knowledge(CTX, "estacionamento")
    assert [f.value for f in facts] == [{"topic": "curated-tem-estacionamento",
                                          "text": "Não temos estacionamento próprio."}]
    assert facts[0].source == "shop:faq:curated-tem-estacionamento" and facts[0].valid_until
    assert source.asked == [("estacionamento", CHANNEL, 3)]
    assert reader.knowledge(CTX, "  ") == ()  # sem assunto, nada se busca (a busca vazia seria a FAQ inteira)


def test_knowledge_from_a_failing_source_is_unknown(shop):
    reader = ShopmanCommerceRead(channel_ref=CHANNEL, knowledge_source=Answers(fails=True))
    assert reader.knowledge(CTX, "pet") == (Unknown(reason="source_failed"),)


def test_read_policy_says_who_answers_by_the_house_name(shop):
    """"Com quem eu falo?": a automação da casa, pelo nome da ``Shop`` (R8). Casa sem nome não vira frase."""
    reader = ShopmanCommerceRead(channel_ref=CHANNEL)
    fact = reader.read_policy(CTX, "identity")
    assert isinstance(fact, Known) and fact.value == {"shop_name": "Nelson Boulangerie"}
    house = Shop.objects.get()
    house.name = ""
    house.save()  # o ``save`` esvazia o cache da ``Shop.load``
    assert reader.read_policy(CTX, "identity") == Unknown(reason="not_found")


class Language:
    """A língua dos alérgenos de mentira: a preocupação casa por palavra inteira, como a da superfície."""

    def covers(self, concern, sources):
        return any(concern.lower() in source.lower() for source in sources)

    def join(self, names):
        return " + ".join(names)


NOTICE = "Produção compartilhada: pode conter traços de leite, ovos e castanhas."


def _notice():
    house = Shop.objects.get()
    house.food_safety_notice = NOTICE
    house.save()  # o ``save`` esvazia o cache da ``Shop.load``


def test_safety_without_the_language_is_declared_and_not_supported(shop):
    reader = ShopmanCommerceRead(channel_ref=CHANNEL)
    assert "safety" in reader.capabilities().unsupported
    assert reader.safety(CTX, None, "castanha") == Unknown(reason="not_supported")


def test_safety_cites_the_house_notice_and_says_what_it_covers(shop):
    _notice()
    reader = ShopmanCommerceRead(channel_ref=CHANNEL, safety_language=Language())
    assert "safety" not in reader.capabilities().unsupported
    fact = reader.safety(CTX, None, "castanhas")
    assert isinstance(fact, Known) and fact.source == "shop:food_safety"
    assert fact.value == {"notice": NOTICE, "covered": True, "item_name": None, "item_allergens": None}
    assert reader.safety(CTX, None, "soja").value["covered"] is False  # o aviso não fala de soja: não cobre
    assert reader.safety(CTX, None, None).value["covered"] is True  # sem preocupação dita, o aviso responde


def test_safety_of_an_item_lists_what_it_declares_and_never_says_free_of(shop):
    from shopman.shop.services import attributes

    _notice()
    reader = ShopmanCommerceRead(channel_ref=CHANNEL, safety_language=Language())
    undeclared = reader.safety(CTX, SKU, "gergelim")
    assert undeclared.value["item_name"] == "Pão de teste"
    assert undeclared.value["item_allergens"] is None  # sem lista cadastrada, nunca "sem alérgeno"
    assert undeclared.value["covered"] is False
    product = Product.objects.get(sku=SKU)
    attributes.set(product, "alergenos", ["glúten", "gergelim"], source="recipe", save=False)
    product.save(update_fields=["metadata"])
    declared = reader.safety(CTX, SKU, "gergelim")
    assert declared.value["item_allergens"] == "glúten + gergelim" and declared.value["covered"] is True
    assert reader.safety(CTX, "NAO-EXISTE", "leite") == Unknown(reason="not_found")


def test_safety_from_a_failing_source_is_unknown(shop):
    reader = ShopmanCommerceRead(channel_ref=CHANNEL, safety_language=Language())
    with mock.patch("shopman.shop.models.Shop.load", side_effect=RuntimeError("fora")):
        assert reader.safety(CTX, None, "leite") == Unknown(reason="source_failed")


def test_read_policy_states_only_the_house_hours(shop):
    """A política que a porta sabe afirmar é o horário, lido do calendário da casa; o resto não se sabe."""
    reader = ShopmanCommerceRead(channel_ref=CHANNEL)
    fact = ShopmanCommerceRead.read_policy(reader, CTX, "hours")
    assert isinstance(fact, Known) and fact.source == "shop:business_calendar"
    assert set(fact.value) == {"open", "opens", "closes"}
    for unknown in ("returns", "delivery_fee", ""):  # ``identity`` tem teste próprio
        assert ShopmanCommerceRead.read_policy(reader, CTX, unknown) == Unknown(reason="not_found")


def test_terms_total_counts_the_merchandise_and_the_delivery_fee_once():
    """A linha ``__DELIVERY_FEE__`` é cobrança, não item: o total dos termos é a mercadoria mais a taxa UMA vez
    (ensaio no ar, 24/11: a cotação somava a taxa duas vezes)."""
    from types import SimpleNamespace

    from shopman.shop.conversational.commerce_read import terms_total

    session = SimpleNamespace(
        items=[{"sku": "PAO", "line_total_q": 180}, {"sku": "__DELIVERY_FEE__", "line_total_q": 800}],
        data={"delivery_fee_q": 800})
    assert terms_total(session) == 980
    assert terms_total(SimpleNamespace(items=[{"sku": "PAO", "line_total_q": 180}], data={})) == 180
