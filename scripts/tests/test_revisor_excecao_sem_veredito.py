# Aceite da DEV-2026-1527 (#5690): exceção não esperada na publicação sai pelo `sem_veredito`, nunca em traceback.
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import revisor  # noqa: E402

HEAD, ARVORE = "a" * 40, "b" * 40
LACUNA = {"arquivo": "x.py", "linha": 1, "gravidade": "importante", "certeza": "CONFIRMADO", "cenario": "c", "classe": "lacuna", "teste": ""}
DADO = {"pr": 7, "arvore": ARVORE, "revisor": "opus", "veredito": "APROVA", "aceite_rodado": {"comando": "-", "resultado": "-"}, "achados": []}


def _sem_traceback(chamar):  # o traceback é o defeito: vira falha de asserção
    try:
        return chamar()
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"traceback em vez de sair pelo sem_veredito: {type(exc).__name__}: {exc}") from None


def _gh(posts, quebra=None):
    def gh(*a):
        a = [str(x) for x in a]
        if quebra and a[:2] == quebra[0]:
            return quebra[1]()
        if a[:2] == ["pr", "view"]:
            return json.dumps({"headRefOid": HEAD, "baseRefOid": HEAD, "title": "t", "body": ""})
        if "--jq" in a:
            return ARVORE
        if a[:3] == ["api", "-X", "POST"]:
            posts.append(dict(x.split("=", 1) for x in a if "=" in x))
        return json.dumps({"statuses": []}) if a[0] == "api" else ""
    return gh


@pytest.mark.parametrize("quebra", [(["issue", "list"], lambda: "isto não é json"), (["pr", "comment"], lambda: subprocess.check_call(["false"]))])
def test_excecao_na_publicacao_marca_o_status_com_o_motivo(tmp_path, quebra):
    posts: list[dict] = []
    arquivo = tmp_path / "v.json"
    arquivo.write_text(json.dumps(DADO), encoding="utf-8")
    args = type("A", (), {"pr": 7, "arquivo": arquivo})
    assert _sem_traceback(lambda: revisor.cmd_veredito(args, gh=_gh(posts, quebra), medir=False, lacunas=[LACUNA])) == 3
    assert [p["state"] for p in posts] == ["failure"] and posts[0]["context"] == revisor.CONTEXTO
    assert posts[0]["description"].startswith(f"sem veredito, árvore {ARVORE[:12]}: a publicação do veredito falhou")
    assert ARVORE not in posts[0]["description"]


def test_rodar_com_excecao_nao_prevista_publica_o_erro_e_o_executor_nao(monkeypatch):
    posts: list[dict] = []
    falsos = {"gh": _gh(posts), "no_repositorio": lambda *a: None, "fichas_auditadas": lambda *a: (frozenset(), {}),
              "run": lambda *a, **k: subprocess.CompletedProcess(a, 0, ARVORE + "\n", ""),
              "rodada_convergente": lambda *a, **k: None, "na_copia": lambda *a, **k: subprocess.check_call(["false"])}
    for nome, falso in falsos.items():
        monkeypatch.setattr(revisor, nome, falso)
    args = type("A", (), {"pr": 7, "revisor": "opus", "spec": None, "sem_publicar": False})
    assert _sem_traceback(lambda: revisor.cmd_rodar(args)) == 3
    assert len(posts) == 1 and "a revisão falhou" in posts[0]["description"]
    posts.clear()
    args.sem_publicar = True
    with pytest.raises(subprocess.CalledProcessError):
        revisor.cmd_rodar(args)  # o executor não publica nada, nem o erro
    assert not posts
