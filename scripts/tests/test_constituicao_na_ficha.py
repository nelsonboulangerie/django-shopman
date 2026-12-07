"""Aceite da DEV-2026-172, tarefa 2: o campo tipado `"constituicao"` da ficha (guarda) e o brief.

Escrito antes do código (§3.4 da spec do esquema): sem marca, falha hoje, e a suíte normal não o
coleta. A execução o entrega com `git mv` para `test_constituicao_na_ficha.py`, sem mudar um byte.
Sem Django: `python -m pytest -p no:django <este arquivo>`.

Guarda (tarefa 2.1 e 2.3): uma tabela (cabeçalho, estado, passa ou reprova). Reprovar é ter ao menos
um erro de `checar(root)` que começa com `Constituição: docs/frentes/<id>.md:` (o prefixo que a
ficha fixou), com a citação inválida, quando o campo traz uma em texto; passar é não ter nenhum. O
`--estado` (`so_estado=True`) segue só a T7: nele o guarda não roda. Toda linha que passa traz o controle: a mesma ficha, ABERTA e
sem o campo, reprova; sem isso, "passa" seria de graça. A prosa `## Constituição` não conta: a linha
`ausente_com_prosa_perfeita` a tem e reprova; `valido_sem_prosa` não a tem e passa.

Brief (tarefa 2.2): igualdade exata de `brief.constituicao(citacoes, root)` com o texto montado aqui
a partir dos documentos do `root`. Cada parte é cópia sem mudar uma letra, recuo e quebras inclusos
(2.2a/b), e as partes se emendam como vêm, sem nada entre elas (junção fixada por este aceite). As
partes, nesta ordem: as duas perguntas (o texto inteiro entre os dois delimitadores da §0, com as
quebras das pontas); depois um bloco por citação, na ordem do campo, da linha do cabeçalho que a
âncora abre até a linha anterior ao próximo cabeçalho de mesmo nível ou acima (ou o fim do arquivo);
ou, com `nenhuma`, a linha `nenhuma: <motivo>\\n`.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from scripts import brief
from scripts import check_frentes as guard
from scripts.check_semantic_docs import markdown_anchors

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (
    "CLAUDE.md",
    "docs/constitution.md",
    "docs/coordination/CHEFE.md",
    "docs/frentes/*.md",
    "docs/reference/glossary.md",
    "docs/reference/principios-omotenashi-kaizen.md",
)

ROOT = Path(__file__).resolve().parents[2]
CONSTITUICAO = Path("docs/constitution.md")
PRINCIPIOS = Path("docs/reference/principios-omotenashi-kaizen.md")
GLOSSARIO = Path("docs/reference/glossary.md")  # documento que não é a lei, com âncora que existe
DOCS = (CONSTITUICAO, PRINCIPIOS, GLOSSARIO)
ID = "DEV-2026-190"
AUSENTE = object()  # o cabeçalho sem a chave "constituicao"
CRIADO = "2026-11-01"  # ledger anterior à 172: o guarda não tem carência por data

# Citações válidas (âncoras conferidas em `_sanidade_das_ancoras`)
C0 = "constitution.md#0-princípios-do-produto"
C2 = "constitution.md#2-cláusulas-pétreas"
C3 = "constitution.md#c3-identidade-cross-domain-usa-refs-textuais"
C7 = "constitution.md#7-emendas"  # a última seção da Constituição
O1 = "principios-omotenashi-kaizen.md#o1-toda-recusa-diz-o-que-aconteceu-e-o-que-resolve"
O6 = "principios-omotenashi-kaizen.md#o6-repetir-não-dobra-e-o-irreversível-avisa-antes"
K6 = "principios-omotenashi-kaizen.md#k6-o-ciclo-fecha"
OMOTENASHI = "principios-omotenashi-kaizen.md#omotenashi-first"
FIM_PRINCIPIOS = "principios-omotenashi-kaizen.md#o-que-este-documento-não-decide"  # a última seção
GLOSSARIO_OFFERMAN = "glossary.md#offerman-catálogo"
O1_SO_ANCORA = O1.split("#", 1)[1]
C0_SO_ANCORA = C0.split("#", 1)[1]
INEXISTENTE = "constitution.md#ancora-que-nao-existe"

PROSA_PERFEITA = (
    "Toca os [princípios do produto](../constitution.md#0-princípios-do-produto) e a "
    "[O1](../reference/principios-omotenashi-kaizen.md#o1-toda-recusa-diz-o-que-aconteceu-e-o-que-resolve): "
    "o aceite confere a recusa e a ação."
)
CHEFE_OK = (
    "# Estado do Chefe\n\n## Fila\n- Vazia.\n\n## Abertas\n- Nenhuma.\n\n"
    "## Esperando o dono\n- Nada.\n\n## Passagem\n- Nada.\n"
)


def _base(root: Path) -> Path:
    """Repositório mínimo: CHEFE.md, CLAUDE.md, os documentos copiados e as pastas da frente."""
    root.mkdir(parents=True, exist_ok=True)
    (root / guard.CHEFE).parent.mkdir(parents=True, exist_ok=True)
    (root / guard.CHEFE).write_text(CHEFE_OK, encoding="utf-8")
    (root / guard.CLAUDE_MD).write_text("# CLAUDE.md\n", encoding="utf-8")
    for doc in DOCS:
        (root / doc).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / doc, root / doc)
    (root / guard.LEDGER_DIR).mkdir(parents=True, exist_ok=True)
    (root / guard.FRENTES_DIR).mkdir(parents=True, exist_ok=True)
    return root


def _ficha(root: Path, campo=AUSENTE, *, estado: str = "ABERTA", ident: str = ID,
           prosa: str | None = PROSA_PERFEITA) -> Path:
    """Grava a ficha `ident` (e a linha dela no ledger) com o campo dado; `prosa=None` tira a seção."""
    (root / guard.LEDGER_DIR / f"{ident}.json").write_text(
        json.dumps({"id": ident, "criado": CRIADO}), encoding="utf-8")
    head = {"id": ident, "tipo": "frente", "estado": estado, "risco": False,
            "aceite": ["scripts/tests/test_x.py"]}
    if campo is not AUSENTE:
        head["constituicao"] = campo
    head["tarefas"] = [{"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": ["a.py"]}]
    corpo = "## Jornada (aprovada pelo dono)\nTrês linhas.\n\n## Pronto é\nVerde.\n\n"
    if prosa is not None:
        corpo += f"## Constituição\n{prosa}\n\n"
    corpo += "## Notas por tarefa\n### Tarefa 1\nNota.\n"
    (root / guard.FRENTES_DIR / f"{ident}.md").write_text(
        f"---\n{json.dumps(head, ensure_ascii=False, indent=2)}\n---\n{corpo}", encoding="utf-8")
    return root


def _repo(root: Path, campo=AUSENTE, **kw) -> Path:
    return _ficha(_base(root), campo, **kw)


def _erros(root: Path, ident: str = ID) -> list[str]:
    """Só os erros do guarda de Constituição para esta ficha (prefixo fixado na ficha, 2.3)."""
    prefixo = f"Constituição: {guard.FRENTES_DIR}/{ident}.md:"
    return [e for e in guard.checar(root) if e.startswith(prefixo)]


def _sanidade_das_ancoras() -> None:
    """As citações "válidas" da tabela existem de fato; as cruzadas não existem no documento citado."""
    ancoras = {"constitution.md": markdown_anchors(ROOT / CONSTITUICAO),
               "principios-omotenashi-kaizen.md": markdown_anchors(ROOT / PRINCIPIOS),
               "glossary.md": markdown_anchors(ROOT / GLOSSARIO)}
    for item in (*VALIDAS, GLOSSARIO_OFFERMAN):
        doc, ancora = item.split("#", 1)
        assert ancora in ancoras[doc], item
    assert O1_SO_ANCORA not in ancoras["constitution.md"]
    assert C0_SO_ANCORA not in ancoras["principios-omotenashi-kaizen.md"]


# ── Guarda (tarefa 2.1 e 2.3) ──
# (nome, campo, estado, reprova?)
CASOS = [
    # ausente ou de outro tipo
    ("ausente_com_prosa_perfeita", AUSENTE, "ABERTA", True),
    ("null", None, "ABERTA", True),
    ("string_em_vez_de_lista", C0, "ABERTA", True),
    ("numero", 172, "ABERTA", True),
    ("booleano", True, "ABERTA", True),
    ("lista_vazia", [], "ABERTA", True),
    ("objeto_vazio", {}, "ABERTA", True),
    # a. nenhuma
    ("nenhuma_motivo_de_uma_palavra", {"nenhuma": "documentação"}, "ABERTA", False),
    ("nenhuma_motivo_frase", {"nenhuma": "só mexe no texto interno do esquema"}, "ABERTA", False),
    ("nenhuma_motivo_vazio", {"nenhuma": ""}, "ABERTA", True),
    ("nenhuma_motivo_so_espacos", {"nenhuma": "   \n "}, "ABERTA", True),
    ("nenhuma_motivo_so_pontuacao", {"nenhuma": "..."}, "ABERTA", True),
    ("nenhuma_motivo_numero", {"nenhuma": 1}, "ABERTA", True),
    ("nenhuma_motivo_null", {"nenhuma": None}, "ABERTA", True),
    ("nenhuma_motivo_lista", {"nenhuma": ["documentação"]}, "ABERTA", True),
    ("nenhuma_com_chave_extra", {"nenhuma": "documentação", "outra": "x"}, "ABERTA", True),
    ("chave_diferente_de_nenhuma", {"nada": "documentação"}, "ABERTA", True),
    ("nenhuma_dentro_da_lista", [{"nenhuma": "documentação"}], "ABERTA", True),
    # b. lista válida
    ("secao_nivel_2_da_constituicao", [C0], "ABERTA", False),
    ("secao_com_subsecoes", [C2], "ABERTA", False),
    ("clausula_da_constituicao", [C3], "ABERTA", False),
    ("ultima_secao_da_constituicao", [C7], "ABERTA", False),
    ("invariante_dos_principios", [O1], "ABERTA", False),
    ("ultima_invariante_dos_principios", [K6], "ABERTA", False),
    ("secao_nivel_2_dos_principios", [OMOTENASHI], "ABERTA", False),
    ("ultima_secao_dos_principios", [FIM_PRINCIPIOS], "ABERTA", False),
    ("lista_mista_dos_dois", [C3, O1, C0, O6], "ABERTA", False),
    # b. lista inválida
    ("documento_que_nao_e_a_lei", [GLOSSARIO_OFFERMAN], "ABERTA", True),
    ("valida_e_documento_que_nao_e_a_lei", [C0, GLOSSARIO_OFFERMAN], "ABERTA", True),
    ("ancora_dos_principios_com_prefixo_da_constituicao", [f"constitution.md#{O1_SO_ANCORA}"], "ABERTA", True),
    ("ancora_da_constituicao_com_prefixo_dos_principios",
     [f"principios-omotenashi-kaizen.md#{C0_SO_ANCORA}"], "ABERTA", True),
    ("ancora_inexistente_na_constituicao", [INEXISTENTE], "ABERTA", True),
    ("ancora_inexistente_nos_principios", ["principios-omotenashi-kaizen.md#o9-codigo-que-nao-existe"], "ABERTA", True),
    ("valida_e_ancora_inexistente", [O1, INEXISTENTE], "ABERTA", True),
    ("ancora_com_maiuscula", ["constitution.md#0-Princípios-do-produto"], "ABERTA", True),
    ("constituicao_sem_cerquilha", ["constitution.md"], "ABERTA", True),
    ("principios_sem_cerquilha", ["principios-omotenashi-kaizen.md"], "ABERTA", True),
    ("ancora_vazia", ["constitution.md#"], "ABERTA", True),
    ("string_vazia", [""], "ABERTA", True),
    ("item_repetido", [C0, C0], "ABERTA", True),
    ("item_repetido_nao_vizinho", [C0, O1, C0], "ABERTA", True),
    ("item_numero", [172], "ABERTA", True),
    ("item_objeto", [{"ref": C0}], "ABERTA", True),
    ("item_null", [None], "ABERTA", True),
    ("valida_e_item_numero", [C0, 1], "ABERTA", True),
    ("prefixo_docs", [f"docs/{C0}"], "ABERTA", True),
    ("prefixo_pai", [f"../{C0}"], "ABERTA", True),
    ("prefixo_ponto", [f"./{C0}"], "ABERTA", True),
    ("prefixo_reference", [f"reference/{O1}"], "ABERTA", True),
    ("prefixo_docs_reference", [f"docs/reference/{O1}"], "ABERTA", True),
    ("prefixo_pai_reference", [f"../reference/{O1}"], "ABERTA", True),
    ("espaco_antes", [f" {C0}"], "ABERTA", True),
    ("espaco_depois", [f"{C0} "], "ABERTA", True),
    # estado
    ("fechada_sem_o_campo", AUSENTE, "FECHADA", False),
    ("cancelada_sem_o_campo", AUSENTE, "CANCELADA", False),
    # o guarda não olha ficha fechada: nem o campo presente e inválido
    ("fechada_com_ancora_inexistente", [INEXISTENTE], "FECHADA", False),
    ("cancelada_com_ancora_inexistente", [INEXISTENTE], "CANCELADA", False),
    ("fechada_com_campo_de_outro_tipo", 172, "FECHADA", False),
    ("cancelada_com_lista_vazia", [], "CANCELADA", False),
    ("rascunho_sem_o_campo", AUSENTE, "RASCUNHO", True),
    ("pronta_sem_o_campo", AUSENTE, "PRONTA", True),
    ("aberta_sem_o_campo", AUSENTE, "ABERTA", True),
    ("no_ar_sem_o_campo", AUSENTE, "NO_AR", True),
    ("rascunho_com_lista_vazia", [], "RASCUNHO", True),
    ("pronta_com_ancora_inexistente", [INEXISTENTE], "PRONTA", True),
    ("no_ar_com_documento_que_nao_e_a_lei", [GLOSSARIO_OFFERMAN], "NO_AR", True),
]
# Todo caso que reprova com citação em texto na lista: o erro traz cada citação inválida ou repetida, como
# está no campo (sem os espaços das pontas), 2.3: "com o código e a âncora quando existirem", para quem
# corrige saber qual falhou. Só isso; o resto da redação é livre. Número, null, objeto e motivo: nada.
VALIDAS = {C0, C2, C3, C7, O1, O6, K6, OMOTENASHI, FIM_PRINCIPIOS}


def _citadas(campo) -> list[str]:
    itens = campo if isinstance(campo, list) else []
    return [i.strip() for i in itens if isinstance(i, str) and i.strip() and (i not in VALIDAS or itens.count(i) > 1)]


@pytest.mark.parametrize(("nome", "campo", "estado", "reprova"), CASOS, ids=[c[0] for c in CASOS])
def test_guarda_do_campo_constituicao(tmp_path: Path, nome, campo, estado, reprova):
    _sanidade_das_ancoras()
    erros = _erros(_repo(tmp_path / "ficha", campo, estado=estado))
    if reprova:
        assert erros, f"devia reprovar com um erro 'Constituição: {guard.FRENTES_DIR}/{ID}.md: ...'"
        for citada in _citadas(campo):
            assert any(citada in e for e in erros), (citada, erros)
    else:
        assert erros == []
        # controle: a mesma ficha, ABERTA e sem o campo, reprova (é o campo, ou o estado, que faz passar)
        assert _erros(_repo(tmp_path / "controle", AUSENTE, estado="ABERTA"))


@pytest.mark.parametrize("prosa", [None, "Texto livre, sem link nenhum.", "nenhuma"],
                         ids=["valido_sem_prosa", "valido_com_prosa_sem_link", "valido_com_prosa_nenhuma"])
def test_a_prosa_nao_e_conferida(tmp_path: Path, prosa):
    """O guarda lê o campo, nunca a seção em prosa: campo válido passa, qualquer que seja a prosa."""
    assert _erros(_repo(tmp_path / "ficha", [O1, C3], prosa=prosa)) == []
    assert _erros(_repo(tmp_path / "controle", AUSENTE, prosa=PROSA_PERFEITA))


# (documento, cabeçalho novo e a âncora dele, cabeçalho que existe hoje e a citação dele)
DOCUMENTOS_DO_ROOT = [
    (CONSTITUICAO, "### C12. Cláusula-só-da-cópia", "constitution.md#c12-cláusula-só-da-cópia",
     "### C3. Identidade cross-domain usa refs textuais", C3),
    (PRINCIPIOS, "### O7. Invariante-só-da-cópia", "principios-omotenashi-kaizen.md#o7-invariante-só-da-cópia",
     "### O1. Toda recusa diz o que aconteceu e o que resolve", O1),
]


@pytest.mark.parametrize(("doc", "novo", "citacao_nova", "existente", "citacao_existente"), DOCUMENTOS_DO_ROOT,
                         ids=["constituicao", "principios"])
def test_as_ancoras_vem_do_documento_do_root(tmp_path: Path, doc, novo, citacao_nova, existente, citacao_existente):
    """As âncoras se calculam do documento do `root` (`markdown_anchors`), não de um conjunto fixo nem do
    repositório: um cabeçalho novo na cópia passa a valer, e um cabeçalho tirado da cópia deixa de valer."""
    com_novo = _base(tmp_path / "com_novo")
    caminho = com_novo / doc
    caminho.write_text(caminho.read_text(encoding="utf-8").rstrip("\n") + f"\n\n{novo}\n\nCorpo novo.\n",
                       encoding="utf-8")
    assert _erros(_ficha(com_novo, [citacao_nova])) == []
    assert _erros(_repo(tmp_path / "sem_o_novo", [citacao_nova]))  # controle: o documento real não o tem

    sem_existente = _base(tmp_path / "sem_existente")
    caminho = sem_existente / doc
    texto = caminho.read_text(encoding="utf-8")
    assert texto.count(f"{existente}\n") == 1
    caminho.write_text(texto.replace(f"{existente}\n", f"{existente.lstrip('# ')}\n"), encoding="utf-8")
    assert any(citacao_existente in e for e in _erros(_ficha(sem_existente, [citacao_existente])))
    assert _erros(_repo(tmp_path / "com_existente", [citacao_existente])) == []  # controle: no real ela vale


def test_o_estado_so_olha_a_t7(tmp_path: Path, capsys):
    """2.1: o guarda mora em `checar(root)`, o modo sem flag; o `--estado` (`so_estado=True`) segue só a T7."""
    root = _repo(tmp_path, AUSENTE)
    assert not [e for e in guard.checar(root, so_estado=True) if e.startswith("Constituição:")]
    capsys.readouterr()
    assert guard.main(["--estado", "--root", str(root)]) == 0
    assert "Constituição:" not in capsys.readouterr().err
    # controle: sem a flag, a mesma ficha reprova, pelo `checar` e pela linha de comando
    assert _erros(root)
    assert guard.main(["--root", str(root)]) == 1
    assert f"Constituição: {guard.FRENTES_DIR}/{ID}.md:" in capsys.readouterr().err


def test_o_erro_nomeia_a_ficha_que_falha(tmp_path: Path):
    """Duas fichas no mesmo repositório: o erro sai no prefixo da que falha, e só nela."""
    root = _repo(tmp_path, [C0])
    _ficha(root, [INEXISTENTE], ident="DEV-2026-191")
    assert any(INEXISTENTE in e for e in _erros(root, "DEV-2026-191"))
    assert _erros(root, ID) == []


def _reescrita(texto: str, head: dict) -> str:
    """O texto da ficha com o cabeçalho trocado por `head`."""
    linhas = texto.splitlines(keepends=True)
    fim = next(i for i in range(1, len(linhas)) if linhas[i].strip() == "---")
    return f"---\n{json.dumps(head, ensure_ascii=False, indent=2)}\n" + "".join(linhas[fim:])


def _sem_o_campo(texto: str) -> str:
    """O texto da ficha com o cabeçalho reescrito sem a chave "constituicao"."""
    head = guard.cabecalho(texto)
    assert "constituicao" in head, "a ficha real da 172 tem o campo (PR #4029)"
    del head["constituicao"]
    return _reescrita(texto, head)


def _aberta(texto: str) -> str:
    """O texto da ficha com o estado forçado a ABERTA: o guarda vale qualquer que seja o estado real."""
    return _reescrita(texto, {**guard.cabecalho(texto), "estado": "ABERTA"})


def test_a_ficha_real_da_172_passa(tmp_path: Path):
    real = _aberta((ROOT / guard.FRENTES_DIR / "DEV-2026-172.md").read_text(encoding="utf-8"))
    for nome, texto, reprova in (("como_esta", real, False), ("sem_o_campo", _sem_o_campo(real), True)):
        root = _base(tmp_path / nome)
        (root / guard.LEDGER_DIR / "DEV-2026-172.json").write_text(
            json.dumps({"id": "DEV-2026-172", "criado": "2026-12-03"}), encoding="utf-8")
        (root / guard.FRENTES_DIR / "DEV-2026-172.md").write_text(texto, encoding="utf-8")
        assert bool(_erros(root, "DEV-2026-172")) is reprova, nome
    assert _erros(ROOT, "DEV-2026-172") == []  # e no próprio repositório


# ── Brief (tarefa 2.2) ──

MARCA = "Linha-que-só-existe-na-cópia-do-root."  # prova que o brief lê os documentos do `root`


def _root_do_brief(tmp_path: Path) -> Path:
    """Os documentos reais copiados no `root`, com uma linha a mais no fim de cada um."""
    root = _base(tmp_path / "brief")
    for doc in (CONSTITUICAO, PRINCIPIOS):
        caminho = root / doc
        caminho.write_text(caminho.read_text(encoding="utf-8").rstrip("\n") + f"\n\n{MARCA}\n", encoding="utf-8")
    return root


def _perguntas(root: Path) -> str:
    """O texto entre os dois delimitadores da §0, sem eles, inteiro (as quebras das pontas inclusas)."""
    texto = (root / CONSTITUICAO).read_text(encoding="utf-8")
    antes, depois = "Toda mudança responde, antes de qualquer outra pergunta:", "As invariantes verificáveis"
    assert texto.count(antes) == 1 and texto.count(depois) == 1
    return texto.split(antes, 1)[1].split(depois, 1)[0]


def _bloco(root: Path, doc: Path, cabecalho: str) -> str:
    """Da linha do cabeçalho que começa com `cabecalho` até a anterior ao próximo de mesmo nível ou acima (ou o
    fim do arquivo), inteiro: as linhas em branco antes do próximo cabeçalho vêm junto."""
    linhas = (root / doc).read_text(encoding="utf-8").splitlines(keepends=True)
    inicios = [i for i, linha in enumerate(linhas) if linha.startswith(cabecalho)]
    assert len(inicios) == 1, cabecalho
    nivel = len(cabecalho) - len(cabecalho.lstrip("#"))
    fim = next((j for j in range(inicios[0] + 1, len(linhas)) if re.match(rf"#{{1,{nivel}}} ", linhas[j])),
               len(linhas))
    return "".join(linhas[inicios[0]:fim])


def _esperado(root: Path, partes: list) -> str:
    return "".join([_perguntas(root)] + [_bloco(root, doc, cab) for doc, cab in partes])


def _sanidade_do_recorte(root: Path) -> None:
    perguntas = _perguntas(root)
    assert perguntas.startswith("\n\n1. A pessoa") and perguntas.endswith("ou se perde?\n\n") and "\n2. " in perguntas
    assert _bloco(root, PRINCIPIOS, "### O1.").endswith("\n\n")  # a linha em branco antes do ### O2. vem junto
    secao_2 = _bloco(root, CONSTITUICAO, "## 2. ")
    assert "### C11." in secao_2 and "## 3. " not in secao_2
    assert "### O2." not in _bloco(root, PRINCIPIOS, "### O1.")
    assert "## Kaizen-first" not in _bloco(root, PRINCIPIOS, "### O6.")
    for doc, cab in ((CONSTITUICAO, "## 7. "), (PRINCIPIOS, "## O que este documento não decide")):
        assert _bloco(root, doc, cab).endswith(f"\n\n{MARCA}\n")  # até o fim do arquivo, com a última quebra


# (nome, campo, blocos esperados depois das perguntas)
BRIEFS = [
    ("secao_nivel_2", [C0], [(CONSTITUICAO, "## 0. ")]),
    ("secao_com_subsecoes", [C2], [(CONSTITUICAO, "## 2. ")]),
    ("clausula_nivel_3", [C3], [(CONSTITUICAO, "### C3.")]),
    ("invariante_nivel_3", [O1], [(PRINCIPIOS, "### O1.")]),
    ("invariante_antes_de_cabecalho_acima", [O6], [(PRINCIPIOS, "### O6.")]),
    ("ultima_invariante_antes_de_secao", [K6], [(PRINCIPIOS, "### K6.")]),
    ("ultima_secao_da_constituicao", [C7], [(CONSTITUICAO, "## 7. ")]),
    ("ultima_secao_dos_principios", [FIM_PRINCIPIOS], [(PRINCIPIOS, "## O que este documento não decide")]),
    ("dois_itens_em_ordem_trocada", [O1, C3], [(PRINCIPIOS, "### O1."), (CONSTITUICAO, "### C3.")]),
    ("tres_itens_na_ordem_do_campo", [K6, C0, O1],
     [(PRINCIPIOS, "### K6."), (CONSTITUICAO, "## 0. "), (PRINCIPIOS, "### O1.")]),
]


@pytest.mark.parametrize(("campo", "partes"), [b[1:] for b in BRIEFS], ids=[b[0] for b in BRIEFS])
def test_constituicao_do_brief_e_exatamente_as_perguntas_e_os_blocos(tmp_path: Path, campo, partes):
    root = _root_do_brief(tmp_path)
    _sanidade_do_recorte(root)
    assert brief.constituicao(campo, root) == _esperado(root, partes)


PERGUNTAS_DA_COPIA = "\n1. Pergunta-só-da-cópia, com recuo\n   e quebra?\n\n2. Segunda-pergunta-só-da-cópia?\n\n\n"


@pytest.mark.parametrize("campo", [[O1], {"nenhuma": "documentação"}], ids=["citacao", "nenhuma"])
def test_as_perguntas_vem_do_documento_do_root(tmp_path: Path, campo):
    """As perguntas se copiam da Constituição do `root`, entre os dois delimitadores: trocadas na cópia, o
    brief devolve as trocadas."""
    root = _root_do_brief(tmp_path)
    caminho = root / CONSTITUICAO
    texto = caminho.read_text(encoding="utf-8")
    real = _perguntas(root)
    assert texto.count(real) == 1
    caminho.write_text(texto.replace(real, PERGUNTAS_DA_COPIA), encoding="utf-8")
    assert _perguntas(root) == PERGUNTAS_DA_COPIA
    resto = "nenhuma: documentação\n" if isinstance(campo, dict) else _bloco(root, PRINCIPIOS, "### O1.")
    assert brief.constituicao(campo, root) == f"{PERGUNTAS_DA_COPIA}{resto}"


def test_constituicao_do_brief_com_nenhuma(tmp_path: Path):
    root = _root_do_brief(tmp_path)
    esperado = _perguntas(root) + "nenhuma: só mexe no texto interno do esquema\n"
    assert brief.constituicao({"nenhuma": "só mexe no texto interno do esquema"}, root) == esperado


@pytest.mark.parametrize("campo", [
    [INEXISTENTE],
    [f"constitution.md#{O1_SO_ANCORA}"],
    [f"principios-omotenashi-kaizen.md#{C0_SO_ANCORA}"],
    [O1, "principios-omotenashi-kaizen.md#o9-codigo-que-nao-existe"],
], ids=["inexistente", "dos_principios_na_constituicao", "da_constituicao_nos_principios", "segunda_inexistente"])
def test_ancora_que_nao_abre_nada_da_brief_error(tmp_path: Path, capsys, campo):
    root = _root_do_brief(tmp_path)
    with pytest.raises(brief.BriefError):
        brief.constituicao(campo, root)
    argv = ["--frente", ID, "--tarefa", "1", "--root", str(root), "--local"]  # sem `--local` morre no `git show`, antes da âncora
    _ficha(root, [O1])
    assert brief.main(argv) == 0  # controle: com a âncora válida o mesmo caminho passa
    capsys.readouterr()
    _ficha(root, campo)
    assert brief.main(argv) == 2
    erro = capsys.readouterr().err
    assert erro.startswith("Brief:") and "Constituição" in erro and "origin/main" not in erro


@pytest.mark.parametrize(("campo", "partes"), [
    ([O1, C3], [(PRINCIPIOS, "### O1."), (CONSTITUICAO, "### C3.")]),
    ([C0], [(CONSTITUICAO, "## 0. ")]),
], ids=["dois_itens", "secao_0"])
def test_o_brief_poe_a_secao_entre_o_pronto_e_as_notas(tmp_path: Path, campo, partes):
    """§3.3: jornada, pronto é, `## Constituição`, notas. O corpo é o de `constituicao(...)`, inteiro; o
    recorte é pelos cabeçalhos do próprio brief em volta, nunca por `brief.secoes()` (o `## 0.` copiado
    pareceria uma seção nova)."""
    root = _ficha(_root_do_brief(tmp_path), campo)
    esperado = f"\n## Pronto é\nVerde.\n\n## Constituição\n{_esperado(root, partes)}\n\n## Notas da tarefa 1\n"
    assert brief.montar(ID, 1, root).count(esperado) == 1


def test_o_brief_com_nenhuma(tmp_path: Path):
    root = _ficha(_root_do_brief(tmp_path), {"nenhuma": "documentação"})
    esperado = (f"\n## Pronto é\nVerde.\n\n## Constituição\n{_perguntas(root)}nenhuma: documentação\n\n\n"
                "## Notas da tarefa 1\n")
    assert brief.montar(ID, 1, root).count(esperado) == 1
