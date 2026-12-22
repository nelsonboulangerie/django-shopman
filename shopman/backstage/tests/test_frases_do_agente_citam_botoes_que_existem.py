"""As frases de remediação do agente do balcão citam rótulos que existem na tela (DEV-2026-1550).

O alerta 139902 mandava o operador a "Gerar o comando completo" como caminho principal, quando
desde o #5703 o caminho é "Baixar instalador". Aqui as páginas são RENDERIZADAS (página do agente
aberta por um navegador Windows, e a ficha do terminal no Admin) e cada rótulo entre aspas curvas,
em todas as frases do agente, tem de estar no HTML; e cada frase tem de citar o instalador.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone
from shopman.cashman.models import Terminal

from shopman.backstage.models import PrintAgentCredential
from shopman.backstage.services.drawer_pulse import relay_capability
from shopman.backstage.services.print_agent_pairing import (
    NEW_COMMAND,
    PairingRefused,
    create_pairing,
    redeem_pairing,
)
from shopman.shop.services.pos_drawer import DRAWER_LOCK_OFF_CAUSES

pytestmark = pytest.mark.django_db

AGENT = {"adapter": "agent", "agent_url": "http://127.0.0.1:47811", "token": "token-do-balcao-com-tamanho"}
PRINTER = {
    "enabled": True, "adapter": "driver", "model": "epson-tm-t20", "role": "preparation", "roll_width_mm": 80,
    "label_width_mm": 60, "label_height_mm": 40, "label_print_width_mm": 52, "label_cut_mode": "none",
}
WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
ROTULO = re.compile(r"“([^”]+)”")


def _terminal(ref="pdv-main", label="PDV principal", **extra) -> Terminal:
    return Terminal.objects.create(
        ref=ref, label=label, metadata={"hardware": {"cash_drawer": AGENT, "printer": PRINTER}}, **extra
    )


def _credencial(terminal, *, ha) -> None:
    credential, _ = PrintAgentCredential.issue(terminal=terminal, label="relay")
    quando = timezone.now() - ha
    PrintAgentCredential.objects.filter(pk=credential.pk).update(rotated_at=quando, created_at=quando, last_seen_at=None)


def _recovery(terminal, code) -> str:
    with pytest.raises(PairingRefused) as exc:
        redeem_pairing(code=code, station_ref=terminal.ref, remote_addr=None)
    return exc.value.recovery


def _acao_print_relay() -> str:
    def varre(o):
        if isinstance(o, dict):
            if isinstance(o.get("print_relay"), dict) and "action" in o["print_relay"]:
                return o["print_relay"]["action"]
            for v in o.values():
                if achou := varre(v):
                    return achou
        return None

    achou = varre(django_settings.WATCHMAN)
    assert achou, "a ação de print_relay sumiu das settings do Watchman"
    return achou


def _todas_as_frases() -> dict[str, str]:
    """A lista única: toda frase que manda o operador instalar ou reinstalar o agente."""
    pendente = _terminal("pdv-pend", "Pendente")
    _credencial(pendente, ha=timedelta(minutes=1))
    nunca = _terminal("pdv-nunca", "Nunca")
    _credencial(nunca, ha=timedelta(days=100))
    substituido = _terminal("pdv-sub", "Substituído")
    _, velho = create_pairing(substituido, user=None)
    create_pairing(substituido, user=None)
    inativo = _terminal("pdv-off", "Inativo")
    _, codigo = create_pairing(inativo, user=None)
    Terminal.objects.filter(pk=inativo.pk).update(is_active=False)
    return {
        "watchman print_relay": _acao_print_relay(),
        "tablet, reserva pendente": relay_capability(pendente)["reason"],
        "tablet, reserva nunca ligada": relay_capability(nunca)["reason"],
        "recusa do pareamento": NEW_COMMAND,
        "pareamento substituído": _recovery(substituido, velho),
        "terminal desativado": _recovery(inativo, codigo),
        "gaveta com agente velho": DRAWER_LOCK_OFF_CAUSES["agent_outdated"],
    }


def test_todo_rotulo_citado_existe_na_tela_renderizada_e_a_frase_leva_ao_instalador(client, settings):
    from shopman.shop.models import Shop

    settings.SHOPMAN_OPERATOR_API_HOST = "api.exemplo.test"
    settings.SHOPMAN_POS_BASE_URL = "https://pdv.exemplo.test"
    Shop.objects.get_or_create(name="Loja")
    ContentType.objects.get_for_model(Terminal)
    user = get_user_model().objects.create_user(username="dono", password="x", is_staff=True)
    for codename in ("change_terminal", "manage_operators"):
        user.user_permissions.add(Permission.objects.get(content_type__app_label="cashman", codename=codename))
    client.force_login(user)
    alvo = _terminal("pdv-alvo", "Alvo")

    pagina = client.get("/admin/pos/terminal/pdv-alvo/agent/", HTTP_USER_AGENT=WINDOWS)  # sem ?so=
    ficha = client.get(f"/admin/cashman/terminal/{alvo.pk}/change/")
    assert pagina.status_code == 200 and ficha.status_code == 200
    tela = pagina.content.decode() + ficha.content.decode()

    for nome, frase in _todas_as_frases().items():
        rotulos = ROTULO.findall(frase)
        assert "Baixar instalador" in rotulos, f"{nome}: a frase não cita “Baixar instalador”: {frase}"
        for rotulo in rotulos:
            assert rotulo in tela, f"{nome}: “{rotulo}” não existe na tela renderizada"


LINUX = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
MACOS = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15"


@pytest.mark.parametrize(
    ("query", "agente", "perms", "botao"),
    [
        ("?so=linux", WINDOWS, ("change_terminal", "manage_operators"), False),  # ?so= vence o navegador
        ("", LINUX, ("change_terminal", "manage_operators"), False),
        ("", MACOS, ("change_terminal", "manage_operators"), False),
        ("", WINDOWS, ("change_terminal", "manage_operators"), True),
        # Comportamento de hoje, fora deste PR (issue #5739): sem manage_operators o botão aparece.
        ("", WINDOWS, ("change_terminal",), True),
    ],
)
def test_o_botao_segue_o_sistema_e_nao_a_permissao_de_parear(client, settings, query, agente, perms, botao):
    from shopman.shop.models import Shop

    settings.SHOPMAN_OPERATOR_API_HOST = "api.exemplo.test"
    settings.SHOPMAN_POS_BASE_URL = "https://pdv.exemplo.test"
    Shop.objects.get_or_create(name="Loja")
    ContentType.objects.get_for_model(Terminal)
    user = get_user_model().objects.create_user(username="gerente", password="x", is_staff=True)
    for codename in perms:
        user.user_permissions.add(Permission.objects.get(content_type__app_label="cashman", codename=codename))
    client.force_login(user)
    _terminal("pdv-alvo", "Alvo")

    corpo = client.get(f"/admin/pos/terminal/pdv-alvo/agent/{query}", HTTP_USER_AGENT=agente).content.decode()

    assert ("Baixar instalador" in corpo) is botao
