"""Aceite da lacuna da auditoria #4708 na trava de ficha real (DEV-2026-289).

A auditoria do PR #4699 mediu que o aceite da DEV-2026-289 só exercita a declaração anotada
``EXERCISES: tuple[...] = (...)`` quando ela não é lida. Um teste que declara a ``EXERCISES``
anotada e depois lê ``ROOT / EXERCISES[0]`` escaparia da trava, porque uma implementação que
sempre isenta ``ast.AnnAssign`` passaria por todos os casos do aceite.

No main de antes este aceite falha por ``AssertionError``: o caso não existe em
``scripts/tests/test_check_frentes_ficha_real.py``. No PR ele lê o teste real e executa a
trava numa raiz temporária, sem Django, rede, git ou banco.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from scripts import check_frentes as guard

RAIZ = Path(__file__).resolve().parents[2]
ACEITE_DA_289 = RAIZ / "scripts/tests/test_check_frentes_ficha_real.py"
FICHA = RAIZ / "docs/frentes/DEV-2026-1070.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1070.json"
ACEITE = "docs/tests/test_lacunas_4708.py"
X = "scripts/tests/test_x.py"
PREFIXO = re.compile(r"^Ficha real: (\S+?):(\d+): ")
ANOTADA = 'EXERCISES: tuple[str, ...] = ("docs/frentes/DEV-2099-901.md",)\n'
LE = "def test_le():\n    return (ROOT / EXERCISES[0]).read_text()\n"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _raiz(tmp_path: Path, arquivos: dict[str, str]) -> Path:
    (tmp_path / "docs/frentes").mkdir(parents=True)
    (tmp_path / "docs/frentes/DEV-2099-901.md").write_text('---\n{"estado": "ABERTA"}\n---\n', encoding="utf-8")
    for caminho, texto in arquivos.items():
        (tmp_path / caminho).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / caminho).write_text(texto, encoding="utf-8")
    return tmp_path


def _pares(linhas: list[str]) -> list[tuple[str, int]]:
    pares = []
    for linha in linhas:
        achado = PREFIXO.match(linha)
        assert achado, linha
        pares.append((achado.group(1), int(achado.group(2))))
    return pares


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def test_o_aceite_da_289_cobre_a_exercises_anotada_lida():
    funcoes = {
        n.name: ast.unparse(n)
        for n in ast.parse(_texto(ACEITE_DA_289)).body
        if isinstance(n, ast.FunctionDef)
    }
    casos = [texto for nome, texto in funcoes.items() if "anotada" in nome and "lida" in nome]
    assert casos, (
        "o aceite da DEV-2026-289 não tem caso para a EXERCISES anotada e lida: "
        "`EXERCISES: tuple[...] = (...)` seguida de `ROOT / EXERCISES[0]`"
    )
    assert any("EXERCISES: tuple[str, ...]" in texto and "EXERCISES[0]" in texto for texto in casos), (
        "o caso anotado não declara a anotação e a leitura da EXERCISES"
    )


def test_a_trava_conta_a_exercises_anotada_lida(tmp_path):
    raiz = _raiz(tmp_path, {X: ANOTADA + "\n\n" + LE})
    assert _pares(guard.fichas_reais(raiz)) == [(X, 1)]


def test_a_trava_nao_conta_a_exercises_anotada_nao_lida(tmp_path):
    raiz = _raiz(tmp_path, {X: ANOTADA})
    assert guard.fichas_reais(raiz) == []


def test_a_ficha_do_reparo_e_o_compromisso_estao_fechados():
    cabecalho = _cabecalho(FICHA)
    assert cabecalho["id"] == "DEV-2026-1070"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["tipo"] == "reparo"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    assert "scripts/tests/test_check_frentes_ficha_real.py" in tarefa["pode_tocar"]
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "4708" in compromisso["prova"]
