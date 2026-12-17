"""#5386 (DEV-2026-1347): a vigia diária confere que o mirror.gcr.io ainda serve cada base fixada do deploy.

O espelho é cache e pode descartar um digest; o teste dos Dockerfiles (`test_base_image_digests.py`) só lê texto.
Aqui o script roda contra respostas falsas do registro e um `gh` falso, sem rede.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest
import yaml

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".github/workflows/ci-image-mirror.yml", "Dockerfile", "surfaces/Dockerfile.surface",
             "surfaces/Dockerfile.operator-group", "scripts/issue_aberta.py", "scripts/deploy_base_mirror_watch.py")

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "deploy_base_mirror_watch.py"
WORKFLOW = ROOT / ".github" / "workflows" / "ci-image-mirror.yml"
RUN_URL = "https://github.com/dono/loja/actions/runs/4242"


def _load(monkeypatch):  # dentro do teste: no main o script não existe e o teste falha por assertion
    assert SCRIPT.exists(), "falta a vigia do espelho das bases do deploy"
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("deploy_base_mirror_watch", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Registro:  # registro falso: índice com linux/amd64 → manifesto → config; `faltando` responde 404
    def __init__(self, faltando=()):
        self.faltando = set(faltando)
        self.urls: list[str] = []

    def __call__(self, url: str) -> tuple[int, bytes]:
        self.urls.append(url)
        if any(parte in url for parte in self.faltando):
            return 404, b""
        if "/blobs/" in url:
            return 200, b"{}"
        if "/manifests/sha256:amd64" in url:
            return 200, json.dumps({"config": {"digest": "sha256:config"}, "layers": []}).encode()
        return 200, json.dumps({"manifests": [
            {"digest": "sha256:arm64", "platform": {"os": "linux", "architecture": "arm64"}},
            {"digest": "sha256:amd64", "platform": {"os": "linux", "architecture": "amd64"}},
        ]}).encode()


class Gh:  # `gh` falso: devolve as issues abertas e grava as escritas
    def __init__(self, issues=(), falha_assignee=False):
        self.issues, self.falha_assignee, self.calls = list(issues), falha_assignee, []

    def __call__(self, *args: str) -> str:
        self.calls.append(args)
        if "--assignee" in args and self.falha_assignee:
            raise subprocess.CalledProcessError(1, ["gh", *args])
        return json.dumps(self.issues) if args[:2] == ("issue", "list") else ""

    @property
    def writes(self):
        return [c for c in self.calls if c[:2] != ("issue", "list")]


def test_espelho_servindo_as_tres_bases_confere_indice_amd64_e_config(monkeypatch):
    watch = _load(monkeypatch)
    assert {r.split("@sha256:")[0] for r in watch.pinned_refs(ROOT)} == {
        "mirror.gcr.io/library/python:3.12-slim", "mirror.gcr.io/library/node:22-alpine",
        "mirror.gcr.io/docker/dockerfile:1"}
    registro = Registro()
    assert watch.check(ROOT, registro) == []
    python = [u.rsplit("/", 2)[-2:] for u in registro.urls if "/library/python/" in u]
    assert python[1:] == [["manifests", "sha256:amd64"], ["blobs", "sha256:config"]]


@pytest.mark.parametrize("faltando", ["/manifests/sha256:b18b", "/manifests/sha256:amd64", "/blobs/sha256:config"])
def test_digest_que_o_espelho_nao_serve_vira_problema(monkeypatch, faltando):
    watch = _load(monkeypatch)
    problemas = watch.check(ROOT, Registro(faltando=[faltando]))
    assert problemas and all("404" in p for p in problemas)
    if faltando.startswith("/manifests/sha256:b18b"):
        assert len(problemas) == 1 and "python:3.12-slim" in problemas[0]


def test_from_direto_e_conferido_e_comentario_nao(monkeypatch, tmp_path):
    watch = _load(monkeypatch)
    (tmp_path / "surfaces").mkdir()
    for name in watch.DOCKERFILES:
        (tmp_path / name).write_text("FROM scratch\n")
    (tmp_path / "Dockerfile").write_text(" # SYNTAX = mirror.gcr.io/docker/dockerfile:1@sha256:def\n"
                                         "# era mirror.gcr.io/library/redis:6@sha256:old\nFROM mirror.gcr.io/library/redis:7@sha256:abc\n")
    assert [r[-3:] for r in watch.pinned_refs(tmp_path)] == ["def", "abc"]
    assert watch.check(tmp_path, Registro(faltando=["sha256:abc", "sha256:old"])) == [
        "- `mirror.gcr.io/library/redis:7@sha256:abc`: índice respondeu 404"]


def test_main_sai_vermelho_e_grava_o_relatorio(tmp_path, monkeypatch):
    watch = _load(monkeypatch)
    monkeypatch.setattr(watch, "fetch", Registro(faltando=["/library/node/"]))
    report = tmp_path / "r.json"
    assert watch.main(["check", "--root", str(ROOT), "--report", str(report)]) == 1
    assert any("node:22-alpine" in p for p in json.loads(report.read_text())["problems"])
    monkeypatch.setattr(watch, "fetch", Registro())
    assert watch.main(["check", "--root", str(ROOT), "--report", str(report)]) == 0


def test_vermelho_abre_a_issue_de_alerta_com_o_problema_e_o_run(monkeypatch, tmp_path):
    watch = _load(monkeypatch)
    report = tmp_path / "r.json"
    report.write_text(json.dumps({"problems": ["- `mirror.gcr.io/library/node@x`: índice respondeu 404"]}))
    gh = Gh(issues=[{"number": 9, "title": watch.TITLE + " (outra causa)"}])
    watch.reconcile("failure", report, gh, RUN_URL)
    [create] = gh.writes
    assert create[:2] == ("issue", "create") and create[create.index("--label") + 1] == "alerta"
    assert create[create.index("--title") + 1] == watch.TITLE
    assert "node@x" in create[-1] and RUN_URL in create[-1]


def test_vermelho_atribui_ao_dono_das_vigias_e_atribuicao_que_falha_nao_cala_o_aviso(monkeypatch, tmp_path):
    watch = _load(monkeypatch)
    monkeypatch.setenv("RUN_URL", RUN_URL)
    monkeypatch.setenv("ASSIGNEE", "dono")  # o que o job passa de `vars.CI_ALERT_ASSIGNEE`
    gh, falha = Gh(), Gh(falha_assignee=True)
    for fake in (gh, falha):
        monkeypatch.setattr(watch, "gh_cli", fake)
        assert watch.main(["report", "--result", "failure", "--report", str(tmp_path / "r.json")]) == 0
    [create] = gh.writes
    assert "--assignee" in create and create[create.index("--assignee") + 1] == "dono", "a issue nasceu sem dono"
    first, second = falha.writes
    assert "--assignee" in first and "--assignee" not in second and second[:2] == ("issue", "create")


def test_vermelho_com_issue_aberta_comenta_e_sem_relatorio_diz_onde_olhar(monkeypatch, tmp_path):
    watch = _load(monkeypatch)
    gh = Gh(issues=[{"number": 77, "title": watch.TITLE}])
    watch.reconcile("failure", tmp_path / "nao-existe.json", gh, RUN_URL)
    [comment] = gh.writes
    assert comment[:3] == ("issue", "comment", "77") and "log do run" in comment[-1]


def test_verde_fecha_a_issue_aberta_e_cancelado_nao_mexe(monkeypatch, tmp_path):
    watch = _load(monkeypatch)
    gh, parado = (Gh(issues=[{"number": 77, "title": watch.TITLE}]) for _ in range(2))
    watch.reconcile("success", tmp_path / "r.json", gh, RUN_URL)
    watch.reconcile("cancelled", tmp_path / "r.json", parado, RUN_URL)
    assert [c[:3] for c in gh.writes] == [("issue", "comment", "77"), ("issue", "close", "77")] and parado.calls == []


def test_workflow_roda_a_vigia_todo_dia_e_so_o_aviso_escreve_issue():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    jobs = wf["jobs"]
    escritores = [n for n, j in jobs.items() if (j.get("permissions") or {}).get("issues") == "write"]
    assert len(escritores) == 1 and (wf.get("permissions") or {}).get("issues") is None
    aviso, vigia = jobs[escritores[0]], jobs[jobs[escritores[0]]["needs"]]
    assert vigia["permissions"] == {"contents": "read"}
    assert any("deploy_base_mirror_watch.py check" in str(s.get("run", "")) for s in vigia["steps"])
    [passo] = [s for s in aviso["steps"] if "deploy_base_mirror_watch.py report" in str(s.get("run", ""))]
    assert passo["env"].get("ASSIGNEE") == "${{ vars.CI_ALERT_ASSIGNEE }}", "o alerta nasce com o dono das vigias"
    condicao = aviso["if"].replace(" ", "")
    assert "always()" in condicao and "github.event_name=='schedule'" in condicao
    assert wf.get("on", wf.get(True))["schedule"]
