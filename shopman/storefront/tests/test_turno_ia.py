"""A IA do turno (DEV-2026-1817): uma porta só, sem dado pessoal, e com a falha anotada."""
from datetime import timedelta
from importlib.util import find_spec
from types import SimpleNamespace

import pytest
from django.utils import timezone

from shopman.storefront.tests.test_concierge_engine import conversation, ctx, customer, surface  # noqa: F401 - fixtures

pytestmark = pytest.mark.django_db


def test_a_ultima_porta_antes_da_ia_cobre_o_que_e_pessoal_e_a_falha_fica_anotada(ctx, monkeypatch):  # noqa: F811
    asked = []
    assert find_spec("shopman.storefront.concierge.turn_mind"), "a IA do turno ainda não mora no repositório"
    from shopman.shop import ai
    from shopman.shop.conversational.turn import Request
    from shopman.storefront.concierge.turn_mind import Mind
    from shopman.storefront.concierge.turn_veil import Veil

    def create(**request):
        asked.append(request)
        return SimpleNamespace(stop_reason="end_turn" if len(asked) == 1 else "max_tokens", usage=None, content=[SimpleNamespace(type="text", text="{}")])

    waited = []
    monkeypatch.setattr(ai, "anthropic_client", lambda purpose, **how: waited.append(how) or (SimpleNamespace(messages=SimpleNamespace(create=create)), "ia"))
    ctx.conversation.claim_until = timezone.now() + timedelta(seconds=55)
    veil = Veil()
    veil.hide("moro na Rua Santos, 350")
    mind = Mind(ctx.conversation, veil)
    request = Request(system="fixo", user="Sacola: 1 Pão (avisar (43) 99912-3456), rua santos, 350, CPF 123.456.789-09, dia 2026-12-29")
    assert (mind(request), mind(request), mind.failures) == ("{}", "", ["max_tokens"])
    assert asked[0]["messages"][0]["content"] == "Sacola: 1 Pão (avisar [número 1]), [endereço 1], CPF [número 2], dia 2026-12-29"
    assert waited[0]["max_retries"] == 1 and 19 < waited[0]["timeout"] <= 20  # as duas tentativas cabem antes de a posse acabar
    ctx.conversation.claim_until = timezone.now() + timedelta(seconds=10)
    assert (mind(request), len(asked), mind.failures[-1]) == ("", 2, "turn_deadline")


def test_quanto_se_espera_pela_ia_e_da_rota_e_nunca_passa_do_que_resta(monkeypatch):
    import anthropic

    from shopman.shop import ai
    from shopman.shop.models import Shop
    from shopman.shop.tests.ai_support import configure_ai

    built = []
    monkeypatch.setattr(anthropic, "Anthropic", lambda **how: built.append(how.get("timeout")) or SimpleNamespace(messages=None))
    ref = configure_ai("k", model="m").ref
    ai.anthropic_client("concierge_turn")
    ai.anthropic_client("concierge_turn", timeout=7)
    shop = Shop.load() or Shop(name="Loja")
    shop.ai_routes = {"concierge_turn": {"connection": ref, "wait_s": 30}}
    shop.save()
    ai.anthropic_client("concierge_turn", timeout=90)
    ai.anthropic_client("copy")
    assert built == [ai.WAIT_S["concierge_turn"], 7, 30, None]
