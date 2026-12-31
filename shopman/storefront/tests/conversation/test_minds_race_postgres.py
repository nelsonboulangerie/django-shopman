"""As chamadas da IA e o banco, com conexões de verdade: enquanto ela pensa, a conversa não segura nenhuma. Só se vê no Postgres."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import psycopg
import pytest
from django.db import connection

from shopman.shop.attribute_defaults import ensure_definitions
from shopman.shop.models import AIConnection, AiInvocation, AiSpendDay
from shopman.storefront.conversation import minds
from shopman.storefront.tests.conversation._phone import VOICE

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("service_hours_clock"),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Exige conexões independentes no PostgreSQL"),
]
REAL = minds.think


@pytest.fixture(autouse=True)
def _the_attributes_of_the_house(db):
    ensure_definitions()


def _open() -> list[str]:
    """As conexões deste banco, fora a que pergunta. A que se fechou agora ainda aparece por um instante."""
    house = connection.settings_dict        # direto, fora do Django: a conexão nova dele abre outras
    with psycopg.connect(dbname=house["NAME"], user=house["USER"], password=house["PASSWORD"], host=house["HOST"], port=house["PORT"],
                         autocommit=True) as watch:
        for _ in range(100):
            left = watch.execute("SELECT state || ': ' || query FROM pg_stat_activity WHERE datname = current_database()"
                                 " AND query NOT LIKE '%pg_stat_activity%'").fetchall()
            if not left:
                break
            time.sleep(0.02)
        return left


def test_no_connection_is_held_while_the_ai_thinks(phone, world, monkeypatch):
    monkeypatch.setattr(minds, "think", REAL)
    house = AIConnection(ref="deepseek", name="DeepSeek", base_url="https://api.deepseek.com/anthropic", model="deepseek-flash", customer_text_approved=True)
    house.set_api_key("chave-de-mentira")
    house.save()
    world.shop.ai_routes = {"default": {"connection": "deepseek"}, "conversation": {"connection": "deepseek", "voice": VOICE},
                            "conversation_second": {"connection": "deepseek", "model": "deepseek-v4-pro"}}
    world.shop.save()
    held, together = [], threading.Barrier(3)

    class Sdk:
        def __init__(self, **_options):
            self.messages = self

        def create(self, **request):
            asked = json.loads(request["messages"][0]["content"])
            if "lines" in asked:
                together.wait(timeout=10)        # as três frases no ar ao mesmo tempo
                held.append(_open())
                said = {"lines": [{"line": int(at), "approved": True, "why": ""} for at in asked["lines"]]}
            else:
                held.append(_open())
                said = {"lines": ["Oi!", "Tudo bem?", "Que bom."]}
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(said))], stop_reason="end_turn",
                                   usage=SimpleNamespace(input_tokens=1000, output_tokens=10))
    monkeypatch.setattr("anthropic.Anthropic", Sdk)
    heard = phone.says("oi")
    assert "Que bom." in heard and held == [[]] * 4, held        # quem escreve, e as três frases juntas
    assert AiInvocation.objects.filter(purpose="conversation_review", outcome="ok").count() == 3
    assert AiSpendDay.objects.get(scope="conversation_review").reserved_usd_micros == 0
    connection.close()
    assert _open() == []        # e no fim, cada linha fechou a sua
