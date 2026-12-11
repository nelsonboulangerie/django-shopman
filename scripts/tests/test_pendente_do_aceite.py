"""O cadeado dos testes de scripts reconhece o aceite pendente de qualquer nome (#4408).

O `_pendente` nasceu preso a `pendente_test_*.py`, mas `check_frentes.caminho_pendente` nomeia
todo aceite como `pendente_<nome final>`: um aceite `scripts/tests/caso.py` vira
`scripts/tests/pendente_caso.py` e o cadeado o tratava como órfão.
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "tests"))

from check_frentes import caminho_pendente  # noqa: E402
from test_local_ci import _pendente  # noqa: E402


def test_o_cadeado_ignora_o_pendente_de_um_aceite_fora_do_padrao_test():
    pendente = caminho_pendente("scripts/tests/caso.py")
    assert pendente == "scripts/tests/pendente_caso.py"
    assert _pendente(pendente)


def test_o_cadeado_continua_ignorando_o_pendente_do_aceite_test():
    pendente = caminho_pendente("scripts/tests/test_caso.py")
    assert pendente == "scripts/tests/pendente_test_caso.py"
    assert _pendente(pendente)


def test_o_cadeado_nao_ignora_arquivo_que_nao_e_pendente_python():
    assert not _pendente("scripts/tests/pendente_x.json")
    assert not _pendente("scripts/tests/pendente_test_w.txt")
    assert not _pendente("scripts/tests/fixtures/x_pendente_test_y.py")

