"""Trava da #5090: DTZ002/DTZ011 no código de produção, com os testes isentos.

Medido em 12/12/2026: 675 ocorrências de `date.today()` no repositório, 5 delas
no código de produção do Django, em 4 arquivos. O `ruff check .` do projeto
passa a selecionar as duas regras; este aceite roda o ruff com a seleção
explícita em `shopman/` e `config/` para reprovar mesmo que o `select` do
pyproject volte a encolher.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
PRODUCAO = ("shopman", "config")
REGRAS = ("DTZ002", "DTZ011")
TRECHO = "from datetime import date\nhoje = date.today()\n"


def _ruff() -> str:
    """O ruff do mesmo ambiente do pytest; a CI o instala pelo `make install`."""
    ao_lado = Path(sys.executable).with_name("ruff")
    if ao_lado.is_file():
        return str(ao_lado)
    achado = shutil.which("ruff")
    assert achado, "ruff não encontrado no ambiente: sem ele a trava não roda"
    return achado


def _rodar(*args: str, entrada: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_ruff(), "check", "--no-cache", *args],
        cwd=RAIZ,
        input=entrada,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_producao_nao_le_o_relogio_do_sistema():
    resultado = _rodar("--select", ",".join(REGRAS), *PRODUCAO)
    assert resultado.returncode == 0, (
        "date.today() no código de produção: troque por timezone.localdate()\n"
        f"{resultado.stdout}{resultado.stderr}"
    )


def test_config_liga_dtz_e_isenta_os_testes():
    config = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))
    lint = config["tool"]["ruff"]["lint"]
    assert set(REGRAS) <= set(lint["select"]), "o select do ruff não liga DTZ002/DTZ011"
    assert lint.get("per-file-ignores"), "sem per-file-ignores os testes com date.today() reprovariam"
    isento = _rodar(
        "--select", ",".join(REGRAS), "--stdin-filename", "shopman/shop/tests/exemplo.py", "-", entrada=TRECHO
    )
    assert isento.returncode == 0, f"teste não isento: {isento.stdout}{isento.stderr}"
    cobrado = _rodar(
        "--select", ",".join(REGRAS), "--stdin-filename", "shopman/shop/services/exemplo.py", "-", entrada=TRECHO
    )
    assert cobrado.returncode == 1 and "DTZ011" in cobrado.stdout, (
        f"produção não cobrada: {cobrado.stdout}{cobrado.stderr}"
    )
