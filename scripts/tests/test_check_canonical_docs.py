from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import check_canonical_docs as guard

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".github/workflows/*.y*ml", ".github/required-status-checks.json", "surfaces/contracts.json")


@pytest.fixture
def surface_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / guard.SURFACE_CONTRACT_FILE
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "surfaces": {
                    "storefront": {"dir": "storefront-nuxt", "kind": "customer"},
                    "kitchensink": {"dir": "kitchensink-nuxt", "kind": "internal"},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(guard, "ROOT", tmp_path)


def test_dynamic_quality_name_distinguishes_internal_preview(surface_contract: None):
    block = [
        f"    name: {guard.INTERNAL_PREVIEW_QUALITY_NAME}",
        "      matrix: ${{ fromJSON(needs.surface-contract.outputs.quality) }}",
    ]

    assert guard._job_check_names("app-quality", block) == {
        "storefront-nuxt",
        "Preview interno — kitchensink-nuxt",
    }


def test_dynamic_quality_name_rejects_an_unrecognized_kind_expression(surface_contract: None):
    block = [
        "    name: ${{ matrix.kind == 'internal' && format('Preview — {0}', matrix.dir) || matrix.dir }}",
        "      matrix: ${{ fromJSON(needs.surface-contract.outputs.quality) }}",
    ]

    with pytest.raises(ValueError, match="dynamic surface matrix must reference matrix.id or matrix.dir"):
        guard._job_check_names("app-quality", block)


def _queue_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checks: dict) -> None:
    workflows = tmp_path / guard.WORKFLOWS_DIR
    workflows.mkdir(parents=True)
    (workflows / "gate.yml").write_text(
        """name: Gate
"on":
  pull_request:
  merge_group:
jobs:
  scope:
    name: Escopo do PR
    runs-on: ubuntu-latest
  shards:
    name: Shard ${{ matrix.part }}
    strategy:
      matrix:
        part: [a, b]
  total:
    name: Testes
    runs-on: ubuntu-latest
""",
        encoding="utf-8",
    )
    (workflows / "nightly.yml").write_text(
        """name: Noturno
"on":
  schedule:
    - cron: "0 6 * * *"
jobs:
  x:
    name: Fora do PR e da fila
""",
        encoding="utf-8",
    )
    path = tmp_path / guard.REQUIRED_CHECKS_FILE
    path.write_text(json.dumps(checks), encoding="utf-8")
    monkeypatch.setattr(guard, "ROOT", tmp_path)


def _gate_errors(tmp_path, monkeypatch, checks):
    _queue_repo(tmp_path, monkeypatch, checks)
    result = guard.Result(errors=[], passed=[])
    guard.check_queue_jobs_gate(result)
    return result.errors


def test_queue_jobs_all_classified_pass(tmp_path, monkeypatch):
    checks = {
        "contexts": ["Testes"],
        "covered_by": {"Shard *": "Testes"},
        "advisory": {"Escopo do PR": "só decide o que pular; os obrigatórios rodam inteiros se falhar"},
    }
    assert _gate_errors(tmp_path, monkeypatch, checks) == []


def test_queue_job_without_class_fails_naming_it(tmp_path, monkeypatch):
    errors = _gate_errors(tmp_path, monkeypatch, {"contexts": ["Testes"], "covered_by": {"Shard *": "Testes"}})
    assert len(errors) == 1 and "'Escopo do PR' (gate.yml)" in errors[0] and "não barra nada" in errors[0]


def test_queue_classification_rejects_dead_pattern_bad_target_and_empty_reason(tmp_path, monkeypatch):
    checks = {
        "contexts": ["Testes"],
        "covered_by": {"Shard *": "Shards", "Velho *": "Testes"},
        "advisory": {"Escopo do PR": "porque sim"},
    }
    errors = "\n".join(_gate_errors(tmp_path, monkeypatch, checks))
    assert "aponta para 'Shards', que não é obrigatório" in errors
    assert "'Velho *' não casa com nenhum job" in errors
    assert "advisory 'Escopo do PR' sem motivo escrito" in errors


def test_queue_classification_of_the_real_repository_is_complete():
    result = guard.Result(errors=[], passed=[])
    guard.check_queue_jobs_gate(result)
    assert result.errors == []
