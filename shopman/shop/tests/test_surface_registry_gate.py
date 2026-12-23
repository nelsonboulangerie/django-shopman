"""Trava do registro de superfícies — ela grita, e grita com o nome do arquivo.

`scripts/check_surface_registry.py` confere cada lugar que enumera superfícies
contra `surfaces/registry.json`. Guard que passa sempre não prova nada, então
estes testes quebram uma cópia do repositório de propósito e cobram que a
mensagem aponte o arquivo e o item que faltam. O caso que motivou tudo — uma
superfície que existe no disco e em nenhum outro lugar — é o primeiro.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "check_surface_registry.py"

_spec = importlib.util.spec_from_file_location("check_surface_registry", SCRIPT)
guard = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = guard  # o @dataclass do script procura o próprio módulo
_spec.loader.exec_module(guard)

FILES = (
    "surfaces/registry.json",
    "surfaces/contracts.json",
    ".github/dependabot.yml",
    ".github/workflows/surfaces-gate.yml",
    "Makefile",
    "surfaces/operator-router/groups.json",
    "surfaces/Dockerfile.operator-group",
    ".do/app.subdomains.yaml",
    ".do/app.alpha-subdomains.yaml",
    "config/settings.py",
    "shopman/backstage/projections/hub.py",
    "surfaces/operator-kit/app-identity.json",
    "tools/pwa-gate/check.mjs",
    "README.md",
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for rel in FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / rel, tmp_path / rel)
    for app in (REPO_ROOT / "surfaces").glob("*-nuxt"):
        (tmp_path / "surfaces" / app.name).mkdir(parents=True)
        for name in ("package.json", "nuxt.config.ts"):
            shutil.copy(app / name, tmp_path / "surfaces" / app.name / name)
    return tmp_path


def edit(root: Path, rel: str, old: str, new: str) -> None:
    path = root / rel
    source = path.read_text(encoding="utf-8")
    assert old in source, f"{rel} mudou; o teste precisa de outra âncora"
    path.write_text(source.replace(old, new, 1), encoding="utf-8")


def test_the_real_repository_agrees_with_the_registry():
    assert guard.run(REPO_ROOT) == []


def test_the_copy_used_by_these_tests_is_faithful(repo: Path):
    assert guard.run(repo) == []


def test_a_surface_that_exists_only_on_disk_is_reported(repo: Path):
    (repo / "surfaces" / "loyalty-nuxt").mkdir()
    assert guard.run(repo) == ["surfaces/: o diretório loyalty-nuxt não está em surfaces/registry.json"]


def test_a_surface_missing_from_dependabot_names_the_file(repo: Path):
    """O caso do `purchase-nuxt`: testado no gate, esquecido na cadência."""
    edit(repo, ".github/dependabot.yml", "      - /surfaces/purchase-nuxt\n", "")
    assert guard.run(repo) == [".github/dependabot.yml: falta o diretório npm purchase-nuxt"]


def test_a_dev_port_missing_from_csrf_origins_names_the_host(repo: Path):
    """O caso do B.I. e do Marketing até 24/09/2026."""
    edit(repo, "config/settings.py", '        "http://localhost:3007",\n', "")
    assert guard.run(repo) == [
        "config/settings.py (CSRF_TRUSTED_ORIGINS, localhost): falta a porta de dev 3007",
    ]


def test_a_new_registry_entry_lists_every_place_that_still_lacks_it(repo: Path):
    registry = json.loads((repo / "surfaces/registry.json").read_text())
    registry["surfaces"]["loyalty"] = {
        "dir": "loyalty-nuxt",
        "kind": "operator",
        "role": "loyalty-management",
        "deployment": "digitalocean",
        "uses_operator_kit": True,
        "dev_port": 3011,
        "service": "operator-office",
        "subdomain": None,
        "path": "/fidelidade",
        "base_url_env": "SHOPMAN_LOYALTY_BASE_URL",
        "hub_tile": "loyalty",
    }
    (repo / "surfaces/registry.json").write_text(json.dumps(registry))

    reported = {error.split(":", 1)[0].split(" (")[0] for error in guard.run(repo)}
    assert reported == {
        "surfaces/",
        "surfaces/contracts.json",
        ".github/dependabot.yml",
        "Makefile",
        "surfaces/operator-router/groups.json",
        "surfaces/Dockerfile.operator-group",
        ".do/app.subdomains.yaml",
        ".do/app.alpha-subdomains.yaml",
        "config/settings.py",
        "shopman/backstage/projections/hub.py",
        "surfaces/operator-kit/app-identity.json",
        "tools/pwa-gate/check.mjs",
        "README.md",
    }


def test_hub_dev_url_on_the_wrong_port_is_reported(repo: Path):
    edit(
        repo, "shopman/backstage/projections/hub.py", '"bi": "http://127.0.0.1:3007/"', '"bi": "http://127.0.0.1:3070/"'
    )
    errors = guard.run(repo)
    assert "shopman/backstage/projections/hub.py (DEV_SURFACE_URLS): falta o tile ('bi', 3007)" in errors


def test_operator_path_falling_to_the_wrong_group_is_reported(repo: Path):
    """Sem a regra do `/mkt`, o caminho do Marketing cai na raiz do `sistema.`, que é do chão."""
    edit(
        repo,
        ".do/app.alpha-subdomains.yaml",
        "  - component:\n      name: operator-office\n      preserve_path_prefix: true\n    match:\n"
        "      authority:\n        exact: sistema.boulangerie.com.br\n      path:\n        prefix: /mkt\n",
        "",
    )
    errors = guard.run(repo)
    assert errors == [
        ".do/app.alpha-subdomains.yaml: sistema.boulangerie.com.br/mkt/ deveria ir para operator-office "
        "(vai para operator-floor)",
    ]


def test_a_subdomain_routed_to_an_operator_group_is_reported(repo: Path):
    """Subdomínio de app de operador não volta pela porta dos fundos (sem legado, 01/12/2026)."""
    edit(
        repo,
        ".do/app.alpha-subdomains.yaml",
        "  - component:\n      name: web-operator\n    match:\n      authority:\n        exact: backup.boulangerie.com.br\n",
        "  - component:\n      name: operator-floor\n    match:\n      authority:\n        exact: pdv.boulangerie.com.br\n"
        "      path:\n        prefix: /\n"
        "  - component:\n      name: web-operator\n    match:\n      authority:\n        exact: backup.boulangerie.com.br\n",
    )
    errors = guard.run(repo)
    assert errors == [
        ".do/app.alpha-subdomains.yaml: pdv.boulangerie.com.br vai para operator-floor; "
        "app de operador só mora em sistema.boulangerie.com.br",
    ]


def test_the_root_of_the_operator_host_belongs_to_one_app(repo: Path):
    """A raiz do `sistema.` é a tela inicial (o hub); um segundo app nela é reportado."""
    edit(repo, "surfaces/registry.json", '"path": "/pdv",', '"path": "/",')
    errors = guard.run(repo)
    assert any("a raiz de sistema. é de um app só (a tela inicial); estão nela hub, pos" in e for e in errors), errors


def test_registry_rejects_unknown_fields_and_duplicated_ports(repo: Path):
    registry = json.loads((repo / "surfaces/registry.json").read_text())
    registry["surfaces"]["bi"]["dev_port"] = 3006
    registry["surfaces"]["bi"]["port"] = 3007
    (repo / "surfaces/registry.json").write_text(json.dumps(registry))
    errors = guard.run(repo)
    assert "surfaces/registry.json: bi com campo desconhecido ['port']" in errors
    assert "surfaces/registry.json: dev_port 3006 repetido" in errors


def test_registry_requires_the_operator_kit_dependency_as_a_boolean(repo: Path):
    registry = json.loads((repo / "surfaces/registry.json").read_text())
    registry["surfaces"]["kitchensink"]["uses_operator_kit"] = "yes"
    (repo / "surfaces/registry.json").write_text(json.dumps(registry))

    assert "surfaces/registry.json: kitchensink precisa declarar uses_operator_kit como booleano" in guard.run(repo)


@pytest.mark.parametrize("field", ["role", "deployment"])
def test_registry_requires_role_and_deployment_on_every_surface(repo: Path, field: str):
    registry = json.loads((repo / "surfaces/registry.json").read_text())
    registry["surfaces"]["pos"].pop(field)
    (repo / "surfaces/registry.json").write_text(json.dumps(registry))

    assert f"surfaces/registry.json: pos sem ['{field}']" in guard.run(repo)


def test_registry_rejects_role_that_is_not_a_job_persona_slug(repo: Path):
    registry = json.loads((repo / "surfaces/registry.json").read_text())
    registry["surfaces"]["pos"]["role"] = "Operator Floor"
    (repo / "surfaces/registry.json").write_text(json.dumps(registry))

    assert "surfaces/registry.json: pos precisa declarar role em kebab-case" in guard.run(repo)


@pytest.mark.parametrize("deployment", [None, "external"])
def test_internal_surface_requires_preview_deployment(repo: Path, deployment: str | None):
    registry = json.loads((repo / "surfaces/registry.json").read_text())
    if deployment is None:
        registry["surfaces"]["kitchensink"].pop("deployment")
    else:
        registry["surfaces"]["kitchensink"]["deployment"] = deployment
    (repo / "surfaces/registry.json").write_text(json.dumps(registry))

    assert "surfaces/registry.json: kitchensink é internal e exige deployment 'preview'" in guard.run(repo)


def test_internal_surface_keeps_technical_gates_without_becoming_operational(repo: Path):
    registry = json.loads((repo / "surfaces/registry.json").read_text())
    kitchensink = registry["surfaces"]["kitchensink"]
    assert kitchensink["kind"] == "internal"
    assert kitchensink["uses_operator_kit"] is True

    contracts = json.loads((repo / "surfaces/contracts.json").read_text())
    contract = contracts["surfaces"]["kitchensink"]
    assert contract["kind"] == "internal"
    assert set(contract["commands"]) == {"unit", "lint", "typecheck", "build"}
    assert contract["capabilities"].get("visual") == "test:visual"
    assert "pwa" not in contract["capabilities"]
    assert guard.run(repo) == []


def test_daily_catalog_customer_supply_stock_and_closing_work_has_a_product_surface():
    registry = json.loads((REPO_ROOT / "surfaces/registry.json").read_text())
    operators = {
        surface_id
        for surface_id, surface in registry["surfaces"].items()
        if surface["kind"] == "operator" and surface["deployment"] == "digitalocean"
    }
    assert operators == {"hub", "pos", "kds", "orders", "production", "marketing", "bi", "purchase"}
    assert registry["surfaces"]["orders"]["role"] == "operations-management"
    assert registry["surfaces"]["purchase"]["role"] == "procurement"

    expected_routes = {
        "catálogo": "surfaces/orders-nuxt/app/pages/catalog.vue",
        "clientes": "surfaces/orders-nuxt/app/pages/customers/index.vue",
        "fornecedores": "surfaces/purchase-nuxt/app/pages/base/suppliers/index.vue",
        "estoque": "surfaces/purchase-nuxt/app/pages/count.vue",
        "fechamento": "surfaces/pos-nuxt/app/pages/session/closing.vue",
    }
    assert {name for name, rel in expected_routes.items() if not (REPO_ROOT / rel).is_file()} == set()


def test_internal_preview_has_an_explicit_quality_job_name(repo: Path):
    edit(
        repo,
        ".github/workflows/surfaces-gate.yml",
        "    name: ${{ matrix.kind == 'internal' && format('Preview interno — {0}', matrix.dir) || matrix.dir }}\n",
        "    name: ${{ matrix.dir }}\n",
    )

    assert guard.run(repo) == [
        ".github/workflows/surfaces-gate.yml (app-quality): o nome precisa distinguir preview internal "
        "com ${{ matrix.kind == 'internal' && format('Preview interno — {0}', matrix.dir) || matrix.dir }}",
    ]


def test_main_exits_nonzero_and_prints_the_file(repo: Path, capsys):
    edit(repo, "Makefile", " bi-nuxt", "")
    assert guard.main(["--root", str(repo)]) == 1
    assert "Makefile (SURFACES): falta o app bi-nuxt" in capsys.readouterr().err
