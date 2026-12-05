"""Aceite da DEV-2026-185, tarefa 3 (`check_commitments.py`, `local_ci.py`, `runtime-gate.yml`): escopo, ledger e CI.

Cada item do `## Contrato` da tarefa 3 tem um caso que passa e um que reprova. Afirma só o código de saída, o campo
`errors` do `--format json` (prefixo `T3:`) e os passos do plano. O `git` é de verdade, num repositório de teste; o
`gh` e as conferências do `make ready` entram por dublê. Sem Django: roda com ``-p no:django``.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import check_commitments as guard

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

import local_ci  # noqa: E402

ID = "DEV-2026-170"
UNITS = "docs/architecture/orchestrator-units.json"
ORQUESTRADOR = (UNITS, "docs/architecture/orchestrator-inventory.json", "docs/architecture/orchestrator-unit.schema.json",
                "docs/architecture/orchestrator-instance-debt.json")
CUSTO = ("scripts/test-shard-weights.json", "scripts/test-cost-baseline.json")
CITADO, SERVICO = "shopman/shop/tests/test_citado.py", "shopman/shop/services/cupom.py"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def _repo(root: Path) -> Path:
    root.mkdir(parents=True)
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@t"), ("config", "user.name", "t")):
        _git(root, *args)
    return root


def _linhas(n: int, marca: str = "l") -> str:
    return "".join(f"{marca}{i}\n" for i in range(n))


def _entrada(ident: str) -> str:
    cells = [ident, "compromisso", "#1", "corrigir o fluxo de encomenda", "Engenharia", "2026-11-01", "2026-12-30", "-", "ABERTO", "-"]
    return guard.entry_json(guard.Entry(**dict(zip(guard.COLUMNS, cells, strict=True))))


def _units(*testes: str) -> str:
    return json.dumps({"schema_version": 1, "units": [{"id": "u", "tests": [f"{t}::T::test_x" for t in testes]}]}, indent=1) + "\n"


def _commit(root: Path, arquivos: dict[str, str | None], msg: str) -> str:
    for caminho, conteudo in arquivos.items():
        if conteudo is None:
            _git(root, "rm", "-q", caminho)
            continue
        (root / caminho).parent.mkdir(parents=True, exist_ok=True)
        (root / caminho).write_text(conteudo, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", msg)
    return _git(root, "rev-parse", "HEAD")


def escopo(tmp_path: Path, monkeypatch, capsys, base: dict[str, str], pr: dict[str, str | None],
           pode: list[str], teto: int = 600) -> list[str]:
    """Os erros `T3:` do gate de corpo (`main --format json`) num PR de código que muda `pr` sobre `base`."""
    monkeypatch.delenv("GITHUB_REF", raising=False)
    root = _repo(tmp_path / "repo")
    ficha = {"id": ID, "tipo": "frente", "estado": "ABERTA", "constituicao": {"nenhuma": "fixture"},
             "tarefas": [{"n": 2, "papel": "execucao", "modelo": "sonnet", "teto_linhas": teto, "pode_tocar": pode}]}
    inicio = _commit(root, {f"docs/frentes/{ID}.md": f"---\n{json.dumps(ficha)}\n---\n## Contrato\nx\n",
                            f"{guard.LEDGER_DIR}/{ID}.json": _entrada(ID), "x.txt": "x\n", **base}, "base")
    _commit(root, pr, "pr")
    corpo = tmp_path / "corpo.md"
    corpo.write_text(f"Compromisso: {ID}\nTarefa: 2\n", encoding="utf-8")
    guard.main(["--root", str(root), "--pr-body", str(corpo), "--pr-base", inicio, "--pr-created", "2026-12-05",
                "--today", "2026-12-05", "--no-fail-overdue", "--format", "json"])
    return [e for e in json.loads(capsys.readouterr().out)["errors"] if e.startswith("T3:")]


def test_fonte_de_producao_do_orquestrador_no_diff_e_no_pode_tocar_puxa_os_quatro_registros(tmp_path, monkeypatch, capsys):
    base = {SERVICO: _linhas(3), **dict.fromkeys(ORQUESTRADOR, "{}\n")}
    pr = {SERVICO: _linhas(5), **dict.fromkeys(ORQUESTRADOR, '{"a": 1}\n')}
    assert escopo(tmp_path, monkeypatch, capsys, base, pr, ["shopman/shop/services/*.py"]) == []


@pytest.mark.parametrize("fonte", ["shopman/shop/tests/test_a.py", "shopman/shop/migrations/0002_x.py",
                                   "shopman/storefront/views.py"])
def test_registro_do_orquestrador_sem_fonte_de_producao_no_diff_fica_fora(tmp_path, monkeypatch, capsys, fonte):
    base = {fonte: _linhas(3), UNITS: _units(CITADO)}
    pr = {fonte: _linhas(5), UNITS: _units(CITADO).replace("test_x", "test_y")}
    assert escopo(tmp_path, monkeypatch, capsys, base, pr, [fonte])


def test_renomear_teste_citado_no_manifesto_puxa_o_registro(tmp_path, monkeypatch, capsys):
    novo = "shopman/shop/tests/test_renomeado.py"
    base = {CITADO: _linhas(3), **dict.fromkeys(ORQUESTRADOR, "{}\n"), UNITS: _units(CITADO)}
    pr = {CITADO: None, novo: _linhas(3), **dict.fromkeys(ORQUESTRADOR, '{"a": 1}\n'), UNITS: _units(novo)}
    assert escopo(tmp_path, monkeypatch, capsys, base, pr, ["shopman/shop/tests/*.py"]) == []  # os quatro registros


def test_apagar_teste_citado_puxa_e_teste_nao_citado_nao_puxa(tmp_path, monkeypatch, capsys):
    outro = "shopman/shop/tests/test_outro.py"
    base = {CITADO: _linhas(3), outro: _linhas(3), **dict.fromkeys(ORQUESTRADOR, "{}\n"), UNITS: _units(CITADO)}
    apaga = {CITADO: None, **dict.fromkeys(ORQUESTRADOR, '{"a": 1}\n'), UNITS: _units()}
    assert escopo(tmp_path / "a", monkeypatch, capsys, base, apaga, ["shopman/shop/tests/*.py"]) == []
    pr = {outro: None, UNITS: _units(CITADO).replace("test_x", "test_y")}
    assert escopo(tmp_path / "b", monkeypatch, capsys, base, pr, ["shopman/shop/tests/*.py"])


@pytest.mark.parametrize("gesto", ["adiciona", "apaga", "renomeia"])
@pytest.mark.parametrize("pasta", ["shopman/backstage/tests", "packages/stockman/stockman/tests"])
def test_adicionar_renomear_ou_apagar_test_py_puxa_os_pesos_e_o_custo(tmp_path, monkeypatch, capsys, gesto, pasta):
    velho, novo = f"{pasta}/test_velho.py", f"{pasta}/test_novo.py"
    base = {velho: _linhas(3), **dict.fromkeys(CUSTO, "{}\n")}
    pr = {**dict.fromkeys(CUSTO, '{"a": 1}\n'),
          **{"adiciona": {novo: _linhas(3)}, "apaga": {velho: None}, "renomeia": {velho: None, novo: _linhas(3)}}[gesto]}
    assert escopo(tmp_path, monkeypatch, capsys, base, pr, [f"{pasta}/*.py"]) == []


@pytest.mark.parametrize("fonte", ["packages/stockman/stockman/tests/test_velho.py", "shopman/shop/services/cupom.py",
                                   "scripts/tests/test_novo.py"])
def test_editar_test_py_ou_tocar_outro_codigo_nao_puxa_os_pesos(tmp_path, monkeypatch, capsys, fonte):
    base = {fonte: _linhas(3), **dict.fromkeys(CUSTO, "{}\n")}
    pr = {fonte: _linhas(5), **dict.fromkeys(CUSTO, '{"a": 1}\n')}
    assert escopo(tmp_path, monkeypatch, capsys, base, pr, [fonte])


def test_fonte_no_diff_mas_fora_do_pode_tocar_nao_puxa_o_registro(tmp_path, monkeypatch, capsys):
    base = {SERVICO: _linhas(3), "shopman/shop/services/outro.py": _linhas(3), UNITS: "{}\n"}
    pr = {SERVICO: _linhas(5), "shopman/shop/services/outro.py": _linhas(5), UNITS: '{"a": 1}\n'}
    erros = escopo(tmp_path, monkeypatch, capsys, base, pr, ["shopman/shop/services/outro.py"])
    assert any(UNITS in e for e in erros)  # o caminho do registro é dado, não redação


def test_as_linhas_do_registro_derivado_contam_no_teto(tmp_path, monkeypatch, capsys):
    base = {SERVICO: _linhas(3), UNITS: "{}\n"}
    pr = {SERVICO: _linhas(13), UNITS: _linhas(60, "r")}
    assert escopo(tmp_path / "a", monkeypatch, capsys, base, pr, ["shopman/shop/services/*.py"], teto=100) == []
    assert escopo(tmp_path / "b", monkeypatch, capsys, base, pr, ["shopman/shop/services/*.py"], teto=50)


# ── make check-fast: o script do portão roda quando o diff toca a fonte ou o registro ──

PORTOES = {"orquestrador": r"(?<!test_)check_orchestrator_units\.py", "custo": r"(?<!test_)check_test_cost\.py"}


def portoes_no_fast(files: list[str], deleted: list[str] = ()) -> set[str]:
    diff = local_ci.Diff("origin/main", "0" * 40, list(files), list(deleted), "t" * 40)
    plano = local_ci.build_plan(REPO, Path("/v/bin/python"), "fast", diff, 4)
    return {nome for nome, padrao in PORTOES.items()
            for passo in plano.steps if re.search(padrao, passo.cmd) and "pytest" not in passo.cmd}


@pytest.mark.parametrize("files,deleted,esperado", [
    (["shopman/shop/adapters/_payment_link.py"], [], {"orquestrador"}),
    ([UNITS], [], {"orquestrador"}),
    (["docs/architecture/orchestrator-instance-debt.json"], [], {"orquestrador"}),
    (["scripts/test-shard-weights.json"], [], {"custo"}),
    (["scripts/test-cost-baseline.json"], [], {"custo"}),
    (["shopman/backstage/tests/test_some_que_sumiu.py"], ["shopman/backstage/tests/test_some_que_sumiu.py"], {"custo"}),
])
def test_check_fast_roda_o_script_do_portao_sem_a_suite_dele(files, deleted, esperado):
    assert portoes_no_fast(files, deleted) >= esperado


@pytest.mark.parametrize("files", [["docs/x.md"], ["shopman/shop/migrations/0001_initial.py"], ["surfaces/x/a.ts"]])
def test_check_fast_nao_roda_portao_que_o_diff_nao_toca(files):
    assert portoes_no_fast(files) == set()


# ── make ready: busca o main antes de conferir; o ledger vale no checkout ou no origin/main ──


def test_ready_busca_o_main_antes_de_qualquer_conferencia(tmp_path, monkeypatch):
    eventos: list[str] = []
    info = {"headRefOid": "h" * 40, "headRefName": "b", "isDraft": False, "state": "OPEN", "baseRefName": "main",
            "body": f"Compromisso: {ID}\n", "mergeable": "MERGEABLE", "author": {"login": "x"}, "createdAt": "2026-12-05"}
    respostas = {"rev-parse": "h" * 40, "status": "", "rev-list": "0", "merge-base": "h" * 40, "diff": ""}
    monkeypatch.setattr(local_ci, "gh", lambda *a: json.dumps(info))
    monkeypatch.setattr(local_ci, "git", lambda *a, **k: respostas.get(a[0], ""))
    monkeypatch.setattr(local_ci, "fetch_main", lambda root: eventos.append("fetch_main"))
    monkeypatch.setattr(local_ci, "find_evidence", lambda tree: {"status": "pass", "level": "preflight", "seconds": 1,
                                                                  "started_at": "x", "tree": tree})
    monkeypatch.setattr(local_ci, "veredito_problem", lambda pr: eventos.append("conferencia: veredito"))

    def run(cmd, *a, **k):
        texto = " ".join(map(str, cmd))
        if "scripts/check_" in texto:
            eventos.append(f"conferencia: {texto}")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    assert local_ci.cmd_ready(tmp_path, Path("/v/bin/python"), 7, None, True) == 0
    conferencias = [i for i, e in enumerate(eventos) if e.startswith("conferencia")]
    assert "fetch_main" in eventos and conferencias and eventos.index("fetch_main") < min(conferencias), eventos


@pytest.fixture
def checkout_velho(tmp_path: Path) -> Path:
    """O checkout parou antes do main: DEV-2026-171 existe só no origin/main."""
    root = _repo(tmp_path / "repo")
    velho = _commit(root, {f"{guard.LEDGER_DIR}/{ID}.json": _entrada(ID)}, "velho")
    novo = _commit(root, {f"{guard.LEDGER_DIR}/DEV-2026-171.json": _entrada("DEV-2026-171")}, "o main andou")
    _git(root, "update-ref", "refs/remotes/origin/main", novo)
    _git(root, "reset", "-q", "--hard", velho)
    return root


@pytest.mark.parametrize("citado,codigo", [(ID, 0), ("DEV-2026-171", 0), ("DEV-2026-172", 1)])
def test_id_citado_existe_no_checkout_ou_no_origin_main(checkout_velho: Path, tmp_path, capsys, citado, codigo):
    corpo = tmp_path / "corpo.md"
    corpo.write_text(f"Compromisso: {citado}\n", encoding="utf-8")
    assert guard.main(["--root", str(checkout_velho), "--pr-body", str(corpo), "--today", "2026-12-05",
                       "--no-fail-overdue"]) == codigo
    capsys.readouterr()


# ── runtime-gate.yml: os testes do esquema por curinga ──


@pytest.mark.parametrize("nome", ["test_check_frentes", "test_check_commitments", "test_brief", "test_revisor"])
def test_runtime_gate_roda_os_testes_do_esquema_por_curinga(nome):
    workflow = (REPO / ".github/workflows/runtime-gate.yml").read_text(encoding="utf-8")
    assert f"scripts/tests/{nome}*.py" in workflow
    assert not re.search(rf"scripts/tests/{nome}\.py\b", workflow)  # no lugar do nome exato
