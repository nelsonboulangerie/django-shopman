"""#5120: as dependências do Playwright não dependem das fontes apt que a imagem do runner trouxe.

Medido na fila de 07 a 14/12/2026: 8 jobs morreram no install com as três tentativas iguais.
Sete numa imagem que só tinha o repositório da Microsoft (o `update` saía 0 sem índice do Ubuntu);
um porque o repositório da Microsoft deu 403 e derrubou o `update` inteiro. Repetir o mesmo apt não
muda a causa: da segunda tentativa em diante o apt lê só o arquivo oficial do Ubuntu.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
SCRIPT = RAIZ / "scripts" / "install_playwright_browsers.mjs"
EXERCISES = ("scripts/install_playwright_browsers.mjs",)

UBUNTU_2604 = 'PRETTY_NAME="Ubuntu 26.04 LTS"\nNAME="Ubuntu"\nID=ubuntu\nID_LIKE=debian\nVERSION_CODENAME=resolute\n'
UBUNTU_SO_CODINOME_ANTIGO = "ID=ubuntu\nUBUNTU_CODENAME=noble\n"
DEBIAN = 'ID=debian\nVERSION_CODENAME="trixie"\n'
INJECAO = "ID=ubuntu\nVERSION_CODENAME=resolute main\\ndeb http://exemplo.invalid/ x\n"


def _node(expressao: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("sem node")
    # Função ausente vira `null`: no main de antes a prova falha na comparação, não no import.
    codigo = (
        'import("./scripts/install_playwright_browsers.mjs").then((m) => {'
        'const f = (nome, ...args) => (typeof m[nome] === "function" ? m[nome](...args) : null);'
        f"console.log(JSON.stringify({expressao}));"
        "})"
    )
    saida = subprocess.run([node, "-e", codigo], cwd=RAIZ, check=True, capture_output=True, text=True).stdout
    return json.loads(saida)


def test_a_fonte_propria_aponta_so_para_o_arquivo_oficial_do_ubuntu_do_runner():
    fonte = _node(f'f("ubuntuArchiveSource", {json.dumps(UBUNTU_2604)}, "x64")')
    chave = "/usr/share/keyrings/ubuntu-archive-keyring.gpg"
    assert fonte == "".join(
        f"deb [signed-by={chave}] http://archive.ubuntu.com/ubuntu/ {suite} main restricted universe multiverse\n"
        for suite in ("resolute", "resolute-updates", "resolute-security")
    )


def test_arquitetura_que_nao_e_amd64_sai_do_ports():
    fonte = _node(f'f("ubuntuArchiveSource", {json.dumps(UBUNTU_SO_CODINOME_ANTIGO)}, "arm64")')
    assert fonte is not None
    linhas = fonte.splitlines()
    assert len(linhas) == 3
    assert all(" http://ports.ubuntu.com/ubuntu-ports/ noble" in linha for linha in linhas)


def test_sistema_que_nao_e_ubuntu_ou_codinome_estranho_fica_com_as_fontes_da_imagem():
    assert _node(
        "[typeof m.ubuntuArchiveSource,"
        f'f("ubuntuArchiveSource", {json.dumps(DEBIAN)}, "x64"),'
        f'f("ubuntuArchiveSource", {json.dumps(INJECAO)}, "x64"),'
        'f("ubuntuArchiveSource", "", "x64")]'
    ) == ["function", None, None, None]


def test_o_apt_le_so_a_lista_dada_e_ignora_o_sources_list_d_da_imagem():
    conf = _node('f("aptOnlySource", "/etc/apt/playwright-ubuntu.list")')
    assert conf == 'Dir::Etc::sourcelist "/etc/apt/playwright-ubuntu.list";\nDir::Etc::sourceparts "-";\n'


def test_a_segunda_tentativa_troca_a_fonte_e_o_fim_devolve_as_da_imagem():
    texto = SCRIPT.read_text(encoding="utf-8")
    corpo = texto.split("async function installSystemDeps()", 1)[1].split("async function installBrowsers", 1)[0]
    assert "useOwnUbuntuSource()" in corpo, "a nova tentativa repete o apt com as mesmas fontes que já falharam"
    tentativa = corpo.split("if (attempt > 1) {", 1)[1]
    assert tentativa.index("useOwnUbuntuSource()") < tentativa.index("refreshAptIndex(attempt)")
    assert corpo.index("finally") < corpo.index("restoreImageSources()"), "as fontes da imagem voltam em qualquer desfecho"
    # Reordenar o apt-mirrors.txt não alcança imagem sem fonte do Ubuntu nem repositório de terceiro fora do ar.
    assert "apt-mirrors.txt" not in texto
