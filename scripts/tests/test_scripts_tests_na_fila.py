"""DEV-2026-201: todo teste de scripts/tests roda na fila, num passo cuja falha reprova.

Teste que nenhum passo da fila cita não roda antes do main: 16 viveram assim, um deles vermelho sem ninguém ver.
Sem Django: roda com ``-p no:django``, como os outros testes de ``scripts/``.
"""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path

import pytest
import yaml

from scripts import check_canonical_docs as leitor

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-225).
EXERCISES = (".github/workflows/*.y*ml", ".github/required-status-checks.json", "scripts/tests/test_*.py")

ROOT = Path(__file__).resolve().parents[2]

#: Linha que chama o Python: variáveis de ambiente na frente e um `python` ou `python3`.
LINHA_DE_PYTHON = re.compile(r"^\s*(?:[A-Za-z_]\w*=\S*\s+)*\S*python3?\s")
#: A linha do pytest que conta, fechada na forma que o Quality usa: estas opções e caminhos `.py`, nada mais. Outra
#: opção (`--co`, `-k`, `--ignore X`), comentário, variável ou redirecionamento: a linha não conta (DEV-2026-207).
OPCOES = r"-p no:django|-p xdist|-n auto|-W ignore::pytest\.PytestConfigWarning|-q"
LINHA_DE_PYTEST = re.compile(rf"\s*PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \.venv/bin/python -m pytest((?: (?:{OPCOES}|[\w./*-]+\.py))+)\s*")
#: Chave que deixa o passo não rodar (`if`, `needs`), tolera a falha ou troca o shell padrão, o `bash -e` (DEV-2026-207),
#: ou muda o diretório de onde o caminho relativo se lê (`working-directory`, DEV-2026-217).
NAO_BARRA = ("if", "needs", "continue-on-error", "shell", "defaults", "working-directory")


def _barra(no: dict) -> bool:
    """Workflow, job ou passo sem chave de `NAO_BARRA` e sem variável `PYTEST*` no `env` (que muda o que o pytest roda)."""
    return not any(k in no for k in NAO_BARRA) and "PYTEST" not in str(no.get("env", ""))


def _obrigatorio(job_id: str, blocos: dict[str, list[str]], contextos: set[str]) -> bool:
    """O job publica um check obrigatório: um nome que o leitor do check_canonical_docs monta está nos `contexts`.
    Id que o leitor não acha (ele guarda as aspas, o YAML não) não tem nome montado: na dúvida, órfão."""
    if job_id not in blocos:
        return False
    try:
        return bool(leitor._job_check_names(job_id, blocos[job_id]) & contextos)
    except ValueError:  # nome que o leitor não sabe montar: na dúvida, órfão
        return False


def _mexe_no_ambiente(passo: dict) -> bool:
    """O passo escreve no ambiente dos seguintes: cita `GITHUB_ENV` ou usa ação que não é checkout nem setup-python."""
    acao = str(passo.get("uses", "actions/checkout")).split("@")[0]
    return "GITHUB_ENV" in str(passo.get("run", "")) or acao not in ("actions/checkout", "actions/setup-python")


def _testes_na_fila(root: Path) -> set[str]:
    """Os `scripts/tests/<...>.py` que a fila roda e cuja falha reprova: workflow com `merge_group` no `on`, job
    obrigatório (`contexts` de `.github/required-status-checks.json`), passo sem anterior que `_mexe_no_ambiente`,
    `_barra` no workflow, no job e no passo, e o passo todo feito de chamadas do Python sem `|`, `;`, `&` nem `\\` (pipe,
    `|| true`, `; true`, `exit 0` e linha continuada engolem ou escondem a falha). Conta só o caminho de uma linha
    inteira em `LINHA_DE_PYTEST`. Na dúvida, órfão."""
    contextos = set(json.loads((root / ".github/required-status-checks.json").read_text(encoding="utf-8"))["contexts"])
    caminhos: set[str] = set()
    for arquivo in sorted((root / ".github/workflows").glob("*.y*ml")):
        texto = arquivo.read_text(encoding="utf-8")
        wf = yaml.safe_load(texto) or {}
        if "merge_group" not in (wf.get("on", wf.get(True)) or {}) or not _barra(wf):  # `on:` vira True no YAML 1.1
            continue
        blocos = leitor._job_blocks(texto.splitlines())
        for job_id, job in (wf.get("jobs") or {}).items():
            if not _barra(job) or not _obrigatorio(job_id, blocos, contextos):
                continue
            ambiente_mexido = False  # um passo anterior escreveu no ambiente dos seguintes
            for passo in job.get("steps") or []:
                linhas = [linha for linha in str(passo.get("run", "")).splitlines() if linha.strip()]
                mexido_antes, ambiente_mexido = ambiente_mexido, ambiente_mexido or _mexe_no_ambiente(passo)
                if mexido_antes or not _barra(passo) or not all(
                        LINHA_DE_PYTHON.match(linha) and not re.search(r"[|;&\\]", linha) for linha in linhas):
                    continue
                for linha in linhas:
                    if chamada := LINHA_DE_PYTEST.fullmatch(linha):
                        caminhos.update(a for a in chamada.group(1).split() if re.fullmatch(r"scripts/tests/\S+\.py", a))
    return caminhos


def _orfaos(root: Path) -> list[str]:
    caminhos = _testes_na_fila(root)
    testes = sorted(t.relative_to(root).as_posix() for t in (root / "scripts/tests").glob("test_*.py"))
    return [t for t in testes if not any(fnmatch.fnmatch(t, c) for c in caminhos)]


def _repo(root: Path, testes: list[str], workflows: dict[str, str], checks: dict) -> None:
    (root / "scripts/tests").mkdir(parents=True)
    for nome in testes:
        (root / f"scripts/tests/test_{nome}.py").write_text("")
    (root / ".github/workflows").mkdir(parents=True)
    (root / ".github/required-status-checks.json").write_text(json.dumps(checks))
    for nome, texto in workflows.items():
        (root / f".github/workflows/{nome}").write_text(texto)


pytest_de = "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -p no:django scripts/tests/{} -q".format


def test_todo_teste_de_scripts_roda_na_fila():
    assert _orfaos(ROOT) == []


def test_trava_dos_orfaos_ve_o_que_a_fila_nao_roda(tmp_path):
    orfaos = ("comentario", "continuada", "e_echo", "echo", "ignorado", "job_if", "ou_true", "passo_pr",
              "passo_sem_fila", "pipe", "ponto_e_virgula", "sem_fila", "tolerado", "variavel")
    fila = {"on": {"pull_request": None, "merge_group": None}, "jobs": {
        "a": {"steps": [{"run": pytest_de("test_nome.py scripts/tests/test_curinga*.py")},
                        {"run": "X=scripts/tests/test_variavel.py " + pytest_de("test_nome.py --ignore=scripts/tests/test_ignorado.py")},
                        {"run": "# " + pytest_de("test_comentario.py") + f"\necho '{pytest_de('test_echo.py')}'"},
                        {"run": pytest_de("test_ou_true.py") + " || true"},
                        {"run": "\n".join([pytest_de("test_pipe.py") + " | tee log", pytest_de("test_ponto_e_virgula.py") + "; true",
                                           pytest_de("test_e_echo.py") + " && echo ok",
                                           pytest_de("test_continuada.py") + " \\", "  || true", "echo fim"])},
                        {"if": "github.event_name == 'pull_request'", "run": pytest_de("test_passo_pr.py")},
                        {"if": "github.event_name != 'merge_group'", "run": pytest_de("test_passo_sem_fila.py")},
                        {"continue-on-error": True, "run": pytest_de("test_tolerado.py")}]},
        "b": {"if": "always()", "steps": [{"run": pytest_de("test_job_if.py")}]}}}
    _repo(tmp_path, ["nome", "curinga_1", *orfaos], {
        "fila.yml": yaml.safe_dump(fila),
        "so_pr.yml": "on: pull_request\njobs:\n  c:\n    steps:\n      - run: " + pytest_de("test_sem_fila.py") + "\n"},
        {"contexts": ["a", "b", "c"]})
    assert _orfaos(tmp_path) == [f"scripts/tests/test_{n}.py" for n in orfaos]


PASSO = {"run": pytest_de("test_caso.py") + "\n.venv/bin/python scripts/check.py"}
#: Caso → (o que muda no job do caso, no passo dele, no workflow dele).
CASOS = {
    "comentario_no_fim": ({}, {"run": pytest_de("test_coberto.py") + " # scripts/tests/test_caso.py"}, {}),
    "opcao_fora_da_lista": ({}, {"run": pytest_de("test_caso.py --co")}, {}),
    "pytest_no_env": ({}, {"env": {"PYTEST_ADDOPTS": "--co"}}, {}),
    "pytest_no_env_do_job": ({"env": {"PYTEST_ADDOPTS": "--co"}}, {}, {}),
    "pytest_no_env_do_workflow": ({}, {}, {"env": {"PYTEST_ADDOPTS": "--co"}}),
    "continue_on_error_no_job": ({"continue-on-error": False}, {}, {}),
    "github_env": ({"steps": [{"run": "echo PYTEST_ADDOPTS=--co >> $GITHUB_ENV"}, PASSO]}, {}, {}),
    "acao_antes": ({"steps": [{"uses": "./.github/actions/configura-pytest"}, PASSO]}, {}, {}),
    "python_de_fora": ({}, {"run": pytest_de("test_caso.py").replace(".venv/bin/python", "fakepython")}, {}),
    "consultivo": ({"name": "Consultivo"}, {}, {}),
    "coberto_por_agregador": ({"name": "Shard scripts"}, {}, {}),
    "needs": ({"needs": "preparo"}, {}, {}),
    "exit_0": ({}, {"run": "exit 0\n" + pytest_de("test_caso.py")}, {}),
    "shell": ({}, {"shell": "bash {0}"}, {}),
    "continue_on_error_falso": ({}, {"continue-on-error": False}, {}),
    "defaults_no_job": ({"defaults": {"run": {"shell": "bash {0}"}}}, {}, {}),
    "defaults_no_workflow": ({}, {}, {"defaults": {"run": {"shell": "bash {0}"}}}),
    "ignore_separado": ({}, {"run": pytest_de("test_coberto.py --ignore scripts/tests/test_caso.py")}, {}),
    "matriz_com_include": ({"strategy": {"matrix": {"include": [{"x": "1"}]}}}, {}, {}),
    "working_directory": ({}, {"working-directory": "nested"}, {}),
}


@pytest.mark.parametrize("caso", CASOS)
def test_trava_conta_so_o_job_obrigatorio_que_a_falha_reprova(tmp_path, caso):
    """#4171 e #4175: job consultivo ou só coberto por agregador, job pulado pelo `needs`, linha depois de
    `exit 0`, shell trocado, `continue-on-error` escrito, `--ignore X`, nome que o leitor não monta, comentário,
    opção fora da lista, `PYTEST*` no ambiente e `working-directory` (#4206) não contam; o job obrigatório ao lado
    conta."""
    no_job, no_passo, no_workflow = CASOS[caso]
    passo = {**PASSO, **no_passo}
    caso_yml = {"on": ["merge_group"], **no_workflow, "jobs": {
        "preparo": {"name": "Preparo", "if": "github.event_name == 'pull_request'", "steps": [{"run": "true"}]},
        "caso": {"name": "Tambem obrigatorio", "steps": [passo], **no_job}}}
    fila_yml = {"on": ["merge_group"], "jobs": {"obrigatorio": {"name": "Obrigatorio", "steps": [
        {"run": pytest_de("test_coberto.py")}]}}}
    _repo(tmp_path, ["coberto", "caso"], {"fila.yml": yaml.safe_dump(fila_yml), "caso.yml": yaml.safe_dump(caso_yml)},
          {"contexts": ["Preparo", "Obrigatorio", "Tambem obrigatorio"], "covered_by": {"Shard *": "Obrigatorio"},
           "advisory": {"Consultivo": "não barra o merge, só avisa"}})
    assert _orfaos(tmp_path) == ["scripts/tests/test_caso.py"]


def test_id_de_job_entre_aspas_nao_vira_o_nome_do_check(tmp_path):
    """O leitor da base guarda as aspas do id; sem o bloco do job, o nome de check não se monta: órfão."""
    consultivo = 'on:\n  merge_group:\njobs:\n  "Obrigatorio":\n    name: Consultivo\n    steps:\n      - run: {}\n'
    _repo(tmp_path, ["coberto", "caso"], {
        "fila.yml": yaml.safe_dump({"on": ["merge_group"], "jobs": {"a": {"name": "Obrigatorio", "steps": [
            {"run": pytest_de("test_coberto.py")}]}}}),
        "consultivo.yml": consultivo.format(pytest_de("test_caso.py"))},
        {"contexts": ["Obrigatorio"], "advisory": {"Consultivo": "não barra o merge, só avisa"}})
    assert _orfaos(tmp_path) == ["scripts/tests/test_caso.py"]


def test_github_env_depois_do_passo_nao_tira_o_teste(tmp_path):
    """O que um passo escreve no `GITHUB_ENV` vale para os seguintes: só o passo anterior tira o do pytest."""
    passos = [{"run": pytest_de("test_caso.py")}, {"run": "echo FIM=1 >> $GITHUB_ENV"}]
    _repo(tmp_path, ["caso"], {"fila.yml": yaml.safe_dump({"on": ["merge_group"], "jobs": {
        "a": {"name": "Obrigatorio", "steps": passos}}})}, {"contexts": ["Obrigatorio"]})
    assert _orfaos(tmp_path) == []


def test_o_check_fast_escolhe_esta_trava_quando_a_fila_muda():
    """DEV-2026-225 (#4215): workflow, contexts e teste novo de scripts/tests escolhem esta trava no check-fast."""
    from scripts import local_ci

    for caminho in (".github/workflows/runtime-gate.yml", ".github/required-status-checks.json", "scripts/tests/test_novo.py",
                    ".github/workflows/novo.yaml"):
        assert "scripts/tests/test_scripts_tests_na_fila.py" in local_ci.focused_tests(ROOT, [caminho]).get(".", []), caminho
    # a declaração exata, não só a pertença: `EXERCISES = ("**",)` ou um `HEAVY` reprovam (DEV-2026-231)
    exercicio = local_ci.scripts_tests_exercising(ROOT)["scripts/tests/test_scripts_tests_na_fila.py"]
    assert exercicio.patterns == (".github/workflows/*.y*ml", ".github/required-status-checks.json", "scripts/tests/test_*.py")
    assert exercicio.heavy == ""
