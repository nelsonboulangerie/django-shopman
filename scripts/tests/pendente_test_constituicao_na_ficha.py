"""Aceite da DEV-2026-172, tarefa 2: a Constituição na ficha (guarda) e no brief.

Escrito antes do código (§3.4 da spec do esquema): falha hoje e o arquivo se chama `pendente_test_*`,
fora do `make test`. A execução o renomeia para `test_*` quando o código passa.
A data de criação da ficha é a do ledger (`criado`), onde o `make intake` a grava.

O guarda se prova por tabela (uma linha por classe de seção) e só pelo prefixo `Constituição:` que a
ficha fixou para os erros dele. O brief se prova por igualdade: a seção esperada é montada aqui, dos
documentos reais, e comparada com a seção inteira do brief.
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
GLOSSARIO = Path("docs/reference/glossary.md")  # documento que não é a lei, com âncora que existe
DOCS = (CONSTITUICAO, PRINCIPIOS, GLOSSARIO)

LINK_O1 = "[O1](../reference/principios-omotenashi-kaizen.md#o1-toda-recusa-diz-o-que-aconteceu-e-o-que-resolve)"
LINK_O6 = "[O6](../reference/principios-omotenashi-kaizen.md#o6-repetir-não-dobra-e-o-irreversível-avisa-antes)"
LINK_C3 = "[C3](../constitution.md#c3-identidade-cross-domain-usa-refs-textuais)"
LINK_O9 = "[O9](../reference/principios-omotenashi-kaizen.md#o9-codigo-que-nao-existe)"
# código inventado com âncora que existe: o código sai do rótulo do link, então reprova do mesmo jeito
LINK_O9_ANCORA_VALIDA = "[O9](../reference/principios-omotenashi-kaizen.md#o1-toda-recusa-diz-o-que-aconteceu-e-o-que-resolve)"
# código que existe, mas no outro documento: C3 não é cabeçalho dos princípios
LINK_C3_NOS_PRINCIPIOS = "[C3](../reference/principios-omotenashi-kaizen.md#o1-toda-recusa-diz-o-que-aconteceu-e-o-que-resolve)"
LINK_SECAO_0 = "[Princípios do produto](../constitution.md#0-princípios-do-produto)"
LINK_SECAO_2 = "[Cláusulas pétreas](../constitution.md#2-cláusulas-pétreas)"
NENHUMA = "nenhuma: só documentação interna do esquema."

CHEFE_OK = (
    "# Estado do Chefe\n\n## Fila\n- Vazia.\n\n## Abertas\n- Nenhuma.\n\n"
    "## Esperando o dono\n- Nada.\n\n## Passagem\n- Nada.\n"
)


def _repo(tmp_path: Path, constituicao: str | None, *, fora: str = "", criado: str = "2026-12-04",
          estado: str = "ABERTA") -> Path:
    """Repositório mínimo com uma ficha DEV-2026-190. `constituicao` é o corpo da seção (None: sem
    a seção); `fora` vai na Jornada e nas Notas, antes e depois da seção."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / guard.CHEFE).parent.mkdir(parents=True)
    (tmp_path / guard.CHEFE).write_text(CHEFE_OK, encoding="utf-8")
    (tmp_path / guard.CLAUDE_MD).write_text("# CLAUDE.md\n", encoding="utf-8")
    for doc in DOCS:
        (tmp_path / doc).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / doc, tmp_path / doc)
    (tmp_path / guard.LEDGER_DIR).mkdir(parents=True)
    (tmp_path / guard.LEDGER_DIR / "DEV-2026-190.json").write_text(
        json.dumps({"id": "DEV-2026-190", "criado": criado}), encoding="utf-8")
    head = {"id": "DEV-2026-190", "tipo": "frente", "estado": estado,
            "tarefas": [{"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": ["a.py"]}]}
    corpo = f"## Jornada\nTrês linhas. {fora}\n\n## Pronto é\nVerde.\n\n"
    if constituicao is not None:
        corpo += f"## Constituição\n{constituicao}\n\n"
    corpo += f"## Notas por tarefa\n### Tarefa 1\nNota. {fora}\n"
    (tmp_path / guard.FRENTES_DIR).mkdir(parents=True)
    (tmp_path / guard.FRENTES_DIR / "DEV-2026-190.md").write_text(
        f"---\n{json.dumps(head, indent=2)}\n---\n{corpo}", encoding="utf-8")
    return tmp_path


def _erros_de_constituicao(root: Path) -> list[str]:
    """Só os erros do guarda de Constituição (prefixo `Constituição:`, fixado na ficha): um erro alheio
    (T7 etc.) não faz "reprova" passar por engano."""
    return [e for e in guard.checar(root) if e.startswith("Constituição:")]


# ── Guarda (tarefa 2.1 e 2.3) ──
# (nome, corpo da seção ou None, texto fora da seção, reprova?, o que algum erro cita)
CASOS = [
    ("ausente_com_citacao_fora_dela", None, f"Toca {LINK_O1}.", True, None),
    ("ausente", None, "", True, None),
    ("vazia", "", "", True, None),
    ("so_linhas_em_branco", "\n\n   \n", "", True, None),
    ("prosa", "Toca a Constituição: ela importa muito.", "", True, None),
    ("prosa_com_citacao_fora_dela", "Toca a lei inteira.", f"Toca {LINK_O1}.", True, None),
    ("nenhuma_sem_motivo", "nenhuma", "", True, None),
    ("nenhuma_ponto", "nenhuma.", "", True, None),
    ("nenhuma_dois_pontos", "nenhuma:", "", True, None),
    ("nenhuma_espacos", "nenhuma   ", "", True, None),
    ("nenhuma_com_motivo", NENHUMA, "", False, None),
    ("link_sem_ancora_rotulo_secao", "Toca [Constituição](../constitution.md).", "", True, None),
    ("link_sem_ancora_rotulo_codigo", "Toca [O1](../reference/principios-omotenashi-kaizen.md).", "", True, None),
    ("ancora_inexistente_rotulo_codigo",
     "Toca [O1](../reference/principios-omotenashi-kaizen.md#ancora-que-nao-existe).", "", True,
     "ancora-que-nao-existe"),
    ("ancora_inexistente_rotulo_secao",
     "Toca [Princípios do produto](../constitution.md#ancora-que-nao-existe).", "", True, "ancora-que-nao-existe"),
    ("codigo_inexistente_ancora_inexistente", f"Toca {LINK_O9}.", "", True, "O9"),
    ("codigo_inexistente_ancora_valida", f"Toca {LINK_O9_ANCORA_VALIDA}.", "", True, "O9"),
    ("codigo_de_outro_documento", f"Toca {LINK_C3_NOS_PRINCIPIOS}.", "", True, "C3"),
    ("documento_que_nao_e_a_lei", "Toca [Offerman](../reference/glossary.md#offerman-catálogo).", "", True, None),
    ("uma_valida_e_uma_com_codigo_inexistente", f"Toca {LINK_O1} e {LINK_O9_ANCORA_VALIDA}.", "", True, "O9"),
    ("link_de_secao_valido", f"Toca {LINK_SECAO_0}.", "", False, None),
    ("link_de_secao_com_subsecoes_valido", f"Toca {LINK_SECAO_2}.", "", False, None),
    ("codigo_valido_dos_principios", f"Toca {LINK_O1}, a recusa diz o que resolve.", "", False, None),
    ("codigo_valido_da_constituicao", f"Toca {LINK_C3}: o aceite prova que usa refs.", "", False, None),
    ("dois_codigos_validos", f"Toca {LINK_C3} e {LINK_O1}.", "", False, None),
]


@pytest.mark.parametrize(("secao", "fora", "reprova", "cita"),
                         [c[1:] for c in CASOS], ids=[c[0] for c in CASOS])
def test_guarda_da_secao_constituicao(tmp_path: Path, secao, fora, reprova, cita):
    root = _repo(tmp_path / "ficha", secao, fora=fora)
    erros = _erros_de_constituicao(root)
    if reprova:
        assert erros, "a ficha devia reprovar por um erro que começa com 'Constituição:'"
        if cita:  # o erro cita o código ou a âncora em causa (ficha, tarefa 2.3)
            assert any(cita.lower() in e.lower() for e in erros), erros
    else:
        assert guard.checar(root) == []  # passa limpa: nem erro do guarda, nem outro
        # e é a seção que faz passar: a mesma ficha sem ela reprova
        assert _erros_de_constituicao(_repo(tmp_path / "sem", None, fora=fora))


@pytest.mark.parametrize("estado", ["ABERTA", "PRONTA"])
def test_a_exigencia_vale_a_partir_de_04_12_pelo_criado_do_ledger(tmp_path: Path, estado: str):
    """A carência: a antiga (ledger de 03/12) passa limpa sem a seção; a nova, do mesmo conteúdo, reprova."""
    antiga = _repo(tmp_path / "antiga", None, criado="2026-12-03", estado=estado)
    nova = _repo(tmp_path / "nova", None, criado="2026-12-04", estado=estado)
    assert guard.checar(antiga) == []
    assert _erros_de_constituicao(nova)


# ── Brief (tarefa 2.2) ──


def _ler(doc: Path) -> str:
    return (ROOT / doc).read_text(encoding="utf-8")


def _bloco(doc: str, cabecalho: str) -> str:
    """Do cabeçalho que começa com `cabecalho` até o próximo cabeçalho de mesmo nível ou acima, sem
    tocar numa letra (só o fim de linha sobrando sai)."""
    linhas = doc.splitlines(keepends=True)
    inicio = next(i for i, linha in enumerate(linhas) if linha.startswith(cabecalho))
    nivel = len(cabecalho) - len(cabecalho.lstrip("#"))
    fim = next((j for j in range(inicio + 1, len(linhas)) if re.match(rf"#{{1,{nivel}}} ", linhas[j])), len(linhas))
    return "".join(linhas[inicio:fim]).rstrip()


def _perguntas() -> str:
    """As duas perguntas da §0 (os itens 1 e 2 da lista), letra por letra."""
    zero = _bloco(_ler(CONSTITUICAO), "## 0. ")
    m = re.search(r"^1\. .*?^2\. .*?(?=\n\s*\n|\Z)", zero, re.MULTILINE | re.DOTALL)
    assert m
    return m.group(0)


def _secao_do_brief(texto: str) -> str:
    """O corpo da seção `## Constituição` do brief, recortado pelo texto: os blocos copiados trazem
    cabeçalhos `## ` dos documentos (o `## 0.`, por exemplo), que `brief.secoes` leria como seção
    nova. A seção vai até o próximo cabeçalho `## ` que é do próprio brief, não dos documentos."""
    assert texto.count("\n## Constituição\n") == 1, "o brief tem uma seção `## Constituição`"
    depois = texto.split("\n## Constituição\n", 1)[1]
    dos_documentos = {linha for doc in (CONSTITUICAO, PRINCIPIOS) for linha in _ler(doc).splitlines()
                      if linha.startswith("## ")}
    for m in re.finditer(r"^## .*$", depois, re.MULTILINE):
        if m.group(0) not in dos_documentos:
            return depois[:m.start()]
    return depois


def _confere(texto: str, partes: list[str]) -> None:
    """A seção é exatamente as partes, nesta ordem, separadas só por linhas em branco."""
    secao = _secao_do_brief(texto)
    padrao = r"\s*" + r"\n\s*".join(re.escape(p) for p in partes) + r"\s*"
    assert re.fullmatch(padrao, secao), f"seção do brief diferente da esperada:\n{secao}"


# (nome, corpo da seção da ficha ou None, texto fora da seção, criado, blocos esperados depois das perguntas)
BRIEFS = [
    ("codigo_dos_principios", f"Toca {LINK_O1}.", "", "2026-12-04", [(PRINCIPIOS, "### O1.")]),
    ("codigo_antes_do_cabecalho_de_nivel_acima", f"Toca {LINK_O6}.", "", "2026-12-04", [(PRINCIPIOS, "### O6.")]),
    ("dois_codigos_na_ordem_da_ficha", f"Toca {LINK_C3} e {LINK_O1}.", "", "2026-12-04",
     [(CONSTITUICAO, "### C3."), (PRINCIPIOS, "### O1.")]),
    ("link_de_secao", f"Toca {LINK_SECAO_0}.", "", "2026-12-04", [(CONSTITUICAO, "## 0. ")]),
    ("link_de_secao_com_subsecoes", f"Toca {LINK_SECAO_2}.", "", "2026-12-04", [(CONSTITUICAO, "## 2. ")]),
    ("nenhuma", NENHUMA, "", "2026-12-04", []),
    ("nenhuma_com_citacao_fora_da_secao", NENHUMA, f"Toca {LINK_O1}.", "2026-12-04", []),
    ("ficha_antiga_sem_a_secao", None, "", "2026-12-03", []),
]


@pytest.mark.parametrize(("secao", "fora", "criado", "blocos"),
                         [b[1:] for b in BRIEFS], ids=[b[0] for b in BRIEFS])
def test_brief_traz_as_duas_perguntas_e_o_bloco_exato_de_cada_citacao(tmp_path: Path, secao, fora, criado, blocos):
    # sanidade do próprio recorte, contra os documentos reais
    constituicao, principios = _ler(CONSTITUICAO), _ler(PRINCIPIOS)
    assert "### C11." in _bloco(constituicao, "## 2. ") and "## 3. " not in _bloco(constituicao, "## 2. ")
    assert "### O2." not in _bloco(principios, "### O1.") and "## Kaizen-first" not in _bloco(principios, "### O6.")
    assert _perguntas().startswith("1. A pessoa") and _perguntas().endswith("ou se perde?")

    texto = brief.montar("DEV-2026-190", 1, _repo(tmp_path, secao, fora=fora, criado=criado))
    _confere(texto, [_perguntas()] + [_bloco(_ler(doc), cab) for doc, cab in blocos])
