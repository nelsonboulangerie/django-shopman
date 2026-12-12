"""PR que fecha uma lista "Lacunas da auditoria" não abre lista nova (DEV-2026-1135, #4991).

Contrato (a auditoria de um PR com `Closes #N` de issue cujo título abre com "Lacunas da auditoria"):
- achado `lacuna` importante: não reprova, não abre nem comenta issue, e o veredito leva a nota `NOTA_DE_LACUNAS`;
- achado `defeito` com teste visto falhar: reprova como antes;
- PR que não fecha lista de lacunas: segue o teto de rodadas de sempre (a lacuna importante vira issue só no teto).
Sem rede e sem Django: roda com ``-p no:django``."""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402

LACUNA = {"arquivo": "docs/frentes/DEV-2026-1.md", "linha": 1, "gravidade": "importante", "certeza": "CONFIRMADO",
          "cenario": "a entrada vazia não tem resultado", "classe": "lacuna", "teste": ""}
DEFEITO = {**LACUNA, "classe": "defeito", "teste": "def test_x():\n    assert False", "medido": "reproduz"}
FICHAS = {"docs/frentes/DEV-2026-1.md": "x"}


@pytest.fixture(autouse=True)
def sem_git(monkeypatch):
    monkeypatch.setattr(revisor, "repo_slug", lambda: "dono/repo")  # a cópia de revisão não tem `.git`: o slug vem do remoto


NOTA = getattr(revisor, "NOTA_DE_LACUNAS", "nota de lacunas")


def fecha_lista(corpo: str, gh) -> bool:
    """Antes da regra nova o `revisor` não olhava o `Closes` do corpo: no `main` de antes a resposta é sempre não."""
    return getattr(revisor, "fecha_lista_de_lacunas", lambda corpo, gh: False)(corpo, gh)


def regra(dado: dict, corpo: str, gh) -> tuple[bool, list, str]:
    """A decisão das lacunas da auditoria; no `main` de antes só valia o teto de rodadas."""
    if (nova := getattr(revisor, "regra_das_lacunas", None)):
        return nova(dado, FICHAS, 5000, corpo, gh)
    rebaixada = revisor.teto_atingido(dado, FICHAS, 5000, gh)
    return rebaixada, revisor.lacunas_rebaixadas(dado, rebaixada), ""


def gh_com(titulos: dict[int, str], rodadas: int = 0):
    def gh(*args):
        a = [str(x) for x in args]
        if a[:2] == ["issue", "view"]:
            if int(a[2]) not in titulos:
                raise subprocess.CalledProcessError(1, ["gh", *a])
            return json.dumps({"title": titulos[int(a[2])]})
        raise AssertionError(f"gh inesperado: {a}")
    return gh


@pytest.mark.parametrize("corpo,fecha", [
    ("Closes #7", True), ("fixes #7\n", True), ("Resolves: #7", True), ("closes #8", False), ("Closes #9", False), ("só cita #7", False), ("", False)])
def test_fecha_lista_de_lacunas_pelo_titulo_da_issue_do_closes(corpo, fecha):
    gh = gh_com({7: "Lacunas da auditoria do PR #4986", 8: "Defeito qualquer"})
    assert fecha_lista(corpo, gh) is fecha


def test_pr_que_fecha_lista_nao_abre_issue_e_leva_a_nota(monkeypatch):
    monkeypatch.setattr(revisor, "rodadas_publicadas", lambda *a, **k: 0)  # rodada 1: sem a regra nova a lacuna reprovaria
    gh = gh_com({7: "Lacunas da auditoria do PR #4986"})
    assert regra({"achados": [LACUNA]}, "Closes #7", gh) == (True, [], NOTA)


def test_pr_que_fecha_lista_nao_perde_o_defeito_com_teste_visto_falhar():
    gh = gh_com({7: "Lacunas da auditoria do PR #4986"})
    dado = {"achados": [DEFEITO]}
    assert regra(dado, "Closes #7", gh) == (False, [], "")  # sem lacuna: a regra nem entra
    assert revisor.com_medicao({**dado, "veredito": "APROVA", "aceite_rodado": {"comando": "-", "resultado": "-"}}, None)["veredito"] == "REPROVA"


def test_pr_comum_segue_o_teto_de_rodadas(monkeypatch):
    gh = gh_com({8: "Defeito qualquer"})
    monkeypatch.setattr(revisor, "rodadas_publicadas", lambda *a, **k: revisor.TETO_LACUNA_AUDITORIA)
    assert regra({"achados": [LACUNA]}, "Closes #8", gh) == (True, [LACUNA], "")
    monkeypatch.setattr(revisor, "rodadas_publicadas", lambda *a, **k: 0)
    assert regra({"achados": [LACUNA]}, "Closes #8", gh) == (False, [], "")


def test_a_nota_vai_no_comentario_do_veredito(tmp_path, monkeypatch):
    arvore = "a" * 40
    arquivo = tmp_path / "v.json"
    arquivo.write_text(json.dumps({"pr": 7, "arvore": arvore, "revisor": "codex", "veredito": "APROVA",
                                   "aceite_rodado": {"comando": "-", "resultado": "-"}, "achados": [LACUNA]}))
    chamadas = []

    def gh(*args):
        a = [str(x) for x in args]
        chamadas.append(a)
        if a[:2] == ["pr", "view"]:
            return json.dumps({"headRefOid": "h" * 40, "commits": [{"oid": "h" * 40}]})
        if a[:1] == ["api"] and "--jq" in a:
            return arvore
        if a[:1] == ["api"] and a[1].endswith("/status"):
            return json.dumps({"statuses": []})
        return ""

    args = type("A", (), {"pr": 7, "arquivo": arquivo})
    extra = {"nota": NOTA} if "nota" in inspect.signature(revisor.cmd_veredito).parameters else {}
    assert revisor.cmd_veredito(args, gh=gh, medir=False, lacunas=[], auditoria=True, **extra) == 0
    comentario = next(c for c in chamadas if c[:2] == ["pr", "comment"])
    assert NOTA in comentario[comentario.index("--body") + 1]
    assert not any(c[:2] == ["issue", "create"] for c in chamadas)
