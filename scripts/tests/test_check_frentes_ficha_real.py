"""DEV-2026-289 (#4378): teste de scripts/tests que lê ficha real de docs/frentes sem forçar o estado reprova.

O teste que depende do ``estado`` vivo de uma ficha quebra o ``main`` quando a frente fecha (reparos 186 e 187).
A trava (``check_frentes.fichas_reais`` e ``checar_ficha_real``) lê os testes pelo AST e aponta
``Ficha real: <arquivo>:<linha>:``; a dívida de hoje mora em ``FICHA_REAL_DIVIDA`` e só desce. O aceite afirma só
sobre o par (arquivo, linha) do prefixo e sobre o prefixo ``Ficha real: <arquivo>: `` da dívida encolhida.
Sem Django, sem rede e sem git: roda com ``-p no:django``.
"""

from __future__ import annotations

import re
from pathlib import Path

from scripts import check_frentes as guard

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda.
EXERCISES = ("docs/frentes/DEV-*.md", "scripts/tests/**/*.py")

PREFIXO = re.compile(r"^Ficha real: (\S+?):(\d+): ")
X = "scripts/tests/test_x.py"
LE = 'texto = (ROOT / "docs/frentes/DEV-2099-901.md").read_text()'


def _raiz(tmp_path: Path, arquivos: dict[str, str]) -> Path:
    """Uma raiz com a ficha DEV-2099-901 em docs/frentes e os arquivos plantados."""
    (tmp_path / "docs/frentes").mkdir(parents=True)
    (tmp_path / "docs/frentes/DEV-2099-901.md").write_text('---\n{"estado": "ABERTA"}\n---\n', encoding="utf-8")
    for caminho, texto in arquivos.items():
        (tmp_path / caminho).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / caminho).write_text(texto, encoding="utf-8")
    return tmp_path


def _trava(nome: str):
    """A função `nome` de check_frentes; sem ela, o caso falha por asserção (a trava não existe)."""
    funcao = getattr(guard, nome, None)
    assert callable(funcao), f"check_frentes.{nome} não existe"
    return funcao


def _onde(linhas: list[str]) -> list[tuple[str, int]]:
    """O par (arquivo, linha) de cada ocorrência; linha fora do prefixo reprova."""
    pares = []
    for linha in linhas:
        achado = PREFIXO.match(linha)
        assert achado, linha
        pares.append((achado.group(1), int(achado.group(2))))
    return pares


def _linha_de(texto: str, trecho: str) -> int:
    return next(n for n, linha in enumerate(texto.splitlines(), 1) if trecho in linha)


def test_le_sem_forcar_o_estado_reprova(tmp_path):
    teste = f"from pathlib import Path\nROOT = Path(__file__).resolve().parents[2]\n\n\ndef test_le():\n    {LE}\n"
    raiz = _raiz(tmp_path, {X: teste})
    assert _onde(_trava("fichas_reais")(raiz)) == [(X, _linha_de(teste, "DEV-2099-901.md"))]


def test_forcar_o_estado_isenta_so_a_propria_funcao(tmp_path):
    teste = (
        "import json\n\n\n"
        "def _aberta(texto):\n    return {**json.loads(texto), \"estado\": \"ABERTA\"}\n\n\n"
        f"def test_forca_aqui():\n    {LE}\n    return {{**json.loads(texto), \"estado\": \"ABERTA\"}}\n\n\n"
        f"def test_forca_pela_auxiliar():\n    {LE}\n    return _aberta(texto)\n\n\n"
        "def test_nao_forca():\n    texto = open(\"docs/frentes/DEV-2099-901.md\").read()\n    return texto\n\n\n"
        f"async def test_assincrono():\n    {LE}\n    return {{\"estado\": \"ABERTA\"}}\n\n\n"
        "class TestClasse:\n    CAB = {\"estado\": \"ABERTA\"}\n\n"
        f"    def test_forca(self):\n        {LE}\n        return {{\"estado\": \"ABERTA\"}}\n\n"
        "    def test_metodo_nao_forca(self):\n        return open(\"docs/frentes/DEV-2099-901.md\" + \"\").read()\n"
    )
    raiz = _raiz(tmp_path, {X: teste})
    assert _onde(_trava("fichas_reais")(raiz)) == [(X, _linha_de(teste, 'open("docs/frentes/DEV-2099-901.md")')),
                                               (X, _linha_de(teste, 'open("docs/frentes/DEV-2099-901.md" + "")'))]


def test_exercises_lida_conta(tmp_path):
    teste = ('EXERCISES = ("docs/frentes/DEV-2099-901.md",)\n\n\n'
             "def test_le():\n    return (ROOT / EXERCISES[0]).read_text()\n")
    assert _onde(_trava("fichas_reais")(_raiz(tmp_path, {X: teste}))) == [(X, 1)]


def test_exercises_anotada_lida_conta(tmp_path):
    teste = ('EXERCISES: tuple[str, ...] = ("docs/frentes/DEV-2099-901.md",)\n\n\n'
             "def test_le():\n    return (ROOT / EXERCISES[0]).read_text()\n")
    assert _onde(_trava("fichas_reais")(_raiz(tmp_path, {X: teste}))) == [(X, 1)]


def test_o_que_nao_le_ficha_real_nao_conta(tmp_path):
    teste = (
        '"""Lê docs/frentes/DEV-2099-901.md na docstring do módulo."""\n'
        'EXERCISES = ("docs/frentes/DEV-2099-901.md",)\n\n\n'
        "def test_a():\n"
        '    """A docstring da função cita DEV-2099-901.md."""\n'
        "    # comentário: docs/frentes/DEV-2099-901.md\n"
        '    return ("docs/frentes/DEV-2099-902.md", "DEV-2099-901")\n\n\n'
        "class TestC:\n"
        '    """A docstring da classe cita DEV-2099-901.md."""\n'
    )
    anotada = 'EXERCISES: tuple[str, ...] = ("docs/frentes/DEV-2099-901.md",)\n'
    quebrado = "def (\n"
    raiz = _raiz(tmp_path, {X: teste, "scripts/tests/test_anotada.py": anotada, "scripts/tests/fixtures/quebrado.py": quebrado})
    assert _trava("fichas_reais")(raiz) == []


def test_constante_de_modulo_pendente_e_subpasta_contam(tmp_path):
    pendente = 'FICHA = "docs/frentes/DEV-2099-901.md"\n\n\ndef test_forca():\n    return {"estado": "ABERTA"}\n'
    dupla = ('PASTA = "docs/frentes"\nDUAS = "docs/frentes/DEV-2099-901.md docs/frentes/DEV-2099-901.md"\n'
             'MONTADA = f"{PASTA}/DEV-2099-901.md"\n')
    z = "scripts/tests/fixtures/z.py"
    raiz = _raiz(tmp_path, {"scripts/tests/pendente_test_y.py": pendente, z: dupla})
    assert _onde(_trava("fichas_reais")(raiz)) == [(z, 2), (z, 2), (z, 3), ("scripts/tests/pendente_test_y.py", 1)]


def test_a_divida_so_encolhe(tmp_path):
    teste = f"def test_um():\n    {LE}\n\n\ndef test_dois():\n    {LE}\n"
    raiz = _raiz(tmp_path, {X: teste, "scripts/tests/test_w.py": f"def test_w():\n    {LE}\n"})
    duas = [(X, 2), (X, 6)]
    assert _onde(_trava("checar_ficha_real")(raiz, {X: 2, "scripts/tests/test_w.py": 1})) == []
    assert _onde(_trava("checar_ficha_real")(raiz, {X: 1, "scripts/tests/test_w.py": 1})) == duas
    encolheu = _trava("checar_ficha_real")(raiz, {X: 3, "scripts/tests/test_w.py": 1})
    assert len(encolheu) == 1 and encolheu[0].startswith(f"Ficha real: {X}: ")
    assert _onde(_trava("checar_ficha_real")(raiz, {X: 2})) == [("scripts/tests/test_w.py", 2)]
    sumiu = _trava("checar_ficha_real")(raiz, {X: 2, "scripts/tests/test_w.py": 1, "scripts/tests/test_sumiu.py": 1})
    assert len(sumiu) == 1 and sumiu[0].startswith("Ficha real: scripts/tests/test_sumiu.py: ")


def test_o_repositorio_nao_tem_ficha_real_nova():
    assert _trava("checar_ficha_real")(guard.ROOT) == []
    divida = getattr(guard, "FICHA_REAL_DIVIDA", None)
    assert isinstance(divida, dict) and all(isinstance(k, str) for k in divida)
    assert all(type(v) is int and v > 0 for v in divida.values())
    assert sum(divida.values()) <= 4  # a medida de 09/12; só desce
