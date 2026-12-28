"""Os testes Python que leem a tela só contam como cobertos se uma suíte rodou, e a saída que os liga não some (#6114)."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import local_ci  # noqa: E402

SUITE = "Testes (test-storefront)"
WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.yml"))


@pytest.fixture
def estado(tmp_path, monkeypatch):
    monkeypatch.setenv("SHOPMAN_LOCAL_CI_HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    (repo / ".github/workflows").mkdir(parents=True)
    (repo / ".github/workflows/a.yml").write_text('node-version: "22"\n')
    (repo / "packages").mkdir()
    for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    return repo


def _situacao(repo: Path, *antes: str) -> str:
    passos = [local_ci.Step(nome, "exit 0", slot="cpu") for nome in (*antes, local_ci.SURFACE_READERS)]
    diff = local_ci.Diff("origin/main", "0" * 40, ["surfaces/x.vue"], [], local_ci.working_tree_hash(repo))
    plano = local_ci.Plan("preflight", {}, passos, [], [])
    return local_ci.run_plan(repo, Path(sys.executable), plano, diff, keep_going=True)["steps"][-1]["status"]


def test_so_tela_nenhuma_suite_rodou_entao_os_leitores_rodam(estado):
    assert _situacao(estado, "pos-nuxt › unit") == "pass"


def test_com_a_suite_inteira_rodada_eles_ja_rodaram_dentro_dela(estado):
    assert _situacao(estado, SUITE) == "covered"


@pytest.mark.parametrize("arquivo", WORKFLOWS, ids=lambda p: p.name)
def test_toda_saida_do_escopo_que_um_job_le_existe(arquivo):
    """Saída apagada vira texto vazio no GitHub: o passo que depende dela se pula calado."""
    texto = arquivo.read_text(encoding="utf-8")
    lidas = set(re.findall(r"needs\.scope\.outputs\.(\w+)", texto))
    if not lidas:
        return
    publicadas = yaml.safe_load(texto)["jobs"]["scope"]["outputs"]
    assert lidas <= set(publicadas), f"{arquivo.name}: lida e não publicada pelo job scope: {sorted(lidas - set(publicadas))}"


def test_a_saida_que_o_job_publica_sai_da_action():
    action = yaml.safe_load((ROOT / ".github/actions/ci-scope/action.yml").read_text(encoding="utf-8"))["outputs"]
    for arquivo in WORKFLOWS:
        job = (yaml.safe_load(arquivo.read_text(encoding="utf-8")).get("jobs") or {}).get("scope") or {}
        passos = {p.get("id") for p in job.get("steps", []) if "ci-scope" in str(p.get("uses"))}
        for nome, valor in (job.get("outputs") or {}).items():
            for passo, saida in re.findall(r"steps\.(\w+)\.outputs\.(\w+)", str(valor)):
                assert passo not in passos or saida in action, f"{arquivo.name}: {nome} lê {saida}, que a action não entrega"
