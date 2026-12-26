"""Piloto de intenções: vocabulário, sorteio, rotulagem no Admin e o placar.

Nenhum teste chama rede: LLM e Jev recebem transporte falso, embeddings usam
vetores de brinquedo. O que se fixa é a disciplina do piloto — texto de cliente
sempre redigido, provedor externo só com permissão escrita, várias intenções
por mensagem — e a conta do placar.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.test import Client
from django.urls import reverse

from shopman.shop.models import Conversation, ConversationBinding, ConversationMessage, Shop
from shopman.shop.services.ai_pricing import Price
from shopman.shop.tests._carimbo import carimbo, conteudo
from shopman.shop.tests.ai_support import configure_ai, configure_jev
from shopman.storefront.concierge.intent_benchmark import (
    Category,
    ContenderNotConfigured,
    ContenderResponseError,
    EmbeddingContender,
    JevContender,
    LLMContender,
    Prediction,
    RegexContender,
    Sample,
    Scoreboard,
    gold_samples,
    load_categories,
    parse_jev_boolean,
    prices_for,
    render_report,
    run,
)
from shopman.storefront.models import IntentCategory, MessageIntentSample, SampleStatus


@pytest.fixture
def categories(db):
    call_command("setup_intent_categories")
    return {category.ref: category for category in IntentCategory.objects.all()}


def _conversation():
    conversation = Conversation.objects.create(phone="+5543999990000")
    ConversationBinding.objects.create(
        conversation=conversation,
        provider="manychat",
        account="bakery-primary",
        transport_channel="whatsapp",
        subject=f"sub-{conversation.pk}",
        connection_key="manychat-whatsapp-primary",
        status=ConversationBinding.Status.ACTIVE,
        identity_assurance="transport_subject",
    )
    return conversation


def _inbound(text, conversation=None):
    conversation = conversation or _conversation()
    return ConversationMessage.objects.create(
        conversation=conversation,
        binding=conversation.transport_bindings.first(),
        role=ConversationMessage.Role.USER,
        kind=ConversationMessage.Kind.INBOUND,
        text=text,
        content=[{"type": "text", "text": text}],
    )


def _labeled(text, *refs, categories):
    sample = MessageIntentSample.objects.create(message=_inbound(text), status=SampleStatus.LABELED)
    sample.intents.set([categories[ref] for ref in refs])
    return sample


# ── Vocabulário e sorteio ───────────────────────────────────────────────────


@pytest.mark.django_db
def test_setup_creates_the_proposed_vocabulary_and_never_overwrites(categories):
    assert list(categories) == [
        "order", "product_question", "hours_delivery", "order_status", "special_order", "house_info",
        "complaint", "allergy", "human", "job", "partnership", "supplier_offer",
    ]
    assert {ref for ref, c in categories.items() if c.sensitive} == {"complaint", "allergy", "human"}
    IntentCategory.objects.filter(ref="order").update(name="Compra")
    call_command("setup_intent_categories")
    assert IntentCategory.objects.get(ref="order").name == "Compra"
    assert IntentCategory.objects.count() == 12


@pytest.mark.django_db
def test_sample_picks_only_customer_text_once():
    conversation = _conversation()
    wanted = _inbound("Vocês abrem domingo?", conversation)
    _inbound("", conversation)  # sem texto (mídia)
    ConversationMessage.objects.create(
        conversation=conversation, binding=conversation.transport_bindings.first(), role=ConversationMessage.Role.ASSISTANT,
        kind=ConversationMessage.Kind.REPLY, text="Abrimos sim!",
    )
    call_command("sample_intent_messages", limit=10)
    assert list(MessageIntentSample.objects.values_list("message_id", flat=True)) == [wanted.pk]
    call_command("sample_intent_messages", limit=10)  # de novo: nada duplicado
    assert MessageIntentSample.objects.count() == 1


@pytest.mark.django_db
def test_sample_follows_the_message_when_it_is_erased():
    sample = MessageIntentSample.objects.create(message=_inbound("Quero um bolo"))
    sample.message.delete()  # retenção ou pedido do titular
    assert not MessageIntentSample.objects.exists()


@pytest.mark.django_db
def test_labelers_and_classifiers_see_the_redacted_text():
    sample = MessageIntentSample.objects.create(
        message=_inbound("Meu CPF é 123.456.789-09, sou alérgica a nozes e quero 2 croissants")
    )
    text = sample.redacted_text()
    assert "123.456.789-09" not in text and "nozes" not in text
    assert "[alergia: detalhe omitido]" in text  # a intenção continua legível


# ── Rotulagem no Admin ──────────────────────────────────────────────────────


@pytest.fixture
def admin_client(db):
    Shop.objects.create(name="Test Shop", brand_name="Test", short_name="TS", primary_color="#C5A55A", default_ddd="43")
    user = User.objects.create_superuser("admin", "admin@test.com", "pass")
    client = Client()
    client.login(username="admin", password="pass")
    client.user = user
    return client


@pytest.mark.django_db
def test_labeling_several_intents_signs_and_moves_to_the_next(admin_client, categories):
    first = MessageIntentSample.objects.create(message=_inbound("Quero 2 croissants, vocês abrem domingo?"))
    second = MessageIntentSample.objects.create(message=_inbound("Cadê meu pedido?"))
    url = reverse("admin:storefront_messageintentsample_change", args=[first.pk])

    page = admin_client.get(url)
    assert page.status_code == 200
    assert "Quero 2 croissants" in page.content.decode()

    response = admin_client.post(url, {
        "intents": [categories["order"].pk, categories["hours_delivery"].pk],
        "status": SampleStatus.LABELED,
        "note": "",
    })
    assert response.status_code == 302
    assert response["Location"] == reverse("admin:storefront_messageintentsample_change", args=[second.pk])
    first.refresh_from_db()
    assert set(first.intents.values_list("ref", flat=True)) == {"order", "hours_delivery"}
    assert first.labeled_by == admin_client.user and first.labeled_at is not None


@pytest.mark.django_db
def test_label_queue_lists_and_skips(admin_client, categories):
    sample = MessageIntentSample.objects.create(message=_inbound("kkkkk"))
    changelist = reverse("admin:storefront_messageintentsample_changelist")
    assert admin_client.get(changelist).status_code == 200
    admin_client.post(changelist, {"action": "skip_selected", "_selected_action": [sample.pk]})
    sample.refresh_from_db()
    assert sample.status == SampleStatus.SKIPPED
    assert admin_client.get(reverse("admin:storefront_intentcategory_changelist")).status_code == 200


# ── Concorrentes ────────────────────────────────────────────────────────────

CATS = [
    Category("order", "Pedido", "quer comprar", False),
    Category("hours_delivery", "Horário", "horário ou entrega", False),
    Category("allergy", "Alergia", "alergia", True),
    Category("human", "Pessoa", "falar com atendente", True),
]


def test_regex_is_single_label_and_speaks_the_pilot_vocabulary():
    sample = Sample(1, "Quero falar com um atendente, sou alérgico a glúten", frozenset({"human", "allergy"}))
    prediction = RegexContender().predict(sample, CATS)
    assert prediction.intents == {"human": 1.0}  # primeira causa que casa, uma só


_VECTORS = {
    "pedido: quer comprar": [1.0, 0.0, 0.0],
    "horário: horário ou entrega": [0.0, 1.0, 0.0],
    "alergia: alergia": [0.0, 0.0, 1.0],
    "pessoa: falar com atendente": [-1.0, 0.0, 0.0],
    "quero pão, abre domingo?": [0.7, 0.7, 0.0],
}


def test_embedding_marks_every_intent_above_the_cut():
    contender = EmbeddingContender(embed=lambda texts: [_VECTORS[t] for t in texts], min_similarity=0.5)
    contender.prepare(CATS)
    prediction = contender.predict(Sample(1, "Quero pão, abre domingo?", frozenset()), CATS)
    assert set(prediction.intents) == {"order", "hours_delivery"}


@pytest.mark.django_db
def test_external_contenders_need_their_connection_cleared_for_customer_text():
    configure_ai("k", customer_text=True)
    configure_jev("k", customer_text=False)
    assert LLMContender(client=object()).name.startswith("llm:")  # aprovado pelo dono em 23/09
    with pytest.raises(ContenderNotConfigured, match="'jev' não está liberada"):
        JevContender(session=object())  # fornecedor novo: fora até ele decidir
    configure_ai("k", customer_text=False)
    with pytest.raises(ContenderNotConfigured, match="'anthropic' não está liberada"):
        LLMContender(client=object())


class _FakeClient:
    def __init__(self, text):
        self.calls = []
        message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=500, output_tokens=30),
            stop_reason="end_turn",
        )

        def create(**kwargs):
            self.calls.append(kwargs)
            return message

        self.messages = SimpleNamespace(create=create)


def test_llm_returns_several_intents_and_drops_the_unsure():
    client = _FakeClient(
        '{"intents": [{"ref": "order", "confidence": 0.9}, {"ref": "hours_delivery", "confidence": 0.8},'
        ' {"ref": "human", "confidence": 0.2}]}'
    )
    contender = LLMContender(model="claude-haiku-4-5", client=client)
    prediction = contender.predict(Sample(1, "Quero pão, abre domingo?", frozenset()), CATS)
    assert prediction.intents == {"order": 0.9, "hours_delivery": 0.8}
    assert (prediction.input_tokens, prediction.output_tokens) == (500, 30)
    assert "<<<\nQuero pão, abre domingo?\n>>>" in client.calls[0]["messages"][0]["content"]


@pytest.mark.django_db
def test_llm_intent_outside_the_list_is_an_error():
    configure_ai("k")
    contender = LLMContender(client=_FakeClient('{"intents": [{"ref": "elogio", "confidence": 0.9}]}'))
    with pytest.raises(ContenderResponseError):
        contender.predict(Sample(1, "Amei!", frozenset()), CATS)


class _FakeSession:
    def __init__(self, payload):
        self.payload, self.sent = payload, []

    def post(self, url, *, json, headers, timeout):
        self.sent.append(json)
        return SimpleNamespace(status_code=200, text="", json=lambda: self.payload)


@pytest.mark.django_db
def test_jev_asks_one_choice_among_the_intents_and_reads_probabilities_and_confidence():
    """Pedido e resposta no formato de https://docs.typesafe.ai/api.md (``choice``)."""
    configure_jev("k")
    session = _FakeSession({
        "model": "jev-1.13.0",
        "answers": {
            "intent": {
                "type": "choice", "choice": "order",
                "probabilities": {"order": 0.81, "hours_delivery": 0.12, "allergy": 0.03, "human": 0.0, "other": 0.04},
                "confidence": 0.77,
            },
        },
        "usage": {"input_tokens": 90, "output_tokens": 20},
    })
    prediction = JevContender(session=session).scores(Sample(1, "Quero pão, abre domingo?", frozenset()), CATS)
    body = session.sent[0]
    assert set(body) == {"model", "state", "questions"}
    assert body["model"] == "jev-latest"
    assert body["state"] == {"customer_message": "Quero pão, abre domingo?"}
    [question] = body["questions"].values()
    assert question["type"] == "choice" and set(question["criteria"]) == {"order", "hours_delivery", "allergy", "human", "other"}
    assert prediction.intents == {"order": 0.81, "hours_delivery": 0.12, "allergy": 0.03, "human": 0.0}
    assert prediction.confidence == pytest.approx(0.77)
    assert prediction.input_tokens == 90


@pytest.mark.django_db
def test_jev_keeps_the_multiple_parts_question_as_noul_in_the_same_call():
    from shopman.storefront.concierge.intent_benchmark import Category
    from shopman.storefront.concierge.local_reader import MULTIPLE_PARTS

    configure_jev("k")
    session = _FakeSession({
        "answers": {
            "intent": {"type": "choice", "choice": "order", "probabilities": {"order": 0.6, "other": 0.4}},
            MULTIPLE_PARTS: {"type": "noul", "noul": 0.9},
        },
    })
    categories = [*CATS[:1], Category(MULTIPLE_PARTS, MULTIPLE_PARTS, "duas coisas")]
    prediction = JevContender(session=session).scores(Sample(1, "x", frozenset()), categories)

    assert session.sent[0]["questions"][MULTIPLE_PARTS]["type"] == "noul"
    assert prediction.intents[MULTIPLE_PARTS] == pytest.approx(0.9)
    assert prediction.confidence is None, "sem confiança na resposta, nada é inventado"


def test_jev_noul_parser_reads_the_documented_shape_and_names_unknown_ones():
    assert parse_jev_boolean({"answers": {"q": {"type": "noul", "noul": 0.25}}}, question="q") == pytest.approx(0.25)
    with pytest.raises(ContenderResponseError, match="Chaves recebidas"):
        parse_jev_boolean({"output": "?"}, question="q")
    with pytest.raises(ContenderResponseError, match="ilegível"):
        parse_jev_boolean({"answers": {"q": {"answer": True, "confidence": 0.8}}}, question="q")


@pytest.mark.django_db
def test_jev_http_error_says_why_and_what_was_sent_without_the_message():
    configure_jev("k")

    class _Rejecting:
        def post(self, url, *, json, headers, timeout):
            detail = {"detail": {"error_type": "api_usage_error", "message": "Invalid request."}}
            return SimpleNamespace(status_code=400, text=str(detail), json=lambda: detail)

    with pytest.raises(ContenderResponseError) as caught:
        JevContender(session=_Rejecting()).predict(Sample(1, "Quero pão, abre domingo?", frozenset()), CATS)
    message = str(caught.value)
    assert "HTTP 400 (api_usage_error: Invalid request.)" in message
    assert "1 pergunta(s) do tipo choice" in message
    assert "Quero pão" not in message


# ── Placar ──────────────────────────────────────────────────────────────────


def test_scoreboard_counts_sets_multi_intent_and_sensitive_recall():
    board = Scoreboard(contender="x", price=Price())
    board.add(Sample(1, "", frozenset({"order", "hours_delivery"})), Prediction({"order": 1, "hours_delivery": 1}))
    board.add(Sample(2, "", frozenset({"allergy", "order"})), Prediction({"order": 1}))
    board.add(Sample(3, "", frozenset()), Prediction({"human": 1}))
    board.add(Sample(4, "", frozenset({"human"})), Prediction({}, error="quebrou"))
    assert (board.total, board.exact, board.multi_total, board.multi_exact, board.errors) == (4, 1, 2, 1, 1)
    precision, recall, f1 = board.micro()
    assert precision == pytest.approx(3 / 4) and recall == pytest.approx(3 / 5)
    assert f1 == pytest.approx(2 * 0.75 * 0.6 / 1.35)
    assert board.recall(["allergy", "human"]) == 0.0


@pytest.mark.django_db
def test_gold_ignores_pending_and_inactive_intents(categories):
    _labeled("Quero pão e sou celíaca", "order", "allergy", categories=categories)
    MessageIntentSample.objects.create(message=_inbound("ainda não rotulada"))
    IntentCategory.objects.filter(ref="allergy").update(active=False)
    samples = gold_samples()
    assert [sample.gold for sample in samples] == [frozenset({"order"})]
    assert "allergy" not in {c.ref for c in load_categories()}


@pytest.mark.django_db
def test_command_reports_without_external_contenders_and_csv_has_no_text(categories, settings, tmp_path, capsys):
    configure_ai("k", customer_text=False)
    configure_jev("k", customer_text=False)
    with pytest.raises(CommandError, match="Gabarito vazio"):
        call_command("benchmark_intent_classifiers", contender=["regex"])
    _labeled("Quero falar com um atendente e fazer um pedido", "human", "order", categories=categories)
    _labeled("Vocês abrem domingo?", "hours_delivery", categories=categories)
    out_csv = tmp_path / "intencoes.csv"
    call_command("benchmark_intent_classifiers", csv=str(out_csv))
    out = capsys.readouterr().out
    assert "llm: fora do placar" in out and "jev: fora do placar" in out
    assert "2 mensagens conferidas (1 com 2+ intenções" in out
    rows = out_csv.read_text(encoding="utf-8")
    assert "regex" in rows and "atendente" not in rows  # sem texto de cliente


def test_run_survives_a_failing_contender():
    class Broken:
        name = "broken"

        def predict(self, sample, categories):
            raise TimeoutError("sem rede")

    boards = run([Sample(1, "oi", frozenset({"order"}))], CATS, [Broken()], prices={})
    assert boards[0].errors == 1 and "TimeoutError" in boards[0].rows[0][4]



# K34 (invariante N21 da v2): modelo sem preço cadastrado tem custo DESCONHECIDO,
# nunca US$ 0,00, e o placar veta a comparação econômica enquanto ele existir.
UNPRICED_MODEL = "claude-modelo-sem-preco"


def test_k34_unpriced_model_is_unknown_cost_listed_and_vetoes_cost_comparison():
    reply = '{"intents": [{"ref": "order", "confidence": 0.9}]}'
    unpriced = LLMContender(model=UNPRICED_MODEL, client=_FakeClient(reply))
    priced = LLMContender(model="claude-haiku-4-5", client=_FakeClient(reply))
    contenders = [RegexContender(), unpriced, priced]
    samples = [Sample(1, "Quero pão", frozenset({"order"}))]

    # 1. Preço ausente fica explícito: ``None``, nunca ``Price(0.0, 0.0)``.
    prices, missing = prices_for(contenders)
    assert missing == [UNPRICED_MODEL]
    assert prices[unpriced.name] is None
    assert prices[priced.name] == Price(1.00, 5.00)
    boards = {board.contender: board for board in run(samples, CATS, contenders, prices=prices)}
    assert boards[unpriced.name].input_tokens == 500  # gastou tokens, só não sabemos quanto custou
    assert boards[unpriced.name].cost_usd is None
    assert boards[priced.name].cost_usd > 0
    assert boards["regex"].cost_usd == 0.0  # roda na casa: zero de fato, não desconhecido

    # 2. A lista dos sem preço sai no relatório; 3. e a comparação de custo é vetada.
    report = render_report(list(boards.values()), samples, CATS, unpriced=missing)
    assert f"Sem preço cadastrado, custo desconhecido: {unpriced.name}." in report
    assert "Comparação de custo vetada" in report
    unpriced_block = report.split(f"■ {unpriced.name}")[1].split("■ ")[0]
    assert "custo desconhecido" in unpriced_block and "US$" not in unpriced_block

    # Com preço cadastrado (argumento), o veto some e o custo volta a ser número.
    prices, missing = prices_for(contenders, llm_price_in=3.0, llm_price_out=15.0)
    assert missing == [] and prices[unpriced.name] == Price(3.0, 15.0)
    report = render_report(run(samples, CATS, contenders, prices=prices), samples, CATS, unpriced=missing)
    assert "vetada" not in report and "desconhecido" not in report


@pytest.mark.django_db
def test_k34_measure_records_unpriced_models_in_the_saved_report(categories, monkeypatch):
    from shopman.storefront.concierge import intent_pilot

    contender = LLMContender(model=UNPRICED_MODEL, client=_FakeClient('{"intents": []}'))
    monkeypatch.setattr(intent_pilot, "MIN_LABELED_TO_MEASURE", 1)
    monkeypatch.setattr(intent_pilot, "build_contenders", lambda *a, **kw: ([RegexContender(), contender], []))
    _labeled("Vocês abrem domingo?", "hours_delivery", categories=categories)

    report = intent_pilot.maybe_measure().report.report
    assert f"custo desconhecido: llm:{UNPRICED_MODEL}" in report
    assert "Comparação de custo vetada" in report


# ── Ciclo automático: a máquina faz, a casa confere ─────────────────────────


class _Suggester:
    name = "llm:claude-opus-5"
    model = "claude-opus-5"

    def predict(self, sample, categories):
        if "pedido" in sample.text.lower() or "quero" in sample.text.lower():
            return Prediction({"order": 0.9, "hours_delivery": 0.7})
        return Prediction({})


@pytest.mark.django_db
def test_suggestions_prefill_but_only_what_someone_confirms_is_gold(categories):
    from shopman.storefront.concierge.intent_pilot import propose_labels

    sample = MessageIntentSample.objects.create(message=_inbound("Quero 2 croissants, abre domingo?"))
    assert propose_labels(contender=_Suggester()) == 1
    sample.refresh_from_db()
    assert sample.status == SampleStatus.PROPOSED and sample.suggested_by == "claude-opus-5"
    assert set(sample.intents.values_list("ref", flat=True)) == {"order", "hours_delivery"}
    assert gold_samples() == []  # sugestão não é gabarito


@pytest.mark.django_db
def test_confirming_suggestions_in_bulk_signs_them(admin_client, categories):
    proposed = MessageIntentSample.objects.create(message=_inbound("Quero pão"), status=SampleStatus.PROPOSED)
    proposed.intents.set([categories["order"]])
    pending = MessageIntentSample.objects.create(message=_inbound("oi"))
    changelist = reverse("admin:storefront_messageintentsample_changelist")
    admin_client.post(changelist, {"action": "confirm_suggestions", "_selected_action": [proposed.pk, pending.pk]})
    proposed.refresh_from_db()
    pending.refresh_from_db()
    assert proposed.status == SampleStatus.LABELED and proposed.labeled_by == admin_client.user
    assert pending.status == SampleStatus.PENDING  # sem sugestão, nada a confirmar
    assert [sample.gold for sample in gold_samples()] == [frozenset({"order"})]


@pytest.mark.django_db
def test_cycle_samples_within_caps_and_waits_for_the_key(settings, monkeypatch):
    from shopman.storefront.concierge import intent_pilot

    configure_ai("")
    conversation = _conversation()
    for index in range(5):
        _inbound(f"mensagem número {index}", conversation)
    monkeypatch.setattr(intent_pilot, "DAILY_SAMPLE_CAP", 3)

    first = intent_pilot.run_cycle()
    assert first.categories_created == 12 and first.sampled == 3
    assert "sem chave" in first.proposal_skipped or "nenhuma conexão" in first.proposal_skipped  # sem chave, a fila espera gente
    assert intent_pilot.run_cycle().sampled == 0  # teto do dia


@pytest.mark.django_db
def test_measure_keeps_an_aggregate_report_without_customer_text(categories, settings, monkeypatch):
    from shopman.storefront.concierge import intent_pilot
    from shopman.storefront.models import IntentPilotReport

    configure_ai("k", customer_text=False)
    configure_jev("k", customer_text=False)
    monkeypatch.setattr(intent_pilot, "MIN_LABELED_TO_MEASURE", 2)
    _labeled("Quero falar com um atendente sobre meu pedido", "human", "order", categories=categories)
    _labeled("Tem vaga de padeiro?", "job", categories=categories)

    measurement = intent_pilot.maybe_measure()
    report = measurement.report
    assert report is not None and report.samples == 2 and "regex" in report.contenders
    assert "llm: " in report.skipped  # provedor não aprovado neste teste
    assert "atendente" not in report.report and "padeiro" not in report.report
    assert "■ regex" in report.report
    assert intent_pilot.maybe_measure().report is None  # um placar por semana
    assert IntentPilotReport.objects.count() == 1


@pytest.mark.django_db
def test_report_is_readable_in_admin_and_read_only(admin_client, categories, monkeypatch):
    from shopman.storefront.concierge import intent_pilot

    monkeypatch.setattr(intent_pilot, "MIN_LABELED_TO_MEASURE", 1)
    _labeled("Vocês abrem domingo?", "hours_delivery", categories=categories)
    report = intent_pilot.maybe_measure().report
    page = admin_client.get(reverse("admin:storefront_intentpilotreport_change", args=[report.pk]))
    assert page.status_code == 200 and "acertou o conjunto inteiro" in page.content.decode()
    assert admin_client.get(reverse("admin:storefront_intentpilotreport_add")).status_code == 403


@pytest.mark.django_db
def test_worker_command_is_silent_when_disabled(settings, capsys):
    settings.SHOPMAN_INTENT_PILOT_ENABLED = False
    call_command("run_intent_pilot")
    assert not IntentCategory.objects.exists()


@pytest.mark.django_db
def test_label_queue_is_observed_corpus_and_needs_the_observation_permission(categories):
    from django.contrib.auth.models import Permission

    Shop.objects.create(name="Test Shop", brand_name="Test", short_name="TS", primary_color="#C5A55A", default_ddd="43")
    sample = MessageIntentSample.objects.create(message=_inbound("Quero pão"), status=SampleStatus.PROPOSED)
    manager = User.objects.create_user("gerente", password="pass", is_staff=True)
    # O que o setup_groups dá ao Gerente sobre o storefront: ver e, aqui, até mudar.
    manager.user_permissions.add(*Permission.objects.filter(
        content_type__app_label="storefront", codename__in=["view_messageintentsample", "change_messageintentsample"],
    ))
    client = Client()
    client.login(username="gerente", password="pass")
    changelist = reverse("admin:storefront_messageintentsample_changelist")
    change = reverse("admin:storefront_messageintentsample_change", args=[sample.pk])

    assert client.get(changelist).status_code == 403  # view_* sozinho não abre o corpus
    assert client.get(change).status_code == 403

    manager.user_permissions.add(Permission.objects.get(codename="review_conversation_observations"))
    manager = User.objects.get(pk=manager.pk)  # limpa o cache de permissões
    client.force_login(manager)
    assert client.get(changelist).status_code == 200
    assert client.get(change).status_code == 200


# ── "Medir agora" ───────────────────────────────────────────────────────────

MEASURE_NOW_URL = "admin:storefront_intentpilotreport_measure_now"
SUBMIT = {"_form_submitted": "on"}  # o POST do diálogo do Unfold


def _measure_directives():
    from shopman.orderman.models import Directive

    from shopman.storefront.concierge.intent_pilot import MEASURE_TOPIC

    return Directive.objects.filter(topic=MEASURE_TOPIC)


@pytest.mark.django_db
def test_measure_now_queues_one_directive_for_the_worker(admin_client, categories, monkeypatch):
    from shopman.storefront.concierge import intent_pilot

    calls = []
    monkeypatch.setattr(intent_pilot, "maybe_measure", lambda **kw: calls.append(kw))
    _labeled("Vocês abrem domingo?", "hours_delivery", categories=categories)
    url = reverse(MEASURE_NOW_URL)

    response = admin_client.post(url, SUBMIT, follow=True)
    assert "Medição enfileirada. O placar aparece aqui em alguns minutos." in response.content.decode()
    directive = _measure_directives().get()
    assert directive.status == "queued"
    # Além do carimbo do fato, só quem pediu.
    assert carimbo(directive.payload)["actor_ref"].startswith("user:")
    assert conteudo(directive.payload) == {"requested_by": "admin"}
    assert calls == []  # nada roda na requisição: fica para o worker

    response = admin_client.post(url, SUBMIT, follow=True)
    assert "Já há uma medição na fila." in response.content.decode()
    assert _measure_directives().count() == 1  # pendente não duplica


@pytest.mark.django_db
def test_measure_now_without_gold_queues_nothing(admin_client, categories):
    response = admin_client.post(reverse(MEASURE_NOW_URL), SUBMIT, follow=True)
    assert "Nenhuma mensagem conferida ainda." in response.content.decode()
    assert not _measure_directives().exists()


@pytest.mark.django_db
def test_measure_handler_forces_the_measurement(monkeypatch):
    from shopman.orderman import registry

    from shopman.storefront.concierge import intent_pilot

    calls = []
    monkeypatch.setattr(
        intent_pilot, "maybe_measure",
        lambda **kw: calls.append(kw) or intent_pilot.Measurement(None, "medido"),
    )
    handler = registry.get_directive_handler(intent_pilot.MEASURE_TOPIC)
    handler.handle(message=SimpleNamespace(payload={"requested_by": "admin"}), ctx={})
    assert calls == [{"force": True}]


@pytest.mark.django_db
def test_measure_now_needs_the_observation_permission(categories):
    from django.contrib.auth.models import Permission

    Shop.objects.create(name="Test Shop", brand_name="Test", short_name="TS", primary_color="#C5A55A", default_ddd="43")
    _labeled("Vocês abrem domingo?", "hours_delivery", categories=categories)
    manager = User.objects.create_user("gerente", password="pass", is_staff=True)
    manager.user_permissions.add(Permission.objects.get(codename="view_intentpilotreport"))
    client = Client()
    client.force_login(manager)

    assert client.post(reverse(MEASURE_NOW_URL), SUBMIT).status_code == 403
    assert not _measure_directives().exists()

    manager.user_permissions.add(Permission.objects.get(codename="review_conversation_observations"))
    client.force_login(User.objects.get(pk=manager.pk))
    client.post(reverse(MEASURE_NOW_URL), SUBMIT)
    assert _measure_directives().count() == 1


@pytest.mark.django_db
def test_report_list_shows_who_was_left_out(admin_client, categories, settings, monkeypatch):
    from shopman.storefront.concierge import intent_pilot

    configure_ai("k", customer_text=False)
    configure_jev("k", customer_text=False)
    monkeypatch.setattr(intent_pilot, "MIN_LABELED_TO_MEASURE", 1)
    _labeled("Vocês abrem domingo?", "hours_delivery", categories=categories)
    intent_pilot.maybe_measure()
    page = admin_client.get(reverse("admin:storefront_intentpilotreport_changelist")).content.decode()
    assert "Fora do placar" in page and "llm" in page and "Medir agora" in page
