"""DEV-2026-201: todo teste de scripts/tests roda na fila, num passo cuja falha reprova.

Teste que nenhum passo da fila cita não roda antes do main: 16 viveram assim, um deles vermelho sem ninguém ver.
Sem Django: roda com ``-p no:django``, como os outros testes de ``scripts/``.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]

#: Linha que roda o pytest: variáveis de ambiente na frente, um Python e `-m pytest`.
LINHA_DE_PYTEST = re.compile(r"^\s*(?:[A-Za-z_]\w*=\S*\s+)*\S*python3?\s+-m\s+pytest\s")


def _testes_na_fila(root: Path) -> set[str]:
    """Os `scripts/tests/<...>.py` que a fila roda e cuja falha reprova: workflow com `merge_group` no `on`, job e
    passo sem `if:` nem `continue-on-error`, linha que começa pela chamada do pytest e não tem `|`, `;`, `&` nem
    `\\` (pipe, `|| true`, `; true`, `&&` no meio do script e linha continuada engolem ou escondem a falha). Conta
    só o argumento do pytest que é o caminho inteiro (nem valor de variável, nem `--ignore=`). Na dúvida, órfão."""
    caminhos: set[str] = set()
    for arquivo in sorted((root / ".github/workflows").glob("*.y*ml")):
        wf = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
        if "merge_group" not in (wf.get("on", wf.get(True)) or {}):  # `on:` sem aspas vira True no YAML 1.1
            continue
        for job in (wf.get("jobs") or {}).values():
            for passo in [] if "if" in job or job.get("continue-on-error") else job.get("steps") or []:
                if "if" not in passo and not passo.get("continue-on-error"):
                    for linha in str(passo.get("run", "")).splitlines():
                        if (chamada := LINHA_DE_PYTEST.match(linha)) and not re.search(r"[|;&\\]", linha):
                            caminhos.update(a for a in linha[chamada.end():].split()
                                            if re.fullmatch(r"scripts/tests/\S+\.py", a))
    return caminhos


def _orfaos(root: Path) -> list[str]:
    caminhos = _testes_na_fila(root)
    testes = sorted(t.relative_to(root).as_posix() for t in (root / "scripts/tests").glob("test_*.py"))
    return [t for t in testes if not any(fnmatch.fnmatch(t, c) for c in caminhos)]


def test_todo_teste_de_scripts_roda_na_fila():
    assert _orfaos(ROOT) == []


def test_trava_dos_orfaos_ve_o_que_a_fila_nao_roda(tmp_path):
    orfaos = ("comentario", "continuada", "e_echo", "echo", "ignorado", "job_if", "ou_true", "passo_pr",
              "passo_sem_fila", "pipe", "ponto_e_virgula", "sem_fila", "tolerado", "variavel")
    (tmp_path / "scripts/tests").mkdir(parents=True)
    for nome in ("nome", "curinga_1", *orfaos):
        (tmp_path / f"scripts/tests/test_{nome}.py").write_text("")
    (tmp_path / ".github/workflows").mkdir(parents=True)
    pytest_de = "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -p no:django scripts/tests/{} -q".format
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
    (tmp_path / ".github/workflows/fila.yml").write_text(yaml.safe_dump(fila))
    (tmp_path / ".github/workflows/so_pr.yml").write_text(
        "on: pull_request\njobs:\n  c:\n    steps:\n      - run: " + pytest_de("test_sem_fila.py") + "\n")
    assert _orfaos(tmp_path) == [f"scripts/tests/test_{n}.py" for n in orfaos]
