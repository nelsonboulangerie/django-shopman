"""O horário que a Nice diz sai do calendário vivo da casa, nunca de texto fixo (#3709).

Palavra do dono (29/11/2026): "O problema é que isso é dinamico, pode ter feriados, ferias coletivas,
etc... Não seria mais adequado beber em uma fonta mais atual que a FAQ, nesse caso? É um dado
dinâmico... nada estático...".

A fonte é a MESMA que recusa a entrega em dia fechado (``business_calendar``): o horário da ``Shop``,
os fechamentos cadastrados em ``closed_dates`` (feriado, férias coletivas) e a próxima abertura. Estes
testes vão do calendário à frase: o fato do relógio (``ShopmanClock.business_hours``), o molde que o
movimento ``inform`` escolhe por ele, e a frase da Nice com os formatadores dela. E a resposta de horário
da FAQ (o caminho de hoje) avisa o fechamento cadastrado, para a grade semanal nunca desmentir o dia.

Nenhum feriado é inventado aqui: cada um é cadastrado pelo teste, como o gestor cadastra no Admin.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from conversational_commerce.engine.moves.inform import hours_template
from conversational_commerce.ports import TrustedContext
from conversational_commerce.reply import PartSpec, compose
from conversational_commerce.reply.evidence import Evidence

from shopman.shop.conversational.clock import ShopmanClock
from shopman.shop.conversational.store import instant
from shopman.shop.models import Channel, Shop
from shopman.storefront.concierge import turn_framework

pytestmark = pytest.mark.django_db

SP = ZoneInfo("America/Sao_Paulo")
CTX = TrustedContext(tenant="t", environment="test", subject="conversation:1")
OPEN_MONDAY_TO_SATURDAY = {day: {"open": "09:00", "close": "18:00"}
                           for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday")}
HOLIDAY = {"date": "2026-12-03", "label": "Feriado municipal"}  # uma quinta
VACATION = {"from": "2026-12-07", "to": "2026-12-12", "label": "Férias coletivas"}  # segunda a sábado


def _at(day: int, hour: int) -> datetime:
    return datetime(2026, 12, day, hour, 0, tzinfo=SP)


@pytest.fixture
def shop():
    Channel.objects.create(ref="whatsapp", name="WhatsApp", config={"payment": {"method": ["pix", "card"]}})
    return Shop.objects.create(name="Calendário", timezone="America/Sao_Paulo", opening_hours=OPEN_MONDAY_TO_SATURDAY)


def _register(shop, *closures):
    shop.defaults = {**(shop.defaults or {}), "closed_dates": list(closures)}
    shop.save()


def _nice_says(monkeypatch, when: datetime) -> tuple[str, str]:
    """A Nice, no instante ``when``, responde "que horas vocês abrem?": (molde, frase)."""
    monkeypatch.setattr("django.utils.timezone.now", lambda: when)
    at = instant(when)
    fact = ShopmanClock(CTX).business_hours(at)
    template_id = hours_template(fact)
    templates = turn_framework.nice_templates()
    slots = templates[template_id].slots
    composed = compose(specs=[PartSpec("inform", template_id, dict.fromkeys(slots, ("fact", "hours")))],
                       templates=templates, evidence=Evidence(now=at, facts={"hours": fact}),
                       formatters=turn_framework.nice_formatters(), decision_id="d-1",
                       record={"id": "rec-1", "tenant": "t", "environment": "test", "trace_id": "trace-1",
                               "occurred_at": at, "episode_id": "ep-1"},
                       voice=frozenset(templates))
    assert composed.text is not None, composed.verification.findings
    return template_id, composed.text


def test_a_normal_day_says_the_hours_of_today(shop, monkeypatch):
    template_id, text = _nice_says(monkeypatch, _at(2, 10))  # quarta, 10h
    assert template_id == "inform.hours"
    assert text == "Estamos abertos agora, das 9h às 18h."


def test_before_opening_says_when_it_opens_today(shop, monkeypatch):
    assert _nice_says(monkeypatch, _at(2, 7)) == ("inform.hours_closed", "Fechado agora. Abrimos hoje às 9h.")


def test_on_sunday_the_shop_is_closed_and_opens_on_monday(shop, monkeypatch):
    template_id, text = _nice_says(monkeypatch, _at(6, 10))  # domingo
    assert template_id == "inform.hours_closed"
    assert text == "Fechado agora. Abrimos amanhã às 9h."


def test_a_registered_holiday_tomorrow_is_said_while_open_today(shop, monkeypatch):
    _register(shop, HOLIDAY)
    template_id, text = _nice_says(monkeypatch, _at(2, 10))  # quarta, véspera do feriado
    assert template_id == "inform.hours_closure_ahead"
    assert text == "Estamos abertos agora, das 9h às 18h. Não abrimos amanhã, 03/12 (Feriado municipal)."


def test_on_the_registered_holiday_the_shop_says_why_and_when_it_opens(shop, monkeypatch):
    _register(shop, HOLIDAY)
    template_id, text = _nice_says(monkeypatch, _at(3, 10))  # o feriado, uma quinta de expediente
    assert template_id == "inform.hours_closed_for"
    assert text == "Fechado agora. Não abrimos hoje (Feriado municipal). Abrimos amanhã às 9h."


def test_collective_vacation_ahead_skips_the_week_with_the_date_of_the_reopening(shop, monkeypatch):
    _register(shop, VACATION)
    template_id, text = _nice_says(monkeypatch, _at(6, 10))  # o domingo antes das férias
    assert template_id == "inform.hours_closed_for"
    assert text == "Fechado agora. Não abrimos de 07/12 a 12/12 (Férias coletivas). Abrimos seg. 14/12 às 9h."


def test_during_collective_vacation_the_shop_says_until_when(shop, monkeypatch):
    _register(shop, VACATION)
    assert _nice_says(monkeypatch, _at(9, 10)) == (
        "inform.hours_closed_for",
        "Fechado agora. Não abrimos até 12/12 (Férias coletivas). Abrimos seg. 14/12 às 9h.",
    )


def test_a_closure_after_the_next_opening_does_not_hide_the_opening(shop, monkeypatch):
    """Domingo, com o feriado na quinta: a segunda abre normalmente, e é isso que se diz."""
    _register(shop, HOLIDAY)
    assert _nice_says(monkeypatch, _at(6, 10)) == ("inform.hours_closed", "Fechado agora. Abrimos amanhã às 9h.")


def test_a_closure_without_label_says_only_the_day(shop, monkeypatch):
    _register(shop, {"date": "2026-12-03"})
    assert _nice_says(monkeypatch, _at(2, 10))[1] == "Estamos abertos agora, das 9h às 18h. Não abrimos amanhã, 03/12."


def test_changing_the_hours_in_the_shop_changes_the_answer(shop, monkeypatch):
    """Nada de texto fixo: a frase muda quando o gestor muda o horário."""
    shop.opening_hours = {**OPEN_MONDAY_TO_SATURDAY, "wednesday": {"open": "07:30", "close": "13:00"}}
    shop.save()
    assert _nice_says(monkeypatch, _at(2, 10))[1] == "Estamos abertos agora, das 7h30 às 13h."


def test_no_hours_template_has_a_fixed_hour():
    for template_id, template in turn_framework.nice_templates().items():
        if template_id.startswith("inform.hours"):
            assert not any(char.isdigit() for char in template.text), template.text


# ── o caminho de hoje: a resposta de horário da FAQ ─────────────────────────────────────


def _faq_hours(monkeypatch, when: datetime) -> str:
    from shopman.storefront.presentation.public_information import build_public_faq

    monkeypatch.setattr("django.utils.timezone.now", lambda: when)
    items = build_public_faq(channel_ref="whatsapp", shop=Shop.load())
    return next(item.answer for item in items if item.ref == "hours")


def test_the_faq_hours_answer_warns_the_registered_holiday(shop, monkeypatch):
    _register(shop, HOLIDAY)
    answer = _faq_hours(monkeypatch, _at(2, 10))
    assert answer.endswith("Não abrimos amanhã, 03/12 (Feriado municipal).")


def test_the_faq_hours_answer_warns_the_collective_vacation(shop, monkeypatch):
    _register(shop, VACATION)
    assert _faq_hours(monkeypatch, _at(9, 10)).endswith("Não abrimos até 12/12 (Férias coletivas).")


def test_without_a_registered_closure_the_faq_answer_has_no_warning(shop, monkeypatch):
    assert "Não abrimos" not in _faq_hours(monkeypatch, _at(2, 10))


# ── a curada que repete o calendário (OC-31, estendida em #3709) ─────────────────────────


def _publish(question: str, answer: str):
    from shopman.shop.models import FAQEntry

    return FAQEntry.objects.create(question=question, answer=answer, is_published=True)


def _search(monkeypatch, when: datetime, text: str):
    from shopman.storefront.concierge.tools import _public_search_terms
    from shopman.storefront.presentation.public_information import search_public_faq

    monkeypatch.setattr("django.utils.timezone.now", lambda: when)
    return search_public_faq(" ".join(_public_search_terms(text)), channel_ref="whatsapp", shop=Shop.load(), limit=1)


def test_the_holiday_question_gets_the_live_calendar_not_the_published_fixed_text(shop, monkeypatch):
    """Produção, 29/11: "Vocês abrem em feriado?" publicada com texto fixo ("Normalmente não...")."""
    _publish("Vocês abrem em feriado?", "Normalmente não. Em alguns feriados abrimos em horário reduzido.")
    _register(shop, HOLIDAY)
    found = _search(monkeypatch, _at(2, 10), "vocês abrem no feriado?")
    assert [item.ref for item in found] == ["hours"]
    assert found[0].answer.endswith("Não abrimos amanhã, 03/12 (Feriado municipal).")


def test_a_curated_question_about_the_shop_hours_repeats_the_configuration(shop):
    entry = _publish("Vocês abrem em feriado?", "Normalmente não.")
    assert entry.repeated_operational_question == "Quais são os horários de funcionamento?"
    assert _publish("Qual o horário de funcionamento?", "Das 9h às 18h.").repeated_operational_question


@pytest.mark.parametrize("question", ["A que horas cada pão fica pronto?", "Até que horas posso pedir para hoje?",
                                      "Como faço para fechar o pedido?"])
def test_other_questions_with_hours_words_are_another_subject(shop, monkeypatch, question):
    from shopman.storefront.presentation.public_information import build_public_faq

    entry = _publish(question, "Resposta curada.")
    assert entry.repeated_operational_question == ""
    monkeypatch.setattr("django.utils.timezone.now", lambda: _at(2, 10))
    assert f"curated-{entry.ref}" in {item.ref for item in build_public_faq(channel_ref="whatsapp", shop=Shop.load())}


# ── O dia perguntado ("abrem domingo?") ─────────────────────────────────────────────────────────────────
# Coordenação, 02/12/2026: "Estamos abertos agora, das 9h às 18h." não diz se abre domingo. O dia perguntado
# é outro fato do mesmo calendário vivo (``ShopmanClock.hours_on``), com moldes próprios.


def _nice_says_on(monkeypatch, when: datetime, day: str) -> tuple[str, str]:
    """A Nice, no instante ``when``, responde "abrem <day>?": (molde, frase)."""
    from conversational_commerce.engine.moves.inform import hours_on_template

    monkeypatch.setattr("django.utils.timezone.now", lambda: when)
    at = instant(when)
    key = f"hours_on.{day}"
    fact = ShopmanClock(CTX).hours_on(day)
    template_id = hours_on_template(fact)
    templates = turn_framework.nice_templates()
    slots = templates[template_id].slots
    composed = compose(specs=[PartSpec("inform", template_id, dict.fromkeys(slots, ("fact", key)))],
                       templates=templates, evidence=Evidence(now=at, facts={key: fact}),
                       formatters=turn_framework.nice_formatters(), decision_id="d-1",
                       record={"id": "rec-1", "tenant": "t", "environment": "test", "trace_id": "trace-1",
                               "occurred_at": at, "episode_id": "ep-1"},
                       voice=frozenset(templates))
    assert composed.text is not None, composed.verification.findings
    return template_id, composed.text


def test_asked_about_sunday_on_a_wednesday_the_shop_says_it_does_not_open_and_when_it_does(shop, monkeypatch):
    assert _nice_says_on(monkeypatch, _at(2, 10), "2026-12-06") == (
        "inform.hours_on_closed", "Não abrimos no domingo, 6/12. Abrimos na segunda, 7/12, às 9h.")


def test_asked_about_a_working_day_the_shop_says_the_hours_of_that_day(shop, monkeypatch):
    assert _nice_says_on(monkeypatch, _at(2, 10), "2026-12-04") == (
        "inform.hours_on", "Abrimos na sexta, 4/12, das 9h às 18h.")


def test_asked_about_a_registered_holiday_the_shop_says_why_and_when_it_opens(shop, monkeypatch):
    _register(shop, HOLIDAY)
    assert _nice_says_on(monkeypatch, _at(2, 10), "2026-12-03") == (
        "inform.hours_on_closed_for", "Não abrimos amanhã, 3/12 (Feriado municipal). Abrimos na sexta, 4/12, às 9h.")
