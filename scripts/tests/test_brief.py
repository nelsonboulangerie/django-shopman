from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import brief

SPEC = Path(__file__).resolve().parents[2] / "docs/plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md"
HEAD = {
    "id": "DEV-2026-170", "tipo": "frente", "estado": "ABERTA",
    "aceite": ["tests/journeys/j12.spec.ts", "tests/j13.spec.ts"],
    "tarefas": [
        {"n": 1, "papel": "aceite", "modelo": "sonnet", "pode_tocar": ["tests/**"]},
        {"n": 2, "papel": "execucao", "modelo": "sonnet", "teto_linhas": 400,
         "pode_tocar": ["a/b.py", "a/test_*.py"]},
    ],
}
CORPO = """## Jornada (aprovada pelo dono)
Cliente aplica o cupom.

## Pronto é
Teste verde.

## O que a base já resolve
Nada.

## Notas por tarefa
### Tarefa 1
Nota um.

### Tarefa 2
Nota dois.
Segunda linha.

### Tarefa 3
Nota três.
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    pasta = tmp_path / "docs/frentes"
    pasta.mkdir(parents=True)
    (pasta / "DEV-2026-170.md").write_text(f"---\n{json.dumps(HEAD, indent=2)}\n---\n{CORPO}", encoding="utf-8")
    return tmp_path


def test_brief_sai_inteiro_e_na_ordem(root: Path):
    texto = brief.montar("DEV-2026-170", 2, root)
    marcas = ["Cliente aplica o cupom.", "Teste verde.", "Nota dois.\nSegunda linha.", "- a/b.py",
              "- a/test_*.py", "400", "- tests/journeys/j12.spec.ts", "- tests/j13.spec.ts",
              "Você implementa só esta tarefa.", "Conjunto mínimo do Nuxt UI"]
    posicoes = [texto.index(m) for m in marcas]
    assert posicoes == sorted(posicoes)
    assert "Nota um." not in texto and "Nota três." not in texto and "Nada." not in texto


def test_teto_padrao_quando_a_tarefa_nao_declara(root: Path):
    assert "## Teto de linhas adicionadas\n600" in brief.montar("DEV-2026-170", 1, root)


def test_bloco_fixo_e_o_da_spec():
    citacao = SPEC.read_text(encoding="utf-8").split("### 3.3", 1)[1].split("### 3.4", 1)[0]
    bloco = " ".join(line[2:] for line in citacao.splitlines() if line.startswith("> "))
    assert brief.BLOCO_FIXO == bloco


def test_frente_ou_tarefa_inexistente_da_codigo_2(root: Path, capsys):
    assert brief.main(["--frente", "DEV-2026-999", "--tarefa", "1", "--root", str(root)]) == 2
    assert "não existe" in capsys.readouterr().err
    assert brief.main(["--frente", "DEV-2026-170", "--tarefa", "9", "--root", str(root)]) == 2
    assert "tarefa 9 não existe" in capsys.readouterr().err
    assert brief.main(["--frente", "DEV-2026-170", "--tarefa", "2", "--root", str(root)]) == 0


def test_bloco_do_aceite_muda_conforme_o_caso(root: Path):
    execucao = brief.montar("DEV-2026-170", 2, root)
    assert "Não toque no aceite: entregar é `git mv tests/journeys/pendente_j12.spec.ts tests/journeys/j12.spec.ts`" in execucao
    assert "`git mv tests/pendente_j13.spec.ts tests/j13.spec.ts`" in execucao and "marca" not in execucao.split("## Regras")[1]
    aceite = brief.montar("DEV-2026-170", 1, root)
    assert "Escreva o teste em `tests/journeys/pendente_j12.spec.ts`, `tests/pendente_j13.spec.ts`, sem marca" in aceite
    assert "pytest tests/journeys/pendente_j12.spec.ts" in aceite
    reparo = {**HEAD, "tipo": "reparo", "aceite": ["./a/test_x.py"]}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(reparo)}\n---\n{CORPO}", encoding="utf-8")
    texto = brief.montar("DEV-2026-170", 2, root)  # o aceite a/test_x.py casa o a/test_*.py do pode_tocar
    assert "pode alterá-lo, sem afrouxar o que ele prova" in texto
    assert "git mv" not in texto.split("## Regras")[1]
    ficha = {**reparo, "tarefas": [{"n": 1, "papel": "aceite", "modelo": "s", "pode_tocar": ["a/test_x.py"]}]}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    assert "pode alterá-lo" in brief.montar("DEV-2026-170", 1, root)  # reparo vale para qualquer papel


def test_aceite_que_nao_e_lista_e_recusado_em_um_lugar_so(root: Path):
    ficha = {**HEAD, "aceite": "tests/a.py"}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    with pytest.raises(brief.BriefError, match="'aceite' tem de ser lista de caminhos"):
        brief.montar("DEV-2026-170", 2, root)
