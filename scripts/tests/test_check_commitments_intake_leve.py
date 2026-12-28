"""O intake acha o próximo número pela reserva do remoto, sem varrer branch nem consultar o GitHub (28/12/2026).

Cada `make intake` fazia `git grep` em mais de 4,8 mil branches, por minutos; onze ao mesmo tempo levaram a máquina a
carga 68. A reserva (`refs/compromissos/*`, DEV-2026-1017) já responde por todas. Sem rede de verdade: o `origin` é um
repositório local."""
from __future__ import annotations

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import check_commitments as cc  # noqa: E402

ANO = "2026"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          capture_output=True, text=True, check=True).stdout


def _registra(root: Path, numero: int) -> None:
    pasta = root / cc.LEDGER_DIR
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / f"DEV-{ANO}-{numero}.json").write_text(f'{{"id": "DEV-{ANO}-{numero}"}}\n')


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """Um clone com o 1500 no `main` (criado sem reserva) e o 1700 reservado por outra máquina."""
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(tmp_path / "origin.git")], check=True)
    root = tmp_path / "clone"
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    _git(root, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _registra(root, 1500)
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "main")
    _git(root, "push", "-q", "origin", "main", f"main:refs/compromissos/DEV-{ANO}-1700")
    _git(root, "fetch", "-q", "origin")
    return root


def _espia(comandos: list[list[str]]):
    def run(cmd, **kwargs):
        comandos.append(list(cmd))
        if cmd[0] == "gh":
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return subprocess.run(cmd, **kwargs)
    return run


def test_nao_varre_branch_nem_consulta_o_github(clone):
    for n in range(5):
        _git(clone, "branch", f"b{n}")
    comandos: list[list[str]] = []
    ids = cc.inflight_ids(clone, run=_espia(comandos))
    assert {f"DEV-{ANO}-1500", f"DEV-{ANO}-1700"} <= ids
    pesados = [c for c in comandos if c[0] == "gh" or {"grep", "fetch"} & set(c) or any("refs/heads/b" in a for a in c)]
    assert not pesados, f"o intake voltou a varrer: {pesados}"
    assert len(comandos) <= 4


def test_numero_sem_reserva_no_main_ou_na_worktree_tambem_e_pulado(clone):
    _git(clone, "worktree", "add", "-q", str(clone.parent / "outra"), "-b", "outra")
    _registra(clone.parent / "outra", 1800)
    assert cc.next_id([], int(ANO), cc.inflight_ids(clone, run=_espia([]))) == f"DEV-{ANO}-1801"


def test_dois_pedidos_ao_mesmo_tempo_recebem_numeros_diferentes(clone):
    """Os dois leem a mesma lista; a reserva no remoto decide quem fica com o número."""
    em_uso = cc.inflight_ids(clone, run=_espia([]))

    def pede(_n: int) -> str:
        em_uso_dele = set(em_uso)
        while not cc.reservar_id(clone, ident := cc.next_id([], int(ANO), em_uso_dele)):
            em_uso_dele.add(ident)
        return ident

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(pede, range(2))) == [f"DEV-{ANO}-1701", f"DEV-{ANO}-1702"]


def test_sem_rede_o_offline_ve_as_branches_locais(clone):
    _git(clone, "checkout", "-q", "-b", "rascunho")
    _registra(clone, 1750)
    _git(clone, "add", ".")
    _git(clone, "commit", "-qm", "rascunho")
    _git(clone, "checkout", "-q", "main")
    assert f"DEV-{ANO}-1750" in cc.inflight_ids(clone, offline=True)
