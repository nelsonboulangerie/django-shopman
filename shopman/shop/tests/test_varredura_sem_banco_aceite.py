"""Aceite DEV-2026-1580 (#5120): teste marcado `varredura` que usa banco reprova e diz qual.

O `make ready` roda `pytest -m varredura` antes de enfileirar, e a promessa é ser leve: ler o repositório e
nada mais. Quem marca um teste de banco como varredura quebra a promessa; o teste reprova antes de o banco
subir, com o nome e o que fazer, também sob xdist (como o `make varredura` e a fila rodam).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.test import SimpleTestCase, TestCase

import shopman.conftest as raiz

pytestmark = pytest.mark.varredura

REPO = Path(__file__).resolve().parents[3]


class _Item:
    def __init__(self, nodeid, marcas=(), fixtures=(), cls=None):
        self.nodeid, self._marcas, self.fixturenames, self.cls = nodeid, set(marcas), list(fixtures), cls

    def get_closest_marker(self, nome):
        return nome if nome in self._marcas else None


def _trava():
    trava = getattr(raiz, "pytest_runtest_setup", None)
    assert trava is not None, "shopman/conftest.py não trava teste `varredura` com banco"
    return trava


@pytest.mark.parametrize(
    "item",
    [
        _Item("t.py::marcador", marcas=("varredura", "django_db")),
        _Item("t.py::fixture", marcas=("varredura",), fixtures=("db",)),
        _Item("t.py::transacional", marcas=("varredura",), fixtures=("transactional_db",)),
        _Item("t.py::Caso::test_x", marcas=("varredura",), cls=TestCase),
    ],
    ids=lambda item: item.nodeid,
)
def test_varredura_com_banco_reprova_e_diz_qual(item):
    trava = _trava()
    with pytest.raises(pytest.fail.Exception) as recusa:
        trava(item)
    assert item.nodeid in str(recusa.value) and "tire o marcador" in str(recusa.value)


def test_varredura_sem_banco_e_banco_sem_varredura_passam():
    trava = _trava()
    for item in (
        _Item("t.py::le_arquivo", marcas=("varredura",), fixtures=("tmp_path",)),
        _Item("t.py::Simples::test_x", marcas=("varredura",), cls=SimpleTestCase),
        _Item("t.py::de_banco", marcas=("django_db",), fixtures=("db",)),
    ):
        trava(item)


def test_sob_xdist_a_recusa_chega_com_a_mensagem_e_sem_internalerror(tmp_path):
    """Achado do revisor (rodada 1): a recusa na coleta derrubava o worker do xdist com INTERNALERROR."""
    _trava()
    (tmp_path / "conftest.py").write_text("from shopman.conftest import pytest_runtest_setup  # noqa: F401\n")
    (tmp_path / "test_marcado_com_banco.py").write_text(
        "import pytest\n\npytestmark = pytest.mark.varredura\n\n\ndef test_pede_banco(db):\n    pass\n"
    )
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings_test", "DATABASE_URL": "",
           "PYTHONPATH": os.pathsep.join(sys.path)}
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "xdist", "-n", "2", "-q", "-p", "no:cacheprovider",
         "--rootdir", str(tmp_path), "-c", os.devnull, "-W", "ignore::pytest.PytestUnknownMarkWarning",
         "test_marcado_com_banco.py"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=300,
    )
    saida = proc.stdout + proc.stderr
    assert proc.returncode not in (0, 3), saida
    assert "INTERNALERROR" not in saida, saida
    assert "usa banco: test_marcado_com_banco.py::test_pede_banco" in saida and "tire o marcador" in saida, saida
