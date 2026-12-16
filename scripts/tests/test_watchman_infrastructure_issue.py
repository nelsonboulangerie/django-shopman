"""#5371 (DEV-2026-1339): o run agendado vermelho do Watchman Infrastructure abre ou comenta a issue; o verde fecha.

O teste executa o passo do próprio workflow: lê o job do aviso no YAML, monta a pasta só com o `sparse-checkout`
dele, resolve o `env` com os contextos do GitHub e roda o `run` no bash, com um `gh` falso no PATH que grava cada
chamada. Assim prova o caminho inteiro (job, permissão, artefato, script) e não só a função.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (
    ".github/workflows/watchman-infrastructure.yml",
    "scripts/issue_aberta.py",
    "scripts/run_watchman_infrastructure_ci.py",
    "scripts/watchman_infrastructure_issue.py",
)

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "watchman-infrastructure.yml"
CONTRACT_JOB = "read-only-contract"
TITLE = "Watchman Infrastructure vermelho no main"
RUN_URL = "https://github.com/dono/loja/actions/runs/4242"
FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if args[:2] == ["issue", "list"]:
    print(os.environ.get("FAKE_GH_ISSUES", "[]"))
if "--assignee" in args and os.environ.get("FAKE_GH_ASSIGNEE_FAILS"):
    sys.exit(1)
"""


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _report_job() -> tuple[str, dict]:
    """O job do aviso: o que tem `issues: write`. Tem de existir, e ser o único com essa permissão."""
    wf = _workflow()
    writers = [(name, job) for name, job in wf["jobs"].items()
               if (job.get("permissions") or {}).get("issues") == "write"]
    assert len(writers) == 1, f"esperado um job com issues: write, achados {[n for n, _ in writers]}"
    assert (wf.get("permissions") or {}).get("issues") is None, "issues: write não pode valer para o workflow todo"
    return writers[0]


def _resolve(value: str, contexts: dict[str, str]) -> str:
    def troca(m: re.Match) -> str:
        expr = m.group(1).strip()
        assert expr in contexts, f"expressão sem contexto no teste: {expr}"
        return contexts[expr]
    return re.sub(r"\$\{\{(.*?)\}\}", troca, str(value))


def _check(check_id: str, status: str, summary: str) -> dict:
    return {"id": check_id, "status": status, "summary": summary, "evidence": {},
            "observed_at": "2026-12-16T09:23:00+00:00", "duration_ms": 1, "remediation": None}


def _report(**statuses: str) -> dict:
    checks = [_check(i, statuses.get(i, "pass"), f"resumo de {i}") for i in
              ("production_contract", "deployment_drift", "external_monitoring", "expiry_lifecycle")]
    order = ("fail", "unknown", "warn", "pass")
    status = next((s for s in order if s in {c["status"] for c in checks}), "skipped")
    return {"schema_version": 1, "profile": "infrastructure", "status": status,
            "started_at": "2026-12-16T09:23:00+00:00", "duration_ms": 10, "checks": checks}


def _run(tmp_path: Path, result: str, *, issues=(), report: dict | None = None, assignee: str = "",
         assignee_fails: bool = False) -> list[list[str]]:
    """Roda o job do aviso como o Actions rodaria e devolve as chamadas ao `gh`."""
    _name, job = _report_job()
    assert job.get("needs") == CONTRACT_JOB
    work = tmp_path / "work"
    work.mkdir()
    checkout = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout"))
    for rel in checkout["with"]["sparse-checkout"].split():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, work / rel)

    contract = _workflow()["jobs"][CONTRACT_JOB]
    upload = next(s for s in contract["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact"))
    download = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/download-artifact"))
    assert download["with"]["name"] == upload["with"]["name"], "o aviso baixa o artefato que o contrato sobe"
    assert result == "failure" or "failure" in download.get("if", ""), "o relatório só se baixa no vermelho"
    if report is not None and result == "failure":
        (work / upload["with"]["path"]).write_text(json.dumps(report), encoding="utf-8")

    contexts = {
        "github.token": "token-falso", "github.repository": "dono/loja", "github.server_url": "https://github.com",
        "github.run_id": "4242", f"needs.{CONTRACT_JOB}.result": result, "vars.CI_ALERT_ASSIGNEE": assignee,
    }
    step = next(s for s in job["steps"] if "run" in s)
    assert "${{" not in step["run"], "expressão do GitHub entra por env, nunca colada no run"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH, encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    log = tmp_path / "gh.log"
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "FAKE_GH_LOG": str(log),
           "FAKE_GH_ISSUES": json.dumps(list(issues)), "FAKE_GH_ASSIGNEE_FAILS": "1" if assignee_fails else "",
           **{k: _resolve(v, contexts) for k, v in (step.get("env") or {}).items()}}
    proc = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
                          cwd=work, env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def _writes(calls: list[list[str]]) -> list[list[str]]:
    return [c for c in calls if c[:2] != ["issue", "list"]]


def _arg(call: list[str], flag: str) -> str:
    return call[call.index(flag) + 1]


def test_o_job_do_aviso_so_roda_no_agendado_e_mesmo_com_o_contrato_vermelho():
    _name, job = _report_job()
    condicao = job["if"].replace(" ", "")
    assert "always()" in condicao and "github.event_name=='schedule'" in condicao


def test_vermelho_sem_issue_abre_com_blocking_link_e_data(tmp_path):
    calls = _run(tmp_path, "failure", report=_report(deployment_drift="fail", expiry_lifecycle="unknown"))
    [create] = _writes(calls)
    assert create[:2] == ["issue", "create"]
    assert _arg(create, "--title") == TITLE and _arg(create, "--label") == "alerta"
    body = _arg(create, "--body")
    assert "`deployment_drift`: resumo de deployment_drift" in body
    assert "`expiry_lifecycle`: resumo de expiry_lifecycle" in body
    assert "production_contract" not in body and RUN_URL in body
    assert f"vermelho em {datetime.now(timezone(timedelta(hours=-3))):%d/%m/%Y}" in body


def test_vermelho_com_issue_aberta_comenta_nela_e_nao_abre_outra(tmp_path):
    issues = [{"number": 77, "title": TITLE}]
    calls = _run(tmp_path, "failure", issues=issues, report=_report(production_contract="fail"))
    [comment] = _writes(calls)
    assert comment[:3] == ["issue", "comment", "77"]
    assert "`production_contract`" in _arg(comment, "--body") and RUN_URL in _arg(comment, "--body")


def test_issue_de_titulo_parecido_nao_e_a_do_aviso(tmp_path):
    parecida = [{"number": 5371, "title": "Watchman Infrastructure vermelho no main não avisa ninguém"}]
    calls = _run(tmp_path, "failure", issues=parecida, report=_report(deployment_drift="fail"))
    [create] = _writes(calls)
    assert create[:2] == ["issue", "create"] and "5371" not in create


def test_vermelho_sem_relatorio_ainda_abre_e_diz_onde_olhar(tmp_path):
    [create] = _writes(_run(tmp_path, "failure", report=None))
    assert "o relatório do Watchman não saiu" in _arg(create, "--body") and RUN_URL in _arg(create, "--body")


def test_dono_das_vigias_e_atribuido_e_atribuicao_que_falha_nao_cala_o_aviso(tmp_path):
    for sub in ("a", "b"):
        (tmp_path / sub).mkdir()
    [create] = _writes(_run(tmp_path / "a", "failure", report=_report(deployment_drift="fail"), assignee="dono"))
    assert _arg(create, "--assignee") == "dono"
    first, second = _writes(_run(tmp_path / "b", "failure", report=_report(deployment_drift="fail"),
                                 assignee="dono", assignee_fails=True))
    assert "--assignee" in first and "--assignee" not in second and second[:2] == ["issue", "create"]


def test_verde_com_issue_aberta_comenta_e_fecha(tmp_path):
    calls = _run(tmp_path, "success", issues=[{"number": 77, "title": TITLE}])
    comment, close = _writes(calls)
    assert comment[:3] == ["issue", "comment", "77"] and RUN_URL in _arg(comment, "--body")
    assert close == ["issue", "close", "77"]


def test_verde_sem_issue_nao_escreve_nada(tmp_path):
    assert _writes(_run(tmp_path, "success")) == []


@pytest.mark.parametrize("result", ["cancelled", "skipped"])
def test_run_cancelado_nao_abre_nem_fecha(tmp_path, result):
    assert _run(tmp_path, result, issues=[{"number": 77, "title": TITLE}]) == []
