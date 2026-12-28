"""O agente volta sozinho depois de reiniciar em qualquer perfil do Windows (#5735, DEV-2026-1838).

Aqui o Windows é dublado; o de verdade roda em ``test_no_windows_de_verdade.py``, na CI. O dublê do ``cmd``
lê o arquivo como ele lê: linha por linha, na página de código da máquina até um ``chcp`` trocá-la.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import counter_agent
import pytest

RAIZ = Path(__file__).resolve().parents[2]
TAREFA = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
PERFIS = ["Caixa", "João", "Conceição & Filhos 100%"]


def _o_que_o_cmd_abre(arquivo: Path) -> list[str]:
    """Os caminhos entre aspas da última linha, como o ``cmd`` de um Windows em português os entende."""
    pagina, partes = "cp850", []
    for linha in arquivo.read_bytes().splitlines():
        texto = linha.decode(pagina, "replace")
        if troca := re.match(r"chcp (\d+)", texto):
            pagina = "utf-8" if troca[1] == "65001" else f"cp{troca[1]}"
        partes = re.findall(r'"([^"]*)"', texto)
    return [re.sub(r"%[^%]+%", "", parte.replace("%%", "\0")).replace("\0", "%") for parte in partes if parte]


@pytest.fixture
def windows(monkeypatch, tmp_path):
    """``instala(perfil)`` roda a instalação; ``estado`` diz o que o agendador responde."""
    estado = {"recusa": b"", "xml": b"", "existe": False, "tarefa": None}

    def run(cmd, **kwargs):
        if cmd[:2] == ["schtasks", "/create"]:
            if estado["recusa"]:  # o schtasks de verdade escreve a recusa no stderr
                junto = kwargs.get("stderr") == counter_agent.subprocess.STDOUT
                return SimpleNamespace(returncode=1, stdout=estado["recusa"] if junto else b"", stderr=estado["recusa"])
            if "/xml" in cmd:
                estado["tarefa"] = ET.fromstring(Path(cmd[cmd.index("/xml") + 1]).read_text(encoding="utf-16"))
            estado["existe"] = True
        if cmd[:2] == ["schtasks", "/query"]:
            return SimpleNamespace(returncode=0 if estado["existe"] else 1, stdout=estado["xml"], stderr=b"")
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    def instala(perfil: str) -> Path:
        pasta = tmp_path / perfil / "NelsonPosCounter"
        pasta.mkdir(parents=True)
        monkeypatch.setattr(counter_agent, "INSTALL_DIR", pasta)
        monkeypatch.setattr(counter_agent, "LOG_PATH", pasta / "counter-agent.log")
        counter_agent._autostart_windows(pasta / "counter_agent.py")
        return pasta

    monkeypatch.setattr(counter_agent.subprocess, "run", run)
    monkeypatch.setenv("USERDOMAIN", "BALCAO")
    monkeypatch.setenv("USERNAME", "João")
    monkeypatch.setattr(counter_agent, "_windows_startup_dir", lambda: tmp_path / "Startup")
    monkeypatch.setattr(counter_agent, "_stop_running_windows_agent", lambda port: None)
    monkeypatch.setattr(counter_agent, "_start_windows_agent", lambda target, launcher: None)
    return instala, estado, tmp_path / "Startup"


@pytest.mark.parametrize("perfil", PERFIS)
def test_o_atalho_da_pasta_inicializar_aponta_para_o_agente_que_existe(windows, perfil):
    instala, estado, inicializar = windows
    estado["recusa"] = b"Acesso negado."
    pasta = instala(perfil)

    abre = _o_que_o_cmd_abre(inicializar / counter_agent.WINDOWS_LAUNCHER_NAME)
    assert abre[-2:] == [str(pasta / "counter_agent.py"), str(pasta / "counter-agent.log")], (
        "no logon o Windows procura o agente num caminho que não existe"
    )


@pytest.mark.parametrize("perfil", PERFIS)
def test_a_tarefa_leva_o_caminho_como_ele_e_e_nao_encerra_o_agente(windows, perfil):
    instala, estado, _inicializar = windows
    pasta = instala(perfil)

    tarefa = estado["tarefa"]
    assert tarefa is not None, "o caminho passou pelo /tr, que troca as letras com acento"
    argumentos = tarefa.findtext(f".//{TAREFA}Arguments")
    assert argumentos == f'"{pasta / "counter_agent.py"}" --log-file "{pasta / "counter-agent.log"}"'
    dono = tarefa.findtext(f"{TAREFA}Triggers/{TAREFA}LogonTrigger/{TAREFA}UserId")
    assert dono == "BALCAO\\João", "sem o dono, a tarefa é do logon de qualquer um e pede administrador"
    ajustes = {no.tag.removeprefix(TAREFA): no.text for no in tarefa.find(f"{TAREFA}Settings")}
    assert ajustes["ExecutionTimeLimit"] == "PT0S"
    assert ajustes["StopIfGoingOnBatteries"] == ajustes["DisallowStartIfOnBatteries"] == "false"


def test_a_recusa_do_agendador_chega_com_o_motivo(windows):
    instala, estado, _inicializar = windows
    estado["recusa"] = b"ERRO: Acesso negado."
    instala("Caixa")

    conferido = counter_agent._conferir_inicio_automatico()
    assert conferido["mode"] == "startup"
    assert "Acesso negado" in conferido["reason"], "o motivo da recusa se perdeu"


def test_tarefa_criada_tira_a_copia_antiga_da_pasta_inicializar(windows):
    instala, _estado, inicializar = windows
    inicializar.mkdir()
    (inicializar / counter_agent.WINDOWS_LAUNCHER_NAME).write_text("antigo")
    instala("Caixa")
    assert not (inicializar / counter_agent.WINDOWS_LAUNCHER_NAME).exists(), "cada logon subiria dois agentes"


@pytest.mark.parametrize("codificacao", ["utf-8", "utf-16"])
def test_tarefa_desativada_no_agendador_nao_conta_como_inicio_automatico(windows, codificacao):
    instala, estado, _inicializar = windows
    instala("Caixa")
    estado["xml"] = "<Task><Settings><Enabled>false</Enabled></Settings></Task>".encode(codificacao)

    conferido = counter_agent._conferir_inicio_automatico()
    assert (conferido["mode"], "desativada" in conferido["reason"]) == ("none", True), conferido


def test_o_pr_que_mexe_no_agente_roda_no_windows_de_verdade():
    import yaml

    fluxo = RAIZ / ".github" / "workflows" / "counter-agent-windows.yml"
    assert fluxo.is_file(), "o agente do PC do caixa nunca roda num Windows"
    lido = yaml.safe_load(fluxo.read_text(encoding="utf-8"))
    assert "tools/pos-counter-agent/**" in lido["on"]["pull_request"]["paths"]
    (job,) = lido["jobs"].values()
    assert job["runs-on"].startswith("windows-")
    assert any("test_no_windows_de_verdade.py" in passo.get("run", "") for passo in job["steps"])
