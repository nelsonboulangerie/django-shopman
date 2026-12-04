"""Vigia da máquina: parsers sobre saídas gravadas e cada alerta nos dois lados do limite."""
from __future__ import annotations

from pathlib import Path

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
