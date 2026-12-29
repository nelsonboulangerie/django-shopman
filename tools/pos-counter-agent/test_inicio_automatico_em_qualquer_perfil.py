"""O agente volta sozinho depois de reiniciar, e reinstalar nunca deixa o balcão sem ele (#5735, DEV-2026-1838).

O Windows é dublado, com o que decide o próximo logon: a tarefa (e de quem ela é), o atalho da pasta
Inicializar (e se alguém o desativou), o agendador que nega e o arquivo travado. A pergunta é uma só:
quem está logado vai ter o agente no próximo logon? O dublê responde por conta própria e compara.
"""

from __future__ import annotations

import errno
import itertools
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import counter_agent
import pytest

TAREFA = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
PERFIS = ["Caixa", "João", "Conceição & Filhos 100%"]
SID = {"João": "S-1-5-21-7-7-7-1001", "Ana": "S-1-5-21-7-7-7-1002"}


def _o_que_o_cmd_abre(arquivo: Path) -> list[str]:
    """Os caminhos entre aspas da última linha, como o ``cmd`` de um Windows em português os entende."""
    pagina, partes = "cp850", []
    for linha in arquivo.read_bytes().splitlines():
        texto = linha.decode(pagina, "replace")
        if troca := re.match(r"chcp (\d+)", texto):
            pagina = "utf-8" if troca[1] == "65001" else f"cp{troca[1]}"
        partes = re.findall(r'"([^"]*)"', texto)
    return [re.sub(r"%[^%]+%", "", parte.replace("%%", "\0")).replace("\0", "%") for parte in partes if parte]


class Windows:
    """O PC do caixa: o que o instalador muda nele e o que acontece no próximo logon do João."""

    def __init__(self, monkeypatch, pasta: Path, perfil: str = "João") -> None:
        self.usuario, self.xml, self.nega, self.desligado = "João", None, False, False
        self.no_ar, self.passos, self.travado = True, [], ""
        self.pasta = pasta / perfil / "NelsonPosCounter"
        self.pasta.mkdir(parents=True)
        self.alvo = self.pasta / "counter_agent.py"
        self.atalho = pasta / "Startup" / counter_agent.WINDOWS_LAUNCHER_NAME
        for nome, valor in {
            "INSTALL_DIR": self.pasta, "LOG_PATH": self.pasta / "counter-agent.log", "IS_WINDOWS": True,
            "_windows_startup_dir": lambda: self.atalho.parent, "_inicializar_desligado": lambda: self.desligado,
            "_stop_running_windows_agent": lambda porta: self._passo("derruba", no_ar=False),
            "stop_legacy_service": lambda: self._passo("derruba", no_ar=False),
            "_start_windows_agent": lambda alvo, launcher: self._passo("sobe", no_ar=True),
        }.items():
            monkeypatch.setattr(counter_agent, nome, valor, raising=False)
        monkeypatch.setattr(counter_agent.subprocess, "run", self.run)
        for classe, nome in ((Path, "write_text"), (Path, "write_bytes"), (counter_agent.shutil, "copyfile")):
            monkeypatch.setattr(classe, nome, self._que_pode_travar(getattr(classe, nome)))

    def _que_pode_travar(self, grava):
        def gravar(*args, **kwargs):
            if self.travado and str(args[-1] if grava.__name__ == "copyfile" else args[0]).endswith(self.travado):
                raise PermissionError(errno.EACCES, "arquivo em uso")
            self._passo("grava", no_ar=self.no_ar)
            return grava(*args, **kwargs)

        return gravar

    def _passo(self, nome: str, *, no_ar: bool) -> None:
        self.passos.append(nome)
        self.no_ar = no_ar

    def run(self, cmd, **kwargs):
        def saiu(codigo: int, texto: bytes = b""):
            junto = kwargs.get("stderr") == counter_agent.subprocess.STDOUT  # o schtasks nega pelo stderr
            return SimpleNamespace(returncode=codigo, stdout=texto if junto or not codigo else b"", stderr=texto)

        if cmd[0] == "whoami":
            return saiu(0, f'"balcao\\{self.usuario.lower()}","{SID[self.usuario]}"\r\n'.encode())
        if cmd[:2] == ["schtasks", "/create"]:
            self._passo("agenda", no_ar=self.no_ar)
            if self.nega:
                return saiu(1, b"ERRO: Acesso negado.")
            self.xml = Path(cmd[cmd.index("/xml") + 1]).read_text(encoding="utf-16") if "/xml" in cmd else "<Task/>"
        if cmd[:2] == ["schtasks", "/query"]:
            return saiu(0, self.xml.encode("utf-16")) if self.xml else saiu(1)
        if cmd[:2] == ["schtasks", "/run"]:
            self._passo("sobe", no_ar=True)
        return saiu(0)

    def tarefa_de(self, dono: str) -> None:
        assert hasattr(counter_agent, "_windows_task_xml"), "a tarefa não diz de quem é"
        self.usuario = dono
        self.xml = counter_agent._windows_task_xml(self.alvo)
        self.usuario = "João"

    def instala(self) -> dict:
        """O que o servidor vai ler: o instalador roda, e o agente que ele subiu confere no boot."""
        counter_agent._autostart_windows(self.alvo)
        return counter_agent._conferir_inicio_automatico()


@pytest.fixture
def windows(monkeypatch, tmp_path):
    return lambda perfil="João": Windows(monkeypatch, tmp_path, perfil)


@pytest.mark.parametrize("perfil", PERFIS)
def test_o_atalho_e_a_tarefa_apontam_para_o_agente_que_existe(windows, perfil):
    pc = windows(perfil)
    pc.instala()
    tarefa, log = ET.fromstring(pc.xml[pc.xml.index("<Task") :]), pc.pasta / "counter-agent.log"
    assert tarefa.findtext(f".//{TAREFA}Arguments") == f'"{pc.alvo}" --log-file "{log}"', "o /tr troca os acentos"
    ajustes = {no.tag.removeprefix(TAREFA): no.text for no in tarefa.find(f"{TAREFA}Settings")}
    assert ajustes["ExecutionTimeLimit"] == "PT0S"
    assert ajustes["StopIfGoingOnBatteries"] == ajustes["DisallowStartIfOnBatteries"] == "false"

    pc.xml, pc.nega = None, True
    pc.instala()
    assert _o_que_o_cmd_abre(pc.atalho)[-2:] == [str(pc.alvo), str(log)], "no logon, um caminho que não existe"


def _confere(pc: Windows, *, tarefa: str, atalho: str, nega: bool, travado: str) -> None:
    """Uma linha da varredura: o estado de antes, a reinstalação e o que ela não pode errar."""
    if tarefa != "não há":
        pc.tarefa_de("João" if tarefa == "deste usuário" else "Ana")
    if atalho != "não há":
        pc.atalho.parent.mkdir()
        pc.atalho.touch()
    pc.desligado, pc.nega, pc.travado, pc.passos = atalho == "desativado", nega, travado, []
    try:
        estado = pc.instala()
    except PermissionError as erro:
        raise AssertionError(f"o arquivo travado parou a instalação no meio; agente no ar: {pc.no_ar}") from erro

    assert pc.no_ar, "o balcão ficou sem o agente"
    assert pc.passos.count("sobe") == 1
    assert not {"grava", "agenda"} & set(pc.passos[pc.passos.index("derruba") :]), "derrubou antes de preparar"

    trocou = not nega and travado != "automatico.xml"
    da_tarefa = trocou or tarefa == "deste usuário"
    no_atalho = not da_tarefa and pc.atalho.is_file()
    volta = "task" if da_tarefa else "startup" if no_atalho and not pc.desligado else "none"
    assert estado["mode"] == volta, estado
    assert not (da_tarefa and pc.atalho.exists()), "cada logon subiria dois agentes"
    causas = [] if da_tarefa else [
        "Acesso negado" if travado != "automatico.xml" else "não consegui preparar a tarefa agendada (PermissionError)",
        "outro usuário" if tarefa == "de outro" else "",
        "desativado nos aplicativos" if no_atalho and pc.desligado else "",
        "" if no_atalho else "não consegui pôr o atalho",
    ]
    assert all(causa in estado["reason"] for causa in causas), estado
    assert bool(estado["reason"]) is bool(causas) and len(estado["reason"]) <= 240

    if volta == "none":  # a causa do atalho some, e a do agendador fica
        pc.atalho.parent.mkdir(exist_ok=True)
        pc.atalho.touch()
        pc.desligado = False
        depois = counter_agent._conferir_inicio_automatico()
        assert (depois["mode"], causas[0] in depois["reason"]) == ("startup", True), depois
        assert "desativado" not in depois["reason"] and "atalho" not in depois["reason"], depois


ANTES = [("não há", "deste usuário", "de outro"), ("não há", "ativo", "desativado"), (False, True)]
ARQUIVOS = ("", "automatico.xml", counter_agent.WINDOWS_LAUNCHER_NAME)


@pytest.mark.parametrize(("tarefa", "atalho", "nega", "travado"), itertools.product(*ANTES, ARQUIVOS))
def test_reinstalar_termina_com_o_agente_de_pe_e_a_verdade_sobre_o_proximo_logon(windows, tarefa, atalho, nega, travado):
    _confere(windows(), tarefa=tarefa, atalho=atalho, nega=nega, travado=travado)


@pytest.mark.parametrize("linha", [
    pytest.param(("de outro", "desativado", True, ""), id="a tarefa da Ana não cobre o logon da Bia"),
    pytest.param(("não há", "não há", False, "automatico.xml"), id="o xml travado não deixa o caixa sem agente"),
    pytest.param(("não há", "desativado", True, ""), id="a recusa chega junto com o atalho desativado"),
])
def test_os_cenarios_do_revisor(windows, linha):
    _confere(windows(), **dict(zip(("tarefa", "atalho", "nega", "travado"), linha, strict=True)))


def test_falha_ao_derrubar_ainda_sobe_o_agente(windows, monkeypatch):
    pc = windows()

    def quebra(porta):
        pc.no_ar = False
        raise RuntimeError("netstat")

    monkeypatch.setattr(counter_agent, "_stop_running_windows_agent", quebra)
    with pytest.raises(RuntimeError):
        pc.instala()
    assert pc.no_ar, "a falha no meio da troca deixou o balcão sem o agente"


@pytest.mark.parametrize("codificacao", ["utf-8", "utf-16"])
def test_tarefa_que_existe_e_nao_sobe_o_agente_nao_conta(windows, monkeypatch, codificacao):
    pc = windows()
    pc.instala()
    inteira = pc.xml
    for troca, motivo in {
        ("<Settings>", "<Settings><Enabled>false</Enabled>"): "desativada",
        ("<LogonTrigger><Enabled>true", "<LogonTrigger><Enabled>false"): "desativada",
        ("<Command>", "<Command>Joao"): "não existe",
        ("</Task>", ""): "não consegui ler",
    }.items():
        assert troca[0] in inteira
        lida = SimpleNamespace(returncode=0, stdout=inteira.replace(*troca).encode(codificacao))
        monkeypatch.setattr(counter_agent.subprocess, "run", lambda cmd, lida=lida, **k: lida if "/query" in cmd else pc.run(cmd))
        estado = counter_agent._conferir_inicio_automatico()
        assert estado["mode"] == "none" and motivo in estado["reason"], estado
