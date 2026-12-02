"""Nuxt deploy config guardrails: os apps de operador num hostname só, um caminho por app."""

from __future__ import annotations

import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[3]
# A lista vem do registro único; cópia à mão aqui era mais um lugar para esquecer.
REGISTRY = json.loads((ROOT / "surfaces" / "registry.json").read_text())["surfaces"]
SURFACES = tuple(surface["dir"] for surface in REGISTRY.values())
OPERATOR_SURFACES = tuple(
    surface["dir"]
    for surface in REGISTRY.values()
    if surface["kind"] == "operator" and surface.get("deployment") != "preview"
)
DIGITALOCEAN_SURFACES = tuple(
    surface["dir"] for surface in REGISTRY.values() if surface.get("deployment") is None
)
NUXT_RUNTIMES = (*SURFACES, "operator-kit")


def _version_tuple(version: str) -> tuple[int, int, int]:
    major, minor, patch = version.split(".")[:3]
    return int(major), int(minor), int(patch)


def test_operator_surfaces_take_the_base_url_from_the_build():
    """O caminho do app (`/pdv/`) chega pelo `NUXT_APP_BASE_URL` do build; sem ele, a raiz (dev)."""
    for surface in ("pos-nuxt", "kds-nuxt", "hub-nuxt"):
        source = (ROOT / "surfaces" / surface / "nuxt.config.ts").read_text()
        assert 'baseURL: process.env.NUXT_APP_BASE_URL || "/"' in source


def test_each_operator_app_is_built_with_the_path_the_router_mounts():
    """A base é de BUILD (assets, manifesto, service worker) e o roteador a impõe em runtime:
    as duas têm de ser o `path` do app no groups.json, senão o app gera links para onde o
    roteador não o procura."""
    source = (ROOT / "surfaces" / "Dockerfile.operator-group").read_text()
    for apps in _operator_groups().values():
        for app in apps:
            stage = source.split(f"FROM kit AS {app['id']}\n", 1)[1].split("\nFROM ", 1)[0]
            # A tela inicial (o hub) mora na raiz: a base é `/`, não `//`.
            base = "/" if app["path"] == "/" else f"{app['path']}/"
            assert f"NUXT_APP_BASE_URL={base} " in stage, f"{app['surface']} não é construído com {base}"
    assert "output-suite" not in source and "-suite" not in source, "o gêmeo da suíte saiu na virada"


def test_nuxt_lockfiles_use_security_patched_runtime():
    for surface in NUXT_RUNTIMES:
        lock = json.loads((ROOT / "surfaces" / surface / "package-lock.json").read_text())
        version = lock["packages"]["node_modules/nuxt"]["version"]
        assert _version_tuple(version) >= (4, 5, 1), f"{surface} pins vulnerable nuxt {version}"


def test_nuxt_ssr_runtime_imports_resolve_to_compatible_packages():
    for surface in NUXT_RUNTIMES:
        lock = json.loads((ROOT / "surfaces" / surface / "package-lock.json").read_text())
        packages = lock["packages"]
        vue_version = packages["node_modules/vue"]["version"]
        renderer_version = packages["node_modules/@vue/server-renderer"]["version"]
        nostics_version = packages["node_modules/nostics"]["version"]

        assert vue_version == renderer_version, f"{surface} mixes vue {vue_version} with renderer {renderer_version}"
        assert _version_tuple(vue_version) >= (3, 5, 41), f"{surface} pins SSR-incompatible vue {vue_version}"
        assert _version_tuple(nostics_version) >= (1, 2, 0), (
            f"{surface} hoists SSR-incompatible nostics {nostics_version}"
        )


def test_make_surfaces_includes_all_nuxt_apps():
    source = (ROOT / "Makefile").read_text()
    line = next(line for line in source.splitlines() if line.startswith("SURFACES :="))
    for surface in SURFACES:
        assert surface in line


OPERATOR_GROUPS_FILE = ROOT / "surfaces" / "operator-router" / "groups.json"
DEPLOY_SPECS = (
    ROOT / ".do" / "app.alpha-subdomains.yaml",
    ROOT / ".do" / "app.subdomains.yaml",
)


def _operator_groups() -> dict[str, list[dict]]:
    return {name: group["apps"] for name, group in json.loads(OPERATOR_GROUPS_FILE.read_text()).items()}


def _group_of(surface: str) -> str | None:
    for name, apps in _operator_groups().items():
        if any(app["surface"] == surface for app in apps):
            return name
    return None


def _env_map(service: dict) -> dict[str, str]:
    return {entry["key"]: str(entry.get("value") or "") for entry in service.get("envs") or []}


def test_operator_groups_cover_every_operator_surface_exactly_once():
    """Os dois grupos da ADR-030 somam os oito apps de operador — nem um a mais.

    `groups.json` é a lista que o launcher sobe, que o deploy-images.yml lê e que
    este teste confere contra `OPERATOR_SURFACES`. App de operador novo que não entra num
    grupo não teria contêiner; app em dois grupos subiria duas vezes.
    """
    groups = _operator_groups()
    assert set(groups) == {"operator-floor", "operator-office"}
    members = [app["surface"] for apps in groups.values() for app in apps]
    assert sorted(members) == sorted(OPERATOR_SURFACES)
    assert len(members) == len(set(members))
    registry = json.loads((ROOT / "surfaces" / "registry.json").read_text())["surfaces"]
    for name, apps in groups.items():
        assert sorted(app["surface"] for app in apps) == sorted(
            s["dir"] for s in registry.values() if s.get("service") == name
        ), f"{name} diverge do registro de superfícies"
    for apps in groups.values():
        for app in apps:
            assert app["id"] == app["surface"].removesuffix("-nuxt"), (
                f"{app['surface']}: o id (prefixo das envs) tem de ser a tag de sempre"
            )


def test_operator_group_dockerfile_builds_each_app_into_its_group():
    """Cada app tem estágio próprio e é copiado para o estágio do SEU grupo."""
    source = (ROOT / "surfaces" / "Dockerfile.operator-group").read_text()
    stages = {}
    current = None
    for line in source.splitlines():
        if line.startswith("FROM "):
            current = line.split(" AS ")[-1].strip() if " AS " in line else None
            stages[current] = []
        elif current:
            stages[current].append(line)
    assert "FROM ${OPERATOR_GROUP} AS group" in source
    for group, apps in _operator_groups().items():
        assert group in stages, f"Dockerfile sem estágio {group}"
        body = "\n".join(stages[group])
        assert f"ENV OPERATOR_GROUP={group}" in body
        for app in apps:
            assert app["id"] in stages, f"Dockerfile sem estágio de build de {app['surface']}"
            copy = f"COPY --from={app['id']} /repo/surfaces/{app['surface']}/.output ./apps/{app['surface']}/.output"
            assert copy in body, f"{app['surface']} não é copiado para {group}"
        others = [a for g, apps_ in _operator_groups().items() if g != group for a in apps_]
        for app in others:
            assert f"./apps/{app['surface']}/" not in body, f"{app['surface']} vazou para {group}"


def test_alpha_app_platform_spec_routes_all_nuxt_apps():
    """Cada superfície Nuxt é alcançável no spec e servida pela IMAGEM certa.

    Desde 26/08 o deploy é por imagem do DOCR (deploy-images.yml), não por
    buildpack com ``source_dir``. O ``deploy_on_push`` fica DESLIGADO, como no
    spec vivo: o push da tag móvel não vira deploy sozinho; o deploy-images.yml
    cria UM deployment por run, depois de publicar todas as tags. Desde a
    ADR-030 os apps de operador não têm service próprio, e desde a virada (ADR-052)
    moram todos em `sistema.`: o ingress manda o caminho para o service do GRUPO
    (`operator-floor`/`operator-office`, tag de mesmo nome) e o roteador entrega ao
    app. O storefront continua com service e tag próprios.
    """
    import yaml

    spec = yaml.safe_load((ROOT / ".do" / "app.alpha-subdomains.yaml").read_text())
    services = {svc["name"]: svc for svc in spec.get("services") or []}
    suite = sorted(
        (
            ((rule.get("match") or {}).get("path") or {}).get("prefix") or "/",
            rule["component"]["name"],
        )
        for rule in spec["ingress"]["rules"]
        # Regra de redirect (apex → www) não tem component.
        if ((rule.get("match") or {}).get("authority") or {}).get("exact") == "sistema.boulangerie.com.br"
        and rule.get("component")
    )
    suite.sort(key=lambda rule: len(rule[0]), reverse=True)

    def assert_image(name: str, tag: str) -> None:
        assert name in services, f"{name} sem service no spec do alpha"
        image = services[name].get("image") or {}
        assert image.get("registry_type") == "DOCR", f"{name} não deploya por imagem do DOCR"
        assert image.get("repository") == "shopman", f"{name} fora do repositório shopman"
        assert image.get("tag") == tag, f"{name} com tag {image.get('tag')!r}; o deploy-images.yml publica {tag!r}"
        assert (image.get("deploy_on_push") or {}).get("enabled") is not True, (
            f"{name} com deploy_on_push ligado; o vivo tem desligado e quem cria o "
            "deployment é o deploy-images.yml (um por run)"
        )

    assert_image("storefront-nuxt", "storefront")
    for surface in DIGITALOCEAN_SURFACES:
        if surface == "storefront-nuxt":
            continue
        assert surface not in services, f"{surface} voltou a ter service próprio (ADR-030)"
        group = _group_of(surface)
        assert group, f"{surface} fora dos grupos de operador"
        assert_image(group, group)
        app_path = next(app["path"] for app in _operator_groups()[group] if app["surface"] == surface)
        routed = next((name for prefix, name in suite if f"{app_path}/".startswith(prefix.rstrip("/") + "/")), None)
        assert routed == group, f"sistema.boulangerie.com.br{app_path}/ ({surface}) não é roteado para {group}"

    source = (ROOT / ".do" / "app.alpha-subdomains.yaml").read_text()
    assert "'https://sistema.boulangerie.com.br/compras'" in source
    assert "SHOPMAN_PURCHASE_BASE_URL" in source


def test_preview_surfaces_are_isolated_from_operator_deployment():
    for surface in REGISTRY.values():
        if surface.get("deployment") != "preview":
            continue
        assert _group_of(surface["dir"]) is None
        for field in ("service", "subdomain", "path", "base_url_env", "hub_tile"):
            assert surface.get(field) is None
        for spec in DEPLOY_SPECS:
            assert surface["dir"] not in spec.read_text()


def test_internal_surfaces_have_no_operational_deploy_identity():
    groups = OPERATOR_GROUPS_FILE.read_text()
    dockerfile = (ROOT / "surfaces" / "Dockerfile.operator-group").read_text()
    for app_id, surface in REGISTRY.items():
        if surface["kind"] != "internal":
            continue
        assert app_id not in groups
        assert f" AS {app_id}" not in dockerfile
        assert surface["dir"] not in dockerfile
        for spec in DEPLOY_SPECS:
            source = spec.read_text()
            assert app_id not in source
            assert surface["dir"] not in source


def test_operator_group_env_prefixes_name_apps_of_that_group():
    """`<APP>__CHAVE` só com APP do próprio grupo — o launcher recusa o resto no boot.

    Pegar aqui é pegar na CI em vez de no deploy vermelho da DigitalOcean.
    """
    import re

    import yaml

    groups = _operator_groups()
    every_id = {app["id"] for apps in groups.values() for app in apps}
    for path in DEPLOY_SPECS:
        spec = yaml.safe_load(path.read_text())
        services = {svc["name"]: svc for svc in spec.get("services") or []}
        for group, apps in groups.items():
            assert group in services, f"{path.name}: service {group} ausente"
            ids = {app["id"] for app in apps}
            for key in _env_map(services[group]):
                match = re.match(r"^([A-Z][A-Z0-9]*)__(.+)$", key)
                if not match:
                    continue
                app_id = match.group(1).lower()
                assert app_id in every_id, f"{path.name}: {key} tem prefixo que não é app"
                assert app_id in ids, f"{path.name}: {key} é de app fora de {group}"
                assert match.group(2) not in {"PORT", "HOST", "NITRO_PORT", "NITRO_HOST"}
            retired = {"OPERATOR_HOSTS", "OPERATOR_PATHS", "OPERATOR_SUITE_HOSTS", "OPERATOR_SUITE_ENTRY", "OPERATOR_SUITE_OUTPUT"}
            assert not retired & set(_env_map(services[group])), f"{path.name}: {group} com chave que saiu na virada"


def test_operator_groups_report_capacity_as_one_service():
    """`NUXT_OPERATOR_SERVICE_NAME` é do SERVIÇO: sem prefixo, igual ao nome do grupo.

    O medidor de capacidade (#783) lê o contêiner, que é um só para
    todos os filhos. Com prefixo por app (ou ausente), cada processo se
    reportaria com o próprio nome e sairia um alerta por app para o mesmo
    contêiner.
    """
    import yaml

    for path in DEPLOY_SPECS:
        spec = yaml.safe_load(path.read_text())
        services = {svc["name"]: svc for svc in spec.get("services") or []}
        for group in _operator_groups():
            envs = _env_map(services[group])
            assert envs.get("NUXT_OPERATOR_SERVICE_NAME") == group, f"{path.name}: {group} sem nome de serviço"
            per_app = [k for k in envs if k.endswith("__NUXT_OPERATOR_SERVICE_NAME")]
            assert not per_app, f"{path.name}: {group} sobrescreve o nome do serviço por app: {per_app}"


def test_operator_groups_declare_container_size_matching_the_instance():
    """`SHOPMAN_CONTAINER_*` é o tamanho do contêiner para o medidor de capacidade.

    Quando o cgroup não é legível (sandbox do App Platform), o medidor soma os
    processos e precisa saber o limite. Sem prefixo, porque os filhos dividem o
    MESMO contêiner; e igual ao `instance_size_slug`, senão o percentual mente
    assim que alguém trocar o tamanho da instância e esquecer a env.
    """
    import re

    import yaml

    for path in DEPLOY_SPECS:
        spec = yaml.safe_load(path.read_text())
        services = {svc["name"]: svc for svc in spec.get("services") or []}
        for group in _operator_groups():
            service = services[group]
            envs = _env_map(service)
            slug = service["instance_size_slug"]
            match = re.match(r"^apps-[a-z]+-(\d+)vcpu-(\d+(?:\.\d+)?)gb(?:-fixed)?$", slug)
            assert match, f"{path.name}: {group} com instance_size_slug que o teste não sabe ler: {slug}"
            vcpus, gigabytes = int(match.group(1)), float(match.group(2))
            assert envs.get("SHOPMAN_CONTAINER_MEMORY_LIMIT_BYTES") == str(int(gigabytes * 1024**3)), (
                f"{path.name}: {group} ({slug}) declara memória diferente da instância"
            )
            assert envs.get("SHOPMAN_CONTAINER_CPU_CORES") == str(vcpus), (
                f"{path.name}: {group} ({slug}) declara núcleos diferentes da instância"
            )
            per_app = [k for k in envs if re.match(r"^[A-Z][A-Z0-9]*__SHOPMAN_CONTAINER_", k)]
            assert not per_app, f"{path.name}: {group} declara tamanho de contêiner por app: {per_app}"


def test_operator_groups_have_capacity_alerts():
    import yaml

    for path in DEPLOY_SPECS:
        spec = yaml.safe_load(path.read_text())
        services = {svc["name"]: svc for svc in spec.get("services") or []}
        for group in _operator_groups():
            rules = {alert["rule"] for alert in services[group].get("alerts") or []}
            assert {"CPU_UTILIZATION", "MEM_UTILIZATION", "RESTART_COUNT"} <= rules, f"{path.name}: {group} sem alerta"


@pytest.mark.parametrize("spec_name", ["app.alpha-subdomains.yaml", "app.subdomains.yaml"])
def test_platform_probes_are_cheap_liveness_never_dependency_readiness(spec_name):
    """O probe da plataforma pergunta o que é motivo para tirar o componente do ar.

    Ele roda a cada poucos segundos em cada componente. Apontado para `/`, cada Nuxt
    renderizava a shell SSR (a loja pedia a home ao Django); apontado para
    `/health/ready/`, o `web` consultava banco, cache, migrations e fila. A prontidão
    das dependências é pergunta do smoke, não motivo para tirar o componente do ar.

    A exceção medida (13/10/2026, 503 do Admin com instância única): a readiness do
    Django é `/health/database/`, um `SELECT 1` pelo pool do processo e nada mais.
    Liveness segue `/health/live/`, zero banco: banco fora não reinicia contêiner.
    """
    import yaml

    spec = yaml.safe_load((ROOT / ".do" / spec_name).read_text())
    services = {service["name"]: service for service in spec["services"]}

    # O Django roda em dois services (mesma imagem): readiness pelo banco do processo,
    # liveness barata.
    for name in ("web-operator", "web-storefront"):
        web = services[name]
        assert web["health_check"]["http_path"] == "/health/database/", name
        assert web["liveness_health_check"]["http_path"] == "/health/live/", name
    # Desde a ADR-030 os apps de operador são servidos pelo service do GRUPO; o
    # probe dele é o /health/live agregado do roteador (todos os filhos de pé).
    probed = {"storefront-nuxt", *_operator_groups()}
    for name in probed:
        service = services[name]
        assert service["health_check"]["http_path"] == "/health/live", name
        liveness = service.get("liveness_health_check")
        if liveness is not None:
            assert liveness["http_path"] == "/health/live", name
    for name, service in services.items():
        for probe in ("health_check", "liveness_health_check"):
            path = (service.get(probe) or {}).get("http_path", "")
            assert "ready" not in path, f"{name}.{probe} usa readiness: {path}"


def test_every_nuxt_surface_serves_a_liveness_route_without_django():
    kit = ROOT / "surfaces" / "operator-kit" / "server" / "routes" / "health"
    assert (kit / "live.get.ts").is_file()
    assert (kit / "ready.get.ts").is_file()
    storefront = ROOT / "surfaces" / "storefront-nuxt" / "server" / "routes" / "health"
    assert (storefront / "live.get.ts").is_file()
    for surface in OPERATOR_SURFACES:
        config = (ROOT / "surfaces" / surface / "nuxt.config.ts").read_text()
        assert '"../operator-kit"' in config, f"{surface} não recebe /health/live da layer"
        assert not (ROOT / "surfaces" / surface / "server" / "routes" / "health").exists(), (
            f"{surface} sombreia a rota de health da layer com uma cópia local"
        )


def test_bi_cross_surface_links_use_the_deployment_hosts():
    """O B.I. não pode herdar os atalhos localhost do kit no deployment."""
    import yaml

    for path in DEPLOY_SPECS:
        spec = yaml.safe_load(path.read_text())
        office = next(service for service in spec["services"] if service["name"] == "operator-office")
        envs = _env_map(office)
        domain = "boulangerie.com.br" if path.name.startswith("app.alpha") else "STORE_DOMAIN"
        assert envs["BI__NUXT_PUBLIC_PRODUCTION_URL"] == f"https://sistema.{domain}/prod/"
        assert envs["BI__NUXT_PUBLIC_ORDERS_URL"] == f"https://sistema.{domain}/gestor/"
