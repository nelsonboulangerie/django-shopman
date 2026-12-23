"""Aceite da DEV-2026-185, tarefa 3 (`check_commitments.py`, `local_ci.py`, `runtime-gate.yml`): escopo, ledger e CI.

Afirma só o código de saída, o campo `errors` do `--format json` (prefixo `T3:`) e os passos do plano. O `git` é de
verdade, num repositório de teste; o `gh` e as conferências do `make ready` entram por dublê. Sem Django: ``-p no:django``.

Tabela de classes (item do contrato: classe → teste[caso]); ✓ passa, ✗ reprova. Prefixo dos testes: `test_`.
orquestrador, fonte de produção: `.py` de `shopman/shop/` editado, adicionado, apagado puxa os quatro ✓ → fonte_de_producao_do_orquestrador_no_diff_e_no_pode_tocar_puxa_os_quatro_registros[edita, adiciona, apaga]
orquestrador, sem fonte: cada um dos quatro registros com teste, migração, `tests/` aninhado, não `.py` em `shopman/shop/`, `.py` fora dele ✗ → registro_do_orquestrador_sem_fonte_de_producao_no_diff_fica_fora[<fonte>-<registro>]
orquestrador, teste citado: renomear puxa os quatro (e o custo) ✓ → renomear_teste_citado_no_manifesto_puxa_o_registro
orquestrador, teste citado: apagar puxa ✓ → apagar_teste_citado_puxa_e_teste_nao_citado_nao_puxa
orquestrador, teste citado: editar o citado, apagar ou renomear o não citado ✗ → editar_teste_citado_ou_mover_nao_citado_nao_puxa_o_registro[edita_citado, apaga_nao_citado, renomeia_nao_citado]
custo: adicionar, apagar, renomear `test_*.py` × `shopman/`, `packages/` ✓ → adicionar_renomear_ou_apagar_test_py_puxa_os_pesos_e_o_custo[<pasta>-<gesto>]
custo: cada um dos dois registros com `test_*.py` editado, código que não é teste, `test_*.py` adicionado fora de `shopman/` e `packages/`, não `test_*.py` adicionado em `tests/` ✗ → editar_test_py_ou_tocar_outro_codigo_nao_puxa_os_pesos[<fonte>-<gesto>-<registro>]
par fonte no diff × no `pode_tocar`: os dois ✓ (acima); no diff e fora do `pode_tocar` ✗ → fonte_no_diff_mas_fora_do_pode_tocar_nao_puxa_o_registro[orchestrator-units.json, scripts/test-shard-weights.json]
par fonte no diff × no `pode_tocar`: no `pode_tocar` e fora do diff ✗ → fonte_no_pode_tocar_mas_fora_do_diff_nao_puxa_o_registro[*]
par as duas famílias: renomear teste citado de `shopman/` puxa os seis juntos ✓ → renomear_teste_citado_no_manifesto_puxa_o_registro
teto: as linhas do registro contam; dentro ✓, estoura ✗ → as_linhas_do_registro_derivado_contam_no_teto
check-fast, orquestrador: fonte de produção, cada um dos quatro registros → check_fast_roda_o_script_do_portao_sem_a_suite_dele[files0 a files4]
check-fast, teste citado sem tocar o manifesto: apagar, renomear → orquestrador e custo → check_fast_roda_o_script_do_portao_sem_a_suite_dele[files5, files6]
check-fast, custo: adicionar teste em `packages/`, os dois registros, apagar teste → check_fast_roda_o_script_do_portao_sem_a_suite_dele[files7, files9 a files11]
check-fast, as duas famílias: fonte de produção e registro de custo juntos → check_fast_roda_o_script_do_portao_sem_a_suite_dele[files8]
check-fast, nenhum portão: docs, migração, `surfaces/`, `.py` fora de `shopman/shop/`, não `.py` em `shopman/shop/` → check_fast_nao_roda_portao_que_o_diff_nao_toca[files0 a files4]
make ready: `fetch_main` antes de toda conferência → ready_busca_o_main_antes_de_qualquer_conferencia
make ready: ID no checkout ✓, só no `origin/main` ✓, em nenhum ✗ → id_citado_existe_no_checkout_ou_no_origin_main[DEV-2026-170-0, DEV-2026-171-0, DEV-2026-172-1]
runtime-gate: os quatro curingas presentes, nenhum nome exato → runtime_gate_roda_os_testes_do_esquema_por_curinga[*]
fora do aceite (entregue à t3 pela ficha): teste citado em `orchestrator-units.json` em qualquer caminho (também `shopman/storefront/`), renomeado ou apagado, puxa os registros e agenda `check_orchestrator_units.py`
fora do aceite (entregue à t3 pela ficha): `test_*.py` só editado não agenda custo (`local_ci.Diff` com o status por arquivo, de `git diff --name-status`)
fora do aceite (entregue à t3 pela ficha): `check-fast` agenda só o portão da família tocada (igualdade, não contém)
fora do aceite (entregue à t3 pela ficha): o `runtime-gate.yml` executa os curingas num passo de `run`, não em comentário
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

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".github/workflows/runtime-gate.yml", "docs/architecture/orchestrator-units.json")

ID = "DEV-2026-170"
UNITS = "docs/architecture/orchestrator-units.json"
ORQUESTRADOR = (UNITS, "docs/architecture/orchestrator-inventory.json", "docs/architecture/orchestrator-unit.schema.json",
                "docs/architecture/orchestrator-instance-debt.json")
CUSTO = ("scripts/test-shard-weights.json", "scripts/test-cost-baseline.json")
CITADO, SERVICO = "shopman/shop/tests/test_citado.py", "shopman/shop/services/cupom.py"
# Um teste que o manifesto real cita (lido do arquivo, sem `git`): o `check-fast` planeja contra o repositório.
CITADO_REAL = next(t.split("::")[0] for u in json.loads((REPO / UNITS).read_text(encoding="utf-8"))["units"]
                   for t in u.get("tests", []) if t.startswith("shopman/"))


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


@pytest.fixture(autouse=True)
def _sem_ambiente_da_ci(monkeypatch):
    """Na CI de pull_request o ambiente traz GITHUB_REF e PR_*; o gate os lê como padrão e o teste não depende deles."""
    for nome in ("GITHUB_REF", "PR_BASE_SHA", "PR_BODY", "PR_TITLE", "PR_NUMBER"):
        monkeypatch.delenv(nome, raising=False)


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


@pytest.mark.parametrize("gesto", ["edita", "adiciona", "apaga"])
def test_fonte_de_producao_do_orquestrador_no_diff_e_no_pode_tocar_puxa_os_quatro_registros(tmp_path, monkeypatch, capsys,
                                                                                            gesto):
    base = {**({} if gesto == "adiciona" else {SERVICO: _linhas(3)}), **dict.fromkeys(ORQUESTRADOR, "{}\n")}
    pr = {SERVICO: None if gesto == "apaga" else _linhas(5), **dict.fromkeys(ORQUESTRADOR, '{"a": 1}\n')}
    assert escopo(tmp_path, monkeypatch, capsys, base, pr, ["shopman/shop/services/*.py"]) == []


@pytest.mark.parametrize("registro", ORQUESTRADOR)
@pytest.mark.parametrize("fonte", ["shopman/shop/tests/test_a.py", "shopman/shop/migrations/0002_x.py",
                                   "shopman/shop/services/tests/helpers.py", "shopman/shop/templates/x.html",
                                   "shopman/storefront/views.py"])
def test_registro_do_orquestrador_sem_fonte_de_producao_no_diff_fica_fora(tmp_path, monkeypatch, capsys, fonte, registro):
    base = {fonte: _linhas(3), registro: "{}\n"}
    pr = {fonte: _linhas(5), registro: '{"a": 1}\n'}
    assert any(registro in e for e in escopo(tmp_path, monkeypatch, capsys, base, pr, [fonte]))


def test_renomear_teste_citado_no_manifesto_puxa_o_registro(tmp_path, monkeypatch, capsys):
    novo = "shopman/shop/tests/test_renomeado.py"
    base = {CITADO: _linhas(3), **dict.fromkeys(ORQUESTRADOR + CUSTO, "{}\n"), UNITS: _units(CITADO)}
    pr = {CITADO: None, novo: _linhas(3), **dict.fromkeys(ORQUESTRADOR + CUSTO, '{"a": 1}\n'), UNITS: _units(novo)}
    assert escopo(tmp_path, monkeypatch, capsys, base, pr, ["shopman/shop/tests/*.py"]) == []  # os seis: as duas famílias


def test_apagar_teste_citado_puxa_e_teste_nao_citado_nao_puxa(tmp_path, monkeypatch, capsys):
    outro = "shopman/shop/tests/test_outro.py"
    base = {CITADO: _linhas(3), outro: _linhas(3), **dict.fromkeys(ORQUESTRADOR, "{}\n"), UNITS: _units(CITADO)}
    apaga = {CITADO: None, **dict.fromkeys(ORQUESTRADOR, '{"a": 1}\n'), UNITS: _units()}
    assert escopo(tmp_path / "a", monkeypatch, capsys, base, apaga, ["shopman/shop/tests/*.py"]) == []


@pytest.mark.parametrize("gesto", ["edita_citado", "apaga_nao_citado", "renomeia_nao_citado"])
def test_editar_teste_citado_ou_mover_nao_citado_nao_puxa_o_registro(tmp_path, monkeypatch, capsys, gesto):
    outro = "shopman/shop/tests/test_outro.py"
    base = {CITADO: _linhas(3), outro: _linhas(3), UNITS: _units(CITADO)}
    pr = {"edita_citado": {CITADO: _linhas(5)}, "apaga_nao_citado": {outro: None},
          "renomeia_nao_citado": {outro: None, "shopman/shop/tests/test_novo.py": _linhas(3)}}[gesto]
    pr[UNITS] = _units(CITADO).replace("test_x", "test_y")
    assert any(UNITS in e for e in escopo(tmp_path, monkeypatch, capsys, base, pr, ["shopman/shop/tests/*.py"]))


@pytest.mark.parametrize("gesto", ["adiciona", "apaga", "renomeia"])
@pytest.mark.parametrize("pasta", ["shopman/backstage/tests", "packages/stockman/stockman/tests"])
def test_adicionar_renomear_ou_apagar_test_py_puxa_os_pesos_e_o_custo(tmp_path, monkeypatch, capsys, gesto, pasta):
    velho, novo = f"{pasta}/test_velho.py", f"{pasta}/test_novo.py"
    base = {velho: _linhas(3), **dict.fromkeys(CUSTO, "{}\n")}
    pr = {**dict.fromkeys(CUSTO, '{"a": 1}\n'),
          **{"adiciona": {novo: _linhas(3)}, "apaga": {velho: None}, "renomeia": {velho: None, novo: _linhas(3)}}[gesto]}
    assert escopo(tmp_path, monkeypatch, capsys, base, pr, [f"{pasta}/*.py"]) == []


@pytest.mark.parametrize("registro", CUSTO)
@pytest.mark.parametrize("fonte,gesto", [
    ("packages/stockman/stockman/tests/test_velho.py", "edita"), ("shopman/shop/services/cupom.py", "edita"),
    ("scripts/tests/test_novo.py", "adiciona"),  # test_*.py fora de shopman/ e packages/
    ("shopman/backstage/tests/helpers.py", "adiciona"),  # sob shopman/, mas não test_*.py
])
def test_editar_test_py_ou_tocar_outro_codigo_nao_puxa_os_pesos(tmp_path, monkeypatch, capsys, fonte, gesto, registro):
    base = {**({fonte: _linhas(3)} if gesto == "edita" else {}), registro: "{}\n"}
    pr = {fonte: _linhas(5), registro: '{"a": 1}\n'}
    assert any(registro in e for e in escopo(tmp_path, monkeypatch, capsys, base, pr, [fonte]))


@pytest.mark.parametrize("registro", [UNITS, CUSTO[0]])
def test_fonte_no_diff_mas_fora_do_pode_tocar_nao_puxa_o_registro(tmp_path, monkeypatch, capsys, registro):
    fonte, livre = ((SERVICO, "docs/livre.md") if registro == UNITS
                    else ("shopman/backstage/tests/test_novo.py", "docs/livre.md"))
    base = {livre: "x\n", registro: "{}\n"}
    pr = {fonte: _linhas(5), livre: "y\n", registro: '{"a": 1}\n'}  # a fonte entra no diff, fora do pode_tocar
    erros = escopo(tmp_path, monkeypatch, capsys, base, pr, [livre])
    assert any(registro in e for e in erros)  # o caminho do registro é dado, não redação


@pytest.mark.parametrize("registro,pode", [(UNITS, "shopman/shop/services/*.py"), (CUSTO[0], "shopman/backstage/tests/*.py")])
def test_fonte_no_pode_tocar_mas_fora_do_diff_nao_puxa_o_registro(tmp_path, monkeypatch, capsys, registro, pode):
    base = {"scripts/x.py": "x\n", registro: "{}\n"}  # código, não PR só de docs
    pr = {"scripts/x.py": "y\n", registro: '{"a": 1}\n'}
    assert any(registro in e for e in escopo(tmp_path, monkeypatch, capsys, base, pr, [pode, "scripts/x.py"]))


def test_as_linhas_do_registro_derivado_contam_no_teto(tmp_path, monkeypatch, capsys):
    base = {SERVICO: _linhas(3), UNITS: "{}\n"}
    pr = {SERVICO: _linhas(13), UNITS: _linhas(60, "r")}
    assert escopo(tmp_path / "a", monkeypatch, capsys, base, pr, ["shopman/shop/services/*.py"], teto=100) == []
    assert escopo(tmp_path / "b", monkeypatch, capsys, base, pr, ["shopman/shop/services/*.py"], teto=50)


# ── make check-fast: o portão roda quando o diff toca a fonte ou o registro, pelo script ou pela suíte que o
# roda inteiro (#4213) ──

PORTOES = {"orquestrador": r"(?<!test_)check_orchestrator_units\.py", "custo": r"(?<!test_)check_test_cost\.py"}


def portoes_no_fast(files: list[str], deleted: list[str] = ()) -> set[str]:
    diff = local_ci.Diff("origin/main", "0" * 40, list(files), list(deleted), "t" * 40)
    plano = local_ci.build_plan(REPO, Path("/v/bin/python"), "fast", diff, 4)
    return {nome for nome, padrao in PORTOES.items()
            for passo in plano.steps if re.search(padrao, passo.cmd) and "pytest" not in passo.cmd}


def suite_do_orquestrador_no_fast(files: list[str], deleted: list[str] = ()) -> bool:
    diff = local_ci.Diff("origin/main", "0" * 40, list(files), list(deleted), "t" * 40)
    plano = local_ci.build_plan(REPO, Path("/v/bin/python"), "fast", diff, 4)
    return any("pytest" in p.cmd and "scripts/tests/test_check_orchestrator_units.py" in p.cmd for p in plano.steps)


@pytest.mark.parametrize("files,deleted,esperado", [
    (["shopman/shop/adapters/_payment_link.py"], [], {"orquestrador"}),
    *(([r], [], {"orquestrador"}) for r in ORQUESTRADOR),
    ([CITADO_REAL], [CITADO_REAL], {"orquestrador", "custo"}),  # apaga teste citado, sem tocar o manifesto
    ([CITADO_REAL, "shopman/shop/tests/test_renomeado_185.py"], [CITADO_REAL], {"orquestrador", "custo"}),  # renomeia
    (["packages/stockman/stockman/tests/test_novo_185.py"], [], {"custo"}),  # adiciona
    (["shopman/shop/adapters/_payment_link.py", "scripts/test-shard-weights.json"], [], {"orquestrador", "custo"}),
    (["scripts/test-shard-weights.json"], [], {"custo"}),
    (["scripts/test-cost-baseline.json"], [], {"custo"}),
    (["shopman/backstage/tests/test_some_que_sumiu.py"], ["shopman/backstage/tests/test_some_que_sumiu.py"], {"custo"}),
])
def test_check_fast_roda_o_portao_que_o_diff_toca(files, deleted, esperado):
    scripts, suite = portoes_no_fast(files, deleted), suite_do_orquestrador_no_fast(files, deleted)
    assert scripts | ({"orquestrador"} if suite else set()) >= esperado
    assert not ("orquestrador" in scripts and suite)


@pytest.mark.parametrize("files", [["docs/x.md"], ["shopman/shop/migrations/0001_initial.py"], ["surfaces/x/a.ts"],
                                   ["shopman/storefront/views.py"], ["shopman/shop/templates/x.html"]])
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
    monkeypatch.setattr(local_ci, "rodar_travas", lambda tree, py, steps, recriar="": eventos.append("conferencia: travas") or [])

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
