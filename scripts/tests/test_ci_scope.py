"""O escopo da CI erra para o lado de rodar, nunca para o de pular."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (
    "scripts/surface_contract.mjs",
    "surfaces/contracts.json",
    "surfaces/registry.json",
    "surfaces/*/package.json",
    ".github/workflows/surfaces-gate.yml",
)

_SPEC = importlib.util.spec_from_file_location(
    "ci_scope", Path(__file__).resolve().parents[1] / "ci_scope.py"
)
ci_scope = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ci_scope)
classify = ci_scope.classify


def test_fila_e_push_rodam_tudo():
    for event in ("merge_group", "push", "workflow_dispatch", "schedule"):
        scope = classify(event, ["docs/x.md", "shopman/shop/x.py"])
        assert scope["heavy"] == "true"
        assert scope["full"] == "true"
        assert scope["python"] == "true"
        assert scope["surfaces"] == "all"


def test_pr_so_de_docs_nao_liga_codigo():
    scope = classify("pull_request", ["docs/reference/ci.md", "CLAUDE.md", "surfaces/pos-nuxt/README.md"])
    assert scope == {
        "full": "false",
        "heavy": "false",
        "docs_only": "false",
        "code": "false",
        "python": "false",
        "surface_readers": "false",
        "surfaces": "[]",
    }


def test_pr_de_um_app_liga_o_app_e_o_kit():
    scope = classify("pull_request", ["surfaces/orders-nuxt/app/pages/index.vue"])
    assert scope["python"] == "false"
    assert scope["code"] == "true"
    assert json.loads(scope["surfaces"]) == ["operator-kit", "orders-nuxt"]


def test_pr_python_nao_liga_superficie():
    scope = classify("pull_request", ["shopman/shop/services/x.py", "packages/orderman/y.py"])
    assert scope["python"] == "true"
    assert scope["surfaces"] == "[]"


def test_infraestrutura_e_pasta_desconhecida_ligam_tudo():
    for path in (
        ".github/workflows/runtime-gate.yml",
        "scripts/surface_contract.mjs",
        "Makefile",
        "surfaces/registry.json",
        "Dockerfile",
        "pasta-nova/arquivo.txt",
    ):
        scope = classify("pull_request", [path])
        assert scope["full"] == "true", path
        assert scope["python"] == "true", path
        assert scope["surfaces"] == "all", path


def test_lista_vazia_roda_tudo():
    assert classify("pull_request", [])["full"] == "true"


# Grupo da fila só de docs/ pula os portões pesados que não leem docs/
# (decisão do dono, 04/12/2026, "Pode pular, ok"; DEV-2026-182).


def test_grupo_da_fila_so_de_docs_pula_e_mantem_so_o_kit():
    scope = classify("merge_group", ["docs/reference/ci-escopo.md", "docs/coordination/commitments/DEV-1.md"])
    assert scope["docs_only"] == "true"
    assert json.loads(scope["surfaces"]) == ["operator-kit"]


def test_grupo_da_fila_com_um_py_roda_tudo():
    scope = classify("merge_group", ["docs/a.md", "scripts/x.py"])
    assert scope["docs_only"] == "false"
    assert scope["surfaces"] == "all"


def test_grupo_da_fila_com_lista_vazia_roda_tudo():
    scope = classify("merge_group", [])
    assert scope["docs_only"] == "false"
    assert scope["surfaces"] == "all"


def test_md_fora_de_docs_nao_conta_como_so_docs_na_fila():
    # No PR qualquer *.md é documentação; na fila a decisão do dono é só `docs/`.
    assert classify("merge_group", ["CLAUDE.md", "docs/a.md"])["docs_only"] == "false"
    assert classify("merge_group", ["evidence/x.json"])["docs_only"] == "false"


def test_docs_only_so_existe_na_fila():
    for event in ("pull_request", "push", "workflow_dispatch", "schedule"):
        assert classify(event, ["docs/a.md"])["docs_only"] == "false", event


def test_app_pulado_na_fila_nao_leva_fase_pesada():
    """Num grupo só de docs o app sai com `skip` e sem navegador (o job nem faz `npm ci`)."""
    import os
    import subprocess

    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "CI_HEAVY": "true", "CI_SURFACES": '["operator-kit"]'}
    out = subprocess.run(
        ["node", "scripts/surface_contract.mjs", "matrix", "quality"],
        cwd=root, env=env, capture_output=True, text=True, check=True,
    ).stdout
    entries = {e["dir"]: e for e in json.loads(out)["include"]}
    assert entries["operator-kit"]["skip"] is False
    for name, entry in entries.items():
        if name == "operator-kit":
            continue
        assert entry["skip"] is True, name
        for phase in ("visual", "geometry", "browser", "browser_suite", "a11y", "security", "catalog"):
            assert entry[phase] is False, (name, phase)


def test_leitores_de_docs_sao_testes_do_app():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import local_ci

    root = Path(__file__).resolve().parents[2]
    for app in ("shop", "backstage", "storefront"):
        files = local_ci.docs_readers(root, app)
        assert files, app
        assert all(f.startswith(f"shopman/{app}/") and Path(f).name.startswith("test_") for f in files)
    # Leitores que montam o caminho por partes (`REPO_ROOT / "docs" / ...`) também entram.
    assert "shopman/storefront/tests/test_remote_multisurface_contract.py" in local_ci.docs_readers(root, "storefront")
    shop = local_ci.docs_readers(root, "shop")
    for name in ("test_architecture_map.py", "test_golive_ensaio.py", "test_manychat_template_contract.py"):
        assert f"shopman/shop/tests/{name}" in shop, name


def test_pr_com_app_pulado_nao_leva_fase_pesada():
    """No pull_request o app fora do diff já saía leve; o conserto do `scoped()` não muda isso."""
    import os
    import subprocess

    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "CI_HEAVY": "false", "CI_SURFACES": '["operator-kit"]'}
    out = subprocess.run(
        ["node", "scripts/surface_contract.mjs", "matrix", "quality"],
        cwd=root, env=env, capture_output=True, text=True, check=True,
    ).stdout
    for entry in json.loads(out)["include"]:
        if entry["dir"] == "operator-kit":
            continue
        assert entry["skip"] is True, entry["dir"]
        for phase in ("visual", "geometry", "browser", "browser_suite", "a11y", "security", "catalog"):
            assert entry[phase] is False, (entry["dir"], phase)


def test_push_e_agenda_so_de_docs_rodam_tudo():
    for event in ("push", "workflow_dispatch", "schedule"):
        scope = classify(event, ["docs/a.md"])
        assert scope["full"] == "true" and scope["surfaces"] == "all" and scope["docs_only"] == "false", event


def test_toda_chave_do_escopo_chega_ao_workflow():
    """A action composta só entrega a saída que declara: a esquecida vira texto vazio, e o job se pula calado."""
    import yaml

    root = Path(__file__).resolve().parents[2]
    outputs = yaml.safe_load((root / ".github/actions/ci-scope/action.yml").read_text(encoding="utf-8"))["outputs"]
    chaves = classify("pull_request", ["docs/a.md"])
    assert {k: v["value"] for k, v in outputs.items()} == {k: f"${{{{ steps.scope.outputs.{k} }}}}" for k in chaves}


def test_pr_de_tela_roda_os_testes_python_que_leem_a_tela():
    """Rota renomeada ou app fora do registro reprova no PR, não na fila (DEV-2026-1782)."""
    import sys

    import yaml

    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "scripts"))
    import local_ci

    for path in ("surfaces/pos-nuxt/app/pages/index.vue", "surfaces/registry.json"):
        assert classify("pull_request", [path]).get("surface_readers") == "true", path
        assert classify("merge_group", [path]).get("surface_readers") == "false", "a fila roda a suíte inteira"
    for path in ("shopman/shop/x.py", "docs/a.md", "surfaces/pos-nuxt/README.md"):
        assert classify("pull_request", [path]).get("surface_readers") == "false", path

    job = yaml.safe_load((root / ".github/workflows/runtime-gate.yml").read_text(encoding="utf-8"))["jobs"]["tests"]
    [step] = [s for s in job["steps"] if "readers surfaces" in s.get("run", "")]
    assert step["if"] == "env.SURFACE_READERS == 'true'"
    for name in ("Checkout", "Set up Python", "Create virtualenv", "Install dependencies"):
        assert "SURFACE_READERS == 'true'" in next(s for s in job["steps"] if s["name"] == name)["if"], name

    files = local_ci.tests_reading(root, local_ci.SURFACE_PATH_RE)
    assert "shopman/shop/tests/test_surface_registry_gate.py" in files
    assert "shopman/backstage/tests/test_aviso_abre_rota_que_existe.py" in files
    # O executor local roda os mesmos quando só a tela mudou.
    [local] = local_ci.surface_readers_step(root, Path("python"), [], True)
    assert all(f in local.cmd for f in files)
