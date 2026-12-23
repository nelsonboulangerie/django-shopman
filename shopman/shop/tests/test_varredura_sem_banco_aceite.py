"""Aceite DEV-2026-1580 (#5120): teste marcado `varredura` que usa banco reprova a coleta.

O `make ready` roda `pytest -m varredura` antes de enfileirar, e a promessa é ser leve: ler o repositório e
nada mais. Quem marca um teste de banco como varredura quebra a promessa; a coleta recusa e diz qual teste.
"""

from __future__ import annotations

import pytest
from django.test import SimpleTestCase, TestCase

import shopman.conftest as raiz

pytestmark = pytest.mark.varredura


class _Item:
    def __init__(self, nodeid, marcas=(), fixtures=(), cls=None):
        self.nodeid, self._marcas, self.fixturenames, self.cls = nodeid, set(marcas), list(fixtures), cls

    def get_closest_marker(self, nome):
        return nome if nome in self._marcas else None


def _trava():
    trava = getattr(raiz, "pytest_collection_modifyitems", None)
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
def test_varredura_com_banco_reprova_a_coleta_e_diz_qual(item):
    trava = _trava()
    with pytest.raises(pytest.UsageError) as recusa:
        trava(None, [item])
    assert item.nodeid in str(recusa.value) and "tire o marcador" in str(recusa.value)


def test_varredura_sem_banco_e_banco_sem_varredura_passam():
    trava = _trava()
    trava(None, [
        _Item("t.py::le_arquivo", marcas=("varredura",), fixtures=("tmp_path",)),
        _Item("t.py::Simples::test_x", marcas=("varredura",), cls=SimpleTestCase),
        _Item("t.py::de_banco", marcas=("django_db",), fixtures=("db",)),
    ])
