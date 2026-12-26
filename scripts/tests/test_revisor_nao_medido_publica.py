"""Aceite da DEV-2026-1524 (#5262): o achado que a máquina não mede vai publicado, e nenhuma saída do `rodar` é silêncio.

Antes, um `defeito` importante cujo `teste` não rodava no sandbox (um `node` ausente, por exemplo) fazia o
`revisor.py` sair 3 sem publicar nada: o achado e o veredito inteiro sumiam. Agora o achado sai no veredito
publicado com `medido: nao_medido` e o motivo em `rebaixado`, e não reprova (§3.7). Desde o #5950 também não aprova:
o status fica `pending` até a medição (`test_revisor_nao_medido_fica_pendente.py`). A saída sem veredito possível
marca o status `revisor` failure com o motivo. As invariantes que não afrouxam: o que a máquina viu reproduzir
continua reprovando, o `--sem-publicar` do executor não publica nada, e o veredito vale só para a árvore exata.

O `rodar` roda de verdade (cópia, medição, decisão, publicação); falsos, só na fronteira: o `gh`, o modelo e o
`sandbox-exec` do macOS, que a CI não tem (um script que só repassa o comando, como no aceite da DEV-2026-1189). O
comando do achado não existe em máquina nenhuma: sai 127 e o achado fica sem medida. Já a máquina sem sandbox nenhum
não mede achado nenhum: isso é rodada sem veredito (status failure com o motivo), nunca um APROVA sem medida.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402

AMBIENTE_REAL = revisor.ambiente_da_medicao
NAO_MEDIVEL = {"arquivo": "scripts/revisor.py", "linha": 1, "gravidade": "importante", "certeza": "CONFIRMADO",
               "cenario": "o comando do teste não existe no sandbox", "classe": "defeito",
               "teste": "comando-ausente-5262 scripts/revisor.py"}


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=revisor.ROOT, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def pr(tmp_path, monkeypatch, na_copia_guardada):
    """O PR 7 no head do checkout, com o `gh` falso: devolve (arvore, chamadas, statuses do head)."""
    if not (revisor.ROOT / ".git").exists():
        pytest.skip("sem .git (a cópia do revisor): o teste precisa do repositório")
    head, arvore = _git("rev-parse", "HEAD"), _git("rev-parse", "HEAD^{tree}")
    chamadas: list[list[str]] = []
    statuses: list[dict] = []

    def gh(*a):
        a = [str(x) for x in a]
        if a[:2] == ["pr", "view"]:
            return json.dumps({"headRefOid": head, "baseRefOid": head, "title": "t", "body": "", "commits": [{"oid": head}],
                               "files": [{"path": "scripts/revisor.py"}], "author": {"login": "pablo"},
                               "createdAt": "2026-12-22T09:00:00Z"})
        if "--jq" in a:
            return arvore
        if a[:2] == ["api", "graphql"]:
            return json.dumps([{"data": {"repository": {"pullRequest": {"timelineItems": {"nodes": []}}}}}])
        if "--slurp" in a:
            return json.dumps([[]])
        if a[0] == "api" and "-X" not in a:
            return json.dumps({"statuses": statuses})
        chamadas.append(a)
        return ""

    monkeypatch.setattr(revisor, "gh", gh)
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    repassa = tmp_path / "repassa"  # no lugar do `sandbox-exec -f perfil comando...`: roda só o comando
    repassa.write_text('#!/bin/sh\nshift 2\nexec "$@"\n', encoding="utf-8")
    repassa.chmod(0o755)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "PYTHONPATH": ""}
    monkeypatch.setattr(revisor, "SANDBOX", str(repassa))
    monkeypatch.setattr(revisor, "ambiente_da_medicao", lambda copia: (Path(sys.executable), tmp_path / "perfil.sb", env))
    spec = tmp_path / "spec.md"
    spec.write_text("spec")
    monkeypatch.setattr(revisor, "chamar_revisor", lambda nome, copia, texto, medidas=None: json.dumps(
        {"pr": 7, "arvore": arvore, "revisor": nome, "veredito": "APROVA",
         "aceite_rodado": {"comando": "-", "resultado": "-"}, "achados": [NAO_MEDIVEL]}))
    return arvore, chamadas, statuses, spec


def _args(spec, **extra):
    return type("A", (), {"pr": 7, "revisor": "opus", "spec": spec, "sem_publicar": False, **extra})


def _comentarios(chamadas) -> list[dict]:
    return [json.loads(c[-1].split("```json\n", 1)[1].rsplit("\n```", 1)[0]) for c in chamadas if c[:2] == ["pr", "comment"]]


def _status(chamadas) -> list[dict]:
    campos = [dict(x.split("=", 1) for x in c if "=" in x and x.split("=", 1)[0] in ("state", "context", "description"))
              for c in chamadas if c[:3] == ["api", "-X", "POST"]]
    return [c for c in campos if c.get("context") == revisor.CONTEXTO]


def test_achado_sem_medida_aparece_no_veredito_publicado(pr, capsys):
    arvore, chamadas, _, spec = pr
    assert revisor.cmd_rodar(_args(spec)) == 1  # não reprova (§3.7) e não aprova: fica pendente de medição
    comentarios = _comentarios(chamadas)
    assert len(comentarios) == 1
    publicado = comentarios[0]
    achados = [a for a in publicado["achados"] if a["teste"] == NAO_MEDIVEL["teste"]]
    assert len(achados) == 1
    achado = achados[0]
    assert (achado["medido"], achado["rebaixado"], achado["gravidade"]) == ("nao_medido", "ambiente", "importante")
    assert publicado["veredito"] == "APROVA" and publicado["arvore"] == arvore
    assert "1 importante(s) que a máquina não mediu" in next(c[-1] for c in chamadas if c[:2] == ["pr", "comment"])
    assert _status(chamadas) == [{"state": "pending", "context": "revisor",
                                  "description": f"medir: revisor.py medir · opus · árvore {arvore} · PR #7 · código"}]
    assert "nada publicado" not in capsys.readouterr().err


def test_o_que_a_maquina_viu_reproduzir_continua_reprovando_ao_lado_do_nao_medido(pr, monkeypatch):
    arvore, chamadas, _, spec = pr
    visto = {**NAO_MEDIVEL, "medido": "reproduz"}
    sem_medida = {**NAO_MEDIVEL, "medido": "nao_medido", "rebaixado": "estouro"}
    dado = {"pr": 7, "arvore": arvore, "revisor": "opus", "veredito": "APROVA", "aceite_rodado": {"comando": "-", "resultado": "-"}}
    for achados, esperado in (([sem_medida, visto], "REPROVA"), ([sem_medida], "APROVA")):
        decidido = revisor.com_medicao({**dado, "achados": achados}, None)
        assert decidido is not None and decidido["veredito"] == esperado and decidido["achados"] == achados
    monkeypatch.setattr(revisor, "medir_pr", lambda *a, **k: ([revisor.achado_medido("scripts/tests/test_x.py", "saida_0")], "x", {}))
    assert revisor.cmd_rodar(_args(spec)) == 1  # o achado da máquina reprova; o sem medida vai junto, publicado
    comentarios = _comentarios(chamadas)
    assert len(comentarios) == 1 and comentarios[0]["veredito"] == "REPROVA"
    assert [a["medido"] for a in comentarios[0]["achados"]] == ["maquina", "nao_medido"]
    assert [s["state"] for s in _status(chamadas)] == ["failure"] and arvore in _status(chamadas)[0]["description"]


def test_o_executor_sem_publicar_nao_publica_nem_o_veredito_nem_o_erro(pr, monkeypatch):
    arvore, chamadas, _, spec = pr
    assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == 0
    arquivos = list(revisor.SAIDA.glob(f"7-{arvore[:12]}-opus.json"))
    assert len(arquivos) == 1 and json.loads(arquivos[0].read_text())["achados"][0]["medido"] == "nao_medido"  # o JSON dele mostra o achado
    monkeypatch.setattr(revisor, "chamar_revisor", lambda *a, **k: "sem json")
    assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == 3
    assert not _comentarios(chamadas) and not _status(chamadas)


@pytest.mark.parametrize("resposta, motivo", [
    (None, "todos os revisores fora"),  # a cadeia inteira cai: revisão interina, e o PR diz por quê
    ("sem json", "resposta inválida duas vezes"),
])
def test_sem_veredito_possivel_publica_o_erro_e_nao_vira_veredito_da_arvore(pr, monkeypatch, capsys, resposta, motivo):
    arvore, chamadas, statuses, spec = pr

    def chamar(nome, *a, **k):
        if resposta is None:
            raise revisor.Indisponivel(f"{nome} fora do ar")
        return resposta

    monkeypatch.setattr(revisor, "chamar_revisor", chamar)
    assert revisor.cmd_rodar(_args(spec)) == 3
    assert motivo in capsys.readouterr().err
    erros = _status(chamadas)
    assert len(erros) == 1
    erro = erros[0]
    assert erro["state"] == "failure" and erro["description"].startswith(f"sem veredito, árvore {arvore[:12]}: {motivo}")
    assert arvore not in erro["description"] and not _comentarios(chamadas)
    statuses.append({**erro})  # o GitHub guarda o erro: a árvore segue sem veredito, a T4 recusa e ela roda de novo
    assert revisor.publicado(_git("rev-parse", "HEAD"), arvore, revisor.gh, 7) is None
    assert revisor.t4(7, revisor.gh) is not None


def test_arvore_que_ja_tem_veredito_nao_ganha_o_status_do_erro(pr, monkeypatch):
    arvore, chamadas, statuses, spec = pr
    statuses.append({"context": "revisor", "state": "success", "description": f"codex · árvore {arvore} · PR #7 · código"})
    assert revisor.cmd_rodar(_args(spec)) == 3  # a árvore exata já tem veredito: esse vale
    sem_veredito = getattr(revisor, "sem_veredito", None)  # a saída sem veredito, chamada direto sobre a árvore que já vale
    assert sem_veredito is not None
    assert sem_veredito(7, _git("rev-parse", "HEAD"), arvore, "revisor indisponível: x", 2, gh=revisor.gh) == 2
    assert not _status(chamadas) and not _comentarios(chamadas)
    assert revisor.t4(7, revisor.gh) is None


def test_maquina_sem_sandbox_nao_publica_aprova_sem_medida_e_diz_por_que(pr, monkeypatch, tmp_path, capsys):
    arvore, chamadas, _, spec = pr
    monkeypatch.setattr(revisor, "ambiente_da_medicao", AMBIENTE_REAL)
    monkeypatch.setattr(revisor, "SANDBOX", str(tmp_path / "sem-sandbox-exec"))  # como no ubuntu-latest
    assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == 2 and not _status(chamadas)  # o executor: só o motivo
    assert "revisor indisponível" in capsys.readouterr().err
    assert revisor.cmd_rodar(_args(spec)) == 2
    erros = _status(chamadas)
    assert len(erros) == 1 and erros[0]["state"] == "failure" and not _comentarios(chamadas)
    assert erros[0]["description"].startswith(f"sem veredito, árvore {arvore[:12]}: revisor indisponível")
    assert arvore not in erros[0]["description"]
