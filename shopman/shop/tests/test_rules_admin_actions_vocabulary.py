"""As ações do Admin de regras falam Pausar/Ativar, o par do vocabulário de operador.

O #448 fixou o léxico de visibilidade (Pausar/Ativar); as ações em lote do
`RuleConfigAdmin` ficaram dizendo "Desativar". Desativar não é um ato do
operador neste cadastro: a regra sai de circulação e pode voltar, então ela é
pausada, como no Admin de promoções e cupons.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.urls import reverse

from shopman.shop.models import RuleConfig, Shop

pytestmark = pytest.mark.django_db

CHANGELIST = "admin:shop_ruleconfig_changelist"


@pytest.fixture(autouse=True)
def shop():
    # Sem `Shop`, o `OnboardingMiddleware` manda todo o Admin para o cadastro da loja.
    return Shop.objects.create(name="Test Shop")


@pytest.fixture
def admin_client(client):
    user = User.objects.create_superuser("admin", "admin@test.com", "pass")
    client.force_login(user)
    client.user = user
    return client


def _regra(ref: str = "regra-teste") -> RuleConfig:
    return RuleConfig.objects.create(
        ref=ref,
        label=ref,
        rule_path="shopman.shop.rules.pricing.HappyHourRule",
        params={"discount_percent": 10, "start": "17:00", "end": "19:00"},
        priority=1,
    )


def _rotulos_das_acoes(response) -> list[str]:
    action_form = response.context["action_form"]
    return [str(label) for _name, label in action_form.fields["action"].choices]


def test_changelist_oferece_pausar_e_ativar_e_nao_desativar(admin_client):
    response = admin_client.get(reverse(CHANGELIST))

    assert response.status_code == 200
    rotulos = _rotulos_das_acoes(response)
    assert "Pausar regras selecionadas" in rotulos
    assert "Ativar regras selecionadas" in rotulos
    assert "Desativar regras selecionadas" not in rotulos


def test_pausar_desliga_a_regra_e_a_mensagem_diz_pausada(admin_client):
    regra = _regra()

    response = admin_client.post(
        reverse(CHANGELIST),
        {"action": "disable_rules", "_selected_action": [regra.pk]},
        follow=True,
    )

    assert response.status_code == 200
    regra.refresh_from_db()
    assert regra.enabled is False
    assert [str(m) for m in get_messages(response.wsgi_request)] == [
        "1 regra(s) pausada(s)."
    ]
