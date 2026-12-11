"""Aceite do reparo da lacuna da auditoria #4235 na ficha fechada DEV-2026-214.

A auditoria do PR #4223, na árvore `3088a4053cf1`, mediu duas lacunas na ficha
`docs/frentes/DEV-2026-214.md`:

1. a ficha atribui a causa aos runs 47783828060 e 146436476335, com placares e duração,
   mas nenhuma prova consultava esses runs;
2. a prova 8 afirmava que o `make ready` exige evidência verde da árvore exata, mas só
   procurava a condição de status e a chamada; uma evidência de outra árvore passaria.

O código tinha o defeito da lacuna 2: `find_evidence(tree)` lia o arquivo com o nome da
árvore do HEAD sem conferir a árvore declarada dentro dele, enquanto `cloud_evidence` já
recusava a árvore diferente. O conserto valida a árvore no `find_evidence`; o teste
`scripts/tests/test_local_ci.py::test_evidencia_local_de_outra_arvore_nao_promove` falha
por `AssertionError` no main de antes e passa no PR.

A lacuna 1 não tem defeito de código: a ficha já dizia que os runs são indício fora das
provas, porque o `provar` roda sem rede. A ficha fechada não é reescrita (#4991); a
evidência vira retrato verificado em `docs/tests/fixtures/` e a ficha desta frente cita os
runs com prova que roda offline. Este arquivo falha por `AssertionError` no main de antes
(a ficha e os retratos do reparo não existem) e passa no PR.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1100.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1100.json"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-214.md"
MEDIDA = RAIZ / "docs/tests/fixtures/run47783828060.json"
MEDIDA_LOG = RAIZ / "docs/tests/fixtures/run47783828060.log"
FILA = RAIZ / "docs/tests/fixtures/job146436476335.json"
FILA_LOG = RAIZ / "docs/tests/fixtures/job146436476335.log"
LOCAL_CI = RAIZ / "scripts/local_ci.py"
TESTE_LOCAL_CI = RAIZ / "scripts/tests/test_local_ci.py"
ACEITE = "docs/tests/test_lacuna_4235.py"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _json(caminho: Path) -> dict:
    return json.loads(_texto(caminho))


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def test_o_retrato_do_run_47783828060_traz_o_placar_e_a_duracao_da_ficha():
    retrato = _json(MEDIDA)
    recorte = _texto(MEDIDA_LOG)
    assert hashlib.sha256(recorte.encode("utf-8")).hexdigest() == retrato["log_sha256"]
    assert retrato["full_log_sha256"] == "affc507ff336066c30b9355511955c1b6d15efb39f031506df87dcd06875717c"
    assert retrato["log_lines"] == recorte.splitlines()
    run = retrato["run"]
    assert run["databaseId"] == 47783828060
    assert run["workflowName"] == "Preflight na nuvem"
    assert run["headSha"] == "97a166661ccff543d00c0b19e074bb2950c91c36"
    assert run["conclusion"] == "failure"
    assert [job["id"] for job in retrato["jobs"]] == [
        146509000134, 146509000587, 146509000611, 146509000694
    ]

    pernas = retrato["legs"]
    for perna in ("webkit deps=main with_deps=false", "webkit deps=novas with_deps=false"):
        assert pernas[perna]["failed"] == 33 and pernas[perna]["passed"] == 1
        assert pernas[perna]["failure"] == "Host system is missing dependencies to run browsers"
    for perna in ("webkit deps=main with_deps=true", "webkit deps=novas with_deps=true"):
        assert pernas[perna]["failed"] == 0 and pernas[perna]["passed"] == 25

    assert len(retrato["missing_libraries"]) == 35
    assert "libgtk-4.so.1" in retrato["missing_libraries"]
    assert "libsoup-3.0.so.0" in retrato["missing_libraries"]
    suite = retrato["production_suite"]
    assert (suite["passed"], suite["skipped"], suite["duration"]) == (267, 643, "3.8m")
    instalacao = retrato["install_with_deps"]
    assert instalacao["install_deps_seconds"] == 61
    assert instalacao["browsers_seconds"] == 9
    assert instalacao["total_seconds"] == 70


def test_o_retrato_do_job_146436476335_repete_o_placar_da_fila():
    retrato = _json(FILA)
    recorte = _texto(FILA_LOG)
    assert hashlib.sha256(recorte.encode("utf-8")).hexdigest() == retrato["log_sha256"]
    assert retrato["full_log_sha256"] == "d4346417c4ac0d21bd00cc75dbb4f36b38b3d662495a92116cbcb60d1cd89520"
    assert retrato["log_lines"] == recorte.splitlines()
    job = retrato["job"]
    assert (job["id"], job["run_id"], job["name"], job["conclusion"]) == (
        146436476335, 47761362756, "production-nuxt", "success"
    )
    suite = retrato["production_suite"]
    assert (suite["passed"], suite["skipped"], suite["duration"]) == (267, 643, "5.3m")


def test_a_ficha_fechada_cita_os_numeros_que_os_retratos_provam():
    ficha = " ".join(_texto(FICHA_AUDITADA).split())
    assert "47783828060" in ficha
    assert "146436476335" in ficha
    assert "33 failed, 1 passed" in ficha
    assert "25 passed" in ficha
    assert "267 passed, 643 skipped" in ficha
    assert "70 s" in ficha
    assert "libgtk-4, gstreamer, libsoup-3, entre 35 bibliotecas" in ficha


def test_a_ficha_do_reparo_registra_as_duas_lacunas_e_a_prova_dos_runs():
    texto = _texto(FICHA)
    cabecalho = _cabecalho(texto)
    assert cabecalho["id"] == "DEV-2026-1100"
    assert cabecalho["tipo"] == "reparo"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE, "scripts/tests/test_local_ci.py"]
    assert "## Contrato" in texto
    assert "## Lacunas da auditoria #4235" in texto
    assert "ficha fechada não é reescrita" in texto
    assert "#4991" in texto
    comandos = "\n".join(prova["comando"] for prova in cabecalho["provas"])
    for run in ("47783828060", "146436476335"):
        assert run in comandos
    assert "docs/tests/fixtures/run47783828060.json" in comandos
    assert "docs/tests/fixtures/run47783828060.log" in comandos
    assert "docs/tests/fixtures/job146436476335.json" in comandos
    assert "docs/tests/fixtures/job146436476335.log" in comandos


def test_a_prova_dos_runs_roda_sem_rede_e_bate():
    cabecalho = _cabecalho(_texto(FICHA))
    comando = next(
        prova["comando"]
        for prova in cabecalho["provas"]
        if "docs/tests/fixtures/run47783828060.json" in prova["comando"]
        and "47783828060" in prova["comando"]
    )
    feito = subprocess.run(
        ["bash", "-c", comando],
        cwd=RAIZ,
        env={**os.environ, "SHOPMAN_PROVA_OFFLINE": "1"},
        capture_output=True,
        text=True,
    )
    assert feito.returncode == 0, feito.stdout + feito.stderr


def test_o_local_ci_confere_a_arvore_da_evidencia_local():
    codigo = _texto(LOCAL_CI)
    assert 'evidence.get("tree") == tree' in codigo
    testes = _texto(TESTE_LOCAL_CI)
    assert "def test_evidencia_local_de_outra_arvore_nao_promove" in testes
    assert "def test_evidencia_da_nuvem_recusa_arvore_diferente_ou_sem_run" in testes


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert {ACEITE, "scripts/tests/test_local_ci.py",
            FICHA.relative_to(RAIZ).as_posix(),
            LEDGER.relative_to(RAIZ).as_posix()} <= set(tarefa["pode_tocar"])

    ledger = _json(LEDGER)
    assert ledger["id"] == "DEV-2026-1100"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"
