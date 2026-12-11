"""Aceite do reparo das duas lacunas da auditoria #4427 na ficha fechada DEV-2026-256.

A auditoria do PR #4420 mediu duas lacunas na ficha DEV-2026-256:

1. o contrato não dizia se `import os, scripts` examina todos os aliases do único `ast.Import` ou só
   o primeiro nome. O `main` já examina todos, e o aceite da DEV-2026-256 já trava o caso, com o id
   `pytest_segundo_nome_do_import`;
2. as provas 9 e 10 da ficha só encontram afirmações em outras fichas e nunca consultam o PR, o
   commit ou o histórico. Elas não podem consultar: o `provar` roda numa cópia sem `.git` e sem rede
   (#4293).

O necessário à T6 é medido por `check_commitments.origem_mergeada`, que pergunta ao `gh` e recusa
origem que não é PR mergeado no `main`; a ficha fechada não é reescrita para "decidir" a lacuna
(#4991). Este arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo não existe) e
passa no PR.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1084.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-256.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1084.json"
ACEITE_DA_256 = RAIZ / "scripts/tests/test_revisor_cita_o_repositorio.py"
TESTE_DA_T6 = RAIZ / "scripts/tests/test_check_commitments.py"
FIXTURE = RAIZ / "docs/tests/fixtures/pr4107.json"

# O snapshot do `main` de antes: as provas 9 e 10 da ficha DEV-2026-256, copiadas do commit que a
# auditoria mediu. Nenhuma consulta o PR, o commit ou o histórico.
COMANDOS_DO_MAIN = (
    "grep -qF 'não é um PR mergeado no main; a origem do defeito é um PR que entrou' scripts/check_commitments.py"
    " && grep -qF 'Desenho da medição em shell (#4107, rodada 5, decisão do Chefe)' docs/frentes/DEV-2026-185.md",
    "grep -qxF 'Origem do defeito: #4107 (achado menor da rodada 7 do revisor, issue #4112).'"
    " docs/frentes/DEV-2026-196.md && grep -qF '\"estado\": \"FECHADA\"' docs/frentes/DEV-2026-196.md",
)


def _cabecalho(caminho: Path) -> dict:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    linhas = caminho.read_text(encoding="utf-8").splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _decisao(numero: int) -> str:
    assert FICHA.is_file(), f"falta {FICHA.relative_to(RAIZ)}"
    texto = FICHA.read_text(encoding="utf-8")
    inicio = texto.find("## Lacunas da auditoria #4427")
    assert inicio >= 0, "a ficha do reparo não registra as lacunas da #4427"
    secao = texto[inicio:]
    marcador = f"- Lacuna {numero} ("
    inicio = secao.find(marcador)
    assert inicio >= 0, f"a ficha do reparo não separa a lacuna {numero}"
    fim = secao.find("\n- Lacuna ", inicio + 1)
    return " ".join(secao[inicio:fim if fim >= 0 else len(secao)].split())


def _gh(estado: str, base: str = "main"):
    """O dublê do `gh pr view`, sem rede: o T6 lê o JSON que ele devolve."""
    def run(cmd, **kwargs):
        merged = "2026-12-05T21:00:29Z" if estado == "MERGED" else None
        corpo = json.dumps({"state": estado, "mergedAt": merged, "baseRefName": base})
        return subprocess.CompletedProcess(cmd, 0, corpo, "")
    return run


def test_lacuna_1_o_import_com_varios_aliases_cita_o_repositorio():
    sys.path.insert(0, str(RAIZ / "scripts"))
    import revisor

    teste = "import os, scripts\n\n\ndef test_x():\n    assert False\n"
    assert revisor.cita_o_repositorio(teste, RAIZ, [RAIZ, RAIZ / "scripts"]) is True
    aceite = ACEITE_DA_256.read_text(encoding="utf-8")
    assert '("import os, scripts' in aceite
    assert '"pytest_segundo_nome_do_import"' in aceite
    decisao = _decisao(1)
    assert "todos os aliases" in decisao
    assert "teste-trava" in decisao


def test_lacuna_2_o_t6_mede_a_origem_mergeada():
    sys.path.insert(0, str(RAIZ / "scripts"))
    import check_commitments as guard

    assert guard.origem_mergeada(4107, run=_gh("MERGED")) is None
    assert "não é um PR mergeado" in guard.origem_mergeada(4107, run=_gh("OPEN"))
    assert "não é um PR mergeado" in guard.origem_mergeada(4107, run=_gh("MERGED", base="release"))
    teste = TESTE_DA_T6.read_text(encoding="utf-8")
    assert "origem_mergeada" in teste
    assert "não é um PR mergeado" in teste
    decisao = _decisao(2)
    assert "origem_mergeada" in decisao
    assert "sem `.git`" in decisao


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(FICHA)
    assert ficha["id"] == "DEV-2026-1084"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == ["docs/tests/test_lacunas_4427.py"]
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert "docs/tests/test_lacunas_4427.py" in tarefa["pode_tocar"]

    assert LEDGER.is_file(), f"falta {LEDGER.relative_to(RAIZ)}"
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    assert ledger["id"] == "DEV-2026-1084"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"
    assert "trilho rápido" in ledger["prova"]


def test_a_ficha_do_reparo_prova_a_origem_real():
    provas = _cabecalho(FICHA)["provas"]
    assert len(provas) == 1
    comando = provas[0]["comando"]
    assert "gh pr view 4107" in comando
    assert "SHOPMAN_PROVA_OFFLINE" in comando
    assert "docs/tests/fixtures/pr4107.json" in comando
    assert FIXTURE.is_file(), f"falta {FIXTURE.relative_to(RAIZ)}"
    retrato = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert retrato["number"] == 4107
    assert retrato["state"] == "MERGED"
    assert retrato["baseRefName"] == "main"
    assert retrato["mergedAt"]


def test_a_prova_da_origem_falha_quando_o_gh_falha_e_le_o_retrato_quando_offline(tmp_path):
    comando = _cabecalho(FICHA)["provas"][0]["comando"]
    offline = subprocess.run(["bash", "-c", comando], env={**os.environ, "SHOPMAN_PROVA_OFFLINE": "1"},
                             capture_output=True, text=True, timeout=30)
    assert offline.returncode == 0, offline.stderr
    falso = tmp_path / "bin"
    falso.mkdir()
    gh = falso / "gh"
    gh.write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
    gh.chmod(0o755)
    env = {**os.environ, "PATH": f"{falso}:{os.environ['PATH']}"}
    env.pop("SHOPMAN_PROVA_OFFLINE", None)
    quebrado = subprocess.run(["bash", "-c", comando], env=env, capture_output=True, text=True, timeout=30)
    assert quebrado.returncode != 0, "a prova aceitou um gh quebrado e caiu no retrato"
    gh.write_text("#!/bin/sh\ncat docs/tests/fixtures/pr4107.json\nexit 2\n", encoding="utf-8")
    com_json = subprocess.run(["bash", "-c", comando], env=env, capture_output=True, text=True, timeout=30)
    assert com_json.returncode != 0, "a prova aceitou o JSON de um gh que saiu com erro"


def test_o_provar_declara_a_copia_sem_rede(monkeypatch):
    sys.path.insert(0, str(RAIZ / "scripts"))
    import revisor

    visto = {}

    def run(cmd, **kwargs):
        visto.update(kwargs["env"])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(revisor, "ambiente_da_medicao", lambda copia: ("python", Path("/perfil"), {"PYTHONPATH": "."}))
    monkeypatch.setattr(revisor, "run", run)
    assert revisor.confere_provas(RAIZ, "docs/frentes/DEV-2026-1084.md", [{"comando": "true", "saida": 0}]) == []
    assert visto.get("SHOPMAN_PROVA_OFFLINE") == "1"


def test_as_provas_9_e_10_do_main_nao_consultam_o_pr_nem_o_historico():
    for comando in COMANDOS_DO_MAIN:
        assert "gh pr view 4107" not in comando
        assert "git show" not in comando
    provas = _cabecalho(FICHA_AUDITADA)["provas"]
    assert tuple(prova["comando"] for prova in provas[8:10]) == COMANDOS_DO_MAIN
