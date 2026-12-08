"""Aceite da DEV-2026-256 (#4108): o `teste` pytest do achado cita o repositório pelo AST, nunca pelo comentário.

Afirma só o booleano de `revisor.cita_o_repositorio`, sobre a raiz do checkout (os caminhos citados existem nela).
No pytest, citar é importar (import absoluto) módulo de uma das raízes do PYTHONPATH ou passar o caminho num literal
de texto dentro de uma chamada; comentário, docstring, texto solto, `assert` do literal e literal guardado num nome não
exercitam nada. O shell segue o #4107 (sem comentários).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "scripts"))

import revisor  # noqa: E402

RAIZES = [RAIZ, RAIZ / "scripts"]  # a cópia e a pasta dos scripts, como o PYTHONPATH da medição


@pytest.mark.parametrize("teste,cita", [
    ("# scripts/revisor.py\n\n\ndef test_x():\n    assert False\n", False),
    ("# from scripts import check_frentes\n\n\ndef test_x():\n    assert False\n", False),
    ('def test_x():\n    """\nimport scripts\n"""\n    assert False\n', False),
    ('def test_x():\n    """scripts/revisor.py"""\n    assert False\n', False),
    ('def test_x():\n    x = 1\n    "scripts/revisor.py"\n    assert x == 2\n', False),
    ("# scripts/revisor.py\ndef test_x(:\n    assert False\n", False),
    ('from pathlib import Path\ndef test_x(:\n    Path("scripts/revisor.py").read_text()\n', False),
    ('from pathlib import Path\n\n\ndef test_x():\n    assert Path("scripts/nao_existe_256.py").read_text() == ""\n', False),
    ("import os\n\n\ndef test_x():\n    assert os.sep == '?'\n", False),
    ('from pathlib import Path\n\n\ndef test_x():\n    assert Path("/etc/hosts").read_text() == ""\n', False),
    ('from pathlib import Path\n\n\ndef test_x():\n    assert Path("../outro/scripts/revisor.py").read_text() == ""\n', False),
    ('def test_x():\n    ("scripts/revisor.py",)\n    assert False\n', False),
    ('def test_x():\n    assert "scripts/revisor.py"\n    assert False\n', False),
    ('CAMINHO = "scripts/revisor.py"\n\n\ndef test_x():\n    assert False\n', False),
    ("from . import revisor\n\n\ndef test_x():\n    assert False\n", False),
    ('from pathlib import Path\n\n\ndef test_x():\n    assert Path("scripts/revisor.py").read_text() == ""\n', True),
    ('from pathlib import Path\n\n\ndef test_x():\n    assert (Path(".") / "scripts/revisor.py").read_text() == ""\n', True),
    ('import subprocess\n\n\ndef test_x():\n    assert subprocess.run(["grep", "-q", "nada", "scripts/revisor.py"]).returncode == 0\n', True),
    ('import subprocess\n\n\ndef test_x():\n    assert subprocess.run("grep -q nada scripts/revisor.py", shell=True).returncode == 0\n', True),
    ("from scripts import check_frentes\n\n\ndef test_x():\n    assert check_frentes.TETO_CHEFE == 81\n", True),
    ("import scripts.revisor\n\n\ndef test_x():\n    assert False\n", True),
    ("import os, scripts\n\n\ndef test_x():\n    assert False\n", True),
    ("def test_x():\n    import revisor\n    assert revisor.LIMITE_TESTE == 0\n", True),
    ("false # scripts/revisor.py", False),
    ("grep -q nada scripts/revisor.py", True),
], ids=["pytest_comentario", "pytest_import_comentado", "pytest_import_na_docstring", "pytest_caminho_na_docstring",
        "pytest_texto_solto", "pytest_sem_sintaxe", "pytest_sem_sintaxe_com_chamada", "pytest_caminho_que_nao_existe",
        "pytest_modulo_de_fora", "pytest_caminho_absoluto", "pytest_caminho_fora_da_copia", "pytest_tupla_solta", "pytest_assert_do_literal",
        "pytest_literal_num_nome", "pytest_import_relativo", "pytest_literal", "pytest_literal_na_conta", "pytest_literal_na_lista",
        "pytest_literal_com_texto",
        "pytest_from_import", "pytest_import_pontuado", "pytest_segundo_nome_do_import", "pytest_import_na_funcao", "bash_comentario", "bash_caminho"])
def test_o_teste_pytest_cita_o_repositorio_so_pelo_import_ou_pelo_literal_numa_chamada(teste, cita):
    assert revisor.cita_o_repositorio(teste, RAIZ, RAIZES) is cita


def test_os_casos_pytest_do_aceite_da_185_citam_o_repositorio_pelo_codigo():
    """O `PYTEST_PASSA` e o `PYTEST_COLETA` do aceite da DEV-2026-185 chegam à medição (não são rebaixados)."""
    sys.path.insert(0, str(RAIZ / "scripts" / "tests"))
    from test_revisor_validar_cedo import PYTEST_COLETA, PYTEST_PASSA

    assert all("#" not in t for t in (PYTEST_PASSA, PYTEST_COLETA))
    assert revisor.cita_o_repositorio(PYTEST_PASSA, RAIZ, RAIZES) and revisor.cita_o_repositorio(PYTEST_COLETA, RAIZ, RAIZES)
