"""A Hora da Xepa vale das 16h30 às 17h, só no PDV, assim que a migração entra (DEV-2026-1653)."""

from __future__ import annotations

import json
from datetime import datetime
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.apps import apps
from django.core.cache import cache

from shopman.shop.models import Channel, FAQEntry, RuleConfig
from shopman.shop.modifiers import time_window_offer

pytestmark = pytest.mark.django_db
NAME = "shopman.shop.migrations.0159_xepa_na_ultima_meia_hora"
BRT = ZoneInfo("America/Sao_Paulo")


def _migration():
    assert find_spec(NAME) is not None, "falta a migração que põe a Hora da Xepa dentro do horário da casa"
    return import_module(NAME)


def _live(**window):
    rule = RuleConfig.objects.create(
        ref="happy_hour", rule_path="shopman.shop.rules.pricing.HappyHourRule", label="Hora da Xepa", enabled=True,
        params={"discount_percent": 25, **_migration().OLD, **window},
    )
    channels = [Channel.objects.create(ref=ref, name=ref, is_active=True) for ref in ("pdv", "web", "whatsapp", "ifood")]
    rule.channels.set(channels[:1])
    cache.clear()
    return rule


def _price(hour, minute, channel="pdv"):
    at = datetime(2026, 12, 29, hour, minute, tzinfo=BRT)
    with patch("django.utils.timezone.now", return_value=at):
        offer = time_window_offer(channel)
    return None if offer is None else offer.price_q(1200)


def test_vale_na_ultima_meia_hora_e_so_no_pdv(django_capture_on_commit_callbacks):
    migration, rule = _migration(), _live()
    # A leitura guarda a janela antiga no cache: a migração tem de derrubá-la.
    assert (_price(16, 45), _price(17, 40)) == (1200, 900)

    with django_capture_on_commit_callbacks(execute=True):
        migration.forwards(apps, None)

    assert [_price(16, 29), _price(16, 30), _price(16, 59), _price(17, 0), _price(17, 40)] == [1200, 900, 900, 1200, 1200]
    assert [_price(16, 45, channel) for channel in ("web", "whatsapp", "ifood")] == [None, None, None]
    rule.refresh_from_db()
    assert rule.params == {"discount_percent": 25, "start": "16:30", "end": "17:00"}
    assert rule.label == "Hora da Xepa"


def test_a_janela_que_a_casa_ja_mudou_fica(django_capture_on_commit_callbacks):
    migration, rule = _migration(), _live(start="17:00")
    # A resposta acompanha a janela: sem mudar a regra, não se publica horário que ela não cumpre.
    answer = "A Hora da Xepa vale das 17h30 às 18h, só no balcão."
    entry = FAQEntry.objects.create(question="Desconto?", answer=answer, is_published=False)
    with django_capture_on_commit_callbacks(execute=True):
        migration.forwards(apps, None)
    rule.refresh_from_db()
    entry.refresh_from_db()
    assert (rule.params["start"], rule.params["end"], entry.answer) == ("17:00", "18:00", answer)


@pytest.mark.parametrize(("before", "after"), [
    # A resposta que está no alpha (24/12/2026).
    ("Sim, a Hora da Xepa: das 17h30 às 18h, 25% de desconto, só no balcão da loja.",
     "Sim, a Hora da Xepa: das 16h30 às 17h, 25% de desconto, só no balcão da loja."),
    ("A Hora da Xepa vale das 17h30 às 18h, só no balcão.", "A Hora da Xepa vale das 16h30 às 17h, só no balcão."),
    ("O curso é das 17h30 às 18h.", "O curso é das 17h30 às 18h."),
])
def test_a_resposta_que_cita_a_xepa_diz_o_horario_novo(before, after):
    migration, _rule = _migration(), _live()
    entry = FAQEntry.objects.create(question="Vocês têm algum desconto no fim do dia?", answer=before, is_published=False)
    migration.forwards(apps, None)
    entry.refresh_from_db()
    assert (entry.answer, entry.is_published) == (after, False)


def test_o_banco_novo_nasce_com_a_mesma_janela():
    root = Path(__file__).resolve().parents[3]
    text = (root / "config/instances/nelson.json").read_text(encoding="utf-8")
    rules = json.dumps(json.loads(text), ensure_ascii=False)
    assert json.dumps({"discount_percent": 25, **_migration().NEW}) in rules
