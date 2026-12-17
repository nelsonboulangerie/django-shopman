"""T6 (I6): o título do PR interpolado num `run:` vira injeção de shell; só por `env:` (`PR_TITLE`)."""

from __future__ import annotations

from pathlib import Path

import yaml

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".github/workflows/*.y*ml",)

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
TITULO = "github.event.pull_request.title"


def _runs(no):
    """Todo valor de `run` do YAML carregado, em qualquer profundidade e qualquer forma de escrita."""
    if isinstance(no, dict):
        for chave, valor in no.items():
            if chave == "run":
                yield str(valor)
            yield from _runs(valor)
    elif isinstance(no, list):
        for item in no:
            yield from _runs(item)


def _titulos_em_run(texto: str) -> list[str]:
    return [run for run in _runs(yaml.safe_load(texto)) if TITULO in run]


def _arquivos(pasta: Path) -> list[Path]:
    return sorted([*pasta.glob("*.yml"), *pasta.glob("*.yaml")])


def test_nenhum_run_de_workflow_interpola_o_titulo_do_pr():
    arquivos = _arquivos(WORKFLOWS)
    assert arquivos and [a.name for a in arquivos if _titulos_em_run(a.read_text(encoding="utf-8"))] == []


def test_o_guarda_enxerga_run_em_qualquer_forma_e_arquivo_yaml(tmp_path):
    ruim = f"jobs:\n  j:\n    steps:\n      - run : |\n          echo ${{{{ {TITULO} }}}}\n      - run: echo ${{{{ {TITULO} }}}}\n"
    assert len(_titulos_em_run(ruim)) == 2
    assert _titulos_em_run(f"jobs:\n  j:\n    steps:\n      - env:\n          T: ${{{{ {TITULO} }}}}\n        run: echo ok\n") == []
    (tmp_path / "x.yaml").write_text(ruim)
    assert [a.name for a in _arquivos(tmp_path) if _titulos_em_run(a.read_text())] == ["x.yaml"]


def test_t6_esta_ligada_nos_workflows():
    fila = (WORKFLOWS / "queue-guard.yml").read_text(encoding="utf-8")
    gate = (WORKFLOWS / "runtime-gate.yml").read_text(encoding="utf-8")
    passo = gate.split("Compromissos: adiamento tem ID", 1)[1].split("- name:", 1)[0]
    sparse = fila.split("sparse-checkout-cone-mode")[0]  # `carregar_frentes` também lê o ledger
    assert "--t6-pr" in fila and "docs/frentes/" in sparse and "docs/coordination/commitments/" in sparse
    # O título e o corpo vêm vivos pelo gh a partir do número (DEV-2026-1407), nunca do payload nem do shell.
    assert "PR_NUMBER:" in passo and "github.event.pull_request.title" not in passo
    assert "test_placar.py" in gate and "test_workflows_sem_titulo_no_shell.py" in gate
