"""O agente num Windows de verdade: sem dublê do agendador, da porta nem do `cmd`.

Roda só na CI (`counter-agent-windows.yml`): num PC de alguém, isto trocaria o agente do balcão.
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import counter_agent
import pytest

pytestmark = pytest.mark.skipif(
    os.name != "nt" or not os.environ.get("CI"), reason="mexe no Windows da máquina: só na CI"
)

FONTE = Path(counter_agent.__file__).resolve()
CONFIG = {"queue": "Microsoft Print to PDF", "token": "t" * 32}


def _roda(*cmd) -> subprocess.CompletedProcess:
    return subprocess.run([str(parte) for parte in cmd], capture_output=True, check=False, timeout=60)


def _porta_livre() -> int:
    with socket.socket() as sonda:
        sonda.bind(("127.0.0.1", 0))
        return sonda.getsockname()[1]


def _health(porta: int, prazo: float = 20.0) -> dict | None:
    fim = time.monotonic() + prazo
    while time.monotonic() < fim:
        try:
            conexao = http.client.HTTPConnection("127.0.0.1", porta, timeout=3)
            conexao.request("GET", "/health")
            return json.loads(conexao.getresponse().read())
        except OSError:
            time.sleep(0.2)
        finally:
            conexao.close()
    return None


class Balcao:
    """Uma instalação do agente numa pasta, com a porta dela."""

    def __init__(self, pasta: Path, **config) -> None:
        self.pasta = pasta
        self.pasta.mkdir(parents=True)
        self.alvo = Path(shutil.copy(FONTE, pasta / "counter_agent.py"))
        self.porta = _porta_livre()
        self.config = pasta / "agent.json"
        self.config.write_text(json.dumps({**CONFIG, "port": self.porta, **config}), encoding="utf-8")
        self.env = {**os.environ, "COUNTER_AGENT_CONFIG": str(self.config), "LOCALAPPDATA": str(pasta.parent)}
        self.processos: list[subprocess.Popen] = []

    def sobe(self, log: str = "a.log", arquivo: Path | None = None) -> subprocess.Popen:
        processo = subprocess.Popen(
            [sys.executable, str(arquivo or self.alvo), "--log-file", str(self.pasta / log)],
            env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.processos.append(processo)
        return processo

    def log(self, nome: str = "a.log") -> str:
        return (self.pasta / nome).read_text(encoding="utf-8")

    def derruba(self) -> None:
        for processo in self.processos:
            processo.kill()
        for pid in counter_agent._windows_listener_pids(self.porta):
            _roda("taskkill", "/PID", pid, "/T", "/F")


@pytest.fixture
def balcao(tmp_path):
    montados = []

    def monta(perfil: str = "Caixa", **config) -> Balcao:
        montados.append(Balcao(tmp_path / perfil / "NelsonPosCounter", **config))
        return montados[-1]

    yield monta
    for cada in montados:
        cada.derruba()


# ── A porta é de um agente só (#5621) ─────────────────────────────────────


def test_o_segundo_agente_sai_dizendo_quem_tem_a_porta_e_o_primeiro_segue(balcao):
    caixa = balcao()
    primeiro = caixa.sobe()
    assert _health(caixa.porta)

    segundo = caixa.sobe("b.log")
    assert segundo.wait(timeout=40) != 0, "dois agentes conviveram na mesma porta"
    assert "porta ocupada" in caixa.log("b.log") and f"PID {primeiro.pid}" in caixa.log("b.log")
    with socket.socket() as intruso:  # nem quem pede para dividir a porta
        intruso.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with pytest.raises(OSError):
            intruso.bind(("127.0.0.1", caixa.porta))
    assert _health(caixa.porta), "o primeiro agente caiu com a chegada do segundo"


def test_agente_derrubado_com_o_pdv_conectado_religa_na_mesma_porta(balcao):
    caixa = balcao()
    primeiro = caixa.sobe()
    assert _health(caixa.porta)
    pdv = http.client.HTTPConnection("127.0.0.1", caixa.porta, timeout=5)
    pdv.request("GET", "/health")
    pdv.getresponse().read()
    primeiro.kill()
    primeiro.wait()

    caixa.sobe("b.log")
    assert _health(caixa.porta), caixa.log("b.log")
    assert "a exclusividade não pegou" not in caixa.log("b.log")


# ── A troca de build sozinha, com o arquivo em uso (#5618) ────────────────


def _servidor_com_build_novo(caixa: Balcao, *, quebrado: bool) -> Path:
    """O agente da pasta com um servidor que espera outro build; o arquivo novo pode não subir."""
    novo = FONTE.read_bytes()
    if quebrado:
        novo = novo.replace(b"raise SystemExit(main())", b"raise SystemExit(7)")
        assert novo != FONTE.read_bytes()
    (caixa.pasta / "novo.bin").write_bytes(novo + b"\n# build novo\n")
    servidor = caixa.pasta / "servidor.py"
    servidor.write_text(textwrap.dedent("""
        import hashlib, json, sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent))
        import counter_agent as agente
        novo = (Path(__file__).parent / "novo.bin").read_bytes()
        sha = hashlib.sha256(novo).hexdigest()
        def get(config, path, *, limit, timeout=30.0):
            if path == agente.RELAY_RELEASE_PATH:
                return json.dumps({"build": sha[:8], "sha256": sha, "size": len(novo)}).encode()
            return novo if path == agente.RELAY_RELEASE_SOURCE_PATH else b'{"allowed_origins": []}'
        agente.Atualizador.__init__.__kwdefaults__["get"] = get
        agente._vigia_da_versao.__kwdefaults__["espera"] = 2.0
        agente.main()
    """), encoding="utf-8")
    return servidor


def _espera_a_troca(caixa: Balcao) -> dict:
    fim = time.monotonic() + 60
    while time.monotonic() < fim:
        tentativa = ((_health(caixa.porta, 15) or {}).get("update") or {}).get("last_attempt") or {}
        if tentativa.get("result") in {"ok", "failed"}:
            return tentativa
        time.sleep(0.5)
    raise AssertionError("a troca não terminou em 60 s")


RELAY = {"server_url": "https://127.0.0.1:9", "station_ref": "pdv", "agent_id": "a", "relay_token": "r" * 32}


def test_o_build_novo_assume_com_o_pdv_conectado(balcao):
    caixa = balcao(**RELAY)
    caixa.sobe(arquivo=_servidor_com_build_novo(caixa, quebrado=False))
    antes = _health(caixa.porta)["build"]
    pdv = http.client.HTTPConnection("127.0.0.1", caixa.porta, timeout=5)
    pdv.request("GET", "/health")
    pdv.getresponse().read()

    tentativa = _espera_a_troca(caixa)
    assert _health(caixa.porta)["build"] == tentativa["to_build"] != antes


def test_build_que_nao_sobe_devolve_o_anterior(balcao):
    caixa = balcao(**RELAY)
    caixa.sobe(arquivo=_servidor_com_build_novo(caixa, quebrado=True))
    antes = _health(caixa.porta)["build"]

    tentativa = _espera_a_troca(caixa)
    assert tentativa["result"] == "failed" and "código 7" in tentativa["reason"], tentativa
    assert _health(caixa.porta)["build"] == antes, "a troca deixou o balcão sem o agente anterior"
    assert caixa.alvo.read_bytes() == FONTE.read_bytes(), "o anterior não voltou ao disco"


# ── O início automático (#5735) ───────────────────────────────────────────


@pytest.mark.parametrize("pagina", ["utf-8", "oem"])
def test_o_nome_de_quem_esta_logado_se_le_nas_duas_paginas(pagina):
    assert counter_agent._texto_do_windows("BALCAO\\José".encode(pagina)) == "BALCAO\\José"

PERFIS = ["Caixa", "João & Conceição 100%"]


@pytest.fixture
def instalado(balcao, monkeypatch):
    """A instalação do início automático de verdade, no perfil pedido."""

    def instala(perfil: str, **config) -> Balcao:
        caixa = balcao(perfil, **config)
        monkeypatch.setattr(counter_agent, "INSTALL_DIR", caixa.pasta)
        monkeypatch.setattr(counter_agent, "LOG_PATH", caixa.pasta / "counter-agent.log")
        monkeypatch.setenv("APPDATA", str(caixa.pasta.parent / "Roaming"))
        # A tarefa roda com o ambiente do usuário, e não com o deste processo.
        _roda("setx", "COUNTER_AGENT_CONFIG", caixa.config)
        return caixa

    yield instala
    _roda("schtasks", "/end", "/tn", counter_agent.WINDOWS_TASK_NAME)
    _roda("schtasks", "/delete", "/f", "/tn", counter_agent.WINDOWS_TASK_NAME)
    _roda("reg", "delete", r"HKCU\Environment", "/v", "COUNTER_AGENT_CONFIG", "/f")


@pytest.mark.parametrize("perfil", PERFIS)
def test_a_tarefa_do_logon_sobe_o_agente_em_qualquer_perfil(instalado, perfil):
    caixa = instalado(perfil)
    counter_agent._autostart_windows(caixa.alvo, caixa.porta)
    assert counter_agent._conferir_inicio_automatico()["mode"] == "task"
    assert _health(caixa.porta), f"a tarefa existe e o agente não subiu no perfil {perfil}"

    _roda("schtasks", "/change", "/tn", counter_agent.WINDOWS_TASK_NAME, "/disable")
    estado = counter_agent._conferir_inicio_automatico()
    assert estado["mode"] == "none" and "desativada" in estado["reason"]


def test_reinstalar_por_cima_troca_o_processo_e_conta_uma_tarefa_so(instalado):
    caixa = instalado("João & Conceição 100%")
    antigo = caixa.sobe()
    assert _health(caixa.porta)
    for _ in range(2):  # por cima do agente solto, e por cima do que a tarefa subiu
        counter_agent._autostart_windows(caixa.alvo, caixa.porta)
        assert _health(caixa.porta), "reinstalar deixou o balcão sem o agente"
    assert antigo.wait(timeout=10) is not None
    assert len(counter_agent._windows_listener_pids(caixa.porta)) == 1


def test_a_tarefa_de_outro_usuario_nao_cobre_este_logon(instalado, monkeypatch):
    caixa = instalado("Caixa")
    _roda("net", "user", "labana", f"Lab-{os.urandom(5).hex()}", "/add")
    try:
        with monkeypatch.context() as ana:
            ana.setattr(counter_agent, "_usuario_do_windows", lambda: [f"{os.environ['COMPUTERNAME']}\\labana"])
            (caixa.pasta / "ana.xml").write_text(counter_agent._windows_task_xml(caixa.alvo), encoding="utf-16")
        criada = _roda("schtasks", "/create", "/f", "/tn", counter_agent.WINDOWS_TASK_NAME, "/xml", caixa.pasta / "ana.xml")
        assert criada.returncode == 0, criada.stderr
        estado = counter_agent._conferir_inicio_automatico()
        assert estado["mode"] == "none" and "outro usuário" in estado["reason"], estado
    finally:
        _roda("net", "user", "labana", "/delete")


def test_o_build_novo_continua_no_ar_quando_quem_o_subiu_foi_a_tarefa(instalado):
    caixa = instalado("Caixa", **RELAY)
    counter_agent._autostart_windows(_servidor_com_build_novo(caixa, quebrado=False), caixa.porta)
    tentativa = _espera_a_troca(caixa)
    assert tentativa["result"] == "ok", tentativa
    time.sleep(5)  # o agendador já encerrou a tarefa do processo que saiu
    assert (_health(caixa.porta) or {}).get("build") == tentativa["to_build"], "o agendador levou o build novo junto"


@pytest.mark.parametrize("perfil", PERFIS)
def test_o_atalho_da_pasta_inicializar_sobe_o_agente_e_fecha_a_janela(instalado, perfil):
    caixa = instalado(perfil)
    launcher = counter_agent._windows_launcher(caixa.alvo)
    # Como no logon de um Windows em português: a página de código do console é a 850.
    janela = subprocess.Popen(f'cmd /c "chcp 850 >nul & call "{launcher}""', env=caixa.env)
    assert _health(caixa.porta), f"no logon o agente não sobe no perfil {perfil}"
    assert janela.wait(timeout=10) == 0, "a janela preta fica aberta no balcão"


def test_inicializar_desativado_na_lista_do_windows_diz_que_nao_volta(instalado):
    import winreg

    caixa = instalado("Caixa")
    pasta = counter_agent._windows_startup_dir()
    pasta.mkdir(parents=True)
    shutil.copy(counter_agent._windows_launcher(caixa.alvo), pasta)
    assert counter_agent._conferir_inicio_automatico()["mode"] == "startup"

    chave = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, chave) as aprovados:
        winreg.SetValueEx(aprovados, counter_agent.WINDOWS_LAUNCHER_NAME, 0, winreg.REG_BINARY, b"\x03" + b"\0" * 11)
        try:
            estado = counter_agent._conferir_inicio_automatico()
        finally:
            winreg.DeleteValue(aprovados, counter_agent.WINDOWS_LAUNCHER_NAME)
    assert estado["mode"] == "none" and "aplicativos de inicialização" in estado["reason"]
