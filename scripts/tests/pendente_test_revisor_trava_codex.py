"""O Codex sem cair o login (DEV-2026-286, #4638): o token renovado se grava sob o sandbox, uma chamada ao
Codex por vez na máquina e a queda de login com a ação certa. Sem rede e sem o CLI real: o Codex é falso,
a casa é falsa. Sem Django: roda com ``-p no:django``."""
from __future__ import annotations

import fcntl
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402

FRASE_DA_4506 = ("ERROR codex_login::auth::manager: Failed to refresh token: Your access token could not be refreshed "
                 "because your refresh token was already used. Please log out and sign in again.")


def tem_a_trava() -> None:
    assert hasattr(revisor, "Ocupado") and hasattr(revisor, "TRAVA_CODEX") and hasattr(revisor, "LIMITE_TRAVA"), \
        "o revisor não tem trava do Codex"


@pytest.fixture
def codex_falso(tmp_path, monkeypatch):
    """Casa falsa e CLIs falsos: cada chamada grava quando começou e quando terminou."""
    monkeypatch.setenv("HOME", str(tmp_path / "casa"))
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for nome in ("codex", "dsh", "claude"):
        cli = bin_ / nome
        cli.write_text(f"#!/bin/sh\necho inicio >> '{tmp_path}/{nome}.log'\nsleep 1\necho fim >> '{tmp_path}/{nome}.log'\n"
                       f"test -f '{tmp_path}/{nome}.cai' && {{ echo 'ERROR: workspace routing discovery unauthorized (401)' >&2; exit 1; }}\n"
                       "echo '{}'\n")
        cli.chmod(0o755)
    sandbox = bin_ / "sandbox-exec"  # passa adiante; o perfil real tem teste próprio
    sandbox.write_text("#!/bin/sh\nshift 2\nexec \"$@\"\n")
    sandbox.chmod(0o755)
    monkeypatch.setattr(revisor, "CODEX", str(bin_ / "codex"))
    monkeypatch.setattr(revisor, "DSH", str(bin_ / "dsh"))
    monkeypatch.setattr(revisor, "SANDBOX", str(sandbox))
    monkeypatch.setattr(revisor, "perfil_sandbox", lambda *a, **k: "(version 1)\n")
    monkeypatch.setattr(revisor, "chave_deepseek", lambda: "sk-falsa")
    monkeypatch.setenv("CLAUDE_CODE_EXECPATH", str(bin_ / "claude"))
    monkeypatch.setattr(revisor, "TRAVA_CODEX", tmp_path / "trava" / "codex.lock", raising=False)
    copias = []
    for i in range(2):
        copia = tmp_path / f"copia{i}"
        (copia / ".revisor").mkdir(parents=True)
        copias.append(copia)
    return tmp_path, copias


def linhas(base: Path, nome: str) -> list[str]:
    arquivo = base / f"{nome}.log"
    return arquivo.read_text().splitlines() if arquivo.exists() else []


def sandbox_real_aninha() -> bool:
    if not Path(revisor.SANDBOX).exists():
        return False
    return subprocess.run([revisor.SANDBOX, "-p", "(version 1)(allow default)", "/usr/bin/true"],
                          capture_output=True).returncode == 0


@pytest.mark.skipif(not sandbox_real_aninha(), reason="sem o sandbox real do macOS, ou já sob um (o macOS não aninha)")
def test_sob_o_sandbox_o_codex_grava_o_token_renovado(tmp_path, monkeypatch):
    casa = tmp_path / "casa"
    (casa / ".codex").mkdir(parents=True)
    (tmp_path / "copia").mkdir()
    monkeypatch.setenv("HOME", str(casa))
    perfil = tmp_path / "codex.sb"
    perfil.write_text(revisor.perfil_sandbox(tmp_path / "copia", ".codex"))  # o perfil real, com o sandbox real

    def sob(comando: str) -> int:
        return subprocess.run([revisor.SANDBOX, "-f", str(perfil), "/bin/sh", "-c", comando],
                              cwd=tmp_path, capture_output=True).returncode

    estado = casa / ".codex"
    assert sob(f"echo novo > {estado}/.auth-s60mxC && mv {estado}/.auth-s60mxC {estado}/auth.json") == 0
    assert (estado / "auth.json").read_text() == "novo\n"
    assert sob(f"echo x > {estado}/config.toml") != 0  # a config roda depois, fora do sandbox: segue sem escrita


def test_duas_chamadas_ao_codex_nunca_ao_mesmo_tempo(codex_falso, capsys):
    base, copias = codex_falso
    erros: list[BaseException] = []

    def chamar(copia: Path) -> None:
        try:
            revisor.chamar_revisor("codex", copia, "pedido")
        except BaseException as exc:  # noqa: BLE001 - a thread devolve o erro ao teste
            erros.append(exc)

    threads = [threading.Thread(target=chamar, args=(c,)) for c in copias]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not erros
    assert linhas(base, "codex") == ["inicio", "fim", "inicio", "fim"]
    assert f"espero a vez até {revisor.LIMITE_TRAVA if hasattr(revisor, 'LIMITE_TRAVA') else '?'} s" in capsys.readouterr().err


@pytest.mark.parametrize("queda", ["sai 1", "estoura o limite"])
def test_a_trava_solta_quando_o_codex_cai(codex_falso, monkeypatch, queda):
    base, copias = codex_falso
    tem_a_trava()
    (base / "codex.cai").write_text("")
    if queda == "estoura o limite":
        monkeypatch.setattr(revisor, "LIMITE_SEGUNDOS", 0.2)  # o `run` levanta TimeoutExpired no meio do CLI
    with pytest.raises(revisor.Indisponivel):
        revisor.chamar_revisor("codex", copias[0], "pedido")
    with open(revisor.TRAVA_CODEX, "a") as outra:  # outro descritor toma na hora: ninguém ficou com ela
        fcntl.flock(outra, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_trava_presa_alem_do_prazo_cai_sem_rodar_o_codex(codex_falso, monkeypatch, capsys):
    base, copias = codex_falso
    tem_a_trava()
    monkeypatch.setattr(revisor, "LIMITE_TRAVA", 1)
    trava = revisor.TRAVA_CODEX
    trava.parent.mkdir(parents=True, exist_ok=True)
    with open(trava, "a") as outra:
        fcntl.flock(outra, fcntl.LOCK_EX)  # outro descritor: outra chamada da máquina
        with pytest.raises(revisor.Ocupado) as exc:
            revisor.chamar_revisor("codex", copias[0], "pedido")
        assert isinstance(exc.value, revisor.Indisponivel) and "trava" in str(exc.value)
        assert linhas(base, "codex") == []
        assert "espero a vez até 1 s" in capsys.readouterr().err
        inicio = time.monotonic()
        revisor.chamar_revisor("deepseek", copias[0], "pedido")  # os outros revisores não esperam a trava
        revisor.chamar_revisor("opus", copias[1], "pedido")
        assert time.monotonic() - inicio < 10
    assert linhas(base, "dsh") == ["inicio", "fim"] and linhas(base, "claude") == ["inicio", "fim"]


def test_trava_que_nao_abre_e_revisor_fora_e_num_home_novo_se_cria(codex_falso, monkeypatch):
    base, copias = codex_falso
    tem_a_trava()
    (base / "arquivo").write_text("x")
    (base / "pasta.lock").mkdir()
    for impossivel in (base / "arquivo" / "codex.lock", base / "pasta.lock"):  # a pasta não se cria; o arquivo não abre
        monkeypatch.setattr(revisor, "TRAVA_CODEX", impossivel)
        with pytest.raises(revisor.Indisponivel, match="trava"):
            revisor.chamar_revisor("codex", copias[0], "pedido")
    assert linhas(base, "codex") == []
    monkeypatch.setattr(revisor, "TRAVA_CODEX", base / "home-novo" / ".shopman-revisor" / "codex.lock")
    revisor.chamar_revisor("codex", copias[0], "pedido")
    assert linhas(base, "codex") == ["inicio", "fim"]


@pytest.mark.parametrize("caso", ["opus responde", "opus cai", "às cegas"])
@pytest.mark.usefixtures("na_copia_guardada")
def test_codex_ocupado_cai_para_a_reserva_sem_avisar_o_dono(tmp_path, monkeypatch, caso):
    if not (revisor.ROOT / ".git").exists():
        pytest.skip("sem .git (a cópia do revisor): o teste precisa do repositório")
    tem_a_trava()

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=revisor.ROOT, check=True, capture_output=True, text=True).stdout.strip()

    head, arvore = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")
    monkeypatch.setattr(revisor, "gh", lambda *a: json.dumps({"headRefOid": head, "baseRefOid": head, "title": "t", "body": ""}))
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    avisos: list[tuple[str, object]] = []
    monkeypatch.setattr(revisor, "avisar_dono", lambda nome, motivo, pr, arv: avisos.append((nome, motivo)))
    monkeypatch.setattr(revisor, "configuracao", lambda: {"ordem": ["codex", "opus"], "modelos": {}})

    def chamar(nome, copia, texto, medidas=None):
        if nome == "codex":
            raise revisor.Ocupado("codex: outra chamada ao Codex nesta máquina segurou a trava por mais de 900 s")
        if caso == "opus cai":
            raise revisor.Indisponivel("opus saiu com 1: not logged in")
        return json.dumps({"pr": 7, "arvore": arvore, "revisor": nome, "veredito": "APROVA",
                           "aceite_rodado": {"comando": "...", "resultado": "passou"}, "achados": []})

    monkeypatch.setattr(revisor, "chamar_revisor", chamar)
    spec = tmp_path / "spec.md"
    spec.write_text("spec")
    args = type("A", (), {"pr": 7, "revisor": "codex", "spec": spec, "sem_publicar": True,
                          "cego": caso == "às cegas", "saida": tmp_path / "cego"})
    saida = revisor.cmd_rodar(args)
    assert saida == {"opus responde": 0, "opus cai": 3, "às cegas": 2}[caso]  # às cegas não há reserva
    assert [nome for nome, _ in avisos] == ([] if caso == "às cegas" else ["opus"])  # do codex ocupado, nenhum


@pytest.mark.parametrize("motivo", [f"codex saiu com 1: {FRASE_DA_4506}",
                                    "codex saiu com 1: ERROR: unexpected status: token_expired"])
def test_a_queda_de_login_e_causa_chave_com_a_acao_de_entrar_de_novo(motivo):
    causa = revisor.causa_do_motivo(motivo)
    assert causa == "chave"
    assert "codex login" in revisor.ACOES[("codex", causa)]
    escrita = ('codex saiu com 1: ERROR codex_login::auth::manager: Failed to refresh token: Operation not permitted '
               '(os error 1) at path "/casa/.codex/.auth-s60mxC"')
    assert revisor.causa_do_motivo(escrita) == "fora"  # entrar de novo não resolve o perfil que nega a escrita
