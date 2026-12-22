"""As frases de remediação do agente do balcão citam rótulos que existem na tela (DEV-2026-1550).

O alerta 139902 mandava o operador a "Gerar o comando completo" como caminho principal, quando
desde o #5703 o caminho é "Baixar instalador". Aqui cada rótulo entre aspas curvas nas frases
tem de existir na página do agente ou no link do terminal, e a frase tem de citar o instalador.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings

from shopman.backstage.services import print_agent_pairing
from shopman.shop.services.pos_drawer import DRAWER_LOCK_OFF_CAUSES

ROOT = Path(__file__).resolve().parents[1]
PAGINA = (ROOT / "templates/admin_console/pos_counter_agent/index.html").read_text()
LINK_DO_TERMINAL = (ROOT / "admin/terminal.py").read_text()
ROTULO = re.compile(r"“([^”]+)”")


def _frases():
    return {
        "watchman print_relay": _acao_print_relay(),
        "recusa do pareamento": print_agent_pairing.NEW_COMMAND,
        "gaveta com agente velho": DRAWER_LOCK_OFF_CAUSES["agent_outdated"],
    }


def _acao_print_relay():
    def varre(o):
        if isinstance(o, dict):
            if "print_relay" in o and isinstance(o["print_relay"], dict) and "action" in o["print_relay"]:
                return o["print_relay"]["action"]
            for v in o.values():
                achou = varre(v)
                if achou:
                    return achou
        return None

    achou = varre(settings.WATCHMAN)
    assert achou, "a ação de print_relay sumiu das settings do Watchman"
    return achou


def test_todo_rotulo_citado_existe_na_tela_e_a_frase_leva_ao_instalador():
    for nome, frase in _frases().items():
        rotulos = ROTULO.findall(frase)
        assert "Baixar instalador" in rotulos, f"{nome}: a frase não cita “Baixar instalador”: {frase}"
        for rotulo in rotulos:
            assert rotulo in PAGINA or rotulo in LINK_DO_TERMINAL, f"{nome}: “{rotulo}” não existe na tela"
