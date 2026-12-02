"""O motor do concierge: executores, a leitura do turno e o turno completo.

Três desenhos protegidos aqui:

1. **O dinheiro é do código.** ``set_item`` reserva estoque de verdade e devolve o
   saldo real quando falta; ``review_order`` fecha o orçamento com um token;
   ``place_order`` recusa token velho e cria o pedido no canal do concierge com o
   Pix vindo do adapter, numa mensagem separada. Nada disso passa pelo modelo.
2. **O turno é do motor.** ``service.run_turn`` entrega a conversa ao motor do framework
   (O7, D-045); quando o motor não diz nada ao cliente, a equipe assume.
3. **O turno responde sempre.** Mídia, teto diário, handoff e o modelo fora do ar
   viram copy da casa e ficam na transcrição; a resposta sai pelo transporte.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.test import override_settings
from django.utils import timezone
from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product
from shopman.orderman.models import Directive, Order, Session

from shopman.shop.models import Channel, Conversation, ConversationBinding, ConversationMessage, FAQEntry, Shop
from shopman.shop.tests.ai_support import configure_ai
from shopman.storefront.concierge import service, tools
from shopman.storefront.concierge.contracts import (
    ChannelCapabilities,
    HandoffOutcome,
    InboundEvent,
    ResponseAuthorization,
    SendOutcome,
    TransportScope,
    WindowEvidence,
)
from shopman.storefront.concierge.handoff import classify_handoff_request
from shopman.storefront.concierge.tools import ToolContext

pytestmark = pytest.mark.django_db

CHANNEL = "whatsapp"
SKU = "PAO-FRANCES"
PHONE = "+5543981234567"
ADAPTER_PATH = "shopman.storefront.tests.test_concierge_engine.CommercialTestAdapter"
CONNECTION_KEY = "commercial-test"
PROVIDER = "provider-test"
ACCOUNT = "test-account"
SUBJECT = "1962036908"


class CommercialTestAdapter:
    """Transporte hermético: os testes comerciais não acessam rede externa."""

    def __init__(self, *, connection):
        self.connection = connection
        self.provider = connection.provider
        self.channel = connection.channel
        self.capabilities = ChannelCapabilities(
            max_text_chars=4000,
            response_window=timedelta(hours=24),
            stable_event_identity_verified=True,
            supports_handoff=True,
        )

    def send_text(self, subject, text):
        return SendOutcome("accepted", "accepted", f"test:{subject}:{hash(text)}")

    def set_handoff(self, subject, on):
        return HandoffOutcome("accepted", "accepted", f"handoff:{subject}:{on}")

    def identify(self, subject, profile):
        return None

    def window_evidence(self, envelope, now):
        return WindowEvidence.from_value(envelope.get("window_evidence"))

    def authorize_response(self, evidence, now, *, purpose):
        evidence = WindowEvidence.from_value(evidence)
        allowed = bool(evidence and evidence.valid_until > now)
        return ResponseAuthorization(
            allowed,
            "test_window" if allowed else "window_closed",
            evidence.valid_until if evidence else None,
        )


CONCIERGE_SETTINGS = {
    "contract_version": 3,
    "suggest_add_ons": True,
    "enabled": True,
    "channel_ref": CHANNEL,
    "max_turns_per_day": 80,
    "dispatch_delay_seconds": 1,
    "connections": {
        CONNECTION_KEY: {
            "active": True,
            "provider": PROVIDER,
            "account": ACCOUNT,
            "channel": CHANNEL,
            "adapter_path": ADAPTER_PATH,
            "options": {
                "allowed_subjects": [SUBJECT],
                "stable_event_identity_verified": True,
            },
        }
    },
}


# ── Cenário ──────────────────────────────────────────────────────────


def _seed_stock(sku: str, qty: Decimal) -> None:
    from shopman.stockman import stock
    from shopman.stockman.models import Position, PositionKind

    position, _ = Position.objects.get_or_create(
        ref="loja",
        defaults={"name": "Loja Principal", "kind": PositionKind.PHYSICAL, "is_saleable": True},
    )
    stock.receive(quantity=qty, sku=sku, position=position, target_date=date.today(), reason="concierge test")


@pytest.fixture
def surface():
    # TransactionTestCase faz flush dos dados semeados pelas migrations.
    from importlib import import_module
    seed = import_module("shopman.shop.migrations.0023_squashed_0044_merge_marketing_excellence")
    for definition in seed.at28_DEFINITIONS:
        from shopman.shop.models import AttributeDefinition
        AttributeDefinition.objects.get_or_create(ref=definition["ref"], defaults={k: v for k, v in definition.items() if k != "ref"})
    Shop.objects.create(
        name="Nelson Boulangerie",
        brand_name="Nelson Boulangerie",
        short_name="Nelson",
        phone="554333231997",
        defaults={
            "pickup_slots": [
                {"ref": "slot-09", "label": "A partir das 9h", "starts_at": "09:00"},
                {"ref": "slot-12", "label": "A partir das 12h", "starts_at": "12:00"},
                {"ref": "slot-15", "label": "A partir das 15h", "starts_at": "15:00"},
            ]
        },
    )
    Channel.objects.create(ref="web", name="Loja online")
    Channel.objects.create(
        ref=CHANNEL,
        name="WhatsApp",
        config={
            "confirmation": {"mode": "auto_confirm", "timeout_minutes": 5},
            "payment": {"method": ["pix", "card"], "timing": "at_commit", "timeout_minutes": 10},
            "notifications": {"backend": "manychat"},
            "stock": {"hold_ttl_minutes": 30, "allow_untracked": False},
        },
    )
    collection = Collection.objects.create(name="Pães", ref="paes", is_active=True, sort_order=1)
    product = Product.objects.create(
        sku=SKU, name="Pão Francês", base_price_q=90, is_published=True, is_sellable=True
    )
    CollectionItem.objects.create(collection=collection, product=product, sort_order=1)
    for ref, name in (("web", "Loja online"), (CHANNEL, "WhatsApp")):
        listing = Listing.objects.create(ref=ref, name=name, is_active=True, priority=5)
        ListingItem.objects.create(listing=listing, product=product, price_q=90, is_published=True, is_sellable=True)
    _seed_stock(SKU, Decimal("10"))
    return product


@pytest.fixture
def customer():
    from shopman.guestman.models import Customer
    from shopman.guestman.services import customer as customer_service

    return customer_service.create(
        ref=Customer.generate_ref(), first_name="Ana", phone=PHONE, source_system="test"
    )


@pytest.fixture
def conversation(surface, customer, settings):
    configure_ai("isolated-fixture", model="claude-sonnet-5")
    settings.SHOPMAN_CONCIERGE = CONCIERGE_SETTINGS
    conversation = Conversation.objects.create(
        phone=PHONE,
        customer_name="Ana",
        customer_ref=customer.ref,
        channel_ref=CHANNEL,
    )
    ConversationBinding.objects.create(
        conversation=conversation,
        provider=PROVIDER,
        account=ACCOUNT,
        transport_channel=CHANNEL,
        subject=SUBJECT,
        connection_key=CONNECTION_KEY,
        status=ConversationBinding.Status.ACTIVE,
        identity_assurance="verified_customer",
        activated_at=timezone.now(),
    )
    return conversation


@pytest.fixture
def ctx(conversation, settings):
    settings.SHOPMAN_CONCIERGE = CONCIERGE_SETTINGS
    configure_ai("isolated-fixture", model="claude-sonnet-5")
    context = ToolContext(conversation=conversation, channel_ref=CHANNEL)
    _create_inbound(conversation, "autoridade da fixture", "fixture-authority")
    _reclaim(context)
    return context


@pytest.fixture
def outbox(monkeypatch):
    sent: list[str] = []
    flags: list[bool] = []

    def send(binding, text):
        sent.append(text)
        return SendOutcome("accepted", "accepted", f"test:{binding.subject}:{len(sent)}")

    def handoff(binding, on):
        flags.append(on)
        return HandoffOutcome("accepted", "accepted", f"handoff:{binding.subject}:{on}")

    monkeypatch.setattr("shopman.storefront.concierge.transport.send_for", send)
    monkeypatch.setattr("shopman.storefront.concierge.transport.handoff_for", handoff)
    return SimpleNamespace(sent=sent, flags=flags)


def _binding(conversation: Conversation) -> ConversationBinding:
    return ConversationBinding.objects.get(conversation=conversation)


def _event(
    *,
    text: str,
    event_id: str,
    subject: str = SUBJECT,
    profile: dict | None = None,
    occurred_at=None,
    message_type="text",
) -> InboundEvent:
    now = timezone.now()
    occurred_at = occurred_at or now
    return InboundEvent(
        scope=TransportScope(
            provider=PROVIDER,
            account=ACCOUNT,
            channel=CHANNEL,
            subject=subject,
            connection_key=CONNECTION_KEY,
        ),
        text=text,
        message_type=message_type,
        received_at=now,
        event_id=event_id,
        event_identity_assurance="verified",
        occurred_at=occurred_at,
        occurred_at_assurance="verified",
        profile=profile or {},
        authentication_assurance="test",
        payload_hash=f"hash:{event_id}:{text}",
        window_evidence=WindowEvidence(
            policy="commercial-test-v1",
            source="authenticated-test-event",
            observed_at=now,
            valid_until=now + timedelta(hours=24),
            assurance="provider_window",
        ),
    )


def _receive(conversation: Conversation, text: str, event_id: str, *, message_type="text"):
    return service.receive_inbound(
        _event(
            text=text,
            event_id=event_id,
            subject=_binding(conversation).subject,
            message_type=message_type,
        )
    )


def _create_inbound(
    conversation: Conversation,
    text: str,
    event_id: str,
    *,
    occurred_at=None,
) -> ConversationMessage:
    event = _event(text=text, event_id=event_id, occurred_at=occurred_at)
    return ConversationMessage.objects.create(
        conversation=conversation,
        binding=_binding(conversation),
        role=ConversationMessage.Role.USER,
        kind=ConversationMessage.Kind.INBOUND,
        text=text,
        content=[{"type": "text", "text": text}],
        external_id=service._external_id(event_id),
        envelope={**event.as_envelope(), "input_assurance": "provider_event"},
    )


def _reclaim(ctx: ToolContext) -> None:
    ctx.conversation = _claim_conversation(ctx.conversation)


def _claim_conversation(conversation: Conversation) -> Conversation:
    Conversation.objects.filter(pk=conversation.pk).update(claim_until=None)
    claimed, _claimed_binding, inbound = service._claim(
        conversation.pk, _binding(conversation).pk
    )
    assert inbound
    return claimed


def _tomorrow() -> str:
    return (date.today() + timedelta(days=1)).isoformat()


def _pickup_ready(ctx) -> dict:
    """Sacola com 2 pães, retirada amanhã ao meio-dia: pronta para orçar."""
    assert tools.set_item(ctx, SKU, 2)["ok"]
    result = tools.set_fulfillment(ctx, "pickup", _tomorrow(), "slot-12", "")
    assert result["ok"], result
    return tools.review_order(ctx, "pix")


def _accept_review(ctx, review, *, confirm=True):
    ConversationMessage.objects.create(conversation=ctx.conversation, binding=_binding(ctx.conversation), role="assistant", kind="reply",
        text=tools.render_result("review_order", review), transport_state="accepted",
        envelope={"quote_token": review["quote_token"]})
    if confirm:
        _create_inbound(
            ctx.conversation,
            "confirmo",
            f"confirm-{ConversationMessage.objects.count()}",
        )
        _reclaim(ctx)


# ── Cliente com roteiro ──────────────────────────────────────────────


def _text(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text)


def _tool(name: str, arguments: dict, call_id: str = "toolu_1") -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=call_id, name=name, input=arguments)


def _response(*blocks, stop_reason: str) -> SimpleNamespace:
    return SimpleNamespace(
        content=list(blocks),
        stop_reason=stop_reason,
        stop_details=None,
        usage=SimpleNamespace(
            input_tokens=100, output_tokens=20, cache_read_input_tokens=50, cache_creation_input_tokens=0
        ),
    )


class ScriptedClient:
    """Devolve as respostas do roteiro em ordem e guarda cada request."""

    def __init__(self, *responses):
        self._responses = list(responses)
        self.requests: list[dict] = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        # Cópia rasa da lista: o laço continua anexando ao mesmo objeto depois.
        self.requests.append({**kwargs, "messages": list(kwargs.get("messages") or [])})
        if not self._responses:
            raise AssertionError("roteiro esgotado")
        return self._responses.pop(0)


# ── Ferramentas ──────────────────────────────────────────────────────


def test_search_storefront_reads_price_and_availability_from_the_listing(ctx):
    result = tools.search_storefront(ctx, "pao")
    assert result["ok"] and result["count"] == 1
    item = result["items"][0]
    assert item["sku"] == SKU
    assert item["price"] == "R$ 0,90"
    assert item["can_order"] is True
    assert item["available_qty"] == 10


def test_search_storefront_generic_menu_question_is_an_overview_by_collection(ctx):
    result = tools.search_storefront(ctx, "o que tem disponível?")
    assert result["overview"] is True and result["available_count"] == 1
    assert [c["ref"] for c in result["collections"]] == ["paes"]
    assert result["collections"][0]["available_count"] == 1
    assert result["collections"][0]["examples"][0]["sku"] == SKU


def test_search_storefront_finds_a_collection_and_does_not_dump_menu_on_no_match(ctx):
    by_label = tools.search_storefront(ctx, "quais pães vocês têm?")
    assert by_label["count"] == 1 and by_label["items"][0]["sku"] == SKU
    unknown = tools.search_storefront(ctx, "vocês vendem bicicletas?")
    assert unknown["code"] == "no_match" and unknown["items"] == []


def test_search_storefront_uses_the_public_storefront_projection(ctx):
    shop = Shop.load()
    shop.formatted_address = "Av. Madre Leônia Milito, 446 - Londrina - PR"
    shop.email = "oi@nelsonboulangerie.com.br"
    shop.save()
    FAQEntry.objects.create(
        question="Tem opção vegana?",
        answer="As opções variam; consulte o cardápio do dia.",
        search_terms="sem ingredientes animais, plant based",
        is_published=True,
    )

    delivery = tools.search_storefront(ctx, "vocês entregam?")
    location = tools.search_storefront(ctx, "onde vocês ficam?")
    faq = tools.search_storefront(ctx, "plant based")

    assert delivery["ok"] and "Fazemos entrega" in delivery["answers"][0]["answer"]
    assert location["answers"][0]["answer"].endswith("Londrina - PR.")
    assert location["links"][0]["url"].startswith("https://www.google.com/maps/")
    assert faq["answers"] == [
        {
            "ref": "curated-tem-opcao-vegana",
            "question": "Tem opção vegana?",
            "answer": "As opções variam; consulte o cardápio do dia.",
        }
    ]


def test_search_storefront_is_the_only_public_read_contract(ctx):
    names = set(tools.INPUT_SCHEMAS)
    assert "search_storefront" in names
    assert not names.intersection({"browse_menu", "store_info"})
    schema = tools.INPUT_SCHEMAS["search_storefront"]
    assert set(schema["properties"]) == {"query"}
    assert schema["required"] == []


def test_search_storefront_keeps_public_answers_when_catalog_is_unavailable(ctx, monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError("isolated catalog failure")

    monkeypatch.setattr("shopman.storefront.presentation.catalog.build_catalog", unavailable)
    result = tools.search_storefront(ctx, "vocês entregam?")

    assert result["ok"] is True
    assert result["code"] == "partial_results"
    assert "Fazemos entrega" in result["answers"][0]["answer"]
    assert result["items"] == []
    assert result["issues"] == [{"source": "catalog", "code": "unavailable"}]


def test_search_storefront_uses_the_channel_fulfillment_policy(ctx):
    channel = Channel.objects.get(ref=CHANNEL)
    channel.config = {
        **channel.config,
        "surface_policy": {"fulfillment_types": ["pickup"]},
    }
    channel.save()

    result = tools.search_storefront(ctx, "vocês entregam?")

    assert result["answers"][0]["ref"] == "delivery"
    assert "retirada na loja" in result["answers"][0]["answer"]
    assert "Fazemos entrega" not in result["answers"][0]["answer"]


def test_fulfillment_tools_obey_the_canonical_channel_policy(ctx):
    channel = Channel.objects.get(ref=CHANNEL)
    channel.config = {
        **channel.config,
        "surface_policy": {"fulfillment_types": ["pickup"]},
    }
    channel.save()

    slots = tools.list_fulfillment_slots(ctx, _tomorrow(), "delivery")
    selected = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "Rua das Flores, 10")

    assert slots["error"] == "fulfillment_unavailable"
    assert selected["error"] == "fulfillment_unavailable"


def test_delivery_slots_are_the_same_grid_the_site_offers(ctx):
    """P2-30a: a concierge e o site leem a MESMA grade de entrega (turno na encomenda)."""
    from shopman.shop.services.fulfillment_window import delivery_windows_for

    tomorrow = _tomorrow()
    slots = tools.list_fulfillment_slots(ctx, tomorrow, "delivery")

    assert slots["ok"], slots
    # As mesmas janelas e os mesmos rótulos; a concierge diz também se cada uma é
    # oferecida e por quê (preparo, prazo de aceite), como o site (#3266).
    listed = [{"ref": s["ref"], "label": s["label"]} for s in slots["delivery_slots"]]
    assert listed == delivery_windows_for(date.fromisoformat(tomorrow))
    assert [s["ref"] for s in slots["delivery_slots"]] == ["slot-09", "slot-12", "slot-15"]
    assert all({"available", "reason"} <= set(s) for s in slots["delivery_slots"])


def test_set_item_reserves_stock_and_tells_the_real_balance(ctx, conversation):
    ok = tools.set_item(ctx, SKU, 3)
    assert ok["ok"] and ok["lines"][0]["qty"] == 3
    conversation.refresh_from_db()
    session = Session.objects.get(session_key=conversation.session_key)
    assert session.channel_ref == CHANNEL
    assert session.data["origin_channel"] == "whatsapp"
    assert session.data["concierge"] == {"conversation_id": conversation.pk}
    assert session.handle_ref == PHONE

    short = tools.set_item(ctx, SKU, 20)
    assert short["ok"] is False
    assert short["error"] == "insufficient_supply"
    assert short["available_qty"] == 10

    removed = tools.set_item(ctx, SKU, 0)
    assert removed["ok"] and removed["empty"]


def test_set_item_rejects_unknown_sku(ctx):
    result = tools.set_item(ctx, "NAO-EXISTE", 1)
    assert result["error"] == "unknown_sku"


def test_review_order_names_what_is_missing_before_issuing_a_quote(ctx, conversation):
    assert tools.review_order(ctx)["missing"] == ["items"]
    tools.set_item(ctx, SKU, 1)
    review = tools.review_order(ctx)
    assert review["ready"] is False
    assert "fulfillment_type" in review["missing"]
    assert "quote_token" not in review
    conversation.refresh_from_db()
    assert conversation.quote == {}


def test_place_order_creates_the_order_and_sends_the_pix_apart(ctx, conversation, django_capture_on_commit_callbacks):
    review = _pickup_ready(ctx)
    _accept_review(ctx, review)
    assert review["ready"], review
    assert review["payment_methods"][0]["ref"] == "pix"
    token = review["quote_token"]

    # O Pix nasce no `on_commit` do lifecycle (timing at_commit); no worker isso
    # roda logo após o COMMIT do checkout, antes de a ferramenta reler o pedido.
    with django_capture_on_commit_callbacks(execute=True):
        placed = tools.place_order(ctx, token, "pix", "")
    assert placed["ok"], placed
    order = Order.objects.get(ref=placed["order_ref"])
    assert order.channel_ref == CHANNEL
    assert order.data["origin_channel"] == "whatsapp"
    assert order.data["fulfillment_type"] == "pickup"
    assert order.data["delivery_time_slot"] == "slot-12"
    assert order.data["customer"]["phone"] == PHONE
    assert order.handle_type == "phone" and order.handle_ref == PHONE
    assert order.snapshot["data"]["customer"]["phone"] == PHONE
    assert order.data["payment"]["method"] == "pix"
    # O Pix nasce no commit (timing at_commit) e vai numa mensagem separada.
    # TestCase contém um outer atomic: callback só executa após o retorno da tool.
    # Consulta pura recupera o pagamento já criado pelo callback, sem iniciar outro.
    recovered = tools.place_order(ctx, token, "pix", "")
    assert recovered["payment"]["pix_code_prepared_separately"] is True
    assert ctx.extra_replies == [order.data["payment"]["copy_paste"]]
    from shopman.shop.services import order_view_link

    # O link da Nice abre o pedido no navegador do WhatsApp sem pedir a entrada (DEV-2026-093).
    assert placed["tracking_url"].endswith(order_view_link.path_for(order))

    conversation.refresh_from_db()
    assert conversation.session_key == "" and conversation.quote["token"] == token


def test_the_add_on_suggestion_is_offered_once_per_conversation(ctx, conversation, monkeypatch):
    from types import SimpleNamespace as NS

    from shopman.shop.projections import cart as cart_projection

    original = cart_projection.build_cart

    def with_upsell(session_key, channel_ref="web"):
        cart = original(session_key, channel_ref)
        return type(cart)(**{**cart.__dict__, "upsell": NS(sku="CAFE", name="Café", price_display="R$ 8,00")})

    monkeypatch.setattr("shopman.shop.projections.cart.build_cart", with_upsell)
    tools.set_item(ctx, SKU, 1)
    tools.set_fulfillment(ctx, "pickup", _tomorrow(), "slot-12", "")

    # LIGADA por padrão desde a F1 do WP-SUGESTÃO: quem escolhe agora é o motor
    # de sugestão (co-ocorrência + pareamentos configuráveis), e não mais "o
    # item mais popular que não está na sacola" — a regra cega ao contexto que
    # ofereceu Água a quem levava pão.
    first = tools.review_order(ctx)
    assert first["suggestion"]["name"] == "Café"

    # E uma por conversa: o segundo recap não repete a oferta.
    conversation.refresh_from_db()
    assert conversation.flags == {"suggestion_offered": True}
    second = tools.review_order(ctx)
    assert "suggestion" not in second


def test_the_add_on_suggestion_can_still_be_turned_off_by_env(ctx, conversation, monkeypatch):
    from types import SimpleNamespace as NS

    from shopman.shop.projections import cart as cart_projection

    original = cart_projection.build_cart

    def with_upsell(session_key, channel_ref="web"):
        cart = original(session_key, channel_ref)
        return type(cart)(**{**cart.__dict__, "upsell": NS(sku="CAFE", name="Café", price_display="R$ 8,00")})

    monkeypatch.setattr("shopman.shop.projections.cart.build_cart", with_upsell)
    monkeypatch.setitem(settings.SHOPMAN_CONCIERGE, "suggest_add_ons", False)
    tools.set_item(ctx, SKU, 1)
    tools.set_fulfillment(ctx, "pickup", _tomorrow(), "slot-12", "")

    assert "suggestion" not in tools.review_order(ctx)


def test_place_order_refuses_a_stale_quote(ctx):
    review = _pickup_ready(ctx)
    _accept_review(ctx, review)
    token = review["quote_token"]
    tools.set_item(ctx, SKU, 3)  # a sacola mudou depois do orçamento
    refused = tools.place_order(ctx, token, "pix", "")
    assert refused["ok"] is False and refused["error"] == "revision_conflict"
    assert not Order.objects.exists()


def test_place_order_refuses_a_payment_method_the_channel_does_not_offer(ctx):
    review = _pickup_ready(ctx)
    _accept_review(ctx, review)
    refused = tools.place_order(ctx, review["quote_token"], "cash", "")
    assert refused["error"] == "invalid_payment_method"


def test_cash_in_the_channel_config_never_reaches_the_conversation(ctx):
    """D-003: dinheiro não entra no fluxo remoto, nem com o canal mal configurado (OC-14).

    Uma régua só (``policies.order_payment.conversation_payment_methods``): o orçamento
    da Concierge e a porta de leitura da conversa oferecem as mesmas formas, e com
    "pix + dinheiro" no canal as duas assumem o Pix, a única que a conversa oferece.
    """
    from shopman.shop.conversational.commerce_read import _fulfillment_conditions

    channel = Channel.objects.get(ref=CHANNEL)
    channel.config["payment"]["method"] = ["pix", "cash"]
    channel.save()
    tools.set_item(ctx, SKU, 1)

    review = tools.review_order(ctx)
    assert [method["ref"] for method in review["payment_methods"]] == ["pix"]
    assert review["payment_method"] == "pix"
    assert tools.review_order(ctx, "cash")["error"] == "invalid_payment_method"
    assert {"code": "payment_method", "value": "pix"} in _fulfillment_conditions({}, CHANNEL)


def test_the_summary_echoes_the_said_hour_only_while_the_day_and_the_window_are_the_same():
    """O resumo ecoa a hora que o cliente disse ("às 16h") com a janela gravada; janela ou dia trocados depois
    (pelo site, pelo PDV) deixam a hora para trás e o resumo volta à janela."""
    from shopman.shop.conversational.commerce_read import _fulfillment_conditions

    said = {"time": "16:00", "date": "2026-11-25", "slot": "slot-15"}
    data = {"delivery_date": "2026-11-25", "delivery_time_slot": "slot-15", "delivery_time_said": said}
    assert {"code": "fulfillment_time", "value": "16:00"} in _fulfillment_conditions(data)
    for changed in ({"delivery_time_slot": "slot-12"}, {"delivery_date": "2026-11-26"}):
        codes = [c["code"] for c in _fulfillment_conditions({**data, **changed})]
        assert "fulfillment_window" in codes and "fulfillment_time" not in codes


def test_set_fulfillment_validates_the_slot_like_the_site(ctx):
    tools.set_item(ctx, SKU, 1)
    bad = tools.set_fulfillment(ctx, "pickup", _tomorrow(), "slot-99", "")
    assert bad["ok"] is False and "delivery_time_slot" in bad["errors"]
    open_slots = tools.set_fulfillment(ctx, "pickup", _tomorrow(), "", "")
    assert open_slots["ok"] and open_slots["pickup_slots"]


def _geocoded(**parts):
    """O resultado do Google para um endereço: as partes que ele separou + a coordenada."""
    from shopman.shop.services.geocoding import ReverseGeocodeResult

    values = {
        "formatted_address": "", "route": "", "street_number": "", "neighborhood": "", "city": "",
        "state": "", "state_code": "", "postal_code": "", "country": "Brasil", "country_code": "BR",
        "latitude": -23.31, "longitude": -51.16, "place_id": "",
    }
    values.update(parts)
    return ReverseGeocodeResult(**values)


FULL_TEXT = {
    "route": "Rua das Flores", "street_number": "10", "neighborhood": "Centro", "city": "Londrina",
    "state": "Paraná", "state_code": "PR", "postal_code": "86010-000",
}


def _geocode_text(monkeypatch, **parts):
    monkeypatch.setattr(
        "shopman.shop.services.geocoding.forward_geocode_structured",
        lambda address: _geocoded(**parts) if parts else None,
    )
    monkeypatch.setattr(
        "shopman.shop.services.geocoding.forward_geocode", lambda address: (-23.31, -51.16) if parts else None
    )


def test_set_fulfillment_refuses_delivery_without_coordinates(ctx, monkeypatch):
    """Sem coordenada não há taxa honesta: falha fechado e pede o que resolve (nunca o site)."""
    tools.set_item(ctx, SKU, 1)
    _geocode_text(monkeypatch)
    refused = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "Rua das Flores, 10")
    assert refused["ok"] is False and refused["error"] == "address_not_located"
    assert "localização" in refused["message"] and "send_web_link" not in refused["message"]
    assert tools.view_cart(ctx)["fulfillment"]["type"] == ""


def test_set_fulfillment_delivery_stores_the_located_address(ctx, monkeypatch):
    tools.set_item(ctx, SKU, 1)
    _geocode_text(monkeypatch, **FULL_TEXT)
    result = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "Rua das Flores, 10, Centro")
    assert result["ok"], result
    assert result["fulfillment"]["type"] == "delivery"
    assert result["fulfillment"]["address"] == "Rua das Flores, 10 - Centro, Londrina - PR, CEP 86010-000"
    session = Session.objects.get(session_key=ctx.conversation.session_key)
    structured = session.data["delivery_address_structured"]
    assert structured["latitude"] == -23.31
    assert (structured["route"], structured["street_number"], structured["postal_code"]) == (
        "Rua das Flores", "10", "86010-000",
    )
    # Tudo o que a nota pede está aí; falta só perguntar o complemento.
    assert result["address_missing"] == []
    assert "complemento" in tools.render_result("set_fulfillment", result)


def _delivery_note_expected(monkeypatch, settings):
    from unittest.mock import Mock

    from shopman.shop.services import fiscal

    monkeypatch.setattr(fiscal.fiscal_pool, "get_backend", lambda: Mock())
    settings.SHOPMAN_FISCAL_EMISSION_RESOLVER = (
        "shopman.shop.fiscal_resolvers.on_request_or_tax_id,shopman.shop.fiscal_resolvers.eletronic_payment"
    )
    _geocode_text(monkeypatch, route="Rua das Flores", street_number="10", neighborhood="Centro")


def test_review_order_does_not_ask_for_the_tax_id_on_a_delivery_with_a_note(ctx, monkeypatch, settings):
    """Decisão do dono (13/10/2026): entrega sem CPF entra; a nota sai presencial.

    A revisão continua pedindo o endereço completo, nunca o documento.
    """
    _delivery_note_expected(monkeypatch, settings)
    tools.set_item(ctx, SKU, 1)
    assert tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "Rua das Flores, 10, Centro")["ok"]
    review = tools.review_order(ctx, "pix")
    assert "fiscal_tax_id" not in review["missing"]
    assert "delivery_address_details" in review["missing"]
    assert "CPF" not in tools.render_result("review_order", review)


def test_set_fulfillment_records_the_tax_id_and_refuses_a_wrong_one(ctx, monkeypatch, settings):
    _delivery_note_expected(monkeypatch, settings)
    tools.set_item(ctx, SKU, 1)
    wrong = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "Rua das Flores, 10, Centro", "11111111111")
    assert wrong["ok"] is False and "fiscal_tax_id" in wrong["errors"]
    ok = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "Rua das Flores, 10, Centro", "529.982.247-25")
    assert ok["ok"], ok
    session = Session.objects.get(session_key=ctx.conversation.session_key)
    assert session.data["fiscal"] == {"tax_id": "52998224725"}
    review = tools.review_order(ctx, "pix")
    # O CPF chegou; o endereço dito na conversa não tem as partes que a nota exige.
    assert "fiscal_tax_id" not in review["missing"]
    assert "delivery_address_details" in review["missing"]
    rendered = tools.render_result("review_order", review)
    assert "a cidade, o estado e o CEP" in rendered and "site" not in rendered


# ── Endereço completo na conversa (decisão do dono, 25/09/2026) ─────────


def _share_location(ctx, latitude=-23.3045, longitude=-51.1696):
    """O cliente manda o pin: a entrada chega pelo transporte com a coordenada no envelope."""
    from dataclasses import replace

    from shopman.storefront.concierge.contracts import LOCATION_TEXT

    event_id = f"pin-{ConversationMessage.objects.count()}"
    event = replace(
        _event(text=LOCATION_TEXT, event_id=event_id, message_type="location"),
        location={"latitude": latitude, "longitude": longitude},
    )
    message = ConversationMessage.objects.create(
        conversation=ctx.conversation,
        binding=_binding(ctx.conversation),
        role=ConversationMessage.Role.USER,
        kind=ConversationMessage.Kind.INBOUND,
        text=LOCATION_TEXT,
        content=[{"type": "text", "text": LOCATION_TEXT}],
        external_id=service._external_id(event_id),
        envelope={**event.as_envelope(), "input_assurance": "provider_event"},
    )
    # O turno que lê o pin é o que o reivindicou: a ferramenta enxerga até ele.
    _reclaim(ctx)
    return message


def _reverse(monkeypatch, **parts):
    calls = []

    def reverse(lat, lng):
        calls.append((lat, lng))
        return _geocoded(latitude=lat + 0.0001, longitude=lng, **parts)

    monkeypatch.setattr("shopman.shop.services.geocoding.reverse_geocode", reverse)
    return calls


PIN_PARTS = {
    "route": "Avenida Higienópolis", "street_number": "1100", "neighborhood": "Centro", "city": "Londrina",
    "state": "Paraná", "state_code": "PR", "postal_code": "86020-080",
}


def test_pin_with_complete_reverse_asks_the_number_and_keeps_the_pin(ctx, monkeypatch, settings):
    """O reverso dá rua, bairro, cidade, UF e CEP; o NÚMERO dele é chute do Google e não entra."""
    _delivery_note_expected(monkeypatch, settings)
    calls = _reverse(monkeypatch, **PIN_PARTS)
    tools.set_item(ctx, SKU, 1)
    _share_location(ctx)
    result = tools.set_fulfillment(
        ctx, "delivery", _tomorrow(), "", "", "529.982.247-25", use_shared_location=True,
    )
    assert result["ok"], result
    assert calls == [(-23.3045, -51.1696)]
    structured = Session.objects.get(session_key=ctx.conversation.session_key).data["delivery_address_structured"]
    assert "street_number" not in structured
    assert (structured["latitude"], structured["longitude"]) == (-23.3045, -51.1696)
    assert structured["coordinates_source"] == "pin"
    assert result["address_missing"] == ["o número (ou S/N)"]
    rendered = tools.render_result("set_fulfillment", result)
    assert "Pela sua localização: Avenida Higienópolis - Centro, Londrina - PR, CEP 86020-080." in rendered
    assert "me diga o número (ou S/N)" in rendered
    review = tools.review_order(ctx, "pix")
    assert "delivery_address_details" in review["missing"] and "quote_token" not in review

    # A resposta seguinte traz só as partes novas; o pin continua sendo o endereço.
    numbered = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "", "", street_number="1100")
    assert numbered["ok"] and numbered["address_missing"] == []
    assert "complemento" in numbered["address_question"]
    done = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "", "", complement="apto 12")
    assert done["ok"] and done["address_question"] == ""
    structured = Session.objects.get(session_key=ctx.conversation.session_key).data["delivery_address_structured"]
    assert structured["formatted_address"] == (
        "Avenida Higienópolis, 1100 - apto 12 - Centro, Londrina - PR, CEP 86020-080"
    )
    assert (structured["latitude"], structured["longitude"]) == (-23.3045, -51.1696)
    assert len(calls) == 1


def test_pin_without_reverse_still_locates_and_asks_every_part(ctx, monkeypatch):
    from shopman.shop.services.geocoding import GeocodingError

    def down(lat, lng):
        raise GeocodingError("quota")

    monkeypatch.setattr("shopman.shop.services.geocoding.reverse_geocode", down)
    tools.set_item(ctx, SKU, 1)
    _share_location(ctx)
    result = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "", "", use_shared_location=True)
    assert result["ok"], result
    assert "a rua" in result["address_question"] and "o CEP" in result["address_question"]


def test_use_shared_location_without_a_pin_asks_for_it(ctx):
    tools.set_item(ctx, SKU, 1)
    refused = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "", "", use_shared_location=True)
    assert refused["ok"] is False and refused["error"] == "no_shared_location"
    assert "Localização" in tools.render_result("set_fulfillment", refused)


def test_incomplete_text_asks_what_is_missing_and_the_answers_complete_it(ctx, monkeypatch):
    """Texto sem número e sem CEP: pergunta os dois; as respostas entram por cima."""
    _geocode_text(monkeypatch, route="Rua das Flores", neighborhood="Centro", city="Londrina", state_code="PR")
    tools.set_item(ctx, SKU, 1)
    first = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "rua das flores centro")
    assert first["ok"], first
    assert first["address_missing"] == ["o número (ou S/N)", "o CEP"]
    assert "Para a entrega, me diga o número (ou S/N) e o CEP." in tools.render_result("set_fulfillment", first)
    assert "delivery_address_details" in tools.review_order(ctx, "pix")["missing"]

    answered = tools.set_fulfillment(
        ctx, "delivery", _tomorrow(), "", "", "",
        street_number="s/n", postal_code="86010000", complement="sem complemento",
    )
    assert answered["ok"] and answered["address_question"] == ""
    structured = Session.objects.get(session_key=ctx.conversation.session_key).data["delivery_address_structured"]
    assert (structured["street_number"], structured["postal_code"], structured["complement"]) == (
        "S/N", "86010-000", "",
    )
    assert tools.review_order(ctx, "pix")["ready"]


def test_complete_address_passes_the_delivery_door_of_1118(
    ctx, monkeypatch, settings, django_capture_on_commit_callbacks,
):
    """Endereço fechado na conversa + CPF: a mesma régua da porta (commit) deixa passar."""
    from shopman.shop.services import delivery_fiscal_identity as identity

    _delivery_note_expected(monkeypatch, settings)
    _reverse(monkeypatch, **PIN_PARTS)
    tools.set_item(ctx, SKU, 1)
    _share_location(ctx)
    assert tools.set_fulfillment(
        ctx, "delivery", _tomorrow(), "", "", "529.982.247-25", use_shared_location=True,
    )["ok"]
    assert tools.set_fulfillment(
        ctx, "delivery", _tomorrow(), "", "", "", street_number="1100", complement="sem complemento",
    )["ok"]
    session = Session.objects.get(session_key=ctx.conversation.session_key)
    assert identity.recipient_gaps(tax_id="52998224725", address=session.data["delivery_address_structured"]) == []
    review = tools.review_order(ctx, "pix")
    assert review["ready"], review
    _accept_review(ctx, review)
    with django_capture_on_commit_callbacks(execute=True):
        placed = tools.place_order(ctx, review["quote_token"], "pix", "")
    assert placed["ok"], placed
    order = Order.objects.get(ref=placed["order_ref"])
    assert order.data["delivery_address_structured"]["street_number"] == "1100"
    assert order.data["delivery_address"] == "Avenida Higienópolis, 1100 - Centro, Londrina - PR, CEP 86020-080"


# ── Endereço do cadastro oferecido antes de perguntar (decisão do dono, 25/09/2026) ──


def _saved_address(customer, **overrides):
    from shopman.guestman.models import CustomerAddress

    values = {
        "label": "home", "route": "Rua Pará", "street_number": "120", "neighborhood": "Centro",
        "city": "Londrina", "state": "Paraná", "state_code": "PR", "postal_code": "86010-100",
        "formatted_address": "Rua Pará, 120 - Centro, Londrina - PR, 86010-100",
        "latitude": Decimal("-23.3101"), "longitude": Decimal("-51.1622"), "is_default": True,
    }
    values.update(overrides)
    return CustomerAddress.objects.create(customer=customer, **values)


def test_delivery_offers_the_saved_address_before_asking_anything(ctx, customer, monkeypatch):
    _geocode_text(monkeypatch)  # nenhuma geocodificação: o cadastro já tem a coordenada
    _saved_address(customer)
    tools.set_item(ctx, SKU, 1)
    offer = tools.set_fulfillment(ctx, "delivery", _tomorrow())
    assert offer["ok"] and offer["code"] == "saved_address_offer"
    assert tools.render_result("set_fulfillment", offer) == (
        "Entregamos no endereço do seu cadastro, Rua Pará, 120 - Centro?"
    )
    # A oferta não grava nada: a resposta do cliente decide.
    assert tools.view_cart(ctx)["fulfillment"]["type"] == ""


def test_accepted_saved_address_passes_the_delivery_door(
    ctx, customer, monkeypatch, settings, django_capture_on_commit_callbacks,
):
    from shopman.shop.services import delivery_fiscal_identity as identity

    _delivery_note_expected(monkeypatch, settings)
    _geocode_text(monkeypatch)
    saved = _saved_address(customer)
    tools.set_item(ctx, SKU, 1)
    assert tools.set_fulfillment(ctx, "delivery", _tomorrow())["code"] == "saved_address_offer"
    accepted = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "", "529.982.247-25", use_saved_address=True)
    assert accepted["ok"], accepted
    assert accepted["address_missing"] == [] and accepted["address_question"] == ""
    session = Session.objects.get(session_key=ctx.conversation.session_key)
    structured = session.data["delivery_address_structured"]
    assert (structured["latitude"], structured["longitude"]) == (-23.3101, -51.1622)
    assert structured["coordinates_source"] == "saved"
    assert session.data["saved_address_id"] == saved.pk
    assert identity.recipient_gaps(tax_id="52998224725", address=structured) == []
    review = tools.review_order(ctx, "pix")
    assert review["ready"], review
    _accept_review(ctx, review)
    with django_capture_on_commit_callbacks(execute=True):
        placed = tools.place_order(ctx, review["quote_token"], "pix", "")
    assert placed["ok"], placed
    order = Order.objects.get(ref=placed["order_ref"])
    assert order.data["delivery_address"] == saved.formatted_address
    # Usou o cadastrado: nenhum endereço duplicado nasce no cadastro.
    assert customer.addresses.count() == 1


def test_saved_address_without_postal_code_is_asked_by_the_same_rule(ctx, customer, monkeypatch):
    _geocode_text(monkeypatch)
    _saved_address(customer, postal_code="")
    tools.set_item(ctx, SKU, 1)
    accepted = tools.set_fulfillment(ctx, "delivery", _tomorrow(), use_saved_address=True)
    assert accepted["ok"] and accepted["address_missing"] == ["o CEP"]
    assert "Para a entrega, me diga o CEP." in tools.render_result("set_fulfillment", accepted)
    session = Session.objects.get(session_key=ctx.conversation.session_key)
    assert "delivery_address_details" in tools.review_order(ctx, "pix")["missing"]
    completed = tools.set_fulfillment(ctx, "delivery", _tomorrow(), postal_code="86010100")
    assert completed["ok"] and completed["address_missing"] == []
    session = Session.objects.get(session_key=ctx.conversation.session_key)
    # Completado na conversa, o pedido leva o endereço novo (o checkout o cadastra).
    assert session.data.get("saved_address_id") is None
    assert session.data["delivery_address_structured"]["postal_code"] == "86010-100"


def test_refused_saved_address_falls_back_to_pin_or_text(ctx, customer, monkeypatch):
    _geocode_text(monkeypatch, route="Rua das Flores", neighborhood="Centro", city="Londrina", state_code="PR")
    _saved_address(customer)
    tools.set_item(ctx, SKU, 1)
    assert tools.set_fulfillment(ctx, "delivery", _tomorrow())["code"] == "saved_address_offer"
    # "Não, é em outro lugar": o texto segue o fluxo da conversa e pergunta o que falta.
    other = tools.set_fulfillment(ctx, "delivery", _tomorrow(), "", "rua das flores centro")
    assert other["ok"], other
    assert "Para a entrega, me diga o número (ou S/N) e o CEP." in tools.render_result("set_fulfillment", other)
    session = Session.objects.get(session_key=ctx.conversation.session_key)
    assert session.data["delivery_address_structured"]["route"] == "Rua das Flores"
    assert session.data.get("saved_address_id") is None


def test_without_saved_address_the_conversation_asks_for_pin_or_text(ctx):
    tools.set_item(ctx, SKU, 1)
    asked = tools.set_fulfillment(ctx, "delivery", _tomorrow())
    assert asked["ok"] is False and "delivery_address" in asked["errors"]
    assert "localização pelo WhatsApp" in tools.render_result("set_fulfillment", asked)
    refused = tools.set_fulfillment(ctx, "delivery", _tomorrow(), use_saved_address=True)
    assert refused["ok"] is False and refused["error"] == "no_saved_address"


def test_two_saved_addresses_offer_the_default_and_let_the_customer_pick(ctx, customer, monkeypatch):
    _geocode_text(monkeypatch)
    _saved_address(customer, label="work", route="Avenida Paraná", street_number="500", is_default=False,
                   formatted_address="Avenida Paraná, 500 - Centro, Londrina - PR")
    _saved_address(customer)
    tools.set_item(ctx, SKU, 1)
    offer = tools.set_fulfillment(ctx, "delivery", _tomorrow())
    assert offer["saved_address_labels"] == ["Casa", "Trabalho"]
    assert tools.render_result("set_fulfillment", offer) == (
        "Entregamos no endereço do seu cadastro, Rua Pará, 120 - Centro? "
        "Se preferir outro endereço cadastrado, é só dizer qual."
    )
    listed = tools.set_fulfillment(ctx, "delivery", _tomorrow(), list_saved_addresses=True)
    assert tools.render_result("set_fulfillment", listed) == (
        "Seus endereços cadastrados: Casa: Rua Pará, 120 - Centro; Trabalho: Avenida Paraná, 500 - Centro. "
        "Em qual entregamos?"
    )
    picked = tools.set_fulfillment(ctx, "delivery", _tomorrow(), saved_address_label="trabalho")
    assert picked["ok"], picked
    assert picked["fulfillment"]["address"].startswith("Avenida Paraná, 500 - Centro")


def test_saved_addresses_without_label_are_called_by_the_street(ctx, customer, monkeypatch):
    """Endereço sem etiqueta (o que o pedido de entrega grava, #2775): quem fala é a rua.

    "entrega" não é nome de nenhum deles: não casa com todos, nem com o primeiro.
    A Concierge lista e pergunta qual, em vez de escolher no escuro.
    """
    _geocode_text(monkeypatch)
    _saved_address(customer, label="other", label_custom="", route="Avenida Paraná", street_number="500",
                   is_default=False, formatted_address="Avenida Paraná, 500 - Centro, Londrina - PR")
    _saved_address(customer, label="other", label_custom="")
    tools.set_item(ctx, SKU, 1)
    offer = tools.set_fulfillment(ctx, "delivery", _tomorrow())
    assert offer["saved_address_labels"] == ["Rua Pará, 120 - Centro", "Avenida Paraná, 500 - Centro"]
    listed = tools.set_fulfillment(ctx, "delivery", _tomorrow(), list_saved_addresses=True)
    assert tools.render_result("set_fulfillment", listed) == (
        "Seus endereços cadastrados: Rua Pará, 120 - Centro; Avenida Paraná, 500 - Centro. Em qual entregamos?"
    )
    said_delivery = tools.set_fulfillment(ctx, "delivery", _tomorrow(), saved_address_label="entrega")
    assert said_delivery["code"] == "saved_addresses"
    assert tools.render_result("set_fulfillment", said_delivery).startswith("Não achei esse endereço no seu cadastro.")
    assert tools.view_cart(ctx)["fulfillment"]["type"] == ""
    picked = tools.set_fulfillment(ctx, "delivery", _tomorrow(), saved_address_label="Avenida Paraná, 500 - Centro")
    assert picked["ok"], picked
    assert picked["fulfillment"]["address"].startswith("Avenida Paraná, 500 - Centro")


def test_two_saved_addresses_with_the_same_label_ask_which(ctx, customer, monkeypatch):
    _geocode_text(monkeypatch)
    _saved_address(customer, route="Avenida Paraná", street_number="500", is_default=False,
                   formatted_address="Avenida Paraná, 500 - Centro, Londrina - PR")
    _saved_address(customer)
    tools.set_item(ctx, SKU, 1)
    asked = tools.set_fulfillment(ctx, "delivery", _tomorrow(), saved_address_label="casa")
    assert asked["code"] == "saved_addresses"
    assert tools.render_result("set_fulfillment", asked) == (
        "Encontrei mais de um endereço assim no seu cadastro. Seus endereços cadastrados: "
        "Casa: Rua Pará, 120 - Centro; Casa: Avenida Paraná, 500 - Centro. Em qual entregamos?"
    )
    assert tools.view_cart(ctx)["fulfillment"]["type"] == ""


def test_saved_addresses_of_another_customer_never_show_up(ctx, monkeypatch):
    from shopman.guestman.models import Customer
    from shopman.guestman.services import customer as customer_service

    stranger = customer_service.create(
        ref=Customer.generate_ref(), first_name="Bia", phone="+5543999990000", source_system="test",
    )
    _saved_address(stranger)
    tools.set_item(ctx, SKU, 1)
    asked = tools.set_fulfillment(ctx, "delivery", _tomorrow())
    assert asked["ok"] is False and "Rua Pará" not in tools.render_result("set_fulfillment", asked)


def test_order_status_reads_the_customer_orders_through_the_projection(ctx, django_capture_on_commit_callbacks):
    review = _pickup_ready(ctx)
    _accept_review(ctx, review)
    with django_capture_on_commit_callbacks(execute=True):
        placed = tools.place_order(ctx, review["quote_token"], "pix", "")
    status = tools.order_status(ctx, "")
    assert status["orders"][0]["order_ref"] == placed["order_ref"]
    assert status["orders"][0]["needs_payment"] is True
    assert tools.order_status(ctx, "XYZ-000")["orders"] == []


@override_settings(SHOPMAN_COURIER_ADAPTER="shopman.shop.adapters.courier_mock")
def test_order_status_says_the_same_fact_as_the_order_page(ctx, django_capture_on_commit_callbacks):
    """L2 da revisão das Entregas: a Concierge diz o que a página do pedido diz."""
    from shopman.storefront.presentation.order_tracking import build_order_tracking

    review = _pickup_ready(ctx)
    _accept_review(ctx, review)
    with django_capture_on_commit_callbacks(execute=True):
        placed = tools.place_order(ctx, review["quote_token"], "pix", "")
    order = Order.objects.get(ref=placed["order_ref"])
    # O mundo do momento, direto no banco: o caminho até o pronto não é o assunto.
    Order.objects.filter(pk=order.pk).update(status="ready", data={
        **(order.data or {}),
        "payment": {"method": "cash"},
        "fulfillment_type": "delivery",
        "courier": {"ride_ref": "777", "status": "A", "driver": {"name": "Diego Souza"},
                    "called_at": timezone.now().isoformat()},
    })
    order.refresh_from_db()

    row = tools.order_status(ctx, order.ref)["orders"][0]
    page = build_order_tracking(order).promise

    assert (row["title"], row["message"]) == (page.title, page.message)
    assert row["title"] == "Diego vem buscar seu pedido"
    assert "Diego vem buscar seu pedido." in tools.render_result("order_status", {"ok": True, "orders": [row]})


@override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "transfer_enabled": True})
def test_send_web_link_carries_the_cart_to_the_store_channel(ctx, conversation, monkeypatch):
    configure_ai("fixture")
    tools.set_item(ctx, SKU, 2)
    chat_key = Conversation.objects.get(pk=conversation.pk).session_key

    captured: dict = {}

    def fake_create_token(info, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(success=True, url="https://loja.exemplo/a?t=abc", expires_at="2026-09-03T10:00:00")

    monkeypatch.setattr("shopman.doorman.services.access_link.AccessLinkService.create_token", fake_create_token)

    result = tools.send_web_link(ctx, "checkout")
    assert result["ok"] and result["logged_in"] and result["cart_carried"]
    assert captured["metadata"]["next"] == "/finalizar"
    # O link leva a OFERTA; a sacola segue aberta aqui até o aceite (OC-15).
    from shopman.shop.services import session_transfer
    carried = captured["metadata"][session_transfer.TRANSFER_METADATA_KEY]
    assert (carried["source_channel"], carried["source_key"], carried["dest_channel"]) == (CHANNEL, chat_key, "web")
    assert Session.objects.get(session_key=chat_key).state == "open"
    assert not Session.objects.filter(channel_ref="web").exists()

    receipt = session_transfer.accept(
        session_transfer.TransferOffer.from_metadata(carried),
        dest_context=session_transfer.TransferDestination(customer_ref=conversation.customer_ref),
        actor="storefront",
    )
    web_session = Session.objects.get(session_key=receipt.dest_session_key)
    assert web_session.channel_ref == "web"
    assert web_session.items[0]["sku"] == SKU and int(Decimal(str(web_session.items[0]["qty"]))) == 2
    assert Session.objects.get(session_key=chat_key).state == "abandoned"
    assert Session.objects.get(session_key=chat_key).data["transferred_to"]["session_key"] == web_session.session_key


def test_notify_when_available_subscribes_the_same_alert_as_the_site(ctx, conversation):
    """UMA assinatura, no eixo que o produto pede — igual ao sino do site.

    Assinava os dois "por garantia", e o preço era mensagem dobrada quando o
    produto tinha os dois gatilhos vivos no mesmo instante.
    """
    from shopman.storefront.models import StockAlertSubscription

    offer = tools.notify_when_available(ctx, SKU)
    ConversationMessage.objects.create(
        conversation=conversation,
        binding=_binding(conversation),
        role="assistant",
        kind="reply",
        transport_state="accepted",
        envelope={"disclosure": offer["disclosure"]},
    )
    _create_inbound(conversation, "aceito", "consent")
    _reclaim(ctx)
    result = tools.notify_when_available(ctx, SKU)
    assert result["ok"], result
    subs = StockAlertSubscription.objects.filter(sku=SKU, customer_ref=conversation.customer_ref)
    assert list(subs.values_list("alert_type", flat=True)) == ["stock_back"]
    # Idempotente: pedir de novo não duplica.
    tools.notify_when_available(ctx, SKU)
    assert subs.count() == 1
    assert tools.notify_when_available(ctx, "NAO-EXISTE")["error"] == "unknown_sku"


def test_send_web_link_for_a_placed_order_points_at_the_tracking_page(
    ctx, conversation, django_capture_on_commit_callbacks
):
    """Pagar pedido feito é no acompanhamento; o checkout ficaria vazio (o "link quebrado")."""
    review = _pickup_ready(ctx)
    _accept_review(ctx, review)
    with django_capture_on_commit_callbacks(execute=True):
        placed = tools.place_order(ctx, review["quote_token"], "pix", "")

    assert tools.send_web_link(ctx, "order")["error"] == "target_required"
    by_order = tools.send_web_link(ctx, "order", placed["order_ref"])
    assert by_order["order_ref"] == placed["order_ref"]
    assert by_order["url"]
    # Link tem alvo autorizado explícito; checkout não escolhe pedido implicitamente.
    assert tools.send_web_link(ctx, "checkout")["error"] == "transfer_disabled"


def test_execute_never_raises(ctx):
    assert tools.execute("nao_existe", {}, ctx)["error"] == "unknown_tool"
    assert tools.execute("set_item", {"sku": SKU}, ctx)["error"] == "invalid_input"


# ── Laço do agente ───────────────────────────────────────────────────


# ── Cortesia: "bom dia" recebe bom dia (observação do dono, 03/10/2026) ──


def _listed(sku: str, name: str, *, description: str = "", stock: str = "5") -> Product:
    product = Product.objects.create(
        sku=sku, name=name, short_description=description, base_price_q=1200,
        is_published=True, is_sellable=True,
    )
    CollectionItem.objects.create(collection=Collection.objects.get(ref="paes"), product=product, sort_order=5)
    ListingItem.objects.create(
        listing=Listing.objects.get(ref=CHANNEL), product=product, price_q=1200,
        is_published=True, is_sellable=True,
    )
    if Decimal(stock):
        _seed_stock(sku, Decimal(stock))
    return product


@pytest.fixture
def alpha_menu(surface):
    """O que a busca do alpha devolveu para "Bom dia, tudo bem?" (mensagem 675).

    O pão com "bom para cachorro quente" na descrição, o croissant, o levain e as
    duas perguntas frequentes reais: levain (que cita croissant e "todos os dias")
    e glúten.
    """
    _listed("HOL4", "Pão para Hot Dog", description="Pão amanteigado, bom para cachorro quente", stock="0")
    _listed("CROISSANT", "Croissant", description="Folhado amanteigado", stock="50")
    _listed("LEVAIN", "Levain", description="Pão de fermentação natural")
    FAQEntry.objects.create(
        question="O que é fermentação natural (levain)?",
        answer=(
            "Levain é o fermento natural. O alimentamos todos os dias. Os pães macios e as massas "
            "amanteigadas, como croissant e brioche, levam fermento biológico."
        ),
        search_terms="levain, fermentação natural, fermento natural, massa madre, pão rústico",
        is_published=True,
    )
    FAQEntry.objects.create(
        question="Vocês têm opções sem glúten? E quanto a alérgenos?",
        answer="Não temos. Todos os nossos produtos contêm ou podem conter glúten.",
        search_terms="glúten, sem glúten, celíaco, alergia, alérgenos, trigo",
        is_published=True,
    )


HOUSE_NOTICE = (
    "Somos uma padaria: trabalhamos com farinha de trigo todos os dias. Todos os nossos produtos "
    "contêm ou podem conter glúten, e não temos como assegurar a ausência dele em nenhum item. "
    "Produzido em cozinha compartilhada, pode conter ainda traços de leite, ovos, castanha-do-brasil, "
    "castanha de caju, gergelim e pimenta-do-reino."
)


@pytest.fixture
def house_notice(alpha_menu):
    """O aviso de produção compartilhada, como o seed o grava (decisão do dono, 08/09).

    O croissant e o panetone têm alérgenos declarados; o levain não tem lista.
    """
    from shopman.shop.services import attributes

    Shop.objects.update(food_safety_notice=HOUSE_NOTICE)
    croissant = Product.objects.get(sku="CROISSANT")
    attributes.set(croissant, "alergenos", ["glúten", "leite", "ovos"], save=False)
    croissant.save(update_fields=["metadata"])
    panetone = _listed("PANETONE", "Panetone", description="Panetone de frutas", stock="3")
    attributes.set(panetone, "alergenos", ["glúten", "leite", "ovos"], save=False)
    panetone.save(update_fields=["metadata"])
    return HOUSE_NOTICE


@pytest.mark.parametrize("text", ["tem ovos de páscoa?", "quero um café com leite", "tem pão de trigo integral?"])
def test_a_product_named_after_an_allergen_is_not_an_allergy_question(text):
    from shopman.storefront.concierge import allergens

    assert allergens.read(text) is None


def test_the_public_faq_finds_the_gluten_answer_and_it_agrees_with_the_notice(ctx, alpha_menu):
    """A FAQ inicial de glúten (``apply_search_presence``) nunca contradiz o aviso e a busca a encontra."""
    from config.management.commands.apply_search_presence import PUBLIC_FAQ
    from shopman.storefront.presentation.public_information import search_public_faq

    entry = next(item for item in PUBLIC_FAQ if item["ref"] == "voces-tem-opcoes-sem-gluten")
    assert entry["answer"].startswith("Não temos.")
    assert "contêm ou podem conter glúten" in entry["answer"]
    FAQEntry.objects.filter(question=entry["question"]).update(search_terms=entry["search_terms"])
    shop = Shop.load()
    for query in ("sem glúten", "celíaco", "celíaca", "trigo"):
        found = search_public_faq(query, channel_ref=CHANNEL, shop=shop)
        assert found and found[0].question == entry["question"], query


def test_search_over_courtesy_alone_finds_nothing_instead_of_the_menu(ctx, alpha_menu):
    """A busca que o servidor roda sozinho não transforma "bom dia" em cardápio."""
    ctx.customer_text = "Bom dia, tudo bem?"

    result = tools.search_storefront(ctx)

    assert result["found"] is False and result["items"] == [] and result["answers"] == []


@pytest.mark.parametrize(("text", "category"), [
    ("quero falar com alguém da equipe", "customer_request"),
    ("meu pedido veio queimado", "complaint"),
    ("preciso de uma encomenda especial", "special_order"),
    ("sou celíaca, tem glúten?", "allergy_review"),
])
def test_handoff_policy_classifies_supported_customer_intent(text, category):
    assert classify_handoff_request(text) == category


@pytest.mark.parametrize("text", [
    "vou querer um pain perdu, vcs entregam?",
    "quais ingredientes tem no Pain Perdu?",
    "sem problema, quero um Pain Perdu",
    "a equipe recomenda qual pão?",
])
def test_handoff_policy_does_not_infer_human_intent_from_public_questions(text):
    assert classify_handoff_request(text) == ""


# ── O turno inteiro ──────────────────────────────────────────────────


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_receive_inbound_queues_one_deferred_directive_per_conversation(surface, customer, monkeypatch):
    configure_ai("sk-teste")
    monkeypatch.setattr(service, "identify", lambda conversation, binding, profile=None: conversation)
    first = service.receive_inbound(_event(text="oi", event_id="m1"))
    again = service.receive_inbound(_event(text="oi", event_id="m1"))
    more = service.receive_inbound(_event(text="tem croissant?", event_id="m2"))

    assert first.queued and first.reason == "queued"
    assert again.reason == "duplicate"
    assert more.queued
    directives = Directive.objects.filter(topic=service.TURN_TOPIC)
    assert directives.count() == 1  # uma diretiva viva por conversa
    directive = directives.get()
    binding = ConversationBinding.objects.get(conversation_id=first.conversation_id)
    assert directive.payload == {
        "conversation_id": first.conversation_id,
        "binding_id": binding.pk,
        "contract_version": 3,
    }
    assert directive.status == "queued"  # não rodou inline no request
    assert ConversationMessage.objects.filter(kind="inbound").count() == 2


@override_settings(
    SHOPMAN_CONCIERGE={
        **CONCIERGE_SETTINGS,
        "connections": {
            CONNECTION_KEY: {
                **CONCIERGE_SETTINGS["connections"][CONNECTION_KEY],
                "options": {
                    **CONCIERGE_SETTINGS["connections"][CONNECTION_KEY]["options"],
                    "allowed_subjects": [SUBJECT],
                },
            }
        },
    },
)
def test_pilot_allowlist_keeps_everyone_else_out_without_side_effects(surface, monkeypatch):
    """A admissão usa o subject autenticado; perfil e telefone não concedem acesso."""
    configure_ai("sk-teste")
    monkeypatch.setattr(service, "identify", lambda conversation, binding, profile=None: conversation)
    by_id = service.receive_inbound(_event(text="oi", event_id="a"))
    by_phone_in_body = service.receive_inbound(
        _event(
            text="oi",
            event_id="b",
            subject="555",
            profile={"whatsapp_phone": "+55 43 98123-4567"},
        )
    )
    by_phone_from_provider = service.receive_inbound(
        _event(
            text="oi",
            event_id="c",
            subject="777",
            profile={"whatsapp_phone": PHONE},
        )
    )
    stranger = service.receive_inbound(_event(text="oi", event_id="d", subject="999"))

    assert by_id.queued
    assert by_phone_in_body.reason == "not_allowed" and by_phone_from_provider.reason == "not_allowed"
    assert stranger.reason == "not_allowed" and stranger.conversation_id is None
    assert not ConversationBinding.objects.exclude(subject=SUBJECT).exists()
    assert Conversation.objects.count() == 1


@override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "enabled": False})
def test_receive_inbound_is_silent_when_disabled(surface):
    configure_ai("sk-teste")
    result = service.receive_inbound(_event(text="oi", event_id="disabled", subject="1"))
    assert result.reason == "disabled" and not Conversation.objects.exists()


def _nice_live() -> None:
    """As três classes de movimento ligadas na loja: a Nice responde pelo motor (O7)."""
    Shop.objects.update(
        conversational_live_inform=True, conversational_live_handoff=True, conversational_live_order=True,
    )


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_run_turn_answers_everything_pending_and_persists_the_transcript(conversation, outbox):
    configure_ai("sk-teste")
    _nice_live()
    for i, text in enumerate(("oi", "tem pão?")):
        _receive(conversation, text, f"m{i}")

    binding = _binding(conversation)
    result = service.run_turn(conversation.pk, binding.pk)

    assert result.replies and not result.handoff, result
    assert outbox.sent == result.replies
    assert result.processed_message_ids and not result.pending_more and not result.fallback
    kinds = list(conversation.messages.order_by("id").values_list("kind", flat=True))
    assert kinds == ["inbound", "inbound", "reply"]
    reply = conversation.messages.get(kind="reply")
    assert reply.transport_state == "accepted"
    assert reply.outbound_attempts.get().state == "accepted"
    conversation.refresh_from_db()
    assert conversation.turns_today == 1
    assert service.unanswered_inbound(conversation, binding) == []


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_run_turn_handoff_marks_the_conversation_and_flags_manychat(conversation, outbox):
    configure_ai("sk-teste")
    _nice_live()
    _receive(conversation, "quero falar com alguém", "m1")
    binding = _binding(conversation)
    result = service.run_turn(conversation.pk, binding.pk)

    conversation.refresh_from_db()
    assert result.handoff and conversation.state == Conversation.State.HANDOFF
    assert outbox.flags == [True]
    assert len(outbox.sent) == 1
    from shopman.backstage.models import OperatorAlert

    alert = OperatorAlert.objects.get(type="concierge_handoff")
    assert alert.acknowledged is False
    assert alert.audience == "orders"

    # Com a equipe na conversa, a próxima mensagem fica na transcrição e o bot cala; a
    # marca do Live Chat é ligada de novo (ela chegou ao bot, então estava desligada).
    later = _receive(conversation, "oi?", "m2")
    assert later.reason == "handoff" and not later.queued
    assert outbox.flags == [True, True]
    assert service.run_turn(conversation.pk, binding.pk).replies == []

    assert service.return_to_concierge(conversation) is False
    conversation.refresh_from_db()
    assert conversation.state == Conversation.State.HANDOFF and outbox.flags == [True, True]


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_run_turn_goes_to_the_team_when_the_engine_fails(conversation, outbox, monkeypatch):
    """O motor que cai nunca derruba o turno nem cala: a equipe assume, com o cartão (O7, D-045)."""
    from shopman.storefront.concierge import turn_framework

    configure_ai("sk-teste")
    _nice_live()
    _receive(conversation, "tem pão?", "m1")
    binding = _binding(conversation)

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(turn_framework, "build_engine", broken)
    result = service.run_turn(conversation.pk, binding.pk)

    assert result.handoff and result.processed_message_ids
    conversation.refresh_from_db()
    assert conversation.state == Conversation.State.HANDOFF
    assert conversation.handoff_reason == service.ENGINE_ABSTAINED_REASON
    assert service.unanswered_inbound(conversation, binding) == []
    from shopman.backstage.models import OperatorAlert

    assert OperatorAlert.objects.filter(type="concierge_handoff", audience="orders").count() == 1


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_with_every_class_off_the_message_goes_to_the_team(conversation, outbox):
    """O padrão da loja (as três classes desligadas): toda mensagem vai à equipe, nunca ao silêncio."""
    configure_ai("sk-teste")
    _receive(conversation, "tem pão?", "m1")
    binding = _binding(conversation)

    result = service.run_turn(conversation.pk, binding.pk)

    conversation.refresh_from_db()
    assert result.handoff and conversation.state == Conversation.State.HANDOFF
    assert conversation.handoff_reason == service.ENGINE_ABSTAINED_REASON


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_run_turn_takes_the_location_pin_as_a_conversation_turn(ctx, outbox, monkeypatch):
    """O pin não é "mídia não suportada": o turno roda (a entrega pelo pin é do executor)."""
    configure_ai("sk-teste")
    _nice_live()
    from dataclasses import replace

    from shopman.storefront.concierge.contracts import LOCATION_TEXT

    _reverse(monkeypatch, **PIN_PARTS)
    tools.set_item(ctx, SKU, 1)
    conversation = ctx.conversation
    event = replace(
        _event(text=LOCATION_TEXT, event_id="pin-1", subject=_binding(conversation).subject, message_type="location"),
        location={"latitude": -23.3045, "longitude": -51.1696},
    )
    assert service.receive_inbound(event).queued
    result = service.run_turn(conversation.pk, _binding(conversation).pk)
    assert result.fallback == "", result
    assert outbox.sent and "[CONCIERGE_MEDIA_UNSUPPORTED]" not in outbox.sent


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_run_turn_answers_media_and_daily_limit_without_the_model(conversation, outbox, monkeypatch):
    configure_ai("sk-teste")
    monkeypatch.setattr(service, "copy_message", lambda key: f"[{key}]")
    _receive(
        conversation,
        "https://lookaside.fbsbx.com/x/audio.ogg",
        "a1",
        message_type="audio",
    )
    binding = _binding(conversation)
    result = service.run_turn(conversation.pk, binding.pk)
    assert result.fallback == "media" and outbox.sent == ["[CONCIERGE_MEDIA_UNSUPPORTED]"]

    conversation.refresh_from_db()
    conversation.turns_today = 80
    conversation.turns_day = date.today()
    conversation.save()
    _receive(conversation, "oi", "a2")
    result = service.run_turn(conversation.pk, binding.pk)
    assert result.fallback == "turn_limit" and outbox.sent[-1] == "[CONCIERGE_TURN_LIMIT]"


# ── Um pedido, uma data: a sacola presa a uma fornada futura ─────────


def _move_cart_hold_to_batch(conversation, batch_date) -> None:
    """A reserva da sacola passa a esperar a fornada de ``batch_date`` (fila)."""
    from shopman.stockman.models import Hold, Position, Quant

    conversation.refresh_from_db()
    planned = Quant.objects.create(
        sku=SKU, position=Position.objects.get(ref="loja"), target_date=batch_date, _quantity=Decimal("10"),
    )
    moved = Hold.objects.filter(metadata__reference=conversation.session_key, sku=SKU).update(
        quant=planned, target_date=batch_date, expires_at=None,
    )
    assert moved == 1
    # Sem pão antes da fornada: com saldo numa data anterior o pedido para ela vale
    # (dono, 10/11/2026), e não haveria o que recusar.
    from shopman.stockman.service import Stock

    for ready in Quant.objects.filter(sku=SKU, _quantity__gt=0).exclude(pk=planned.pk):
        Stock.issue(ready._quantity, ready, reason="concierge test: vendeu tudo")


def test_set_fulfillment_refuses_a_date_before_the_batch_the_cart_waits_for(ctx, conversation):
    from shopman.shop.policies.order_date_before_batch import batch_day_phrase

    assert tools.set_item(ctx, SKU, 1)["ok"]
    batch_date = date.today() + timedelta(days=3)
    _move_cart_hold_to_batch(conversation, batch_date)

    refused = tools.set_fulfillment(ctx, "pickup", _tomorrow(), "slot-12", "")

    assert refused["ok"] is False and refused["error"] == "validation"
    assert refused["errors"]["delivery_date"] == (
        f"Pão Francês sai {batch_day_phrase(batch_date)}. Escolha essa data ou uma depois dela."
    )
    accepted = tools.set_fulfillment(ctx, "pickup", batch_date.isoformat(), "slot-12", "")
    assert "Pão Francês sai" not in str(accepted.get("errors") or "")


def test_place_order_names_the_item_and_the_batch_day_when_the_date_is_before_the_batch(ctx, conversation):
    from shopman.shop.policies.order_date_before_batch import batch_day_phrase

    review = _pickup_ready(ctx)
    _accept_review(ctx, review)
    batch_date = date.today() + timedelta(days=3)
    # A sacola entrou na fila da fornada depois de a retirada de amanhã estar combinada.
    _move_cart_hold_to_batch(conversation, batch_date)

    refused = tools.place_order(ctx, review["quote_token"], "pix", "")

    assert refused["ok"] is False and refused["error"] == "revision_conflict", refused
    assert refused["errors"]["delivery_date"] == (
        f"Pão Francês sai {batch_day_phrase(batch_date)}. Escolha essa data ou uma depois dela."
    )
    assert not Order.objects.exists()


def test_place_order_relays_the_commit_gate_refusal_instead_of_a_generic_failure(ctx, monkeypatch):
    """A recusa do gate de commit (corrida depois da revalidação) chega com item e dia."""
    from shopman.orderman.exceptions import ValidationError

    from shopman.shop.policies.order_date_before_batch import ORDER_DATE_BEFORE_BATCH
    from shopman.shop.services import checkout as checkout_service

    review = _pickup_ready(ctx)
    _accept_review(ctx, review)
    message = "Pão Francês sai na quarta, 11/11. Escolha essa data ou uma depois dela."

    def refuse(*args, **kwargs):
        raise ValidationError(
            code=ORDER_DATE_BEFORE_BATCH, message=message,
            context={"field": "delivery_date", "batch_date": "2026-11-11"},
        )

    monkeypatch.setattr(checkout_service, "process", refuse)

    refused = tools.place_order(ctx, review["quote_token"], "pix", "")

    assert refused["ok"] is False and refused["error"] == ORDER_DATE_BEFORE_BATCH, refused
    assert refused["message"].startswith(message)
    assert "set_fulfillment" in refused["message"]
    assert refused["facts"]["batch_date"] == "2026-11-11"
    assert not Order.objects.exists()
