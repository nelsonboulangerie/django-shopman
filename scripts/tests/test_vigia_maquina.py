"""Vigia da máquina: parsers sobre saídas gravadas e cada alerta nos dois lados do limite."""
from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts import vigia_maquina as v

SWAP = "vm.swapusage: total = 9216.00M  used = {u}M  free = 921.50M  (encrypted)\n"
VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               12345.
Pages active:                            200000.
"""
DF = """Filesystem   1024-blocks      Used Available Capacity  Mounted on
/dev/disk3s5   971350180 800000000 104857600    {c}%    /System/Volumes/Data
"""
PS = """  101     05:00 /bin/zsh -l
  202  17:03:10 /Users/x/.venv/bin/python -m pytest -n 8 shopman/shop
  303     11:00 /Users/x/.venv/bin/python -m pytest shopman/shop/tests/test_a.py
  404     02:00 /Users/x/.venv/bin/python -m pytest scripts/tests
  505     03:00 python3 scripts/local_ci.py run preflight
  606     03:00 python3 scripts/local_ci.py run fast
  707     01:00 grep pytest
  808  1-02:00:00 /Users/x/.venv/bin/pytest -nauto
"""
CWD = "p202\nfcwd\nn/Users/x/worktrees/frente-a\n"


def test_parsers_das_saidas_gravadas():
    assert v.parse_swap(SWAP.format(u="8294.50")) == (8294.5, 9216.0)
    assert v.parse_vm_stat(VM_STAT) == (12345, 16384)
    assert v.parse_df(DF.format(c=88)) == (88.0, 100.0)
    assert v.parse_cwd(CWD) == "/Users/x/worktrees/frente-a"
    assert [v.parse_etime(t) for t in ("05:00", "17:03:10", "1-02:00:00")] == [300, 61390, 93600]


def test_processos_pesados_nomeados_com_pid_motivo_e_worktree():
    pesados = v.listar_pesados(PS, proprio=404, cwd_de=lambda pid: f"/wt/{pid}")
    por_pid = {p["pid"]: p for p in pesados}
    assert set(por_pid) == {202, 303, 505, 808}  # 404 e o proprio, 606 leve, 707 grep, 101 shell
    assert por_pid[202]["motivo"] == "pytest com -n" and por_pid[202]["cwd"] == "/wt/202"
    assert "há mais de 10 min" in por_pid[303]["motivo"]
    assert "preflight local" in por_pid[505]["motivo"]


def test_pytest_curto_e_sem_n_nao_e_pesado():
    assert v.motivo_pesado({"pid": 4, "segundos": 120, "cmd": "python -m pytest scripts/tests"}) is None


def test_limite_de_tempo_do_pytest_nos_dois_lados():
    base = {"pid": 1, "cmd": "python -m pytest x"}
    assert v.motivo_pesado({**base, "segundos": 600}) is None
    assert v.motivo_pesado({**base, "segundos": 601})


def test_o_proprio_processo_nunca_e_pesado():
    assert v.motivo_pesado({"pid": 9, "segundos": 5, "cmd": "python -m pytest -n 4"}, proprio=9) is None


def alertas(carga=None, swap=None, disco=None, pesados=()):
    return v.avaliar(carga, 8, swap, disco, list(pesados))


def test_alerta_de_carga_so_acima_de_1_5_vezes_os_nucleos():
    assert not alertas(carga=12.0)
    assert any("carga de 15 min" in a for a in alertas(carga=12.1))
    assert not alertas(carga=None)


def test_alerta_de_swap_so_acima_de_75_por_cento():
    assert not alertas(swap=(7500.0, 10000.0))
    assert any("swap" in a for a in alertas(swap=(7501.0, 10000.0)))
    assert not alertas(swap=(0.0, 0.0))


def test_alerta_de_disco_so_acima_de_85_por_cento():
    assert not alertas(disco=(85.0, 20.0))
    assert any("make limpeza" in a for a in alertas(disco=(86.0, 20.0)))


def test_alerta_de_processo_pesado_diz_o_que_fazer():
    p = {"pid": 202, "segundos": 1020, "cwd": "/wt/a", "motivo": "pytest com -n"}
    (a,) = alertas(pesados=[p])
    assert "PID 202" in a and "/wt/a" in a and "ci-preflight/<nome>" in a


def test_sem_travessao_no_texto_visivel():
    p = {"pid": 1, "segundos": 5, "cwd": "/wt", "motivo": "pytest com -n"}
    todos = alertas(carga=99, swap=(9, 10), disco=(99, 1), pesados=[p])
    assert all("—" not in a and "–" not in a for a in todos)


def test_falha_de_comando_vira_nao_medido_e_saida_zero(monkeypatch, capsys):
    def falha(*cmd):
        raise RuntimeError("sem comando")

    monkeypatch.setattr(v, "executar", falha)
    assert v.main([]) == 0
    saida = capsys.readouterr().out
    assert saida.startswith("== Máquina") and "não medido (sem comando)" in saida
    assert "Traceback" not in saida


def test_fora_do_macos_memoria_nao_medida_e_notificacao_nao_dispara(monkeypatch):
    monkeypatch.setattr(v.platform, "system", lambda: "Linux")
    chamadas = []
    monkeypatch.setattr(v.subprocess, "run", lambda *a, **k: chamadas.append(a))
    v.notificar(["ALERTA qualquer"])
    assert chamadas == []
    monkeypatch.setattr(v, "executar", lambda *cmd: (_ for _ in ()).throw(RuntimeError("x")))
    linhas, _ = v.relatorio(Path("."))
    assert any(ln.startswith("swap: não medido (só no macOS)") for ln in linhas)


def test_notificar_no_macos_so_com_alerta(monkeypatch):
    monkeypatch.setattr(v.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(v.shutil, "which", lambda _: "/usr/bin/osascript")
    chamadas = []
    monkeypatch.setattr(v.subprocess, "run", lambda cmd, **k: chamadas.append(cmd))
    v.notificar([])
    assert chamadas == []
    v.notificar(['PID 1 "x"'])
    assert chamadas and chamadas[0][0] == "osascript"


def test_pytest_com_n_em_qualquer_forma_mesmo_curto():
    formas = [
        "python3 -u -m pytest -n 8 shopman/shop",
        "python3 -mpytest -n8 x",
        "/v/bin/python -W ignore -m pytest -nauto x",
        "/v/bin/pytest --numprocesses=4 x",
        "py.test -n 2",
    ]
    for cmd in formas:
        assert v.motivo_pesado({"pid": 1, "segundos": 5, "cmd": cmd}) == "pytest com -n", cmd


def test_argumento_pytest_nao_e_o_executavel():
    for cmd in ("grep -n pytest scripts", "vim pytest.ini -n 3", "ls -n pytest"):
        assert v.motivo_pesado({"pid": 1, "segundos": 5000, "cmd": cmd}) is None, cmd


def test_pytest_sob_coverage_e_preflight_com_opcao_antes_do_nivel():
    cov = "python3 -m coverage run --source=shopman/backstage -m pytest shopman/backstage/tests -q"
    assert v.motivo_pesado({"pid": 1, "segundos": 1200, "cmd": cov})
    assert v.motivo_pesado({"pid": 1, "segundos": 5, "cmd": "python3 -m coverage run -m pytest -n auto x"}) == "pytest com -n"
    pre = {"pid": 2, "segundos": 5, "cmd": "python3 scripts/local_ci.py run --keep-going preflight"}
    assert "preflight local" in v.motivo_pesado(pre)
    assert v.motivo_pesado({**pre, "cmd": "python3 scripts/local_ci.py run --keep-going fast"}) is None


def test_pytest_sob_lancador_coverage_e_uv():
    for cmd in (
        "coverage run -m pytest -n 8 shopman/shop",
        "/v/bin/coverage run --source=x -m pytest -nauto x",
        "python -m coverage run -m pytest -n 8 shopman/shop",
        "uv run pytest -n 8 shopman/shop",
        "uv run --with foo python -m pytest -n 8 x",
    ):
        assert v.motivo_pesado({"pid": 1, "segundos": 5, "cmd": cmd}) == "pytest com -n", cmd
    assert v.motivo_pesado({"pid": 1, "segundos": 5, "cmd": "uv run pytest scripts/tests"}) is None
    assert v.motivo_pesado({"pid": 1, "segundos": 5, "cmd": "coverage report -m"}) is None
    # falso positivo aceito pelo desenho (o vigia só mostra): script com `-m pytest -n`
    assert v.motivo_pesado({"pid": 1, "segundos": 5, "cmd": "python3 script.py -m pytest -n 8"}) == "pytest com -n"


def test_deteccao_por_presenca_das_formas_dos_reprovas_anteriores():
    for cmd in ("/opt/venv/bin/python /opt/venv/bin/pytest -n 8 shopman/shop",
                "/v/bin/coverage run --source=x -m pytest -nauto x",
                "python3.13t -m pytest -n 8 shopman/shop"):
        assert v.motivo_pesado({"pid": 1, "segundos": 5, "cmd": cmd}) == "pytest com -n", cmd
    for cmd in ("python3 scripts/local_ci.py run --base origin/main preflight",
                "python3 scripts/local_ci.py run --base origin/main --keep-going full"):
        assert "preflight local" in v.motivo_pesado({"pid": 2, "segundos": 5, "cmd": cmd}), cmd
    assert v.motivo_pesado({"pid": 2, "segundos": 5, "cmd": "python3 scripts/local_ci.py run --base origin/main fast"}) is None


def test_opcao_desconhecida_ainda_sai_zero(capsys):
    assert v.main(["--invalido"]) == 0
    assert "== Máquina" in capsys.readouterr().out


# ── A linha da trava do git (DEV-2026-222, #4001) ─────────────────────────
AGORA = datetime(2026, 12, 7, 9, 30, tzinfo=timezone(timedelta(hours=-3)))


@pytest.fixture(autouse=True)
def _home_temporario(tmp_path, monkeypatch):
    """Nenhum teste deste arquivo lê o ``~/.shopman-trava`` real: o ``Path.home()`` segue o ``HOME``."""
    monkeypatch.setenv("HOME", str(tmp_path / "casa"))


def _barragem(pasta: Path, hora: datetime, **extra) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    linha = {"hora": hora.isoformat(timespec="seconds"), "worktree": "/wt/chefe", "comando": "git diff --cached", "motivo": "passou de 10s", "duracao_s": 10.0, **extra}
    with (pasta / f"{hora.date().isoformat()}.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(linha, ensure_ascii=False) + "\n")


def _quando(hora: datetime) -> str:
    return f"{hora.astimezone():%d/%m/%Y às %H:%M}"


def _linha(pasta: Path, agora: datetime = AGORA) -> str:
    texto = v.linha_da_trava(pasta, agora)
    assert "—" not in texto and "–" not in texto and "\n" not in texto, texto
    return texto


def test_trava_sem_registro_diz_que_nao_ha_barragem(tmp_path):
    pasta = tmp_path / "trava"
    nada = f"trava do git: nenhuma barragem registrada (nada em {pasta})"
    assert _linha(pasta) == nada
    pasta.mkdir()
    (pasta / "nota.txt").write_text("não é registro\n")
    assert _linha(pasta) == nada
    (pasta / "2026-12-07.jsonl").write_text("")
    assert _linha(pasta) == nada


def test_trava_conta_so_as_ultimas_24_h_nos_dois_lados(tmp_path):
    pasta = tmp_path / "trava"
    uma_hora = AGORA - timedelta(hours=1)
    _barragem(pasta, uma_hora, worktree="/wt/ultima", motivo="saiu 128: fatal: índice ilegível",
              comando="git merge-tree --write-tree HEAD MERGE_HEAD", duracao_s=0.25)
    _barragem(pasta, AGORA - timedelta(hours=23, minutes=59))  # dia 06, outro arquivo
    _barragem(pasta, AGORA - timedelta(hours=24))  # exatamente 24 h: conta
    _barragem(pasta, AGORA - timedelta(hours=24, minutes=1))  # não conta
    assert _linha(pasta) == (
        f"trava do git: 3 barragens nas últimas 24 h; a última em {_quando(uma_hora)}, em /wt/ultima "
        "(git merge-tree --write-tree HEAD MERGE_HEAD: saiu 128: fatal: índice ilegível, 0.25 s); "
        f"o registro está em {pasta}")
    (pasta / f"{AGORA.date().isoformat()}.jsonl").unlink()
    assert _linha(pasta) == (
        f"trava do git: 2 barragens nas últimas 24 h; a última em {_quando(AGORA - timedelta(hours=23, minutes=59))}, "
        f"em /wt/chefe (git diff --cached: passou de 10s, 10.0 s); o registro está em {pasta}")
    _barragem(pasta, AGORA - timedelta(hours=23, minutes=59), worktree="/wt/empate", duracao_s=10**1000)  # no empate, a gravada por último; inteiro além do float
    assert f", em /wt/empate (git diff --cached: passou de 10s, {10**1000} s); " in _linha(pasta)


def test_trava_sem_barragem_recente_diz_a_ultima(tmp_path):
    pasta = tmp_path / "trava"
    antiga = AGORA - timedelta(days=3)
    _barragem(pasta, antiga)
    _barragem(pasta, AGORA - timedelta(days=5), comando="git rev-parse")
    esperado = (f"trava do git: nenhuma barragem nas últimas 24 h; a última foi em {_quando(antiga)} "
                "(git diff --cached: passou de 10s)")
    assert _linha(pasta) == esperado
    with (pasta / f"{antiga.date().isoformat()}.jsonl").open("a", encoding="utf-8") as out:
        out.write('{"hora": "quebrado\n')
    assert _linha(pasta) == f"{esperado}; 1 linha ilegível"


def test_trava_conta_linha_ilegivel_sem_quebrar(tmp_path):
    pasta = tmp_path / "trava"
    _barragem(pasta, AGORA - timedelta(minutes=5))
    valida = {"hora": (AGORA - timedelta(minutes=1)).isoformat(), "worktree": "/wt/x", "comando": "git x", "motivo": "m", "duracao_s": 1.0}
    trocas = [{"hora": "2026-12-07T09:00:00"}, {"hora": (AGORA + timedelta(minutes=1)).isoformat()}, {"hora": 123}, {"duracao_s": "10"}, {"duracao_s": True}, {"duracao_s": float("nan")}, {"duracao_s": float("inf")}, {"worktree": 7}, {"comando": []}, {"motivo": None}]
    ilegiveis = ['{"hora": "quebrado', "[1, 2]", json.dumps({"hora": valida["hora"]}),  # quebrado, não objeto, só a hora
                 *(json.dumps({**valida, **troca}) for troca in trocas)]  # sem fuso, no futuro, tipo errado
    with (pasta / f"{AGORA.date().isoformat()}.jsonl").open("a", encoding="utf-8") as out:
        out.write("\n".join(ilegiveis) + "\n\n")  # linha vazia não conta
    assert _linha(pasta) == (
        f"trava do git: 1 barragem nas últimas 24 h; a última em {_quando(AGORA - timedelta(minutes=5))}, em /wt/chefe "
        f"(git diff --cached: passou de 10s, 10.0 s); o registro está em {pasta}; 13 linhas ilegíveis")
    so_ilegivel = tmp_path / "outra"
    so_ilegivel.mkdir()
    (so_ilegivel / "2026-12-07.jsonl").write_text("[1, 2]\n")
    assert _linha(so_ilegivel) == f"trava do git: nenhuma barragem registrada (nada em {so_ilegivel}); 1 linha ilegível"


def test_trava_uma_barragem_e_uma_linha_no_fuso_local(tmp_path, monkeypatch):
    monkeypatch.setenv("TZ", "America/Sao_Paulo")
    time.tzset()
    try:
        pasta = tmp_path / "trava"
        _barragem(pasta, datetime(2026, 12, 7, 12, 0, tzinfo=UTC), worktree="/tmp/a\nALERTA: falso",
                  comando="git\tdiff  --cached", motivo="fatal: falhou\nALERTA: falso", duracao_s=0.5)
        assert _linha(pasta, datetime(2026, 12, 7, 13, 0, tzinfo=UTC)) == (
            "trava do git: 1 barragem nas últimas 24 h; a última em 07/12/2026 às 09:00, em /tmp/a ALERTA: falso "
            f"(git diff --cached: fatal: falhou ALERTA: falso, 0.5 s); o registro está em {pasta}")
        _barragem(antiga := tmp_path / "antiga", datetime(1, 1, 1, tzinfo=UTC))  # no fuso local, antes do ano 1
        assert _linha(antiga).startswith("trava do git: nenhuma barragem nas últimas 24 h; a última foi em 01/01/")
    finally:
        monkeypatch.undo()
        time.tzset()


def test_trava_le_o_que_a_trava_grava(tmp_path, monkeypatch, capsys):
    from scripts import layer_decision_guard as guard

    monkeypatch.chdir(tmp_path)
    guard._record(guard.GitUnavailable("git diff --cached --name-only --no-renames", "passou de 10s", 10.0))
    (registro,) = (pasta := Path.home() / ".shopman-trava").glob("*.jsonl")
    gravado = json.loads(registro.read_text(encoding="utf-8"))
    assert Path(gravado["worktree"]).resolve() == tmp_path.resolve()
    monkeypatch.setattr(v, "executar", lambda *cmd: (_ for _ in ()).throw(RuntimeError("sem comando")))
    assert v.main([]) == 0
    (linha,) = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("trava do git:")]
    assert linha == (
        f"trava do git: 1 barragem nas últimas 24 h; a última em {_quando(datetime.fromisoformat(gravado['hora']))}, "
        f"em {gravado['worktree']} (git diff --cached --name-only --no-renames: passou de 10s, 10.0 s); "
        f"o registro está em {pasta}")


def test_trava_recente_nao_vira_alerta(monkeypatch):
    _barragem(Path.home() / ".shopman-trava", datetime.now().astimezone() - timedelta(minutes=1))
    monkeypatch.setattr(v.os, "getloadavg", lambda: (0.1, 0.1, 0.1))
    monkeypatch.setattr(v, "executar", lambda *cmd: (_ for _ in ()).throw(RuntimeError("x")))
    linhas, alertas_ = v.relatorio(Path("."))
    assert alertas_ == []
    (trava,) = [i for i, ln in enumerate(linhas) if ln.startswith("trava do git: 1 barragem nas últimas 24 h; ")]
    assert trava < linhas.index("sem alerta: a máquina está folgada")


@pytest.mark.parametrize("bytes_", [None, b'{"hora": "\xff\xfe"}\n'])  # um diretório (IsADirectoryError), não UTF-8
def test_trava_que_nao_se_le_vira_nao_medido(bytes_, monkeypatch, capsys):
    registro = Path.home() / ".shopman-trava" / "2026-12-07.jsonl"
    registro.mkdir(parents=True)
    if bytes_:
        registro.rmdir()
        registro.write_bytes(bytes_)
    monkeypatch.setattr(v, "executar", lambda *cmd: (_ for _ in ()).throw(RuntimeError("x")))
    linhas, _ = v.relatorio(Path("."))
    assert [ln for ln in linhas if ln.startswith("trava do git:")][0].startswith("trava do git: não medido (")
    assert v.main([]) == 0 and "trava do git: não medido (" in capsys.readouterr().out
