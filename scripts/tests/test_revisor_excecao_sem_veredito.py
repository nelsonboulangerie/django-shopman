import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import revisor  # noqa: E402

HEAD, ARVORE = "a" * 40, "b" * 40
DADO = {"pr": 7, "arvore": ARVORE, "revisor": "opus", "veredito": "APROVA", "aceite_rodado": {"comando": "-", "resultado": "-"}, "achados": []}


def _main(argv):
    try:
        return revisor.main(argv)
    except Exception as exc:  # noqa: BLE001  o traceback é o defeito
        raise AssertionError(f"traceback: {type(exc).__name__}: {exc}") from None


def _prepara(monkeypatch, tmp_path, quebra=lambda a: None):
    """`quebra(args do gh)` devolve None (segue), um texto (a resposta) ou uma exceção (levantada)."""
    posts, arquivo = [], tmp_path / "v.json"
    arquivo.write_text(json.dumps(DADO), encoding="utf-8")

    def gh(*a):
        a = [str(x) for x in a]
        if (q := quebra(a)) is not None:
            if isinstance(q, Exception):
                raise q
            return q
        if a[:2] == ["pr", "view"]:
            return json.dumps({"headRefOid": HEAD, "baseRefOid": HEAD, "title": "t", "body": "", "commits": [{"oid": HEAD}]})
        if a[:3] == ["api", "-X", "POST"]:
            posts.append(dict(x.split("=", 1) for x in a if "=" in x))
        return ARVORE if "--jq" in a else json.dumps({"statuses": []}) if a[0] == "api" else ""

    falsos = {"gh": gh, "_REPO_SLUG": "dono/repo", "no_repositorio": lambda *a: None, "fichas_auditadas": lambda *a: (frozenset(), {}),
              "run": lambda *a, **k: subprocess.CompletedProcess(a, 0, ARVORE + "\n", ""), "rodada_convergente": lambda *a, **k: None,
              "na_copia": lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))}
    for nome, falso in falsos.items():
        monkeypatch.setattr(revisor, nome, falso)
    monkeypatch.setattr("tmp_orfaos.varrer", lambda *a: None)
    return posts, ["veredito", "--pr", "7", "--arquivo", str(arquivo)]


@pytest.mark.parametrize("cmd, quebra", [
    ("veredito", lambda a: None),  # a cópia levanta RuntimeError na medição
    ("veredito", lambda a: "não é json" if "baseRefOid,body" in a else None),
    ("rodar", lambda a: None),  # a cópia levanta RuntimeError depois do head
])
def test_excecao_publica_status_failure_com_o_motivo(monkeypatch, tmp_path, cmd, quebra):
    posts, argv = _prepara(monkeypatch, tmp_path, quebra)
    assert _main([cmd, *argv[1:]] if cmd == "veredito" else ["rodar", "--pr", "7"]) == 3  # sem traceback
    assert [p["state"] for p in posts] == ["failure"] and posts[0]["context"] == revisor.CONTEXTO
    assert posts[0]["description"].startswith(f"sem veredito, árvore {ARVORE[:12]}: erro não previsto") and ARVORE not in posts[0]["description"]


@pytest.mark.parametrize("flags", [["--sem-publicar"], ["--cego", "--saida", "x"]])
def test_sem_publicar_e_cego_saem_limpos_sem_tocar_no_pr(monkeypatch, tmp_path, flags):
    posts, _ = _prepara(monkeypatch, tmp_path)
    assert _main(["rodar", "--pr", "7", *flags]) == 3 and not posts
