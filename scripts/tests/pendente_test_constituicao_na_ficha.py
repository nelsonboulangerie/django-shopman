"""Aceite da DEV-2026-172, tarefa 2: a Constituição na ficha (guarda) e no brief.

Escrito antes do código (§3.4 da spec do esquema): falha hoje e o arquivo se chama `pendente_test_*`,
fora do `make test`. A tarefa 5 o renomeia para `test_*` quando o código passa.
A data de criação da ficha é a do ledger (`criado`), onde o `make intake` a grava.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from scripts import brief
from scripts import check_frentes as guard

ROOT = Path(__file__).resolve().parents[2]
CONSTITUICAO = Path("docs/constitution.md")
PRINCIPIOS = Path("docs/reference/principios-omotenashi-kaizen.md")
LINK_O1 = "[O1](../reference/principios-omotenashi-kaizen.md#o1-toda-recusa-diz-o-que-aconteceu-e-o-que-resolve)"
LINK_C3 = "[C3](../constitution.md#c3-identidade-cross-domain-usa-refs-textuais)"
LINK_O9 = "[O9](../reference/principios-omotenashi-kaizen.md#o9-codigo-que-nao-existe)"
# código inventado com âncora que existe: o código sai do rótulo do link, então reprova do mesmo jeito
LINK_O9_ANCORA_VALIDA = "[O9](../reference/principios-omotenashi-kaizen.md#o1-toda-recusa-diz-o-que-aconteceu-e-o-que-resolve)"
CHEFE_OK = (
    "# Estado do Chefe\n\n## Fila\n- Vazia.\n\n## Abertas\n- Nenhuma.\n\n"
    "## Esperando o dono\n- Nada.\n\n## Passagem\n- Nada.\n"
)
CORPO = "## Jornada\nTrês linhas.\n\n## Pronto é\nVerde.\n\n## Notas por tarefa\n### Tarefa 1\nNota.\n"


def _repo(tmp_path: Path, constituicao: str | None, *, criado: str = "2026-12-04", estado: str = "ABERTA") -> Path:
    (tmp_path / guard.CHEFE).parent.mkdir(parents=True)
    (tmp_path / guard.CHEFE).write_text(CHEFE_OK, encoding="utf-8")
    (tmp_path / guard.CLAUDE_MD).write_text("# CLAUDE.md\n", encoding="utf-8")
    for doc in (CONSTITUICAO, PRINCIPIOS):
        (tmp_path / doc).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / doc, tmp_path / doc)
    (tmp_path / guard.LEDGER_DIR).mkdir(parents=True)
    (tmp_path / guard.LEDGER_DIR / "DEV-2026-190.json").write_text(
        json.dumps({"id": "DEV-2026-190", "criado": criado}), encoding="utf-8")
    head = {"id": "DEV-2026-190", "tipo": "frente", "estado": estado,
            "tarefas": [{"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": ["a.py"]}]}
    corpo = CORPO + (f"\n## Constituição\n{constituicao}\n" if constituicao is not None else "")
    (tmp_path / guard.FRENTES_DIR).mkdir(parents=True)
    (tmp_path / guard.FRENTES_DIR / "DEV-2026-190.md").write_text(
        f"---\n{json.dumps(head, indent=2)}\n---\n{corpo}", encoding="utf-8")
    return tmp_path


def _erros_de_constituicao(root: Path) -> list[str]:
    """Só os erros do guarda de Constituição (prefixo `Constituição:`, fixado na ficha): um erro alheio
    (T7 etc.) não faz "reprova" passar por engano."""
    return [e for e in guard.checar(root) if e.startswith("Constituição:")]


def test_ficha_aberta_nova_sem_a_secao_reprova(tmp_path: Path):
    assert _erros_de_constituicao(_repo(tmp_path, None))


def test_ficha_pronta_nova_sem_a_secao_reprova(tmp_path: Path):
    assert _erros_de_constituicao(_repo(tmp_path, None, estado="PRONTA"))


def test_ficha_anterior_a_04_12_nao_exige_a_secao(tmp_path: Path):
    """A carência: a antiga passa limpa e a nova, do mesmo conteúdo, reprova."""
    antiga = _repo(tmp_path / "antiga", None, criado="2026-12-03")
    nova = _repo(tmp_path / "nova", None, criado="2026-12-04")
    assert guard.checar(antiga) == [] and _erros_de_constituicao(nova)


def test_codigo_inventado_reprova(tmp_path: Path):
    for i, link in enumerate((LINK_O9, LINK_O9_ANCORA_VALIDA)):
        erros = _erros_de_constituicao(_repo(tmp_path / str(i), f"Toca {link}."))
        assert any("o9" in e.lower() for e in erros)  # o código ou a âncora


def test_citacao_valida_ou_nenhuma_com_motivo_passa_e_sem_motivo_reprova(tmp_path: Path):
    sem = _erros_de_constituicao(_repo(tmp_path / "sem", None))
    com_link = _erros_de_constituicao(_repo(tmp_path / "link", f"Toca {LINK_O1}, a recusa diz o que resolve."))
    com_c3 = _erros_de_constituicao(_repo(tmp_path / "c3", f"Toca {LINK_C3}: o aceite prova que usa refs."))
    nenhuma = _erros_de_constituicao(_repo(tmp_path / "nenhuma", "nenhuma: só documentação interna do esquema."))
    assert sem and not com_link and not com_c3 and not nenhuma
    secao = _erros_de_constituicao(_repo(
        tmp_path / "secao", "Toca [Princípios do produto](../constitution.md#0-princípios-do-produto)."))
    assert not secao  # link de seção com âncora existente vale
    assert guard.checar(_repo(tmp_path / "limpa", "nenhuma: só documentação interna do esquema.")) == []


@pytest.mark.parametrize("texto", ["nenhuma", "nenhuma.", "nenhuma:", "nenhuma   "])
def test_nenhuma_sem_motivo_reprova(tmp_path: Path, texto: str):
    assert _erros_de_constituicao(_repo(tmp_path, texto))


def _bloco(doc: str, codigo: str) -> str:
    """Do cabeçalho `### <codigo>.` até o próximo cabeçalho, sem tocar numa letra."""
    m = re.search(rf"^### {codigo}\..*?(?=^#{{1,3}} |\Z)", doc, re.MULTILINE | re.DOTALL)
    assert m, codigo
    return m.group(0).rstrip()


def _codigos(secao: str) -> list[str]:
    """Os códigos dos blocos `### O1.`, `### C3.` etc. que a seção traz."""
    return re.findall(r"^### ([A-Z]\d+)\.", secao, re.MULTILINE)


def _perguntas(constituicao: str) -> str:
    depois = constituicao.split("Toda mudança responde, antes de qualquer outra pergunta:", 1)[1]
    return depois.split("As invariantes verificáveis", 1)[0].strip()


def test_brief_traz_a_secao_com_as_duas_perguntas_e_o_bloco_exato_do_o1(tmp_path: Path):
    root = _repo(tmp_path, f"Toca {LINK_O1}.")
    secao = brief.secoes(brief.montar("DEV-2026-190", 1, root)).get("Constituição", "")
    constituicao = (ROOT / CONSTITUICAO).read_text(encoding="utf-8")
    principios = (ROOT / PRINCIPIOS).read_text(encoding="utf-8")
    assert secao
    assert _perguntas(constituicao) in secao  # as duas perguntas da §0, letra por letra
    assert _bloco(principios, "O1") in secao  # o bloco do O1, letra por letra
    assert _codigos(secao) == ["O1"]  # só o citado: nem C1 nem qualquer outro bloco


def test_brief_de_ficha_sem_codigo_traz_as_perguntas_e_nenhum_bloco(tmp_path: Path):
    root = _repo(tmp_path, "nenhuma: só documentação interna do esquema.")
    secao = brief.secoes(brief.montar("DEV-2026-190", 1, root)).get("Constituição", "")
    assert secao and _perguntas((ROOT / CONSTITUICAO).read_text(encoding="utf-8")) in secao
    assert _codigos(secao) == []


def test_brief_copia_o_bloco_de_cada_codigo_citado_da_constituicao_e_dos_principios(tmp_path: Path):
    root = _repo(tmp_path, f"Toca {LINK_C3} e {LINK_O1}.")
    secao = brief.secoes(brief.montar("DEV-2026-190", 1, root)).get("Constituição", "")
    assert _bloco((ROOT / CONSTITUICAO).read_text(encoding="utf-8"), "C3") in secao
    assert _bloco((ROOT / PRINCIPIOS).read_text(encoding="utf-8"), "O1") in secao
    assert sorted(_codigos(secao)) == ["C3", "O1"]


def test_brief_de_ficha_antiga_sem_a_secao_traz_as_duas_perguntas(tmp_path: Path):
    root = _repo(tmp_path, None, criado="2026-12-03")
    secao = brief.secoes(brief.montar("DEV-2026-190", 1, root)).get("Constituição", "")
    assert secao and _perguntas((ROOT / CONSTITUICAO).read_text(encoding="utf-8")) in secao


def test_rotulo_valido_com_ancora_inexistente_reprova(tmp_path: Path):
    link = "[O1](../reference/principios-omotenashi-kaizen.md#ancora-que-nao-existe)"
    assert _erros_de_constituicao(_repo(tmp_path, f"Toca {link}."))


def test_ficha_pronta_antiga_passa_sem_a_secao_e_a_nova_reprova(tmp_path: Path):
    antiga = _repo(tmp_path / "antiga", None, criado="2026-12-03", estado="PRONTA")
    nova = _repo(tmp_path / "nova", None, criado="2026-12-04", estado="PRONTA")
    assert guard.checar(antiga) == [] and _erros_de_constituicao(nova)


def test_secao_constituicao_vazia_reprova(tmp_path: Path):
    assert _erros_de_constituicao(_repo(tmp_path, ""))


def test_prosa_sem_link_e_sem_nenhuma_reprova(tmp_path: Path):
    assert _erros_de_constituicao(_repo(tmp_path, "Toca a Constituição: ela importa muito."))


def test_link_sem_ancora_reprova(tmp_path: Path):
    assert _erros_de_constituicao(_repo(tmp_path, "Toca [Constituição](../constitution.md)."))


def _secao_zero(constituicao: str) -> str:
    """O bloco `## 0. Princípios do produto` inteiro, até o próximo `## `."""
    m = re.search(r"^## 0\. .*?(?=^## |\Z)", constituicao, re.MULTILINE | re.DOTALL)
    assert m
    return m.group(0).rstrip()


def test_brief_com_link_de_secao_traz_o_bloco_inteiro_do_documento(tmp_path: Path):
    link = "[Princípios do produto](../constitution.md#0-princípios-do-produto)"
    texto = brief.montar("DEV-2026-190", 1, _repo(tmp_path, f"Toca {link}."))
    bloco = _secao_zero((ROOT / CONSTITUICAO).read_text(encoding="utf-8"))
    # o bloco traz o próprio `## 0.`, que `brief.secoes` cortaria: confere no texto do brief inteiro
    assert bloco in texto and texto.index("## Constituição") < texto.index(bloco)


def test_brief_com_link_de_secao_com_subsecoes_vai_ate_o_proximo_cabecalho_do_mesmo_nivel(tmp_path: Path):
    link = "[Cláusulas pétreas](../constitution.md#2-cláusulas-pétreas)"
    texto = brief.montar("DEV-2026-190", 1, _repo(tmp_path, f"Toca {link}."))
    doc = (ROOT / CONSTITUICAO).read_text(encoding="utf-8")
    bloco = re.search(r"^## 2\..*?(?=^## |\Z)", doc, re.MULTILINE | re.DOTALL).group(0).rstrip()
    assert "### C11." in bloco and bloco in texto  # as subseções C1 a C11 vêm junto, até o `## 3.`
