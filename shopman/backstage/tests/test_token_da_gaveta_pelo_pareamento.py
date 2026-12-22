"""O token da gaveta chega ao balcão pela troca do código, não dentro do arquivo (#5702, DEV-2026-1544).

O instalador de dois cliques levava o token local da gaveta no `.cmd`. Agora ele leva só o código de
uma vez; a troca do código devolve o token junto da credencial do relay. Sem pareamento (quem não pode
parear), o comando segue levando o token, como hoje.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from shopman.cashman.models import Terminal

from shopman.backstage.projections.pos_agent import build_agent_install
from shopman.backstage.services.print_agent_pairing import create_pairing

pytestmark = pytest.mark.django_db

TOKEN = "token-da-gaveta-com-tamanho"
SEPARATOR = b"::AGENTE-DO-BALCAO-ABAIXO::\r\n"


@pytest.fixture(autouse=True)
def _ambiente(settings):
    cache.clear()
    settings.SHOPMAN_OPERATOR_API_HOST = "api.exemplo.test"
    settings.SHOPMAN_POS_BASE_URL = "https://pdv.exemplo.test"
    yield
    cache.clear()


def _terminal() -> Terminal:
    printer = {"enabled": True, "adapter": "driver", "model": "epson-tm-t20", "role": "preparation",
               "roll_width_mm": 80, "label_width_mm": 60, "label_height_mm": 40, "label_print_width_mm": 52,
               "label_cut_mode": "none"}
    agent = {"adapter": "agent", "agent_url": "http://127.0.0.1:47811", "token": TOKEN}
    return Terminal.objects.create(ref="pdv-main", label="PDV principal",
                                   metadata={"hardware": {"cash_drawer": agent, "printer": printer}})


def _gerente(client):
    from shopman.shop.models import Shop

    Shop.objects.get_or_create(name="Loja")
    user = get_user_model().objects.create_user(username="dono", password="x", is_staff=True)
    for codename in ("change_terminal", "manage_operators"):
        user.user_permissions.add(Permission.objects.get(content_type__app_label="cashman", codename=codename))
    client.force_login(user)
    return user


def test_a_troca_do_codigo_traz_o_token_da_gaveta(client):
    terminal = _terminal()
    _pairing, code = create_pairing(terminal, user=_gerente(client))

    response = client.post("/api/v1/backstage/print-agent/pair/", {"code": code, "station": "pdv-main"},
                           content_type="application/json")

    assert response.status_code == 200, response.content
    assert response.json().get("agent_token") == TOKEN, "o token da gaveta não vem com o código"
    assert "no-store" in response["Cache-Control"]


def test_o_instalador_de_dois_cliques_nao_leva_o_token_da_gaveta(client):
    _terminal()
    _gerente(client)

    response = client.post("/admin/pos/terminal/pdv-main/agent/installer.cmd")

    assert response.status_code == 200, response.status_code
    script = response.content.partition(SEPARATOR)[0].decode("utf-8")
    assert "--pair " in script
    assert TOKEN not in script, "o token da gaveta ainda vai dentro do arquivo"
    assert "--token" not in script


def test_o_comando_da_pagina_so_leva_o_token_sem_codigo():
    terminal = _terminal()

    com_codigo = build_agent_install(terminal, download_url="/x/", os_key="windows", pairing_code="codigo-de-uma-vez-1234")
    sem_codigo = build_agent_install(terminal, download_url="/x/", os_key="windows")

    assert "--pair codigo-de-uma-vez-1234" in com_codigo.install_command
    assert TOKEN not in com_codigo.install_command
    assert f"--token {TOKEN}" in sem_codigo.install_command  # quem não pareia segue como hoje
