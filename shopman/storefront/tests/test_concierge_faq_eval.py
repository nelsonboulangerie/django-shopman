"""O placar da resposta às perguntas frequentes (WP-18), pelo motor com o molde que cita o texto publicado."""

from __future__ import annotations

import pytest

from config.management.commands.apply_search_presence import PUBLIC_FAQ
from shopman.shop.models import FAQEntry
from shopman.storefront.concierge import faq_eval
from shopman.storefront.tests import test_concierge_engine as engine

surface = engine.surface
pytestmark = pytest.mark.django_db


@pytest.fixture
def faqs(surface):
    for entry in PUBLIC_FAQ:
        FAQEntry.objects.create(
            ref=entry["ref"], question=entry["question"], answer=entry["answer"],
            search_terms=entry["search_terms"], is_published=True, position=entry["position"],
        )
    return faq_eval.live_faq("whatsapp")


def _case(text, parts):
    return {"ref": "t", "text": text, "parts": parts, "source": "teste"}


def _read(text, parts, *reading):
    return {**_case(text, parts), "reading": list(reading)}


def test_a_faq_that_is_not_published_counts_as_none(surface):
    case = _read("o que é levain?", [["curated-o-que-e-fermentacao-natural"]], {"act": "ask_info", "topic": "levain"})
    report = faq_eval.run([case], channel_ref="whatsapp")
    assert report.rows[0].expected == [set()], "sem a FAQ publicada, a resposta certa é verificar"


def test_a_part_without_faq_must_be_flagged_to_count_as_full(faqs):
    case = _case("Qual o horário de vocês no sábado? E tem estacionamento?", [["hours"], []])
    silent = faq_eval.score(case, faq_eval.Answer(refs=["hours"], text="Abrimos das 7h."), live={"hours"})
    flagged = faq_eval.score(
        case, faq_eval.Answer(refs=["hours"], text="Abrimos das 7h.", uncovered="estacionamento"), live={"hours"},
    )
    assert silent.exact and not silent.covered, "calou o estacionamento"
    assert flagged.covered


def test_the_golden_set_is_well_formed():
    cases = faq_eval.load_golden()
    assert len(cases) >= 20
    assert all(isinstance(c["parts"], list) and all(isinstance(p, list) for p in c["parts"]) for c in cases)
    assert sum(c["source"] == "real" for c in cases) >= 7


def test_drafts_enter_only_the_test_and_stay_unpublished(surface):
    for entry in PUBLIC_FAQ:
        FAQEntry.objects.create(
            ref=entry["ref"], question=entry["question"], answer=entry["answer"],
            search_terms=entry["search_terms"], is_published=False, position=entry["position"],
        )
    case = _read("o que é levain?", [["curated-o-que-e-fermentacao-natural"]], {"act": "ask_info", "topic": "levain"})

    without = faq_eval.run([case], channel_ref="whatsapp")
    with_drafts = faq_eval.run([case], channel_ref="whatsapp", include_drafts=True)

    assert without.rows[0].expected == [set()], "sem a opção, rascunho não conta"
    assert with_drafts.rows[0].expected == [{"curated-o-que-e-fermentacao-natural"}], "com a opção, o rascunho conta"
    assert not FAQEntry.objects.filter(is_published=True).exists(), "nada foi publicado"
    from shopman.shop.models import Shop
    from shopman.storefront.presentation.public_information import search_public_faq

    assert not search_public_faq("levain", channel_ref="whatsapp", shop=Shop.load()), "o cliente não vê o rascunho"


def test_the_body_of_an_answer_never_picks_the_faq(surface):
    """A vizinha que respondia errado (produção, 21/11/2026): o corpo da resposta só desempata.

    "Até que horas" levava a encomenda ("24 horas de antecedência"), "me avise" levava as
    fotos ("nos avise antes"). Sem palavra na pergunta nem nos termos, não casa: vale o
    "vou verificar", que é melhor que a resposta de outra coisa.
    """
    from shopman.shop.models import Shop
    from shopman.storefront.presentation.public_information import search_public_faq

    FAQEntry.objects.create(ref="fotos", question="Posso tirar fotos na loja?", search_terms="",
                            answer="Na parte interna, pedimos que nos avise antes.", is_published=True)
    # A pergunta não repete a operacional da encomenda ("Posso encomendar para outro dia?"):
    # essa a FAQ pública já responde pela configuração, e a curada igual fica de fora (OC-31).
    FAQEntry.objects.create(ref="encomenda", question="Posso encomendar um pão especial?", search_terms="",
                            answer="Alguns pães precisam de 24 horas de antecedência.", is_published=True)
    shop = Shop.load()

    def refs(text):
        return [a.ref for a in search_public_faq(text, channel_ref="whatsapp", shop=shop)]

    assert "curated-fotos" not in refs("me avise")
    assert "curated-encomenda" not in refs("horas")
    assert refs("tirar fotos")[:1] == ["curated-fotos"], "a pergunta casa"
    assert "curated-encomenda" in refs("antecedência encomendar"), "a pergunta casa; o corpo só soma"


def test_closing_hours_are_the_hours_question(surface):
    from shopman.shop.models import Shop
    from shopman.storefront.presentation.public_information import search_public_faq

    shop = Shop.load()
    shop.opening_hours = {"monday": {"open": "09:00", "close": "18:00"}}
    shop.save(update_fields=["opening_hours"])
    FAQEntry.objects.create(ref="pao-pronto", question="A que horas cada pão fica pronto?", search_terms="",
                            answer="O croissant fica pronto às 9h.", is_published=True)

    found = search_public_faq("fecham horas", channel_ref="whatsapp", shop=shop)

    assert found[0].ref == "hours"


def test_the_scorecard_checks_that_the_text_says_what_was_asked(faqs):
    case = {"ref": "x", "text": "aceitam pix?", "parts": [["payment"]], "mentions": ["pix"]}
    said = faq_eval.score(case, faq_eval.Answer(refs=["payment"], text="Aceitamos Pix."), live={"payment"})
    silent = faq_eval.score(case, faq_eval.Answer(refs=["payment"], text="Fale com a gente."), live={"payment"})

    assert said.says is True and silent.says is False, "o ref certo não basta: o texto tem de dizer"
    assert faq_eval.score({**case, "mentions": []}, said.answer, live={"payment"}).says is None


# ── O5: a pergunta frequente pelo motor, com o molde que cita o texto publicado ─────────────────────────────


PET = "Pets são bem-vindos na área externa, na guia."


@pytest.fixture
def house_faqs(faqs):
    """As da casa e mais três: a do pet, e duas do horário em texto guardado (que nunca respondem)."""
    FAQEntry.objects.create(ref="posso-levar-meu-pet", question="Posso levar meu pet?", answer=PET,
                            search_terms="pet, pets, cachorro", is_published=True, position=50)
    FAQEntry.objects.create(ref="qual-o-horario-de-funcionamento", question="Qual o horário de funcionamento?",
                            answer="Abrimos todos os dias das 7h às 20h.", search_terms="horário, abre, fecha",
                            is_published=True, position=51)
    FAQEntry.objects.create(ref="voces-abrem-em-feriado", question="Vocês abrem em feriado?",
                            answer="Abrimos em todos os feriados.", search_terms="feriado, feriados",
                            is_published=True, position=52)
    return faq_eval.live_faq("whatsapp")


def test_the_engine_arm_cites_the_published_text_without_any_model(house_faqs):
    case = _read("Aceitam pets ai na padaria?", [["curated-posso-levar-meu-pet"]], {"act": "ask_info", "topic": "pet"})

    row = faq_eval.run([case], channel_ref="whatsapp").rows[0]

    assert row.exact and row.answer.refs == ["curated-posso-levar-meu-pet"]
    assert row.answer.text == PET  # o texto da casa, letra por letra


def test_the_engine_arm_answers_hours_only_by_the_house_clock(house_faqs):
    case = _read("Até qui horas vcs e", [["hours", "curated-qual-o-horario-de-funcionamento"]], {"act": "ask_hours"})
    row = faq_eval.run([case], channel_ref="whatsapp").rows[0]
    assert row.answer.refs == ["hours"]  # o molde do relógio, nunca a pergunta frequente do horário
    assert "7h" not in row.answer.text  # nunca o texto guardado
    # A loja do teste não tem horário cadastrado: o relógio não diz a hora, e a resposta segura em vez de "None".
    assert "None" not in row.answer.text and row.answer.error.startswith("segurada")


def test_the_knowledge_source_never_answers_hours_or_holidays(house_faqs):
    from shopman.storefront.presentation.public_information import PublicFAQKnowledge

    found = PublicFAQKnowledge().answers("horário de funcionamento feriado", channel_ref="whatsapp", limit=3)
    assert all(ref != "hours" for ref, _ in found)
    assert "curated-voces-abrem-em-feriado" not in {ref for ref, _ in found}
    assert "curated-qual-o-horario-de-funcionamento" not in {ref for ref, _ in found}


def test_the_engine_arm_verifies_what_no_published_faq_covers(house_faqs):
    case = _read("tem wi-fi pra cliente?", [[]], {"act": "ask_info", "topic": "wi-fi"})
    row = faq_eval.run([case], channel_ref="whatsapp").rows[0]
    assert row.answer.refs == []
    assert "wi" not in row.answer.text.lower()  # nada dito sobre o assunto que a casa não publicou


def test_every_golden_case_has_a_reading_for_the_engine_arm():
    from conversational_commerce.engine.acts import ACTS

    for case in faq_eval.load_golden():
        assert case["reading"], case["ref"]
        assert all(act["act"] in ACTS for act in case["reading"]), case["ref"]
