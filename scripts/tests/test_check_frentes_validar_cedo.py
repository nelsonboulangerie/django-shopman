"""Aceite da DEV-2026-185, tarefa 2 (`check_frentes.py`, `brief.py`): contrato e provas na ficha, brief que recusa.

Afirma só o código de saída, o stdout vazio e os prefixos fixados (`Ficha: docs/frentes/<id>.md:`, `Brief:`). O `gh`
entra por dublê no `subprocess.run`; o `git` é de verdade, num repositório com remoto. Sem Django: ``-p no:django``.

Tabela de classes (item do contrato: classe → teste[caso]); ✓ passa, ✗ reprova. Prefixo dos testes: `test_`.
provas: ausente ✓; no formato, `afirma` de 1 letra e de 200 depois do strip, `saida` 0 e 255 ✓ → provas_no_formato_passam_e_ausentes_tambem
provas: objeto e não lista ✗ → provas_fora_do_formato_reprovam_com_o_prefixo_da_ficha[provas0]
provas: `[]` ✗ → provas_fora_do_formato_reprovam_com_o_prefixo_da_ficha[provas1]
provas: item que não é objeto, chave a menos, chave a mais ✗ → provas_fora_do_formato_...[provas2, provas3, provas4]
provas: `afirma` vazia, só espaço, 201, sem letra, duas linhas, tipo errado ✗ → provas_fora_do_formato_...[provas5 a provas10]
provas: `comando` vazio, só espaço, duas linhas, lista, None ✗ → provas_fora_do_formato_...[provas11 a provas15]
provas: `saida` booleano, -1, 256, string, float ✗ → provas_fora_do_formato_...[provas16 a provas20]
provas: dois itens com o mesmo `comando` ✗ → provas_fora_do_formato_...[provas21]
depende_de: ausente, local e de outra frente, cadeia sem volta ✓ → depende_de_no_formato_passa_e_ciclo_dentro_ou_entre_frentes_reprova
depende_de: ciclo entre frentes, dentro da frente, misto (arestas dentro e entre na mesma volta) ✗ → depende_de_no_formato_passa_e_ciclo_...
depende_de: `[]`, objeto, item escalar, `{}` ✗ → depende_de_fora_do_formato_reprova[depende0 a depende3]
depende_de: `tarefa` 0, -1, booleano, string, float ✗ → depende_de_fora_do_formato_reprova[depende4 a depende8]
depende_de: chave errada, chave a mais, `frente` sem `tarefa`, `frente` de tipo errado ✗ → depende_de_fora_...[depende9 a depende12]
depende_de: `frente` fora do formato (minúscula, achável em disco sem caixa) ✗ → depende_de_fora_do_formato_reprova[depende13]
depende_de: de si mesma, local e pela frente ✗ → depende_de_fora_do_formato_reprova[depende14, depende15]
depende_de: frente sem arquivo, tarefa inexistente na citada e na própria ✗ → depende_de_fora_do_formato_reprova[depende16 a depende18]
## Contrato: tipo {frente, reparo} × estado {PRONTA, ABERTA} com a seção ✓, sem ela ✗, só linha vazia ✗ → contrato_obrigatorio_em_frente_e_reparo_pronta_ou_aberta[*]
## Contrato: última seção com conteúdo até o fim do arquivo ✓, última seção vazia ✗ → contrato_obrigatorio_em_frente_e_reparo_pronta_ou_aberta[*]
## Contrato: fora da regra sem a seção ✓ → sem_contrato_fora_da_regra_passa[remocao-ABERTA, remocao-PRONTA, frente-RASCUNHO, reparo-RASCUNHO, reparo-NO_AR, frente-FECHADA, frente-CANCELADA]
prefixo `Ficha:`: todo erro de `checar(root)` nos casos ✗ leva o prefixo da ficha → `erros_da_ficha`, em todo caso ✗ acima
T1 inalterada: `pode_tocar` disjuntos que puxariam o mesmo registro ✓; o mesmo arquivo ✗ (`T1:`) → t1_compara_so_o_pode_tocar_declarado
fonte do brief: ficha diferente no `origin/main` e no checkout: lê a do main, sem `RASCUNHO LOCAL` → le_a_ficha_do_origin_main_e_nao_do_checkout
fonte do brief: só no checkout ✗; `--local` lê o checkout, primeira linha `RASCUNHO LOCAL`, o mesmo `## Contrato` → ficha_ausente_no_origin_main_recusa_e_local_le_do_checkout
fonte do brief: commitada no `main` local sem push ✗ → ficha_commitada_so_no_main_local_recusa
estado × papel × fonte: aceite em PRONTA, ABERTA ✓; RASCUNHO, NO_AR, FECHADA, CANCELADA ✗; com e sem `--local` → aceite_sai_em_pronta_ou_aberta_e_execucao_so_em_aberta[<estado>-1-*-main|local]
estado × papel × fonte: execução em ABERTA ✓; PRONTA, RASCUNHO, FECHADA, NO_AR, CANCELADA ✗; com e sem `--local` → aceite_sai_em_pronta_ou_aberta_e_execucao_so_em_aberta[<estado>-2-*-main|local]
## Contrato no brief: inteiro (subseção, linha em branco, crase), logo depois do `## Pronto é` → imprime_o_contrato_inteiro_logo_depois_do_pronto_e
dependências: todas no main, local e de outra frente ✓; a busca é a do contrato (`merged`, `main`, as duas linhas) → dependencias_mergeadas_no_main_liberam_e_a_busca_e_a_do_contrato
dependências: uma fora do main, `Tarefa: 31`, `Compromisso` com dois IDs, `Tarefa: 3 e 4` ✗; com e sem `--local` → dependencia_fora_do_main_ou_sem_as_duas_linhas_exatas_recusa[corpos0 a corpos3]
dependências: uma linha sem a outra, as duas linhas em dois corpos ✗; com e sem `--local` → dependencia_fora_do_main_ou_sem_as_duas_linhas_exatas_recusa[corpos4, corpos5]
`gh` fora: ausente do PATH, erro de rede ✗ → gh_ausente_ou_erro_de_rede_recusa[ausente, rede]
fora do aceite (entregue à t2 pela ficha): dois `comando` iguais depois do strip são duplicata e reprovam
fora do aceite (entregue à t2 pela ficha): `--local` com a ficha ausente também no checkout sai 2 com `Brief:`
fora do aceite (entregue à t2 pela ficha): o `gh pr list` leva `--repo <origem>` (o dublê confere)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts import brief
from scripts import check_frentes as guard

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = ("docs/constitution.md", "docs/reference/principios-omotenashi-kaizen.md")

REPO = Path(__file__).resolve().parents[2]
ID, OUTRA = "DEV-2026-170", "DEV-2026-171"
CHEFE_OK = "# Estado do Chefe\n\n## Fila\n- Vazia.\n\n## Abertas\n- Nada.\n\n## Esperando o dono\n- Nada.\n\n## Passagem\n- Nada.\n"
CONTRATO = ("**Entrada.** `cupom` vencido ou `None`.\n- Vencido: recusa.\n  continua na mesma linha lógica.\n\n"
            "### Limites\n- até 3 por pedido; `0` é ausência.")
PRONTO = "Teste verde."
PROVA = {"afirma": "o guarda existe", "comando": "test -f scripts/check_frentes.py", "saida": 0}


def prefixo(ident: str = ID) -> str:
    return f"Ficha: docs/frentes/{ident}.md:"


def corpo(contrato: str | None = CONTRATO, pronto: str = PRONTO) -> str:
    secao = f"## Contrato\n{contrato}\n\n" if contrato is not None else ""
    return (f"## Jornada (aprovada pelo dono)\nCliente aplica o cupom.\n\n## Pronto é\n{pronto}\n\n{secao}"
            "## Notas por tarefa\n### Tarefa 1\nNota um.\n\n### Tarefa 2\nNota dois.\n")


def cabeca(ident: str = ID, estado: str = "ABERTA", tipo: str = "frente", tarefas: list | None = None, **extra) -> dict:
    return {"id": ident, "tipo": tipo, "estado": estado, "constituicao": {"nenhuma": "fixture do guarda"},
            "tarefas": tarefas or [{"n": 1, "papel": "aceite", "modelo": "opus", "pode_tocar": [f"t/{ident}/pendente_test_a.py"]},
                                   {"n": 2, "papel": "execucao", "modelo": "sonnet", "pode_tocar": [f"src/{ident}.py"]}],
            **extra}


def ficha(dado: dict, texto: str | None = None) -> str:
    return f"---\n{json.dumps(dado, indent=2, ensure_ascii=False)}\n---\n{corpo() if texto is None else texto}"


# ── checar(root): provas, depende_de e ## Contrato ──


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / guard.CHEFE).parent.mkdir(parents=True)
    (tmp_path / guard.CHEFE).write_text(CHEFE_OK, encoding="utf-8")
    (tmp_path / guard.CLAUDE_MD).write_text("# CLAUDE.md\n", encoding="utf-8")
    (tmp_path / guard.FRENTES_DIR).mkdir(parents=True)
    (tmp_path / guard.LEDGER_DIR).mkdir(parents=True)
    return tmp_path


def grava(root: Path, dado: dict, texto: str | None = None) -> None:
    (root / guard.LEDGER_DIR / f"{dado['id']}.json").write_text("{}", encoding="utf-8")
    (root / guard.FRENTES_DIR / f"{dado['id']}.md").write_text(ficha(dado, texto), encoding="utf-8")


def erros_da_ficha(root: Path, *ids: str) -> list[str]:
    """Os erros de `checar(root)`, só se todos levam o prefixo (a raiz da fixture fica limpa sem a ficha ruim)."""
    erros = guard.checar(root)
    return erros if all(e.startswith(tuple(prefixo(i) for i in (ids or (ID,)))) for e in erros) else []


def test_provas_no_formato_passam_e_ausentes_tambem(root: Path):
    limite = {**PROVA, "afirma": "  " + "a" * 200 + "  ", "comando": "grep -q x y", "saida": 255}  # 200 sem as pontas
    grava(root, cabeca(provas=[PROVA, limite, {"afirma": "é", "comando": "true", "saida": 0}]))  # 1 letra
    grava(root, cabeca(OUTRA))  # sem a chave: vale
    assert guard.checar(root) == []


@pytest.mark.parametrize("provas", [
    {"afirma": "x", "comando": "true", "saida": 0},  # objeto, não lista
    [],  # sem provas se diz omitindo o campo
    ["true"],  # item que não é objeto
    [{"comando": "true", "saida": 0}],  # chave a menos
    [{**PROVA, "por_que": "x"}],  # chave a mais
    *([{**PROVA, "afirma": v}] for v in ("", "   ", "a" * 201, "1234", "duas\nlinhas", 1)),
    *([{**PROVA, "comando": v}] for v in ("", "   ", "a\nb", ["true"], None)),  # vazio depois do strip é vazio
    *([{**PROVA, "saida": v}] for v in (True, -1, 256, "0", 0.0)),
    [PROVA, {**PROVA, "afirma": "outra afirmação", "saida": 1}],  # dois itens com o mesmo comando
])
def test_provas_fora_do_formato_reprovam_com_o_prefixo_da_ficha(root: Path, provas):
    grava(root, cabeca(provas=provas))
    assert erros_da_ficha(root), provas


@pytest.mark.parametrize("depende", [
    [], {"tarefa": 1}, [1], [{}], [{"tarefa": 0}], [{"tarefa": -1}], [{"tarefa": True}], [{"tarefa": "1"}],
    [{"tarefa": 1.0}], [{"n": 1}], [{"tarefa": 1, "motivo": "x"}], [{"frente": OUTRA}], [{"frente": 171, "tarefa": 1}],
    [{"frente": OUTRA.lower(), "tarefa": 1}],  # fora do formato, mesmo com o arquivo achável num disco sem caixa
    [{"tarefa": 2}],  # de si mesma
    [{"frente": ID, "tarefa": 2}],  # de si mesma, pela frente
    [{"frente": "DEV-2026-999", "tarefa": 1}],  # frente sem arquivo em docs/frentes/
    [{"frente": OUTRA, "tarefa": 9}],  # tarefa inexistente na frente citada
    [{"tarefa": 9}],  # tarefa inexistente na própria frente
])
def test_depende_de_fora_do_formato_reprova(root: Path, depende):
    tarefas = cabeca()["tarefas"]
    grava(root, cabeca(OUTRA))
    grava(root, cabeca(tarefas=[tarefas[0], {**tarefas[1], "depende_de": depende}]))
    assert erros_da_ficha(root), depende


def test_depende_de_no_formato_passa_e_ciclo_dentro_ou_entre_frentes_reprova(root: Path):
    (t1, t2), (o1, o2) = cabeca()["tarefas"], cabeca(OUTRA)["tarefas"]
    grava(root, cabeca(tarefas=[t1, {**t2, "depende_de": [{"tarefa": 1}, {"frente": OUTRA, "tarefa": 2}]}]))
    grava(root, cabeca(OUTRA, tarefas=[o1, {**o2, "depende_de": [{"tarefa": 1}]}]))
    assert guard.checar(root) == []  # a cadeia sem volta, dentro e entre frentes
    grava(root, cabeca(OUTRA, tarefas=[o1, {**o2, "depende_de": [{"frente": ID, "tarefa": 2}]}]))
    assert erros_da_ficha(root, ID, OUTRA)  # ciclo entre frentes
    grava(root, cabeca(OUTRA))
    grava(root, cabeca(tarefas=[{**t1, "depende_de": [{"tarefa": 2}]}, {**t2, "depende_de": [{"tarefa": 1}]}]))
    assert erros_da_ficha(root)  # ciclo dentro da frente
    grava(root, cabeca(OUTRA, tarefas=[{**o1, "depende_de": [{"frente": ID, "tarefa": 2}]}, {**o2, "depende_de": [{"tarefa": 1}]}]))
    grava(root, cabeca(tarefas=[{**t1, "depende_de": [{"frente": OUTRA, "tarefa": 2}]}, {**t2, "depende_de": [{"tarefa": 1}]}]))
    assert erros_da_ficha(root, ID, OUTRA)  # ciclo misto: arestas dentro e entre frentes na mesma volta


@pytest.mark.parametrize("tipo", ["frente", "reparo"])
@pytest.mark.parametrize("estado", ["PRONTA", "ABERTA"])
def test_contrato_obrigatorio_em_frente_e_reparo_pronta_ou_aberta(root: Path, tipo, estado):
    grava(root, cabeca(estado=estado, tipo=tipo))
    assert guard.checar(root) == []
    grava(root, cabeca(estado=estado, tipo=tipo), corpo(contrato=None))
    assert erros_da_ficha(root)
    grava(root, cabeca(estado=estado, tipo=tipo), corpo(contrato="\n   \n"))  # só linha vazia até o próximo `## `
    assert erros_da_ficha(root)
    grava(root, cabeca(estado=estado, tipo=tipo), corpo(contrato=None) + "\n## Contrato\n- no fim do arquivo.\n")
    assert guard.checar(root) == []  # a última seção vai até o fim do arquivo
    grava(root, cabeca(estado=estado, tipo=tipo), corpo(contrato=None) + "\n## Contrato\n  \n")
    assert erros_da_ficha(root)


@pytest.mark.parametrize("tipo,estado", [("remocao", "ABERTA"), ("remocao", "PRONTA"), ("frente", "RASCUNHO"),
                                         ("reparo", "RASCUNHO"), ("reparo", "NO_AR"), ("frente", "FECHADA"),
                                         ("frente", "CANCELADA")])
def test_sem_contrato_fora_da_regra_passa(root: Path, tipo, estado):
    grava(root, cabeca(estado=estado, tipo=tipo), corpo(contrato=None))
    assert guard.checar(root) == []


def test_t1_compara_so_o_pode_tocar_declarado(root: Path):
    """Duas frentes ABERTA com `pode_tocar` disjuntos que puxariam o mesmo registro derivado não colidem na T1."""
    def com(ident: str, arquivo: str) -> dict:
        t1, t2 = cabeca(ident)["tarefas"]
        return cabeca(ident, tarefas=[t1, {**t2, "pode_tocar": [arquivo]}])
    grava(root, com(ID, "shopman/shop/services/a.py"))
    grava(root, com(OUTRA, "shopman/shop/services/b.py"))
    assert guard.checar(root) == []
    grava(root, com(OUTRA, "shopman/shop/services/a.py"))
    assert any(e.startswith("T1:") for e in guard.checar(root))


# ── make brief: lido do origin/main, recusa estado e dependência, imprime o ## Contrato ──

RUN_ORIGINAL = subprocess.run


def _git(cwd: Path, *args: str) -> str:
    return RUN_ORIGINAL(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    """Um checkout com remoto `origin` de verdade; o `gh` real nunca roda (o do PATH sai 97)."""
    falso = tmp_path / "bin"
    falso.mkdir()
    (falso / "gh").write_text("#!/bin/sh\necho 'gh real chamado no teste' >&2\nexit 97\n")
    (falso / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{falso}:{os.environ['PATH']}")
    origem, root = tmp_path / "origem.git", tmp_path / "root"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origem))
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    _git(root, "remote", "add", "origin", str(origem))
    for doc in ("docs/constitution.md", "docs/reference/principios-omotenashi-kaizen.md"):
        (root / doc).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / doc, root / doc)
    (root / guard.FRENTES_DIR).mkdir(parents=True)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    _git(root, "push", "-q", "origin", "main")
    monkeypatch.setattr(subprocess, "run", Gh())  # sem dependência, o gh não é chamado; quem precisa troca o dublê
    return root


def no_main(root: Path, dado: dict, texto: str | None = None) -> None:
    so_no_checkout(root, dado, texto)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", f"ficha {dado['id']}")
    _git(root, "push", "-q", "origin", "main")


def so_no_checkout(root: Path, dado: dict, texto: str | None = None) -> None:
    (root / guard.FRENTES_DIR / f"{dado['id']}.md").write_text(ficha(dado, texto), encoding="utf-8")


class Gh:
    """Dublê do `gh pr list` do brief: `corpos` por frente e tarefa citadas na busca; `fora` simula gh ausente ou rede."""

    def __init__(self, corpos: dict[tuple[str, int], list[str]] | None = None, fora: str | None = None):
        self.corpos, self.fora, self.chamadas = corpos or {}, fora, []

    def __call__(self, cmd, *args, **kwargs):
        if not (isinstance(cmd, (list, tuple)) and cmd and Path(str(cmd[0])).name == "gh"):
            return RUN_ORIGINAL(cmd, *args, **kwargs)
        self.chamadas.append([str(c) for c in cmd])
        if self.fora == "ausente":
            raise FileNotFoundError(2, "No such file or directory", "gh")
        if self.fora == "rede":
            return subprocess.CompletedProcess(cmd, 1, "", "error connecting to api.github.com\n")
        busca = " ".join(map(str, cmd))
        corpos = [b for (frente, n), bs in self.corpos.items()
                  if f'"Compromisso: {frente}" "Tarefa: {n}" in:body' in busca for b in bs]
        return subprocess.CompletedProcess(cmd, 0, json.dumps([{"body": b} for b in corpos]), "")


def rodar(root: Path, capsys, tarefa: int = 2, *extra: str) -> tuple[int, str, str]:
    try:
        codigo = brief.main(["--frente", ID, "--tarefa", str(tarefa), "--root", str(root), *extra])
    except SystemExit as exc:  # opção que ainda não existe (`--local`): erro de uso do argparse
        codigo = exc.code if isinstance(exc.code, int) else 2
    saida = capsys.readouterr()
    return codigo, saida.out, saida.err


def recusou(resultado: tuple[int, str, str]) -> bool:
    codigo, out, err = resultado
    return codigo == 2 and out == "" and any(linha.startswith("Brief:") for linha in err.splitlines())


def test_le_a_ficha_do_origin_main_e_nao_do_checkout(repo: Path, capsys, monkeypatch):
    no_main(repo, cabeca(), corpo(pronto="Pronto do main."))
    so_no_checkout(repo, cabeca(), corpo(pronto="Pronto do checkout."))
    codigo, out, _ = rodar(repo, capsys)
    assert codigo == 0 and "Pronto do main." in out and "Pronto do checkout." not in out
    assert out.splitlines()[0] != "RASCUNHO LOCAL, não despachar"


def test_ficha_ausente_no_origin_main_recusa_e_local_le_do_checkout(repo: Path, capsys, monkeypatch):
    so_no_checkout(repo, cabeca(), corpo(pronto="Só no checkout."))
    assert recusou(rodar(repo, capsys))
    codigo, out, _ = rodar(repo, capsys, 2, "--local")
    assert codigo == 0 and out.splitlines()[0] == "RASCUNHO LOCAL, não despachar" and "Só no checkout." in out
    assert f"## Contrato\n{CONTRATO}\n" in out  # o `--local` imprime o mesmo `## Contrato`


def test_ficha_commitada_so_no_main_local_recusa(repo: Path, capsys):
    so_no_checkout(repo, cabeca())
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "ficha sem push")  # o `main` local andou, o `origin/main` não
    assert recusou(rodar(repo, capsys))


@pytest.mark.parametrize("local", [False, True], ids=["main", "local"])
@pytest.mark.parametrize("estado,tarefa,sai", [
    ("PRONTA", 1, True), ("ABERTA", 1, True), ("RASCUNHO", 1, False), ("NO_AR", 1, False),
    ("FECHADA", 1, False), ("CANCELADA", 1, False),
    ("ABERTA", 2, True), ("PRONTA", 2, False), ("RASCUNHO", 2, False), ("FECHADA", 2, False), ("NO_AR", 2, False),
    ("CANCELADA", 2, False),
])
def test_aceite_sai_em_pronta_ou_aberta_e_execucao_so_em_aberta(repo: Path, capsys, estado, tarefa, sai, local):
    (so_no_checkout if local else no_main)(repo, cabeca(estado=estado))  # `--local` confere como o modo normal
    resultado = rodar(repo, capsys, tarefa, *(["--local"] if local else []))
    assert (resultado[0] == 0) if sai else recusou(resultado), resultado


def test_imprime_o_contrato_inteiro_logo_depois_do_pronto_e(repo: Path, capsys, monkeypatch):
    no_main(repo, cabeca())
    codigo, out, _ = rodar(repo, capsys)
    assert codigo == 0
    fim_do_pronto = out.index(f"## Pronto é\n{PRONTO}") + len(f"## Pronto é\n{PRONTO}")
    assert out[fim_do_pronto:].lstrip("\n").startswith(f"## Contrato\n{CONTRATO}\n")


DEPENDE = [{"tarefa": 1}, {"frente": OUTRA, "tarefa": 3}]


def com_dependencias(depende: list) -> dict:
    t1, t2 = cabeca()["tarefas"]
    return cabeca(tarefas=[t1, {**t2, "depende_de": depende}])


def test_dependencias_mergeadas_no_main_liberam_e_a_busca_e_a_do_contrato(repo: Path, capsys, monkeypatch):
    gh = Gh({(ID, 1): [f"Compromisso: {ID}\nTarefa: 1\n"], (OUTRA, 3): [f"x\nCompromisso: {OUTRA}\nTarefa: 3\n## Camada\n"]})
    monkeypatch.setattr(subprocess, "run", gh)
    no_main(repo, com_dependencias(DEPENDE))
    assert rodar(repo, capsys)[0] == 0
    buscas = [" ".join(c) for c in gh.chamadas]
    for frente, n in ((ID, 1), (OUTRA, 3)):
        assert any(f'"Compromisso: {frente}" "Tarefa: {n}" in:body' in b and "merged" in b and "main" in b for b in buscas)


@pytest.mark.parametrize("corpos", [
    {(ID, 1): [f"Compromisso: {ID}\nTarefa: 1\n"]},  # a da outra frente não está no main
    {(ID, 1): [f"Compromisso: {ID}\nTarefa: 1\n"], (OUTRA, 3): [f"Compromisso: {OUTRA}\nTarefa: 31\n"]},
    {(ID, 1): [f"Compromisso: {ID}\nTarefa: 1\n"], (OUTRA, 3): [f"Compromisso: {OUTRA}, {ID}\nTarefa: 3\n"]},
    {(ID, 1): [f"Compromisso: {ID}\nTarefa: 1\n"], (OUTRA, 3): [f"Tarefa: 3 e 4\nCompromisso: {OUTRA}\n"]},
    {(ID, 1): [f"Compromisso: {ID}\nTarefa: 1\n"], (OUTRA, 3): [f"Compromisso: {OUTRA}\n"]},  # uma linha sem a outra
    {(ID, 1): [f"Compromisso: {ID}\nTarefa: 1\n"], (OUTRA, 3): [f"Compromisso: {OUTRA}\n", "Tarefa: 3\n"]},  # em dois corpos
])
def test_dependencia_fora_do_main_ou_sem_as_duas_linhas_exatas_recusa(repo: Path, capsys, monkeypatch, corpos):
    monkeypatch.setattr(subprocess, "run", Gh(corpos))
    no_main(repo, com_dependencias(DEPENDE))
    assert recusou(rodar(repo, capsys))
    assert recusou(rodar(repo, capsys, 2, "--local"))  # `--local` confere o `depende_de` como o modo normal


@pytest.mark.parametrize("fora", ["ausente", "rede"])
def test_gh_ausente_ou_erro_de_rede_recusa(repo: Path, capsys, monkeypatch, fora):
    if fora == "ausente":  # nem no PATH: só o git
        so_git = repo.parent / "so-git"
        so_git.mkdir()
        (so_git / "git").symlink_to(shutil.which("git"))
        monkeypatch.setenv("PATH", str(so_git))
    monkeypatch.setattr(subprocess, "run", Gh(fora=fora))
    no_main(repo, com_dependencias([{"tarefa": 1}]))
    assert recusou(rodar(repo, capsys))
