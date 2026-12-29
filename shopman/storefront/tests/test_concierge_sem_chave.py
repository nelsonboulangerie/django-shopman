"""WP-03 do plano da Concierge: atende sem chave e só manda texto redigido.

Dois contratos, os dois de /privacidade e da operação:

- **Sem chave, ela existe.** Sem ``AIConnection``, o turno do motor lê pela regra local
  (``local_reader``) e responde, sem modelo.
- **O leitor de IA só recebe texto redigido.** A frase pública aprovada pelo dono
  (16/11, PR #2520): "Nome, documento, e-mail, telefone, endereço, número de cartão, alergia
  ou doença que você escrever não são enviados: a loja apaga tudo isso do texto antes."
  Vale para o leitor do motor (``model_reader.NiceReader``), o Jev (``triage.jev_scores``)
  e o pré-rótulo (``labeling``).
"""

from __future__ import annotations

import pytest
from django.test import override_settings

from shopman.shop.models import Conversation, ConversationMessage, Shop
from shopman.shop.tests.ai_support import configure_ai
from shopman.storefront.concierge import model_reader, observation_privacy, service, triage
from shopman.storefront.concierge.intent_benchmark import Prediction
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_model_reader import FakeAI, _read

CUSTOMER_NAME = "Maria Souza"

#: (fala, trechos que não podem sair). Uma linha por categoria da frase pública.
FALAS = [
    ("Oi, aqui é a Maria Souza, tem croissant?", ("Maria", "Souza")),
    ("meu nome é joana prado, tem croissant?", ("joana",)),
    ("Sou a Helena Duarte, tem croissant?", ("Helena", "Duarte")),
    ("Maria aqui, tem croissant?", ("Maria",)),
    ("tem croissant? obrigada, Beatriz Lima", ("Beatriz", "Lima")),
    ("meu CPF é 123.456.789-09, tem croissant?", ("123.456.789-09",)),
    ("me liga no (43) 99876-5432, tem croissant?", ("99876-5432",)),
    ("manda pra maria@exemplo.com, tem croissant?", ("maria@exemplo.com",)),
    ("paga no cartão 4111 1111 1111 1111, tem croissant?", ("4111",)),
    ("entrega na Rua das Flores, 120? tem croissant?", ("Rua das Flores",)),
    ("sou alérgica a castanha, tem croissant?", ("castanha",)),
    ("tenho diabetes, tem croissant?", ("diabetes",)),
    ("minha filha de 6 anos adora, tem croissant?", ("6 anos",)),
]


class JevFalso:
    """O Jev de mentira: guarda o texto que receberia."""

    def __init__(self):
        self.sent: list[str] = []

    def scores(self, sample, categories):
        self.sent.append(sample.text)
        return Prediction(intents={"product_question": 0.9})


ASK_CROISSANT = [{"act": "ask_item", "span": "tem croissant?", "product": "croissant"}]


def _reading_sent(text: str) -> str:
    """O que o leitor do motor manda à IA (a conversa 1 do leitor existe no banco)."""
    ai = FakeAI(ASK_CROISSANT)
    _read(text, ai)
    assert ai.requests
    return str(ai.requests[0]["messages"])


def _all_classes_on() -> None:
    shop = Shop.load()
    shop.conversational_live_inform = shop.conversational_live_handoff = shop.conversational_live_order = True
    shop.save()


def _assert_without(pieces, sent: str, who: str) -> None:
    for piece in pieces:
        assert piece.casefold() not in sent.casefold(), f"{who} recebeu {piece!r}: {sent}"


# ── (a) Sem chave, ela responde ───────────────────────────────────────


@pytest.fixture
def without_ai(monkeypatch):
    """Nenhuma conexão de IA, e qualquer tentativa de criar cliente de modelo reprova."""
    configure_ai("")

    def no_client(*args, **kwargs):
        raise AssertionError("cliente de modelo criado num turno sem conexão de IA")

    monkeypatch.setattr("shopman.shop.ai.anthropic_client", no_client)
    monkeypatch.setattr("shopman.storefront.concierge.intent_benchmark.JevContender", no_client)


@pytest.mark.django_db
def test_without_ai_connection_the_concierge_is_not_disabled(conversation, without_ai):  # noqa: F811 (fixtures)
    assert service.disabled_reason() == ""


@pytest.mark.django_db
def test_without_ai_connection_a_whole_turn_answers_courtesy_and_product(
    conversation, outbox, without_ai  # noqa: F811 (fixtures)
):
    """Sem chave, o motor lê pela regra local e responde sem modelo."""
    _all_classes_on()
    with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
        _receive(conversation, "bom dia", "sem-chave-1")
        first = service.run_turn(conversation.pk, _binding(conversation).pk)
        _receive(conversation, "tem pão francês?", "sem-chave-2")
        second = service.run_turn(conversation.pk, _binding(conversation).pk)

    assert not first.handoff and not second.handoff
    assert first.fallback == "" and second.fallback == ""
    assert len(outbox.sent) == 2
    assert outbox.sent[0] == service.copy_message("CONCIERGE_SMALL_TALK_OFFER").strip()  # o cumprimento (O7)
    assert "Pão Francês" in outbox.sent[1]
    stamps = ConversationMessage.objects.filter(conversation=conversation, kind="reply")
    assert all(not (stamp.usage or {}).get("calls") for stamp in stamps)


# ── (b) O leitor de IA só recebe texto redigido ───────────────────────


@pytest.fixture
def reader_conversation(db):
    return Conversation.objects.create(pk=1, channel_ref="whatsapp", session_key="sess-1")


@pytest.mark.parametrize(("text", "pieces"), FALAS)
def test_the_reading_never_receives_personal_data(reader_conversation, text, pieces):
    with observation_privacy.known_names(CUSTOMER_NAME):
        sent = _reading_sent(text)
    assert "croissant" in sent
    _assert_without((*pieces, "Maria", "Souza"), sent, "A leitura de partes")


@pytest.mark.parametrize(("text", "pieces"), FALAS)
def test_the_jev_never_receives_personal_data(text, pieces):
    jev = JevFalso()
    with observation_privacy.known_names(CUSTOMER_NAME):
        triage.jev_scores(text, contender=jev)
    assert jev.sent and "croissant" in jev.sent[0]
    _assert_without((*pieces, "Maria", "Souza"), jev.sent[0], "O Jev")


def test_the_known_name_is_released_after_the_block():
    with observation_privacy.known_names(CUSTOMER_NAME):
        pass
    assert "Maria" in observation_privacy.redact_observation_text("Maria aqui").text


@pytest.mark.django_db
def test_a_whole_turn_sends_neither_the_name_nor_personal_data_to_jev_or_reading(
    conversation, outbox, monkeypatch  # noqa: F811 (fixtures)
):
    """O ``customer_name`` da conversa entra no redator pelo turno (``service.run_turn``)."""
    from shopman.storefront.concierge import intent_benchmark

    _all_classes_on()
    conversation.customer_name = CUSTOMER_NAME
    conversation.save(update_fields=["customer_name"])
    jev = JevFalso()
    ai = FakeAI([{"act": "ask_item", "span": "tem pão francês?", "product": "pão francês"}])
    monkeypatch.setattr(intent_benchmark, "JevContender", lambda **kwargs: jev)
    real = model_reader.NiceReader
    monkeypatch.setattr(model_reader, "NiceReader", lambda **kwargs: real(client=ai, model="m"))
    text = "Maria aqui, meu CPF é 123.456.789-09. tem pão francês?"
    _receive(conversation, text, "nome-no-turno")
    with override_settings(
        SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "triage_with_model": True}
    ):
        service.run_turn(conversation.pk, _binding(conversation).pk)

    assert jev.sent and ai.requests
    sent = [*jev.sent, *(str(request["messages"]) for request in ai.requests)]
    for each in sent:
        _assert_without(("Maria", "Souza", "123.456.789-09"), each, "O leitor de IA")
    assert "Pão Francês" in outbox.sent[-1]
    # O nome não ficou preso no redator depois do turno.
    assert "Maria" in observation_privacy.redact_observation_text("Maria aqui").text


@pytest.mark.django_db
def test_the_labeling_sample_drops_the_name_the_conversation_knows(conversation):  # noqa: F811 (fixtures)
    from shopman.storefront.models import MessageIntentSample

    conversation.customer_name = CUSTOMER_NAME
    conversation.save(update_fields=["customer_name"])
    _receive(conversation, "Maria aqui, tem croissant?", "rotulo-1")
    message = ConversationMessage.objects.filter(conversation=conversation, kind="inbound").latest("pk")
    sample = MessageIntentSample.objects.create(message=message)
    assert sample.redacted_text() == "[nome omitido] aqui, tem croissant?"


# ── (e) Nome de produto não é nome de gente ───────────────────────────


@pytest.mark.parametrize("text", ["tem pão Maria?", "bolo de rolo tem hoje?", "aqui é a padaria?", "sou cliente"])
def test_product_names_and_plain_phrases_are_not_erased(text):
    with observation_privacy.known_names(CUSTOMER_NAME):
        redacted = observation_privacy.redact_observation_text(text)
    assert redacted.text == text
    assert "name" not in redacted.categories
