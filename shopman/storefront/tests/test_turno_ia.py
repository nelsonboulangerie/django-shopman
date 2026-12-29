"""A IA do turno (DEV-2026-1817): uma porta só, sem dado pessoal, e com a falha anotada."""
from importlib.util import find_spec
from types import SimpleNamespace

import pytest

from shopman.storefront.tests.test_concierge_engine import conversation, ctx, customer, surface  # noqa: F401 - fixtures

pytestmark = pytest.mark.django_db


def test_a_ultima_porta_antes_da_ia_cobre_o_que_e_pessoal_e_a_falha_fica_anotada(ctx, monkeypatch):  # noqa: F811
    asked, house = [], "Rua da Casa, 12 - Centro, (43) 3323-1997, casa@example.com, CEP 86010-100"
    assert find_spec("shopman.storefront.concierge.turn_mind"), "a IA do turno ainda não mora no repositório"
    from shopman.shop import ai
    from shopman.shop.conversational.turn import Request
    from shopman.shop.models import Shop
    from shopman.storefront.concierge.turn_mind import Mind
    from shopman.storefront.concierge.turn_veil import Veil

    def create(**request):
        asked.append(request)
        return SimpleNamespace(stop_reason="end_turn" if len(asked) == 1 else "max_tokens", usage=None, content=[SimpleNamespace(type="text", text="{}")])

    monkeypatch.setattr(ai, "anthropic_client", lambda purpose, **how: (SimpleNamespace(messages=SimpleNamespace(create=create)), "ia"))
    Shop.objects.update(route="Rua da Casa", street_number="12", phone="554333231997", email="casa@example.com", postal_code="86010-100")
    veil = Veil()
    veil.hide_talk(["moro na Rua Santos, 350"])
    mind = Mind(ctx.conversation, veil)
    request = Request(system=f"Fixo: Rua Santos, 350, loja@example.com. A loja: {house}. Ele: Rua da Casa, 125, (43) 3323-19975", user="Sacola: 1 Pão (avisar (43) 99912-3456), rua santos, 350, CPF 123.456.789-09, dia 2026-12-29")
    assert (mind(request), mind(request), mind.failures) == ("{}", "", ["max_tokens"])
    assert asked[0]["messages"][0]["content"] == "Sacola: 1 Pão (avisar [dado omitido]), [dado omitido], CPF [dado omitido], dia 2026-12-29"
    assert (fixed := asked[0]["system"][0]["text"]).startswith("Fixo: [dado omitido]") and "loja@" not in fixed  # sistema_cobre_dados_conhecidos
    assert house in fixed and "125" not in fixed and "19975" not in fixed  # o que a casa publica dela fica; o parecido, do cliente, não
