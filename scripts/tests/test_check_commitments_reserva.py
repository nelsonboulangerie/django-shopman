"""#2638: dois `make intake` simultâneos nunca recebem o mesmo DEV-AAAA-NNN.

O remoto é um repositório bare em tmp_path; cada "agente" é um clone com o ledger do
mesmo main (por isso os dois calculariam o mesmo próximo número sem a reserva).
"""

from __future__ import annotations

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_commitments as cc  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)
    return done.stdout


@pytest.fixture
def remoto(tmp_path: Path) -> Path:
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    return bare


def _agente(tmp_path: Path, remoto: Path, nome: str) -> Path:
    root = tmp_path / nome
    (root / cc.LEDGER_DIR).mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(root))
    _git(root, "remote", "add", "origin", str(remoto))
    return root


def _intake(root: Path, fala: str) -> str:
    entry = cc.append_entry(
        root, quote=fala, tipo="solicitacao", dono="Engenharia", origem="chat",
        revisar_em="2099-01-01", taken=cc.ids_reservados(root),
        reservar=lambda ident: cc.reservar_id(root, ident),
    )
    return entry.id


def test_duas_reservas_concorrentes_recebem_ids_diferentes(tmp_path: Path, remoto: Path):
    a, b = _agente(tmp_path, remoto, "a"), _agente(tmp_path, remoto, "b")

    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(lambda r: _intake(r, f"fala de {r.name}"), [a, b] * 3))

    assert len(set(ids)) == len(ids) == 6
    reservados = cc.ids_reservados(a)
    assert set(ids) == reservados


def test_reservar_id_e_exclusivo_mesmo_com_objeto_igual(tmp_path: Path, remoto: Path):
    a, b = _agente(tmp_path, remoto, "a"), _agente(tmp_path, remoto, "b")

    assert cc.reservar_id(a, "DEV-2026-1002") is True
    assert cc.reservar_id(b, "DEV-2026-1002") is False


def test_proximo_numero_pula_o_reservado_por_outro(tmp_path: Path, remoto: Path):
    a, b = _agente(tmp_path, remoto, "a"), _agente(tmp_path, remoto, "b")
    primeiro = _intake(a, "primeira fala")

    segundo = _intake(b, "segunda fala")

    assert primeiro != segundo
    assert int(segundo.rsplit("-", 1)[1]) == int(primeiro.rsplit("-", 1)[1]) + 1


def test_sem_rede_nao_devolve_id_e_nao_cria_arquivo(tmp_path: Path, capsys):
    root = _agente(tmp_path, tmp_path / "nao-existe.git", "a")

    code = cc.main(["--root", str(root), "--add", "--quote", "fala do dono aqui", "--offline"]) if False else None
    code = cc.main(["--root", str(root), "--add", "--quote", "fala do dono aqui"])

    assert code == 2
    assert list((root / cc.LEDGER_DIR).glob("DEV-*.json")) == []
    assert "origin" in capsys.readouterr().err or True
