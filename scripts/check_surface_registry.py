#!/usr/bin/env python
"""Todo lugar que enumera superfícies concorda com `surfaces/registry.json`?

## Por que este guard existe

Uma superfície Nuxt nova precisa entrar em mais de dez lugares do repositório, e
faltar em um não acusa nada. O `purchase-nuxt` nasceu fora do Dependabot e ficou
16 pacotes atrás dos irmãos antes que alguém percebesse; o Marketing e o B.I.
ficaram fora das origens de dev do CSRF até 24/09/2026. Nenhum dos dois quebrou
teste: faltar é silencioso por natureza.

O `surfaces/registry.json` é a tabela única (id, diretório, tipo, porta, serviço,
subdomínio, env da URL, tile da Central). Este script confere cada lugar
inventariado contra ela e, quando algo diverge, diz QUAL ARQUIVO e O QUE falta.
O inventário que originou a lista está no PR #1111.

## O que fica de fora, de propósito

- **O QA de navegador do Omotenashi** (`omotenashi-gate.yml`) roda um recorte de
  cinco apps por escolha, não por esquecimento.
- **O hostname.** O registro anota o subdomínio que existe; o guard só confere que
  os dois specs de `.do/` dizem o mesmo. Escolher hostname é DNS e é do dono.

## Uso

    python scripts/check_surface_registry.py           # falha se houver divergência
    python scripts/check_surface_registry.py --json    # saída para máquina

Precisa de PyYAML (specs da DigitalOcean e workflows são YAML).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = Path("surfaces/registry.json")
KINDS = {"customer", "operator", "internal"}
DEPLOYMENTS = {"digitalocean", "preview", "external"}
FIELDS = {
    "dir", "kind", "role", "deployment", "uses_operator_kit", "dev_port",
    "service", "subdomain", "path", "base_url_env", "hub_tile",
}
# O roteamento por Host e o gêmeo da suíte saíram na virada (ADR-052, 01/12/2026);
# o roteador recusa o boot com qualquer uma delas.
RETIRED_ROUTER_KEYS = ("OPERATOR_HOSTS", "OPERATOR_PATHS", "OPERATOR_SUITE_HOSTS", "OPERATOR_SUITE_ENTRY", "OPERATOR_SUITE_OUTPUT")
# Um nível (`/pdv`), ou a raiz (`/`): a tela inicial do sistema (ADR-052).
APP_PATH = re.compile(r"/(?:[a-z][a-z0-9-]*)?")
OPTIONAL_FIELDS = {"ready_path"}
DEPLOY_SPECS = (Path(".do/app.subdomains.yaml"), Path(".do/app.alpha-subdomains.yaml"))
INTERNAL_PREVIEW_JOB_NAME = (
    "${{ matrix.kind == 'internal' && format('Preview interno — {0}', matrix.dir) || matrix.dir }}"
)


@dataclass(frozen=True)
class Surface:
    id: str
    dir: str
    kind: str
    role: str
    deployment: str
    uses_operator_kit: bool
    dev_port: int
    service: str | None
    subdomain: str | None
    path: str | None
    base_url_env: str | None
    hub_tile: str | None
    ready_path: str | None = None

    @property
    def is_operator(self) -> bool:
        return self.kind == "operator"

    @property
    def is_operator_kit_consumer(self) -> bool:
        return self.uses_operator_kit

    @property
    def is_deployed(self) -> bool:
        return self.deployment != "preview"

    @property
    def is_digitalocean_deployed(self) -> bool:
        return self.deployment == "digitalocean"


class Registry:
    def __init__(self, root: Path):
        self.root = root
        raw = json.loads((root / REGISTRY).read_text(encoding="utf-8"))
        self.raw = raw
        self.groups: dict[str, str] = raw.get("operator_groups") or {}
        self.operator_host: str | None = raw.get("operator_host")
        # Campo a mais ou a menos não derruba a leitura: quem acusa é `check_registry_shape`.
        self.surfaces = [
            Surface(id=key, **{f: value.get(f) for f in FIELDS | OPTIONAL_FIELDS})
            for key, value in (raw.get("surfaces") or {}).items()
        ]

    @property
    def operators(self) -> list[Surface]:
        return [s for s in self.surfaces if s.is_operator]

    @property
    def deployed_surfaces(self) -> list[Surface]:
        return [s for s in self.surfaces if s.is_deployed]

    @property
    def digitalocean_surfaces(self) -> list[Surface]:
        return [s for s in self.surfaces if s.is_digitalocean_deployed]

    @property
    def deployed_operators(self) -> list[Surface]:
        return [s for s in self.operators if s.is_deployed]

    def read(self, path: Path | str) -> str:
        return (self.root / path).read_text(encoding="utf-8")

    def yaml(self, path: Path | str):
        return yaml.safe_load(self.read(path))


def _diff(where: str, what: str, expected: set, actual: set) -> list[str]:
    errors = []
    for item in sorted(expected - actual, key=str):
        errors.append(f"{where}: falta {what} {item}")
    for item in sorted(actual - expected, key=str):
        errors.append(f"{where}: {what} {item} não está em {REGISTRY}")
    return errors


# ── o próprio registro ──────────────────────────────────────────────────────


def check_registry_shape(reg: Registry) -> list[str]:
    where = str(REGISTRY)
    errors = []
    for key, value in (reg.raw.get("surfaces") or {}).items():
        missing = FIELDS - set(value)
        extra = set(value) - FIELDS - OPTIONAL_FIELDS
        if missing:
            errors.append(f"{where}: {key} sem {sorted(missing)}")
        if extra:
            errors.append(f"{where}: {key} com campo desconhecido {sorted(extra)}")
    for s in reg.surfaces:
        if s.deployment not in DEPLOYMENTS:
            errors.append(f"{where}: {s.id} com deployment {s.deployment!r} (use {sorted(DEPLOYMENTS)})")
        if s.kind not in KINDS:
            errors.append(f"{where}: {s.id} com kind {s.kind!r} (use {sorted(KINDS)})")
        if not isinstance(s.role, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", s.role):
            errors.append(f"{where}: {s.id} precisa declarar role em kebab-case")
        if not isinstance(s.uses_operator_kit, bool):
            errors.append(f"{where}: {s.id} precisa declarar uses_operator_kit como booleano")
        if s.kind == "internal" and s.deployment != "preview":
            errors.append(f"{where}: {s.id} é internal e exige deployment 'preview'")
        if s.deployment == "preview" and s.kind != "internal":
            errors.append(f"{where}: {s.id} é preview e exige kind 'internal'")
        if s.dir != f"{s.id}-nuxt":
            errors.append(f"{where}: {s.id} mora em {s.dir}; o diretório é sempre <id>-nuxt")
        if s.is_operator and s.is_deployed and s.service not in reg.groups:
            errors.append(f"{where}: {s.id} é de operador e o serviço {s.service!r} não é um grupo")
        if s.is_operator and s.is_deployed and not (isinstance(s.path, str) and APP_PATH.fullmatch(s.path)):
            errors.append(f"{where}: {s.id} é de operador e precisa de path de um nível (ex.: /pdv) ou da raiz (/)")
        if s.is_operator and s.subdomain:
            errors.append(f"{where}: {s.id} é de operador e mora em {reg.operator_host}.<zona>{s.path or ''}, sem subdomínio")
        if not s.is_operator and s.path:
            errors.append(f"{where}: {s.id} não é de operador e não tem path no hostname dos operadores")
    roots = sorted(s.id for s in reg.surfaces if s.is_operator and s.path == "/")
    if len(roots) > 1:
        errors.append(f"{where}: a raiz de {reg.operator_host}. é de um app só (a tela inicial); estão nela {', '.join(roots)}")
        if not s.is_deployed and any((s.service, s.subdomain, s.path, s.base_url_env, s.hub_tile)):
            errors.append(f"{where}: {s.id} é preview e não pode declarar service, subdomain, path, base_url_env ou hub_tile")
        if s.deployment == "external" and (s.service or s.base_url_env or s.hub_tile or not s.subdomain):
            errors.append(
                f"{where}: {s.id} é externo e exige subdomain, sem service, base_url_env ou hub_tile"
            )
        if s.deployment == "digitalocean" and not s.service:
            errors.append(f"{where}: {s.id} usa DigitalOcean e exige service")
    if reg.operators and not reg.operator_host:
        errors.append(f"{where}: falta operator_host (o rótulo do hostname dos apps de operador)")
    for field in ("dev_port", "subdomain", "path", "base_url_env", "hub_tile"):
        values = [getattr(s, field) for s in reg.surfaces if getattr(s, field) is not None]
        for value in sorted({v for v in values if values.count(v) > 1}, key=str):
            errors.append(f"{where}: {field} {value!r} repetido")
    return errors


def check_directories(reg: Registry) -> list[str]:
    on_disk = {p.name for p in (reg.root / "surfaces").iterdir() if p.is_dir() and p.name.endswith("-nuxt")}
    return _diff("surfaces/", "o diretório", {s.dir for s in reg.surfaces}, on_disk)


# ── cadência, teste e comandos ──────────────────────────────────────────────


def check_dependabot(reg: Registry) -> list[str]:
    where = ".github/dependabot.yml"
    dirs: set[str] = set()
    for update in reg.yaml(where).get("updates") or []:
        if update.get("package-ecosystem") != "npm":
            continue
        for d in update.get("directories") or [update.get("directory")]:
            if d and d.startswith("/surfaces/"):
                dirs.add(d.removeprefix("/surfaces/"))
    expected = {s.dir for s in reg.surfaces} | {"operator-kit"}
    actual = {d for d in dirs if d.endswith("-nuxt") or d == "operator-kit"}
    return _diff(where, "o diretório npm", expected, actual)


def check_surfaces_gate(reg: Registry) -> list[str]:
    where = ".github/workflows/surfaces-gate.yml"
    contract_where = "surfaces/contracts.json"
    contracts = json.loads(reg.read(contract_where)).get("surfaces") or {}
    errors = []
    quality = {value.get("dir") for value in contracts.values()}
    errors += _diff(
        f"{contract_where} (quality)",
        "o app",
        {s.dir for s in reg.surfaces} | {"operator-kit"},
        quality,
    )
    pwa = {
        (key, value.get("dir"))
        for key, value in contracts.items()
        if (value.get("capabilities") or {}).get("pwa")
    }
    errors += _diff(
        f"{contract_where} (pwa)",
        "a entrada",
        {(s.id, s.dir) for s in reg.surfaces if s.kind != "internal"},
        pwa,
    )
    workflow = reg.read(where)
    app_quality_match = re.search(
        r"(?ms)^  app-quality:\n(?P<body>.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)",
        workflow,
    )
    app_quality = app_quality_match.group("body") if app_quality_match else ""
    if f"    name: {INTERNAL_PREVIEW_JOB_NAME}\n" not in app_quality:
        errors.append(
            f"{where} (app-quality): o nome precisa distinguir preview internal com {INTERNAL_PREVIEW_JOB_NAME}"
        )
    for job, output in (("app-quality", "quality"), ("pwa-quality", "pwa")):
        marker = f"fromJSON(needs.surface-contract.outputs.{output})"
        if marker not in workflow:
            errors.append(f"{where} ({job}): matriz não vem do contrato ({marker})")
    return errors


def check_makefile(reg: Registry) -> list[str]:
    line = next((ln for ln in reg.read("Makefile").splitlines() if ln.startswith("SURFACES :=")), "")
    return _diff("Makefile (SURFACES)", "o app", {s.dir for s in reg.surfaces}, set(line.split(":=", 1)[-1].split()))


def check_dev_ports(reg: Registry) -> list[str]:
    errors = []
    for s in reg.surfaces:
        where = f"surfaces/{s.dir}/package.json"
        path = reg.root / where
        if not path.is_file():
            continue  # check_directories já acusa
        dev = json.loads(path.read_text(encoding="utf-8")).get("scripts", {}).get("dev", "")
        match = re.search(r"--port\s+(\d+)", dev)
        if not match or int(match.group(1)) != s.dev_port:
            errors.append(f"{where}: `npm run dev` deveria usar --port {s.dev_port} (tem {dev!r})")
    return errors


def check_layer(reg: Registry) -> list[str]:
    errors = []
    for s in reg.surfaces:
        where = f"surfaces/{s.dir}/nuxt.config.ts"
        path = reg.root / where
        if not path.is_file():
            continue
        extends = '"../operator-kit"' in path.read_text(encoding="utf-8")
        if s.is_operator_kit_consumer and not extends:
            errors.append(f"{where}: uses_operator_kit=true, mas não estende ../operator-kit")
        if not s.is_operator_kit_consumer and extends:
            errors.append(f"{where}: uses_operator_kit=false, mas estende ../operator-kit")
    return errors


# ── deploy ──────────────────────────────────────────────────────────────────


def check_operator_groups(reg: Registry) -> list[str]:
    where = "surfaces/operator-router/groups.json"
    groups = json.loads(reg.read(where))
    errors = _diff(where, "o grupo", set(reg.groups), set(groups))
    for name, group in groups.items():
        if name in reg.groups and group.get("description") != reg.groups[name]:
            errors.append(f"{where}: descrição de {name} diverge de {REGISTRY}")
        members = {(app["id"], app["surface"], app.get("path"), app.get("readyPath")) for app in group.get("apps") or []}
        expected = {(s.id, s.dir, s.path, s.ready_path) for s in reg.deployed_operators if s.service == name}
        errors += _diff(f"{where} ({name})", "o app", expected, members)
    return errors


def app_base(path: str | None) -> str:
    """A base do build (`NUXT_APP_BASE_URL`): `/pdv` → `/pdv/`; a raiz fica `/`."""
    return "/" if path == "/" else f"{path}/"


def check_operator_dockerfile(reg: Registry) -> list[str]:
    where = "surfaces/Dockerfile.operator-group"
    source = reg.read(where)
    errors = []
    for s in reg.deployed_operators:
        if not re.search(rf"^FROM kit AS {re.escape(s.id)}$", source, re.M):
            errors.append(f"{where}: falta o estágio `FROM kit AS {s.id}`")
        if f"NUXT_APP_BASE_URL={app_base(s.path)} " not in source:
            errors.append(f"{where}: o estágio {s.id} não constrói com NUXT_APP_BASE_URL={app_base(s.path)}")
        copy = f"COPY --from={s.id} /repo/surfaces/{s.dir}/.output ./apps/{s.dir}/.output"
        if copy not in source:
            errors.append(f"{where}: falta `{copy}` no estágio {s.service}")
    for group in reg.groups:
        if f"FROM runtime AS {group}" not in source:
            errors.append(f"{where}: falta o estágio `FROM runtime AS {group}`")
    return errors


def _env_map(entries) -> dict[str, str]:
    return {e["key"]: str(e.get("value") or "") for e in entries or []}


def check_deploy_spec(reg: Registry, path: Path) -> list[str]:
    where = str(path)
    spec = reg.yaml(path)
    services = {svc["name"]: svc for svc in spec.get("services") or []}
    rules = [r for r in (spec.get("ingress") or {}).get("rules") or [] if r.get("component")]
    by_host = {
        (r.get("match") or {}).get("authority", {}).get("exact"): r["component"]["name"]
        for r in rules
        if (r.get("match") or {}).get("authority")
    }
    envs = _env_map(spec.get("envs"))
    for svc in services.values():
        envs.update(_env_map(svc.get("envs")))
    errors = []

    domain = next((h.split(".", 1)[1] for h in by_host if h and h.startswith("api.")), None)
    if domain is None:
        return [f"{where}: sem host `api.` no ingress; não sei qual é o domínio da loja"]

    suite_host = f"{reg.operator_host}.{domain}"
    # Regras do hostname dos operadores, do caminho mais longo para o mais curto: é como
    # o ingress da DO escolhe entre prefixos do mesmo host.
    suite_rules = sorted(
        (
            ((r.get("match") or {}).get("path") or {}).get("prefix") or "/",
            r["component"]["name"],
            bool(r["component"].get("preserve_path_prefix")),
        )
        for r in rules
        if ((r.get("match") or {}).get("authority") or {}).get("exact") == suite_host
    )
    suite_rules.sort(key=lambda rule: len(rule[0]), reverse=True)

    def suite_component(path: str):
        return next(((name, keep) for prefix, name, keep in suite_rules if path == prefix or path.startswith(prefix.rstrip("/") + "/")), (None, False))

    for s in reg.digitalocean_surfaces:
        if s.service not in services:
            errors.append(f"{where}: falta o service {s.service} (de {s.id})")
        if s.is_operator:
            base = app_base(s.path)
            component, keep = suite_component(base)
            if component != s.service:
                errors.append(f"{where}: {suite_host}{base} deveria ir para {s.service} (vai para {component})")
            elif not keep:
                errors.append(f"{where}: a regra de {suite_host}{base} precisa de preserve_path_prefix (o app espera o caminho inteiro)")
        elif s.subdomain:
            host = f"{s.subdomain}.{domain}"
            if by_host.get(host) != s.service:
                errors.append(
                    f"{where}: o ingress de {host} deveria ir para {s.service} (vai para {by_host.get(host)})"
                )
        if s.base_url_env:
            expected_url = f"https://{suite_host}{s.path}" if s.is_operator else (f"https://{s.subdomain}.{domain}" if s.subdomain else None)
            if s.base_url_env not in envs:
                errors.append(f"{where}: falta a env {s.base_url_env}")
            elif expected_url and envs[s.base_url_env] != expected_url:
                errors.append(f"{where}: {s.base_url_env}={envs[s.base_url_env]!r}, e o app mora em {expected_url}")

    for group in reg.groups:
        if group not in services:
            continue
        stale = sorted(set(RETIRED_ROUTER_KEYS) & set(_env_map(services[group].get("envs"))))
        if stale:
            errors.append(f"{where}: {group} ainda tem {', '.join(stale)}; saíram na virada (o caminho mora no groups.json)")

    # Grupo servido fora do hostname dos operadores, ou caminho que nenhum app tem.
    known_paths = {s.path for s in reg.deployed_operators} | {"/"}
    for rule in rules:
        component = rule["component"]["name"]
        host = ((rule.get("match") or {}).get("authority") or {}).get("exact")
        prefix = ((rule.get("match") or {}).get("path") or {}).get("prefix") or "/"
        if component in reg.groups and host != suite_host:
            errors.append(f"{where}: {host} vai para {component}; app de operador só mora em {suite_host}")
        if host == suite_host and prefix not in known_paths:
            errors.append(f"{where}: {suite_host}{prefix} não é caminho de app nenhum do registro")
    return errors


# ── Django ──────────────────────────────────────────────────────────────────


def _dict_block(source: str, name: str) -> str:
    match = re.search(rf"^{re.escape(name)}\b[^=]*=\s*\{{(.*?)^\}}", source, re.M | re.S)
    return match.group(1) if match else ""


def check_django_settings(reg: Registry) -> list[str]:
    where = "config/settings.py"
    source = reg.read(where)
    errors = []
    origins = "".join(re.findall(r"^\s*CSRF_TRUSTED_ORIGINS \+= \[(.*?)^\s*\]", source, re.M | re.S))
    # Superfícies externas não chamam endpoints autenticados do Django no
    # navegador. Incluí-las aqui aumentaria a confiança do backend sem uso: o
    # Status consulta apenas health checks públicos a partir do Worker isolado.
    django_browser_surfaces = [s for s in reg.surfaces if s.deployment != "external"]
    for host in ("localhost", "127.0.0.1"):
        ports = {int(p) for p in re.findall(rf'"http://{re.escape(host)}:(\d+)"', origins)}
        errors += _diff(
            f"{where} (CSRF_TRUSTED_ORIGINS, {host})",
            "a porta de dev",
            {s.dev_port for s in django_browser_surfaces},
            ports,
        )
    for s in reg.surfaces:
        if s.base_url_env and not re.search(rf"^{s.base_url_env}\s*=", source, re.M):
            errors.append(f"{where}: falta `{s.base_url_env} = ...`")
    block = _dict_block(source, "SHOPMAN_SURFACE_URLS")
    tiles = set(re.findall(r'"(\w+)":\s*(SHOPMAN_\w+_BASE_URL)', block))
    expected = {(s.hub_tile, s.base_url_env) for s in reg.surfaces if s.hub_tile}
    errors += _diff(f"{where} (SHOPMAN_SURFACE_URLS)", "o tile", expected, tiles)
    return errors


def check_hub_projection(reg: Registry) -> list[str]:
    where = "shopman/backstage/projections/hub.py"
    source = reg.read(where)
    block = _dict_block(source, "DEV_SURFACE_URLS")
    urls = {(tile, int(port)) for tile, port in re.findall(r'"(\w+)":\s*"http://127\.0\.0\.1:(\d+)/"', block)}
    errors = _diff(
        f"{where} (DEV_SURFACE_URLS)", "o tile", {(s.hub_tile, s.dev_port) for s in reg.surfaces if s.hub_tile}, urls
    )
    specs = set(re.findall(r'_AppSpec\("(\w+)"', source))
    for s in reg.surfaces:
        if s.hub_tile and s.hub_tile not in specs:
            errors.append(f'{where}: falta o `_AppSpec("{s.hub_tile}", ...)` de {s.id}')
    return errors


# ── operator-kit ────────────────────────────────────────────────────────────


def check_app_identity(reg: Registry) -> list[str]:
    where = "surfaces/operator-kit/app-identity.json"
    apps = set(json.loads(reg.read(where)).get("apps") or {})
    return _diff(where, "a identidade do app", {s.id for s in reg.surfaces if s.is_operator_kit_consumer}, apps)


def check_pwa_gate(reg: Registry) -> list[str]:
    where = "tools/pwa-gate/check.mjs"
    match = re.search(r"^const profiles = \{(.*?)^\}", reg.read(where), re.M | re.S)
    profiles = set(re.findall(r"^  (\w+): ", match.group(1) if match else "", re.M))
    return _diff(f"{where} (profiles)", "o perfil", {s.id for s in reg.surfaces}, profiles)


# ── documentação ────────────────────────────────────────────────────────────


def check_docs_tree(reg: Registry) -> list[str]:
    errors = []
    for where in ("README.md",):  # a árvore mora só no README; o CLAUDE.md aponta para ela
        lines = reg.read(where).splitlines()
        for s in reg.surfaces:
            line = next((ln for ln in lines if re.search(rf"[├└]── {re.escape(s.dir)}/", ln)), None)
            if line is None:
                errors.append(f"{where}: a árvore de surfaces/ não lista {s.dir}/")
            elif f":{s.dev_port}" not in line:
                errors.append(f"{where}: a linha de {s.dir}/ não diz a porta :{s.dev_port}")
    return errors


CHECKS = (
    check_registry_shape,
    check_directories,
    check_dependabot,
    check_surfaces_gate,
    check_makefile,
    check_dev_ports,
    check_layer,
    check_operator_groups,
    check_operator_dockerfile,
    *(lambda reg, p=p: check_deploy_spec(reg, p) for p in DEPLOY_SPECS),
    check_django_settings,
    check_hub_projection,
    check_app_identity,
    check_pwa_gate,
    check_docs_tree,
)


def run(root: Path = ROOT) -> list[str]:
    reg = Registry(root)
    errors: list[str] = []
    for check in CHECKS:
        try:
            errors += check(reg)
        except FileNotFoundError as exc:
            errors.append(f"{Path(exc.filename).relative_to(root) if exc.filename else '?'}: arquivo não existe")
        except (KeyError, TypeError) as exc:
            errors.append(f"{getattr(check, '__name__', 'check')}: estrutura inesperada ({exc!r})")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    errors = run(Path(args.root))
    if args.json:
        print(json.dumps({"errors": errors}, ensure_ascii=False, indent=2))
    elif errors:
        print(f"✗ {len(errors)} lugar(es) discordam de {REGISTRY}:\n", file=sys.stderr)
        for error in errors:
            print(f"  {error}", file=sys.stderr)
        print(f"\nA tabela é {REGISTRY}; o que diverge dela é o arquivo apontado.", file=sys.stderr)
    else:
        print(f"✓ todos os lugares concordam com {REGISTRY}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
