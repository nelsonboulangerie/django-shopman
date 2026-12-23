"""Aceite do trilho rápido DEV-2026-1578 (#5120, causa 3): teste de relógio quebra de madrugada no main, não na fila.

Caixa-preta, pelo que o Actions executa: o workflow agendado, o plano que o script imprime e o passo do aviso rodado
no bash com um `gh` falso no PATH (o mesmo molde de `test_watchman_infrastructure_issue.py`). No main de antes não há
workflow nem script: cada teste reprova por assertion. Sem Django: roda com ``-p no:django``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".github/workflows/clock-shift-nightly.yml", ".github/workflows/runtime-gate.yml",
             "scripts/relogio_deslocado.py", "scripts/issue_aberta.py")

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows" / "clock-shift-nightly.yml"
TITLE = "Teste de relógio reprovou com a hora deslocada no main"
FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if args[:2] == ["issue", "list"]:
    print(os.environ.get("FAKE_GH_ISSUES", "[]"))
"""
JUNIT = ('<?xml version="1.0"?><testsuites><testsuite name="pytest"><testcase classname="shopman.shop.tests.test_lote" '
         'name="test_vira_o_dia"><failure message="AssertionError: assert 24 == 23">tb</failure></testcase>'
         '</testsuite></testsuites>')


def _workflow() -> dict:
    assert WF.is_file(), "nenhum workflow roda a suíte da fila de madrugada com o relógio deslocado"
    return yaml.safe_load(WF.read_text(encoding="utf-8"))


def _plano() -> dict:
    proc = subprocess.run([sys.executable, "scripts/relogio_deslocado.py", "plano"], cwd=ROOT, capture_output=True, text=True)
    assert proc.returncode == 0, f"o plano da madrugada não sai: {proc.stderr.strip()}"
    return json.loads(proc.stdout)


def test_a_madrugada_roda_cada_shard_da_fila_nas_tres_horas_com_o_relogio_deslocado():
    wf = _workflow()
    assert wf["on"].get("schedule"), "o workflow não é agendado"
    gate = yaml.safe_load((ROOT / ".github/workflows/runtime-gate.yml").read_text(encoding="utf-8"))["jobs"]
    shards = {f"shop-{s}" for s in gate["tests-shop-shards"]["strategy"]["matrix"]["shard"]}
    shards |= {f"backstage-{s}" for s in gate["tests-backstage-shards"]["strategy"]["matrix"]["shard"]} | {"storefront"}
    plano = _plano()
    assert sorted(plano["alvo"]) == sorted(shards) and plano["hora"] == ["10h00", "23h55", "00h05"]
    testes = next(p for p in wf["jobs"]["relogio"]["steps"] if p.get("id") == "testes")
    assert testes["run"] == "make test-${{ matrix.alvo }}" and "libfaketime" in testes["env"]["LD_PRELOAD"]


def _aviso(tmp_path: Path, plano: str, matriz: str, artefatos: dict[str, tuple[str, str]], issues=()) -> list[list[str]]:
    """Roda o passo do aviso como o Actions rodaria, no main, e devolve as chamadas ao `gh`."""
    job = _workflow()["jobs"]["aviso"]
    assert job["if"] == "${{ always() }}", "o aviso tem de rodar também no run cortado"
    work, temp, bin_dir = tmp_path / "work", tmp_path / "temp", tmp_path / "bin"
    for pasta in (work, temp, bin_dir):
        pasta.mkdir()
    checkout = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout"))
    for rel in checkout["with"]["sparse-checkout"].split():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, work / rel)
    for nome, (conclusao, junit) in artefatos.items():  # `relogio-<hora>-<alvo>`, como o download-artifact deixa
        hora, alvo = nome.split("-", 1)
        pasta = temp / "relogio" / f"relogio-{nome}"
        pasta.mkdir(parents=True)
        (pasta / "resultado.json").write_text(json.dumps({"hora": hora, "alvo": alvo, "alvo_iso": "2026-12-24T23:55:00-03:00",
                                                           "job": "success", "conferido": "success", "conclusao": conclusao}))
        if junit:
            (pasta / "junit.xml").write_text(junit)
    contextos = {"github.token": "x", "github.repository": "dono/loja", "github.server_url": "https://github.com",
                 "github.run_id": "4242", "vars.CI_ALERT_ASSIGNEE": "", "needs.plano.result": plano,
                 "needs.relogio.result": matriz, "github.ref == 'refs/heads/main'": "true"}
    passo = job["steps"][-1]
    env = {k: re.sub(r"\$\{\{\s*(.*?)\s*\}\}", lambda m: contextos[m.group(1)], str(v)) for k, v in passo["env"].items()}
    (bin_dir / "gh").write_text(FAKE_GH, encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    log = tmp_path / "gh.log"
    env |= {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "FAKE_GH_LOG": str(log),
            "FAKE_GH_ISSUES": json.dumps(list(issues)), "RUNNER_TEMP": str(temp)}
    proc = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", passo["run"]],
                          cwd=work, env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return [json.loads(linha) for linha in log.read_text().splitlines() if json.loads(linha)[:2] != ["issue", "list"]]


def _todos(**trocas: tuple[str, str]) -> dict[str, tuple[str, str]]:
    plano = _plano()
    return {f"{h}-{a}": trocas.get(f"{h}-{a}", ("success", "")) for h in plano["hora"] for a in plano["alvo"]}


def test_o_vermelho_abre_uma_issue_com_teste_hora_e_link(tmp_path):
    chamadas = _aviso(tmp_path, "success", "failure", _todos(**{"23h55-shop-rest-1": ("failure", JUNIT)}))
    assert [c[:2] for c in chamadas] == [["issue", "create"]]
    corpo = chamadas[0][chamadas[0].index("--body") + 1]
    assert chamadas[0][chamadas[0].index("--title") + 1] == TITLE
    assert "23h55" in corpo and "test_vira_o_dia" in corpo and "https://github.com/dono/loja/actions/runs/4242" in corpo


def test_o_run_cortado_comenta_dizendo_cortado_e_nao_fecha(tmp_path):
    artefatos = _todos()
    artefatos.pop("00h05-storefront")  # o job cortado não deixa resultado
    chamadas = _aviso(tmp_path, "success", "cancelled", artefatos, issues=[{"number": 7, "title": TITLE}])
    assert [c[:2] for c in chamadas] == [["issue", "comment"]]
    assert "cortado" in chamadas[0][chamadas[0].index("--body") + 1]


def test_so_a_rodada_inteira_verde_fecha_a_issue(tmp_path):
    chamadas = _aviso(tmp_path, "success", "success", _todos(), issues=[{"number": 7, "title": TITLE}])
    assert [c[:2] for c in chamadas] == [["issue", "comment"], ["issue", "close"]]
