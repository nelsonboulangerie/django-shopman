"""O servidor diz ao balcão as origens que ele aceita, e a lista segue o endereço do sistema (#5602, DEV-2026-1542)."""

from __future__ import annotations

import pytest
from shopman.cashman.models import Terminal

from shopman.backstage.models import PrintAgentCredential

pytestmark = pytest.mark.django_db

ORIGINS = "/api/v1/backstage/print-agent/origins/"


def _bearer() -> dict:
    terminal = Terminal.objects.create(ref="pdv-main", label="PDV principal")
    _credential, token = PrintAgentCredential.issue(terminal=terminal, label="relay")
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


def test_o_endereco_novo_do_sistema_chega_ao_balcao_sem_reinstalar(client, settings):
    bearer = _bearer()
    settings.SHOPMAN_POS_BASE_URL = "https://pdv.boulangerie.com.br"
    antes = client.get(ORIGINS, **bearer)
    assert antes.status_code == 200, "o balcão só ganha origem nova reinstalando"
    assert {"https://pdv.boulangerie.com.br"} <= set(antes.json()["allowed_origins"])
    assert "no-store" in antes["Cache-Control"]

    settings.SHOPMAN_POS_BASE_URL = "https://sistema.boulangerie.com.br/pdv"  # a mudança de 01/12/2026
    depois = set(client.get(ORIGINS, **bearer).json()["allowed_origins"])
    assert {"https://sistema.boulangerie.com.br"} <= depois
    assert depois.isdisjoint({"https://pdv.boulangerie.com.br"})


def test_as_origens_saem_so_pela_credencial_do_relay(client):
    _bearer()
    assert client.get(ORIGINS).status_code == 401
    assert client.get(ORIGINS, HTTP_AUTHORIZATION="Bearer outra.credencial").status_code == 401
