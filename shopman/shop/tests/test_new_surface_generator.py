"""`make new-surface`: o app nasce registrado em TODO lugar que a trava confere.

O teste que importa é o primeiro: gerar uma superfície numa cópia do repositório e
rodar `scripts/check_surface_registry.py` nela. Se um lugar novo entrar na trava e o
gerador não souber escrever nele, é aqui que reprova — antes de alguém criar um app
de verdade e descobrir na CI.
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


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


guard = _load("check_surface_registry")
generator = _load("new_surface")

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
    "shopman/backstage/permissions.py",
    "shopman/backstage/models/closing.py",
    "surfaces/operator-kit/app-identity.json",
    "docs/reference/operator-component-ledger.json",
    "tools/pwa-gate/check.mjs",
    "README.md",
)
MOLD = (
    "package.json",
    "package-lock.json",
    ".gitignore",
    "tsconfig.json",
    "vitest.config.ts",
    "app/assets/css/tailwind.css",
    "public/robots.txt",
)
ARGS = {
    "name": "loyalty",
    "label": "Fidelidade",
    "role": "loyalty-management",
    "path": "/fidelidade",
    "group": "operator-office",
    "perm": "backstage.view_loyalty",
    "color": "#5b6b2e",
    "symbol": "lucide:heart-handshake",
    "article": "a",
}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for rel in FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / rel, tmp_path / rel)
    for app in (REPO_ROOT / "surfaces").glob("*-nuxt"):
        for name in ("package.json", "nuxt.config.ts") + (MOLD if app.name == generator.MOLD_DEPENDENCIES else ()):
            (tmp_path / "surfaces" / app.name / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(app / name, tmp_path / "surfaces" / app.name / name)
    return tmp_path


def test_a_generated_surface_passes_the_registry_gate(repo: Path):
    assert guard.run(repo) == []
    generator.create(repo, **ARGS)
    assert guard.run(repo) == []


def test_the_generated_app_extends_the_kit_and_locks_on_its_permission(repo: Path):
    generator.create(repo, **ARGS)
    app = repo / "surfaces" / "loyalty-nuxt"
    config = (app / "nuxt.config.ts").read_text()
    shell = (app / "app" / "app.vue").read_text()
    assert 'extends: ["../operator-kit"]' in config
    assert "ssr: true" in config
    assert "operatorSecurityHeaders: true" in config
    assert "operatorUpstreamFailFast: true" in config
    assert 'const OPERATOR_PERM = "backstage.view_loyalty"' in shell
    assert "<OperatorAppRoot>" in shell
    assert "<OperatorRail" not in shell
    assert (app / "tests" / "shell.test.ts").is_file()
    package = json.loads((app / "package.json").read_text())
    assert package["name"] == "loyalty-nuxt"
    registry = json.loads((repo / "surfaces/registry.json").read_text())
    assert registry["surfaces"]["loyalty"]["uses_operator_kit"] is True
    assert registry["surfaces"]["loyalty"]["role"] == "loyalty-management"
    assert registry["surfaces"]["loyalty"]["deployment"] == "digitalocean"
    assert package["scripts"]["dev"] == f"nuxt dev --host 127.0.0.1 --port {registry['surfaces']['loyalty']['dev_port']}"
    contract = json.loads((repo / "surfaces/contracts.json").read_text())
    assert contract["surfaces"]["loyalty"] == {
        "dir": "loyalty-nuxt",
        "kind": "operator",
        "commands": {"unit": "test:unit", "lint": "lint", "typecheck": "typecheck", "build": "build"},
        "capabilities": {"pwa": True},
    }
    ledger = json.loads((repo / "docs/reference/operator-component-ledger.json").read_text())
    generated = next(item for item in ledger["apps"] if item["id"] == "loyalty")
    assert generated["owner"] == "surface:loyalty"
    assert generated["surfaces"] == [
        {
            "id": "home",
            "source_files": ["app/pages/index.vue"],
            "routes": ["/"],
            "variants": ["normal", "loading", "empty", "error"],
            "families": ["action", "navigation", "data-display", "feedback"],
            "status": "pending",
        }
    ]


def test_the_lock_is_the_mold_lock_so_versions_start_aligned(repo: Path):
    generator.create(repo, **ARGS)
    mold = json.loads((repo / "surfaces" / generator.MOLD_DEPENDENCIES / "package-lock.json").read_text())
    lock = json.loads((repo / "surfaces" / "loyalty-nuxt" / "package-lock.json").read_text())
    mold["name"] = mold["packages"][""]["name"] = "loyalty-nuxt"
    assert lock == mold


def test_the_tile_asks_the_same_permission_as_the_app_door(repo: Path):
    """O tile e a porta perguntam `backstage.view_loyalty`; conceder é gesto de Admin, não código."""
    touched = generator.create(repo, **ARGS)
    assert touched.declared_permission is True
    closing = (repo / "shopman/backstage/models/closing.py").read_text()
    assert '("view_loyalty", "Pode usar a Fidelidade no app dedicado"),' in closing
    permissions = (repo / "shopman/backstage/permissions.py").read_text()
    assert "def can_view_loyalty(user) -> bool:" in permissions
    assert 'return is_superuser(user) or user.has_perm("backstage.view_loyalty")' in permissions
    hub = (repo / "shopman/backstage/projections/hub.py").read_text()
    assert '"heart-handshake", "launch", can_view_loyalty),' in hub
    assert "    can_view_bi,\n    can_view_loyalty,\n    is_superuser,\n)" in hub


def test_the_predicate_import_stays_sorted(repo: Path):
    """`can_audit_x` entra no meio da lista, não antes de `is_superuser` (isort reprovaria)."""
    generator.create(repo, **{**ARGS, "perm": "backstage.audit_loyalty"})
    hub = (repo / "shopman/backstage/projections/hub.py").read_text()
    block = hub.split("from shopman.backstage.permissions import (\n", 1)[1].split(")", 1)[0]
    names = [line.strip().rstrip(",") for line in block.splitlines()]
    assert "can_audit_loyalty" in names
    assert names == sorted(names)


def test_an_existing_permission_reuses_its_predicate_and_declares_nothing(repo: Path):
    closing = (repo / "shopman/backstage/models/closing.py").read_text()
    permissions = (repo / "shopman/backstage/permissions.py").read_text()
    touched = generator.create(repo, **{**ARGS, "perm": "backstage.view_bi"})
    assert touched.declared_permission is False
    assert (repo / "shopman/backstage/models/closing.py").read_text() == closing
    assert (repo / "shopman/backstage/permissions.py").read_text() == permissions
    assert '"launch", can_view_bi),' in (repo / "shopman/backstage/projections/hub.py").read_text()
    assert guard.run(repo) == []


def test_dry_run_touches_nothing(repo: Path):
    before = {p: p.read_bytes() for p in repo.rglob("*") if p.is_file()}
    touched = generator.create(repo, **ARGS, dry_run=True).touched
    assert "surfaces/registry.json" in touched
    assert {p: p.read_bytes() for p in repo.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"name": "pos"}, "pos já existe"),
        ({"name": "Loyalty"}, "minúsculas"),
        ({"role": "Loyalty Manager"}, "kebab-case"),
        ({"path": "/pdv"}, "já usado"),
        ({"path": "fidelidade"}, "um nível"),
        ({"group": "operator-everything"}, "use um de"),
        ({"perm": "view_loyalty"}, "<app_label>.<codename>"),
        ({"perm": "loyalty.view_card"}, "só declara"),
        ({"color": "verde"}, "#RRGGBB"),
        ({"symbol": "heart"}, "lucide:<nome>"),
    ],
)
def test_bad_arguments_are_refused_before_writing(repo: Path, override: dict, message: str):
    before = (repo / "surfaces/registry.json").read_text()
    with pytest.raises(generator.SurfaceError, match=message):
        generator.create(repo, **{**ARGS, **override})
    assert (repo / "surfaces/registry.json").read_text() == before


def test_json_writers_preserve_the_hand_formatting():
    """Reescrever o arquivo inteiro não pode virar diff de formatação."""
    for rel in ("surfaces/registry.json", "surfaces/operator-kit/app-identity.json"):
        source = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert generator.dump_json(json.loads(source)) == source, rel
    groups = (REPO_ROOT / "surfaces/operator-router/groups.json").read_text(encoding="utf-8")
    assert generator.dump_groups(json.loads(groups)) == groups
