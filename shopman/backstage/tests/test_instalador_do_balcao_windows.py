"""Instalar o agente do balcão no Windows é baixar um arquivo e abrir (DEV-2026-1532).

O dono, no balcão Windows: "o que ficou pior foi justamente a instalação mesmo".
O botão de copiar não copiou, e a página não dizia que o comando ainda tinha de
ser colado no Prompt de Comando. Aqui se prova o instalador de dois cliques, que
leva o código de uma vez e o MESMO comando da página, a cópia que nunca fica
calada e os três passos na tela.

As URLs vão escritas à mão de propósito: no main a rota não existe e o teste cai
por assertion, não por erro de import.
"""

from __future__ import annotations

import re
import subprocess
import sys

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from shopman.cashman.models import Terminal

from shopman.backstage.models import PrintAgentPairing
from shopman.backstage.projections.pos_agent import AGENT_SOURCE, agent_source_build, build_agent_install

pytestmark = pytest.mark.django_db

AGENT = {
    "adapter": "agent",
    "agent_url": "http://127.0.0.1:47811",
    "token": "token-do-balcao-com-tamanho",
}
SEPARATOR = b"::AGENTE-DO-BALCAO-ABAIXO::\r\n"


def _relay_terminal(ref="pdv-agente") -> Terminal:
    return Terminal.objects.create(
        ref=ref,
        label="Balcão",
        metadata={
            "hardware": {
                "cash_drawer": AGENT,
                "printer": {
                    "enabled": True,
                    "adapter": "driver",
                    "model": "epson-tm-t20",
                    "role": "preparation",
                    "roll_width_mm": 80,
                    "label_width_mm": 60,
                    "label_height_mm": 40,
                    "label_print_width_mm": 52,
                    "label_cut_mode": "none",
                },
            }
        },
    )


def _staff(client, *codenames):
    from shopman.shop.models import Shop

    Shop.objects.get_or_create(name="Loja")
    user = get_user_model().objects.create_user(username="dono", password="x", is_staff=True)
    for app_label, codename in codenames:
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app_label, codename=codename))
    client.force_login(user)
    return user


@pytest.fixture
def manager(client):
    ContentType.objects.get_for_model(Terminal)
    return _staff(client, ("cashman", "change_terminal"), ("cashman", "manage_operators"))


@pytest.fixture
def relay_settings(settings):
    settings.SHOPMAN_OPERATOR_API_HOST = "api.exemplo.test"
    settings.SHOPMAN_POS_BASE_URL = "https://pdv.exemplo.test"
    return settings


def _installer(client, ref="pdv-agente"):
    return client.post(f"/admin/pos/terminal/{ref}/agent/installer.cmd")


def _split(response) -> tuple[str, bytes]:
    assert response.status_code == 200, response.status_code
    script, sep, agent = response.content.partition(SEPARATOR)
    assert sep, "o instalador não traz o agente dentro"
    return script.decode("utf-8"), agent


# ── O arquivo ──────────────────────────────────────────────────────────────


def test_o_instalador_leva_o_codigo_de_uma_vez_e_o_mesmo_comando_da_pagina(client, manager, relay_settings):
    from shopman.backstage.services.print_agent_pairing import PairingRefused, redeem_pairing

    terminal = _relay_terminal()

    response = _installer(client)

    script, agent = _split(response)
    assert response["Content-Disposition"] == 'attachment; filename="instalar-agente-do-balcao.cmd"'
    assert "no-store" in response["Cache-Control"]
    assert response["Referrer-Policy"] == "no-referrer"
    match = re.search(r"--pair ([A-Za-z0-9_-]{16,})", script)
    assert match, script
    code = match.group(1)
    # Uma fonte só: a linha do arquivo é o comando que a página monta com este código.
    pairing = PrintAgentPairing.objects.get(terminal=terminal)
    page = build_agent_install(
        terminal,
        download_url="/x/",
        os_key="windows",
        pairing_code=code,
        pairing_expires_at=pairing.expires_at,
    )
    assert page.install_command.startswith("python counter_agent.py --install")
    assert page.install_command in script.split("\r\n")
    # O agente dentro é o mesmo arquivo do botão "Baixar counter_agent.py".
    assert agent == AGENT_SOURCE.read_bytes()
    # É o código de verdade, com o mesmo prazo e uso único.
    assert pairing.created_by == manager
    assert (pairing.expires_at - pairing.created_at).total_seconds() == pytest.approx(600, abs=2)
    redeem_pairing(code=code, station_ref=terminal.ref, remote_addr=None)
    with pytest.raises(PairingRefused):
        redeem_pairing(code=code, station_ref=terminal.ref, remote_addr=None)


def test_o_instalador_nunca_leva_a_credencial_do_relay(client, manager, relay_settings):
    from shopman.backstage.services.print_agent_pairing import issue_relay_bearer

    terminal = _relay_terminal()
    _credential, bearer = issue_relay_bearer(terminal)

    script, _agent = _split(_installer(client))

    assert bearer not in script
    assert bearer.split(".", 1)[-1] not in script
    assert "--relay-token" not in script
    # O token local da gaveta chega na troca do código (#5702), e o arquivo não o leva.
    assert "--token" not in script
    assert AGENT["token"] not in script
    assert 'del "%~f0"' in script


def test_quem_nao_pareia_baixa_o_instalador_sem_codigo(client, relay_settings):
    _staff(client, ("cashman", "change_terminal"))
    _relay_terminal()

    script, _agent = _split(_installer(client))

    assert "--pair" not in script
    assert "--install --token" in script
    assert PrintAgentPairing.objects.count() == 0


def test_baixar_o_instalador_so_por_post(client, manager, relay_settings):
    _relay_terminal()

    response = client.get("/admin/pos/terminal/pdv-agente/agent/installer.cmd")

    assert response.status_code == 405
    assert PrintAgentPairing.objects.count() == 0


def test_o_roteiro_confere_o_python_extrai_o_agente_instala_e_espera_uma_tecla(client, manager, relay_settings):
    _relay_terminal()

    script, _agent = _split(_installer(client))
    lines = script.split("\r\n")

    def at(prefix: str) -> int:
        return next(i for i, line in enumerate(lines) if line.startswith(prefix))

    assert at('python -c "import sys"') < at('python -c "import hashlib') < at("python counter_agent.py --install")
    assert at("python counter_agent.py --install") < at("echo  Pronto.")
    assert "Microsoft Store" in script
    assert "Não deu certo: a instalação parou" in script
    assert script.count("pause >nul") == 2
    assert "\n" not in script.replace("\r\n", "")


def test_o_roteiro_extrai_o_agente_byte_a_byte_e_recusa_arquivo_incompleto(client, manager, relay_settings, tmp_path):
    """Executa a linha de extração do .cmd com o Python daqui, contra o arquivo baixado."""
    _relay_terminal()
    response = _installer(client)
    script, _agent = _split(response)
    line = next(line for line in script.split("\r\n") if line.startswith('python -c "import hashlib'))
    code = re.match(r'python -c "(.*)" "%~f0" (\w+)$', line)
    assert code, line
    assert code.group(2) == agent_source_build()

    whole = tmp_path / "inteiro.cmd"
    whole.write_bytes(response.content)
    ok = subprocess.run([sys.executable, "-c", code.group(1), str(whole), code.group(2)], cwd=tmp_path)
    assert ok.returncode == 0
    assert (tmp_path / "counter_agent.py").read_bytes() == AGENT_SOURCE.read_bytes()

    (tmp_path / "counter_agent.py").unlink()
    cut = tmp_path / "cortado.cmd"
    cut.write_bytes(response.content[:-500])
    broken = subprocess.run([sys.executable, "-c", code.group(1), str(cut), code.group(2)], cwd=tmp_path)
    assert broken.returncode == 1
    assert not (tmp_path / "counter_agent.py").exists()


# ── A página ───────────────────────────────────────────────────────────────


def test_a_pagina_do_windows_mostra_os_tres_passos_e_o_comando_como_alternativa(client, manager, relay_settings):
    _relay_terminal()

    body = client.get("/admin/pos/terminal/pdv-agente/agent/?so=windows").content.decode()

    steps = (
        "1. Baixe o instalador.",
        "2. Abra o arquivo (dois cliques).",
        "3. Quando aparecer “Pronto”, volte aqui.",
        "Prefere o comando?",
        "python counter_agent.py --install",
    )
    positions = [body.find(step) for step in steps]
    assert -1 not in positions, dict(zip(steps, positions, strict=True))
    assert positions == sorted(positions)
    assert 'action="/admin/pos/terminal/pdv-agente/agent/installer.cmd"' in body
    assert "Baixar instalador" in body
    assert "Prompt de Comando" in body


def test_o_instalador_so_aparece_no_windows(client, manager, relay_settings):
    _relay_terminal()

    body = client.get("/admin/pos/terminal/pdv-agente/agent/?so=linux").content.decode()

    assert "Baixar instalador" not in body
    assert "installer.cmd" not in body


def test_o_botao_de_copiar_tem_queda_e_diz_quando_nao_copiou(client, manager, relay_settings):
    _relay_terminal()

    body = client.get("/admin/pos/terminal/pdv-agente/agent/?so=windows").content.decode()

    assert '@click="copiar()"' in body
    assert "navigator.clipboard.writeText" in body
    # Queda: seleção do texto e o copiar do próprio navegador.
    assert "selectNodeContents(this.$refs.cmd)" in body
    assert "document.execCommand('copy')" in body
    # Nunca calado: a falha aparece e o comando fica selecionado.
    assert "Não deu para copiar sozinho. O comando ficou selecionado" in body
    assert "copiado = true" not in body


# ── Sem o código de ligação (#5739) ────────────────────────────────────────

AVISO_SEM_CODIGO = "Este instalador vai sem o código de ligação"
GERENCIA = "quem gerencia os operadores"


def test_sem_manage_operators_a_pagina_avisa_antes_do_clique(client, relay_settings):
    _relay_terminal()
    ContentType.objects.get_for_model(Terminal)
    _staff(client, ("cashman", "change_terminal"))

    body = client.get("/admin/pos/terminal/pdv-agente/agent/?so=windows").content.decode()

    assert "Baixar instalador" in body
    assert AVISO_SEM_CODIGO in body
    assert GERENCIA in body


def test_com_manage_operators_o_aviso_nao_aparece(client, manager, relay_settings):
    _relay_terminal()

    body = client.get("/admin/pos/terminal/pdv-agente/agent/?so=windows").content.decode()

    assert AVISO_SEM_CODIGO not in body


def test_o_instalador_sem_codigo_diz_que_nao_ligou_os_tablets(client, relay_settings):
    _relay_terminal()
    ContentType.objects.get_for_model(Terminal)
    _staff(client, ("cashman", "change_terminal"))

    script, _ = _split(_installer(client))

    assert "sem o código de ligação" in script
    assert "NÃO ligados" in script


def test_o_instalador_com_codigo_nao_traz_o_aviso(client, manager, relay_settings):
    _relay_terminal()

    script, _ = _split(_installer(client))

    assert "sem o código de ligação" not in script
    assert "NÃO ligados" not in script
