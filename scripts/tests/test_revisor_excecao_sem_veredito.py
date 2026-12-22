import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import revisor  # noqa: E402

HEAD, ARVORE = "a" * 40, "b" * 40
DADO = {"pr": 7, "arvore": ARVORE, "revisor": "opus", "veredito": "APROVA", "aceite_rodado": {"comando": "-", "resultado": "-"}, "achados": []}


def _prepara(monkeypatch, tmp_path, quebra=lambda a: None):
    posts, arquivo = [], tmp_path / "v.json"
    arquivo.write_text(json.dumps(DADO), encoding="utf-8")

    def gh(*a):
        a = [str(x) for x in a]
        if (q := quebra(a)) is not None:  # a resposta que o teste impõe ao `gh`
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


@pytest.mark.parametrize("cmd, quebra, postou, diz", [
    ("veredito", lambda a: None, 1, "RuntimeError: boom"),  # a cópia levanta RuntimeError na medição
    ("veredito", lambda a: "não é json" if "baseRefOid,body" in a else None, 1, "JSONDecodeError"),
    ("rodar", lambda a: None, 1, "RuntimeError: boom"),  # a cópia levanta RuntimeError depois do head
    *[("rodar", lambda a, t=t: t if "commits" in a else None, 1, "erro não previsto") for t in ('{"commits": null}', "[]", '"x"')],
    *[("rodar", lambda a, t=t: t if a[0] == "api" and "status" in a[1] else None, 1, "erro não previsto") for t in ('{"statuses": null}', "[]", '"x"')],
    ("rodar", lambda a: (_ for _ in ()).throw(RuntimeError("gh caiu")) if a[:3] == ["api", "-X", "POST"] else None, 0,
     "boom; o status do erro também não saiu: RuntimeError: gh caiu"),  # a última rede: os dois motivos, sem traceback
    ("rodar --sem-publicar", lambda a: None, 0, "erro não previsto"),  # o executor e o teste às cegas nunca publicam
    ("rodar --cego --saida x", lambda a: None, 0, "erro não previsto"),
])
def test_excecao_sai_3_sem_traceback_e_marca_o_status_quando_publica(monkeypatch, tmp_path, capsys, cmd, quebra, postou, diz):
    posts, argv = _prepara(monkeypatch, tmp_path, quebra)
    try:
        assert revisor.main(argv if cmd == "veredito" else [*cmd.split(), "--pr", "7"]) == 3
    except Exception as exc:  # noqa: BLE001  o traceback é o defeito
        raise AssertionError(f"traceback: {type(exc).__name__}: {exc}") from None
    assert [p["state"] for p in posts] == ["failure"] * postou and all(p["context"] == revisor.CONTEXTO for p in posts)
    assert all(p["description"].startswith(f"sem veredito, árvore {ARVORE[:12]}: erro não previsto") and ARVORE not in p["description"] for p in posts)
    assert diz in capsys.readouterr().err
