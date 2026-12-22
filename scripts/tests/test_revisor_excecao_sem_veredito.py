"""Aceite da DEV-2026-1527 (#5690): exceção não esperada na publicação sai pelo `sem_veredito`, nunca em traceback."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402

HEAD, ARVORE = "a" * 40, "b" * 40
LACUNA = {"arquivo": "x.py", "linha": 1, "gravidade": "importante", "certeza": "CONFIRMADO", "cenario": "c", "classe": "defeito",
          "teste": "t"}
DADO = {"pr": 7, "arvore": ARVORE, "revisor": "opus", "veredito": "APROVA", "aceite_rodado": {"comando": "-", "resultado": "-"}, "achados": []}


def _caso(tmp_path, falha):
    """`gh` falso: `falha(a)` devolve o texto (ou levanta) das chamadas que o teste quer quebrar. Devolve (gh, posts)."""
    posts: list[list[str]] = []

    def gh(*a):
        a = [str(x) for x in a]
        if falha(a) is not None:
            return falha(a)
        if a[:2] == ["pr", "view"]:
            return json.dumps({"headRefOid": HEAD})
        if "--jq" in a:
            return ARVORE
        if a[:3] == ["api", "-X", "POST"]:
            posts.append(a)
            return ""
        if a[0] == "api":
            return json.dumps({"statuses": []})
        return ""

    arquivo = tmp_path / "v.json"
    arquivo.write_text(json.dumps(DADO), encoding="utf-8")
    return gh, posts, type("A", (), {"pr": 7, "arquivo": arquivo})


def _sem_traceback(chamar):
    """Roda e devolve o código de saída; a exceção que escapar vira falha de asserção (o traceback é o defeito)."""
    try:
        return chamar()
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"traceback em vez de sair pelo sem_veredito: {type(exc).__name__}: {exc}") from None


def _erro(posts):
    campos = [dict(x.split("=", 1) for x in p if "=" in x) for p in posts]
    return [c for c in campos if c.get("context") == revisor.CONTEXTO]


@pytest.mark.parametrize("alvo, saida", [
    (["issue", "list"], "isto não é json"),
    (["pr", "comment"], subprocess.CalledProcessError(1, ["gh"])),
])
def test_excecao_na_publicacao_marca_o_status_com_o_motivo(tmp_path, capsys, alvo, saida):
    def falha(a):
        if a[:2] == alvo:
            if isinstance(saida, Exception):
                raise saida
            return saida
        return None

    gh, posts, args = _caso(tmp_path, falha)
    assert _sem_traceback(lambda: revisor.cmd_veredito(args, gh=gh, medir=False, lacunas=[LACUNA])) == 3
    erros = _erro(posts)
    assert len(erros) == 1 and erros[0]["state"] == "failure"
    assert erros[0]["description"].startswith(f"sem veredito, árvore {ARVORE[:12]}: a publicação do veredito falhou")
    assert ARVORE not in erros[0]["description"]  # não é veredito da árvore
    assert "a publicação do veredito falhou" in capsys.readouterr().err


def test_arquivo_ilegivel_so_recusa_sem_mudar_o_status(tmp_path):
    gh, posts, args = _caso(tmp_path, lambda a: None)
    args.arquivo.write_text("{ não é json", encoding="utf-8")
    assert _sem_traceback(lambda: revisor.cmd_veredito(args, gh=gh, medir=False)) == 1 and not posts


def test_rodar_com_excecao_nao_prevista_publica_o_erro_e_o_executor_nao(tmp_path, monkeypatch):
    posts: list[list[str]] = []

    def gh(*a):
        a = [str(x) for x in a]
        if a[:2] == ["pr", "view"]:
            return json.dumps({"headRefOid": HEAD, "baseRefOid": HEAD, "title": "t", "body": ""})
        if a[0] == "api" and "-X" not in a:
            return json.dumps({"statuses": []})
        if a[:3] == ["api", "-X", "POST"]:
            posts.append(a)
        return ""

    monkeypatch.setattr(revisor, "gh", gh)
    monkeypatch.setattr(revisor, "no_repositorio", lambda *a: None)
    monkeypatch.setattr(revisor, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, ARVORE + "\n", ""))
    monkeypatch.setattr(revisor, "publicado", lambda *a, **k: None)
    monkeypatch.setattr(revisor, "fichas_auditadas", lambda *a: (frozenset(), {}))
    monkeypatch.setattr(revisor, "rodada_convergente", lambda *a, **k: None)

    def quebra(*a, **k):
        raise subprocess.CalledProcessError(128, ["git", "archive"])

    monkeypatch.setattr(revisor, "na_copia", quebra)
    args = type("A", (), {"pr": 7, "revisor": "opus", "spec": None, "sem_publicar": False})
    assert _sem_traceback(lambda: revisor.cmd_rodar(args)) == 3
    assert len(_erro(posts)) == 1 and "a revisão falhou" in _erro(posts)[0]["description"]
    posts.clear()
    args.sem_publicar = True
    with pytest.raises(subprocess.CalledProcessError):
        revisor.cmd_rodar(args)  # o executor não publica nada, nem o erro
    assert not posts
