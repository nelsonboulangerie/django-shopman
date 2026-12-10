"""A voz do anúncio do seed fala de disponibilidade, nunca de sair do forno (#2801).

A regra da loja é "Disponível a partir das ..." para o produto, e o anúncio que a
casa escreve PARA o cliente não diz "saiu do forno" nem "pronto". O aceite falha
no main de antes porque o modelo do seed ainda tem o nome e o corpo antigos.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from config.management.commands.seed import Command
from shopman.shop.models import AnnouncementTemplate
from shopman.shop.services import campaign, marketing_ai

ROOT = Path(__file__).resolve().parents[3]
SEED = ROOT / "config" / "management" / "commands" / "seed.py"
OLD_BODY = '"body": "{{product_name}} acabou de sair do forno! {{price}} 🥖\\n{{link}}",'
NEW_BODY = '"body": "{{product_name}} disponível a partir das {{time}}! {{price}} 🥖\\n{{link}}",'
BODY = "{{product_name}} disponível a partir das {{time}}! {{price}} 🥖\n{{link}}"


def test_seed_template_says_disponivel_and_not_sair_do_forno():
    text = SEED.read_text(encoding="utf-8")

    assert OLD_BODY not in text
    assert NEW_BODY in text
    assert 'name="Lote disponível"' in text


def test_rendered_seed_body_has_no_readiness_or_oven_claim():
    rendered = campaign.render(
        BODY,
        {
            "product_name": "Baguete",
            "time": "10h",
            "price": "R$ 12,00",
            "link": "https://loja/p/baguete",
        },
    )

    assert rendered == "Baguete disponível a partir das 10h! R$ 12,00 🥖\nhttps://loja/p/baguete"
    assert "saiu do forno" not in rendered.lower()
    assert "pronto" not in rendered.lower()


def test_the_new_phrase_is_recognized_as_producao_concluida():
    assert "disponível a partir das" in marketing_ai._EVENT_PHRASES["Produção concluída"]


def test_new_phrase_is_accepted_with_event_and_time_facts():
    raw = json.dumps({
        "body": "Croissant disponível a partir das 10h!",
        "hashtags": [],
        "used_fact_ids": ["product_name", "event_type", "time"],
        "warnings": [],
    })
    facts = (
        marketing_ai.Fact("product_name", "Produto", "Croissant"),
        marketing_ai.Fact("event_type", "Ocasião", "Produção concluída"),
        marketing_ai.Fact("time", "Horário", "10h"),
    )

    body, *_ = marketing_ai.validate_output(raw, facts=facts)

    assert body == "Croissant disponível a partir das 10h!"


def test_canonical_phrase_accepts_a_call_to_action():
    raw = json.dumps({
        "body": "Croissant disponível a partir das 10h! Peça o seu.",
        "hashtags": [],
        "used_fact_ids": ["product_name", "event_type", "time"],
        "warnings": [],
    })
    facts = (
        marketing_ai.Fact("product_name", "Produto", "Croissant"),
        marketing_ai.Fact("event_type", "Ocasião", "Produção concluída"),
        marketing_ai.Fact("time", "Horário", "10h"),
    )

    body, *_ = marketing_ai.validate_output(raw, facts=facts)

    assert body == "Croissant disponível a partir das 10h! Peça o seu."


@pytest.mark.parametrize(
    "body",
    [
        "Croissant disponível amanhã às 10h.",
        "Croissant disponível a partir das 10h desde ontem.",
        "Croissant ontem disponível a partir das 10h.",
        "Croissant disponível a partir das 10h na véspera.",
        "Croissant disponível a partir das 10h! Peça ontem.",
        "Croissant disponível a partir das 10h! Peça em janeiro.",
        "Croissant disponível a partir das 10h! Peça o artesanal.",
        "Croissant disponível a partir das 10h! Peça o ремесленный.",
        "Croissant disponível a partir das 10h! Peça o 💯.",
    ],
)
def test_invented_date_is_not_authorized_by_event_and_time(body):
    raw = json.dumps({
        "body": body,
        "hashtags": [],
        "used_fact_ids": ["product_name", "event_type", "time"],
        "warnings": [],
    })
    facts = (
        marketing_ai.Fact("product_name", "Produto", "Croissant"),
        marketing_ai.Fact("event_type", "Ocasião", "Produção concluída"),
        marketing_ai.Fact("time", "Horário", "10h"),
    )

    with pytest.raises(marketing_ai.MarketingAIError) as raised:
        marketing_ai.validate_output(raw, facts=facts)

    assert raised.value.code == "ai_unverified_availability"


@pytest.mark.django_db
def test_seed_replaces_the_old_template_without_orphan():
    old = AnnouncementTemplate.objects.create(
        name="Saiu do forno",
        body="{{product_name}} acabou de sair do forno! {{price}} 🥖\n{{link}}",
    )

    Command()._seed_campaigns()

    assert not AnnouncementTemplate.objects.filter(pk=old.pk).exists()
    assert AnnouncementTemplate.objects.filter(name="Lote disponível").count() == 1
