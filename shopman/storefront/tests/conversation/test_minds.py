"""A borda da IA: o que se pede a ela, de onde vêm modelo e modo, e o que fica de fora quando ela falha."""

from __future__ import annotations

import json
import traceback
from types import SimpleNamespace

import pytest

from shopman.shop.conversational.kernel.ears import REVIEW
from shopman.shop.conversational.kernel.model import INSTRUCTION
from shopman.shop.models import AIConnection
from shopman.storefront.conversation import minds
from shopman.storefront.tests.conversation._phone import VOICE

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]
CUT = '{"lines": []}'
REAL = minds.think        # o ``phone`` põe o roteiro no lugar


@pytest.fixture
def provider(phone, world, monkeypatch):
    """O provedor falso, no lugar do SDK; a conexão e as rotas são as da loja."""
    monkeypatch.setattr(minds, "think", REAL)
    connection = AIConnection(ref="deepseek", name="DeepSeek", base_url="https://api.deepseek.com/anthropic", model="deepseek-flash",
                              customer_text_approved=True)
    connection.set_api_key("chave-de-mentira")
    connection.save()
    world.shop.ai_routes = {"conversation": {"connection": "deepseek", "thinking": {"type": "disabled"}, "voice": VOICE}, "conversation_review": {"connection": "deepseek"},
                            "conversation_second": {"connection": "deepseek", "model": "deepseek-v4-pro", "thinking": {"type": "disabled"}}}
    world.shop.save()
    seen, answers = [], []

    class Sdk:
        def __init__(self, **options):
            self.options, self.messages = options, self

        def create(self, **request):
            seen.append({**request, "options": self.options})
            said = answers.pop(0)
            if isinstance(said, Exception):
                raise said
            return SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking="hum"), SimpleNamespace(type="text", text=said)],
                                   stop_reason="max_tokens" if said == CUT else "end_turn",
                                   usage=SimpleNamespace(input_tokens=1000, output_tokens=10))
    monkeypatch.setattr("anthropic.Anthropic", Sdk)
    return SimpleNamespace(seen=seen, answers=answers, connection=connection)


def test_each_role_asks_as_it_was_measured(phone, provider):
    provider.answers += [f"```json\n{json.dumps({'lines': ['Oi!']})}\n```", json.dumps({"lines": [{"line": 0, "approved": True, "why": ""}]})]
    assert phone.says("oi").startswith("Oi!")
    step, review = provider.seen
    system, form = step["system"].split(f"\n\n{minds.FORM}\n")
    assert system == f"{INSTRUCTION}\n## VOZ\n\n{VOICE}" and "anyOf" in json.loads(form)        # a voz da loja, e nada além dela
    assert json.loads(step["messages"][0]["content"])["said"] == ["oi"] and "output_config" not in step
    assert (step["model"], step["thinking"], step["max_tokens"]) == ("deepseek-flash", {"type": "disabled"}, 6000)
    assert ("thinking" not in review, review["max_tokens"]) == (True, 2000) and review["system"].startswith(REVIEW)
    assert step["options"]["timeout"] == minds.CALL_S and step["options"]["max_retries"] == 0
    assert [(one["stage"], one["calls"]) for one in phone.replies[-1].usage["calls"]] == [("conversation", 1), ("conversation_review", 1)]


def test_the_second_reader_is_another_model(phone, provider):
    provider.answers += ["{}"]
    assert minds.think("conversation_second", None)("leia", "sim", {"type": "object"}) == {}
    assert (provider.seen[0]["model"], provider.seen[0]["thinking"]["type"]) == ("deepseek-v4-pro", "disabled")


def test_the_two_who_read_the_yes_are_never_the_same_model(phone, provider):
    phone.world.shop.ai_routes = {"default": {"connection": "deepseek"}, "conversation": {"voice": VOICE}}
    phone.world.shop.save()
    phone.says("oi")
    assert phone.talk.state == "handoff" and not provider.seen
    with pytest.raises(minds.NotReady, match="mesmo modelo"):
        minds.think(minds.SECOND, None)


@pytest.mark.parametrize("answer", ["isto não é json: 43 99999-8888", CUT, RuntimeError("corpo com 43 99999-8888")])
def test_a_failure_says_only_the_kind_of_error(phone, provider, answer):
    provider.answers.append(answer)
    with pytest.raises(minds.Failed) as caught:
        minds.think("conversation", None)("instrução", "material", {"type": "object"})
    assert "99999" not in "".join(traceback.format_exception(caught.value)) and caught.value.__context__ is None


def test_an_http_error_keeps_its_code(phone, provider):
    error = RuntimeError("corpo")
    error.status_code = 429
    provider.answers.append(error)
    with pytest.raises(minds.Failed, match="RuntimeError 429"):
        minds.think("conversation", None)("instrução", "material", {"type": "object"})


def test_without_ai_the_team_has_the_talk(phone, provider):
    AIConnection.objects.update(is_active=False)
    phone.says("oi")
    assert phone.talk.state == "handoff" and not provider.seen
    AIConnection.objects.update(is_active=True, customer_text_approved=False)
    with pytest.raises(minds.NotReady, match="não está liberada"):
        minds.think("conversation", None)
