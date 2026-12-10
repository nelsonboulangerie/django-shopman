"""#2638: dois `make intake` simultâneos nunca recebem o mesmo DEV-AAAA-NNN.

O remoto é um repositório bare em tmp_path; cada "agente" é um clone com o ledger do
mesmo main (por isso os dois calculariam o mesmo próximo número sem a reserva). O
caminho exercitado é o do `make intake` (`main --add`), só sem o `gh` (sem PRs abertos).
"""

from __future__ import annotations

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_commitments as cc  # noqa: E402


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        capture_output=True, text=True, check=True,
    )


@pytest.fixture(autouse=True)
def _sem_gh(monkeypatch):
    monkeypatch.setattr(cc, "open_pr_heads", lambda root, run=None: [])


@pytest.fixture
def remoto(tmp_path: Path) -> Path:
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(bare)], check=True)
    semente = tmp_path / "semente"
    subprocess.run(["git", "init", "-q", "-b", "main", str(semente)], check=True)
    _git(semente, "commit", "--allow-empty", "-q", "-m", "main")
    _git(semente, "push", "-q", str(bare), "main")
    return bare


def _agente(tmp_path: Path, remoto: Path, nome: str) -> Path:
    root = tmp_path / nome
    (root / cc.LEDGER_DIR).mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    _git(root, "remote", "add", "origin", str(remoto))
    return root


def _intake(root: Path, fala: str) -> str:
    assert cc.main(["--root", str(root), "--add", "--quote", fala]) == 0
    (arquivo,) = (root / cc.LEDGER_DIR).glob("DEV-*.json")
    arquivo_id = arquivo.stem
    arquivo.unlink()  # o agente seguinte nasce do mesmo main: sem o arquivo do anterior
    return arquivo_id


def test_intakes_concorrentes_recebem_ids_diferentes(tmp_path: Path, remoto: Path):
    agentes = [_agente(tmp_path, remoto, f"a{n}") for n in range(4)]

    with ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(lambda root: _intake(root, f"fala de {root.name}"), agentes))

    assert len(set(ids)) == 4, ids


def test_intake_pula_o_id_que_outro_agente_reservou(tmp_path: Path, remoto: Path):
    a, b = _agente(tmp_path, remoto, "a"), _agente(tmp_path, remoto, "b")

    primeiro = _intake(a, "primeira fala")
    segundo = _intake(b, "segunda fala")

    assert primeiro != segundo
    assert int(segundo.rsplit("-", 1)[1]) == int(primeiro.rsplit("-", 1)[1]) + 1


def test_sem_rede_nao_devolve_id_e_nao_cria_arquivo(tmp_path: Path, capsys):
    root = _agente(tmp_path, tmp_path / "nao-existe.git", "a")

    code = cc.main(["--root", str(root), "--add", "--quote", "fala do dono aqui"])

    assert code == 2
    assert list((root / cc.LEDGER_DIR).glob("DEV-*.json")) == []
    assert "[FAIL]" in capsys.readouterr().err
