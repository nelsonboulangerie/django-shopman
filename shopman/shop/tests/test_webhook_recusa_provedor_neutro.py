"""Lacuna da #4328: o nome do provedor vindo da rota não fura o vocabulário do sino.

O contrato da DEV-2026-230 manda, para provedor fora da tabela, usar o nome que veio na rota e, ao
mesmo tempo, proíbe token (com webhook, servidor, api e payload) em qualquer texto do sino. Uma rota
futura com conversor (``api/webhooks/<slug:provider>/hooks/``) pode receber ``token`` como provedor.
As duas regras convivem sem perder o fato: o sino troca o nome que colide com o vocabulário por um
rótulo neutro, e o aviso do Admin continua nomeando o provedor que veio na rota.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.http import JsonResponse
from django.test import override_settings
from django.urls import include, path
from django.views.decorators.csrf import csrf_exempt

pytestmark = pytest.mark.django_db

CONDICAO = "webhook_rejection_series"
PROIBIDAS = ("\u2014", "webhook", "servidor", "api", "token", "payload")


@csrf_exempt
def _recusa(request, provider):
    return JsonResponse({"detail": "Não autorizado"}, status=401)


urlpatterns = [
    path("api/webhooks/<slug:provider>/hooks/", _recusa),
    path("", include("config.urls")),
]


@pytest.fixture(autouse=True)
def ambiente(settings):
    settings.DEBUG = False
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def gerente():
    user = get_user_model().objects.create_user("gina", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))
    return user


def test_provedor_token_na_rota_nao_poe_jargao_no_sino(client, gerente):
    from shopman.backstage.models import OperatorAlert
    from shopman.shop.models import UserNotification

    with override_settings(ROOT_URLCONF=__name__):
        for _ in range(5):
            resposta = client.post(
                "/api/webhooks/token/hooks/", data="{}", content_type="application/json"
            )
            assert resposta.status_code == 401

    assert OperatorAlert.objects.filter(
        type="webhook_failed", message__startswith="Webhook token falhou (recusa em série): "
    ).count() == 1

    sino = UserNotification.objects.get(source_condition=CONDICAO, source_ref="webhook:token", user=gerente)
    assert sino.title.endswith(": o sistema parou de receber")
    texto = f"{sino.title} {sino.message}".casefold()
    for palavra in PROIBIDAS:
        assert palavra not in texto, f"{palavra!r} no sino: {sino.title} | {sino.message}"


@pytest.mark.parametrize("nome", ["token", "api", "webhook", "payload", "servidor", "token-pix"])
def test_nome_fora_da_tabela_que_o_sino_proibe_vira_rotulo_neutro(nome):
    from shopman.shop.services import webhook_rejection_alerts

    rotulo, _acao = webhook_rejection_alerts.provider_text(nome)
    assert rotulo == "um provedor"
    texto = rotulo.casefold()
    for palavra in PROIBIDAS:
        assert palavra not in texto, f"{palavra!r} no rótulo de {nome!r}: {rotulo!r}"


def test_provedor_conhecido_mantem_o_rotulo_da_tabela():
    from shopman.shop.services import webhook_rejection_alerts

    assert webhook_rejection_alerts.provider_text("efi")[0] == "Pix da Efí"
