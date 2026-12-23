"""O drift-check enxerga domínio e ingress, e sabe o que é diferença de propósito.

O script nasceu (PR #546) olhando só env, e por isso deu "OK" enquanto o
arquivo trazia um domínio **morto** como PRIMARY e deixava de fora um domínio
**vivo**. `doctl apps update --spec` não faz merge em nenhuma seção: domínio e
regra de ingress somem com o mesmo silêncio que uma env.

O outro lado é o ruído. Duas chaves existem no arquivo e não no vivo de
propósito — `FOCUS_NFE_ENVIRONMENT` e `SENTRY_DSN` —, e um relatório que nunca
fecha limpo deixa de ser lido. Elas são **declaradas** como esperadas, com a
razão junto; o que não está declarado continua acusando.

⚠️ A allowlist de "só no arquivo" só vale para o lado "nasceriam". Na direção
que apaga (existe no vivo, não no arquivo) a declaração é outra, por chave, e
este arquivo prova que uma não cobre a outra.

Terceiro caso: a chave existe dos dois lados com valores diferentes de
propósito. A declaração prende os DOIS valores: qualquer outro par continua
acusando. Como o arquivo ganha no ``apps update``, a declaração é uma mudança no
vivo, e só entra aprovada (DEV-2026-1375; o sync do Merchant, DEV-2026-1380).

O script vive fora da árvore do pacote, então é carregado por caminho.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_do_spec_drift.py"
_spec = importlib.util.spec_from_file_location("check_do_spec_drift", _SCRIPT)
drift = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drift)


def _env(key: str, value: str | None = None, *, secret: bool = False) -> dict:
    entry: dict = {"key": key, "scope": "RUN_TIME", "type": "SECRET" if secret else "GENERAL"}
    if value is not None:
        entry["value"] = value
    return entry


def _rule(component: str, host: str | None = None) -> dict:
    match: dict = {"path": {"prefix": "/"}}
    if host:
        match["authority"] = {"exact": host}
    return {"component": {"name": component}, "match": match}


# ---------------------------------------------------------------------------
# Diferença declarada como esperada
# ---------------------------------------------------------------------------


def test_expected_only_versioned_key_is_not_drift():
    problems, expected = drift.compare(
        {},
        {"FOCUS_NFE_ENVIRONMENT": _env("FOCUS_NFE_ENVIRONMENT", "homologacao")},
        label="envs de app",
        expected_only_versioned=drift.EXPECTED_ONLY_VERSIONED,
    )
    assert problems == []
    assert len(expected) == 1
    assert "FOCUS_NFE_ENVIRONMENT" in expected[0]
    # A razão viaja junto com a linha: quem confere não precisa abrir o script.
    assert "homologacao" in expected[0]


def test_machine_envs_born_from_the_file_are_declared_and_the_switch_is_not():
    """As envs da Machine que só o arquivo tem são diferença declarada; o adapter não.

    As quatro GENERAL repetem o padrão do settings.py e as quatro SECRET vêm sem valor.
    ``SHOPMAN_COURIER_ADAPTER`` não é declarada: ela liga o despacho, então arquivo
    e vivo têm que concordar nela, e qualquer lado sozinho acusa.
    """
    versioned = {
        key: _env(key, value, secret=value is None)
        for key, value in (
            ("MACHINE_API_BASE", "https://api.taximachine.com.br/api/integracao"),
            ("MACHINE_DETAILS_BASE", "https://api.taximachine.com.br/api/integracao/v1"),
            ("MACHINE_FORMA_PAGAMENTO", "F"),
            ("MACHINE_TIMEOUT", "15"),
            ("MACHINE_API_USER", None),
            ("MACHINE_API_PASSWORD", None),
            ("MACHINE_API_KEY", None),
            ("MACHINE_WEBHOOK_TOKEN", None),
        )
    }
    problems, expected = drift.compare(
        {}, versioned, label="envs de app", expected_only_versioned=drift.EXPECTED_ONLY_VERSIONED
    )
    assert problems == []
    assert len(expected) == 8
    assert any("MACHINE_DETAILS_BASE" in line and "/api/integracao/v1" in line for line in expected)

    armed = {"SHOPMAN_COURIER_ADAPTER": _env("SHOPMAN_COURIER_ADAPTER", "shopman.shop.adapters.courier_machine")}
    problems, _ = drift.compare(
        {}, armed, label="envs de app", expected_only_versioned=drift.EXPECTED_ONLY_VERSIONED
    )
    assert any("SHOPMAN_COURIER_ADAPTER" in line for line in problems)


def test_undeclared_only_versioned_key_still_reports():
    problems, expected = drift.compare(
        {},
        {"NOVA_ENV": _env("NOVA_ENV", "x")},
        label="envs de app",
        expected_only_versioned=drift.EXPECTED_ONLY_VERSIONED,
    )
    assert expected == []
    assert any("NOVA_ENV" in line for line in problems)


def test_allowlist_never_covers_the_direction_that_deletes():
    """A mesma chave, do lado do vivo, continua sendo SUMIRIA."""
    problems, expected = drift.compare(
        {"SENTRY_DSN": _env("SENTRY_DSN", secret=True)},
        {},
        label="envs de app",
        expected_only_versioned=drift.EXPECTED_ONLY_VERSIONED,
    )
    assert expected == []
    assert any("SUMIRIAM" in line for line in problems)
    assert any("SENTRY_DSN" in line for line in problems)


# ---------------------------------------------------------------------------
# Divergência de valor declarada, e remoção declarada
# ---------------------------------------------------------------------------


def _compare_app_envs(live: dict, versioned: dict):
    return drift.compare(
        live,
        versioned,
        label="envs de app",
        expected_only_versioned=drift.EXPECTED_ONLY_VERSIONED,
        expected_only_live=drift.EXPECTED_ONLY_LIVE,
        expected_value_divergence=drift.EXPECTED_VALUE_DIVERGENCE,
    )


#: Uma divergência declarada de exemplo: os casos abaixo provam o mecanismo, não uma chave real.
_DECLARED_FLAG = "FLAG_DECLARADA"
_DECLARED_DIVERGENCE = {_DECLARED_FLAG: ("true", "false", "exemplo de divergência aprovada")}


def _compare_with_declared(live: dict, versioned: dict):
    return drift.compare(live, versioned, label="envs de app", expected_value_divergence=_DECLARED_DIVERGENCE)


def test_declared_value_divergence_is_not_drift():
    key = _DECLARED_FLAG
    problems, expected = _compare_with_declared({key: _env(key, "true")}, {key: _env(key, "false")})
    assert problems == []
    assert len(expected) == 1
    assert key in expected[0]


def test_undeclared_value_divergence_still_reports():
    """Sem esta prova, a declaração viraria um jeito de calar drift."""
    problems, expected = _compare_app_envs(
        {"SHOPMAN_MARKETING_MEDIA_HOSTS": _env("SHOPMAN_MARKETING_MEDIA_HOSTS", "a.example")},
        {"SHOPMAN_MARKETING_MEDIA_HOSTS": _env("SHOPMAN_MARKETING_MEDIA_HOSTS", "b.example")},
    )
    assert expected == []
    assert any("SHOPMAN_MARKETING_MEDIA_HOSTS" in line and "`value` diverge" in line for line in problems)


@pytest.mark.parametrize(
    ("live_value", "versioned_value"),
    [
        ("false", "true"),  # o par invertido não é o declarado
        ("yes", "false"),  # o vivo mudou para um valor que ninguém declarou
    ],
)
def test_declared_key_with_another_value_pair_still_reports(live_value, versioned_value):
    key = _DECLARED_FLAG
    problems, expected = _compare_with_declared({key: _env(key, live_value)}, {key: _env(key, versioned_value)})
    assert expected == []
    assert any(key in line and "`value` diverge" in line for line in problems)


def test_declared_value_divergence_does_not_hide_scope_divergence():
    key = _DECLARED_FLAG
    live_entry = _env(key, "true")
    live_entry["scope"] = "RUN_AND_BUILD_TIME"
    problems, _ = _compare_with_declared({key: live_entry}, {key: _env(key, "false")})
    assert any(key in line and "`scope` diverge" in line for line in problems)


def test_declared_removal_from_the_live_app_is_not_drift():
    key = "FLAG_QUE_SAIU"
    problems, expected = drift.compare(
        {key: _env(key, "true")},
        {},
        label="envs de app",
        expected_only_live={key: "saiu do arquivo; nenhum código lê"},
    )
    assert problems == []
    assert len(expected) == 1
    assert key in expected[0]
    assert "nenhum código lê" in expected[0]


def test_ghost_flag_is_no_longer_declared_after_leaving_the_live_app():
    """Removida do vivo em 30/09/2026; se voltar ao painel, tem de acusar."""
    key = "SHOPMAN_REQUIRE_ACTIVE_OPERATOR"
    problems, expected = _compare_app_envs({key: _env(key, "true")}, {})
    assert expected == []
    assert any("SUMIRIAM" in line for line in problems)


def test_undeclared_key_only_in_the_live_app_still_deletes():
    problems, expected = _compare_app_envs({"EMAIL_HOST": _env("EMAIL_HOST", "smtp.x")}, {})
    assert expected == []
    assert any("SUMIRIAM" in line for line in problems)
    assert any("EMAIL_HOST" in line for line in problems)


# ---------------------------------------------------------------------------
# Valor de segredo
# ---------------------------------------------------------------------------


def test_secret_value_is_never_compared_nor_printed():
    problems, _ = drift.compare(
        {"EMAIL_HOST_PASSWORD": _env("EMAIL_HOST_PASSWORD", "EV[1:cifrado:blob]", secret=True)},
        {"EMAIL_HOST_PASSWORD": _env("EMAIL_HOST_PASSWORD", secret=True)},
        label="envs de app",
    )
    assert problems == []


# ---------------------------------------------------------------------------
# Domínios
# ---------------------------------------------------------------------------


def test_domain_only_in_the_live_app_is_reported_as_deleting():
    live = {"domains": [{"domain": "backup.boulangerie.com.br", "type": "ALIAS", "zone": "b"}]}
    problems = drift.compare_plain(
        drift.domain_index(live), drift.domain_index({}), label="domínios", unit="hostnames"
    )
    assert any("SUMIRIAM" in line for line in problems)
    assert any("backup.boulangerie.com.br" in line for line in problems)


def test_dead_domain_only_in_the_file_is_reported_as_being_born():
    versioned = {"domains": [{"domain": "alpha.nelsonboulangerie.com.br", "type": "PRIMARY"}]}
    problems = drift.compare_plain(
        drift.domain_index({}),
        drift.domain_index(versioned),
        label="domínios",
        unit="hostnames",
    )
    assert any("nasceriam" in line for line in problems)
    assert any("alpha.nelsonboulangerie.com.br" in line for line in problems)


def test_primary_moving_between_hosts_is_a_divergence():
    live = {"domains": [{"domain": "menu.x.br", "type": "PRIMARY", "zone": "x.br"}]}
    versioned = {"domains": [{"domain": "menu.x.br", "type": "ALIAS", "zone": "x.br"}]}
    problems = drift.compare_plain(
        drift.domain_index(live),
        drift.domain_index(versioned),
        label="domínios",
        unit="hostnames",
    )
    assert any("PRIMARY" in line and "ALIAS" in line for line in problems)


# ---------------------------------------------------------------------------
# Ingress
# ---------------------------------------------------------------------------


def test_ingress_rule_serving_another_component_is_a_divergence():
    live = {"ingress": {"rules": [_rule("web", "backup.b.br")]}}
    versioned = {"ingress": {"rules": [_rule("storefront-nuxt", "backup.b.br")]}}
    problems = drift.compare_plain(
        drift.ingress_index(live), drift.ingress_index(versioned), label="ingress", unit="regras"
    )
    assert any("web" in line and "storefront-nuxt" in line for line in problems)


def test_ingress_is_compared_as_a_set_not_as_an_ordered_list():
    """O painel acrescenta regra no fim; o arquivo agrupa por leitura.

    Se a ordem contasse, todo ciclo de conferência acusaria uma diferença que
    não muda roteamento nenhum — e o relatório perderia a autoridade que só tem
    enquanto não mente.
    """
    rules = [_rule("web", "api.b.br"), _rule("pos-nuxt", "pdv.b.br"), _rule("storefront-nuxt")]
    live = {"ingress": {"rules": rules}}
    versioned = {"ingress": {"rules": list(reversed(rules))}}
    assert (
        drift.compare_plain(
            drift.ingress_index(live),
            drift.ingress_index(versioned),
            label="ingress",
            unit="regras",
        )
        == []
    )


def test_missing_catch_all_rule_is_reported():
    live = {"ingress": {"rules": [_rule("storefront-nuxt")]}}
    problems = drift.compare_plain(
        drift.ingress_index(live), drift.ingress_index({}), label="ingress", unit="regras"
    )
    assert any("<catch-all>" in line for line in problems)


# ---------------------------------------------------------------------------
# Relatório
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("section", ["domains", "ingress"])
def test_main_fails_when_only_a_non_env_section_diverges(tmp_path, capsys, section):
    """Antes, drift fora de `envs` saía com 0 — o update parecia liberado."""
    import yaml

    base = {
        "name": "app",
        "envs": [_env("A", "1")],
        "domains": [{"domain": "menu.x.br", "type": "PRIMARY", "zone": "x.br"}],
        "ingress": {"rules": [_rule("storefront-nuxt", "menu.x.br")]},
    }
    versioned = {**base, section: [] if section == "domains" else {"rules": []}}

    live_path = tmp_path / "vivo.yaml"
    spec_path = tmp_path / "versionado.yaml"
    live_path.write_text(yaml.safe_dump(base), encoding="utf-8")
    spec_path.write_text(yaml.safe_dump(versioned), encoding="utf-8")

    code = drift.main(["--spec", str(spec_path), "--live-spec", str(live_path)])
    assert code == 1
    assert "SUMIRIAM" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Bancos anexados: o incidente de 29-30/09/2026
# ---------------------------------------------------------------------------

#: O bloco do arquivo versionado, idêntico ao `.do/app.alpha-subdomains.yaml`.
_DATABASES_FULL = [
    {
        "cluster_name": "shopman-staging-postgres",
        "db_name": "shopman",
        "db_user": "shopman",
        "engine": "PG",
        "name": "postgres",
        "production": True,
        "version": "16",
    },
    {
        "cluster_name": "shopman-staging-cache",
        "engine": "VALKEY",
        "name": "cache",
        "production": True,
        "version": "8",
    },
]

#: O que o `apps update` do deployment ded45b84 deixou no vivo (29/09 21:47 UTC).
_DATABASES_MUTILATED = [{"name": "postgres"}, {"name": "cache"}]


def test_real_case_mutilated_databases_block_fails_naming_postgres(tmp_path, capsys):
    """Reconstituição do incidente: o vivo com `databases` reduzido a `name`.

    Por 21 horas todo deploy morreu em `Creating database` com InternalError,
    e o drift-check, que não olhava `databases`, teria dito OK para o bloco.
    """
    import yaml

    base = {"name": "app", "envs": [_env("A", "1")]}
    live_path = tmp_path / "vivo.yaml"
    spec_path = tmp_path / "versionado.yaml"
    live_path.write_text(yaml.safe_dump({**base, "databases": _DATABASES_MUTILATED}), encoding="utf-8")
    spec_path.write_text(yaml.safe_dump({**base, "databases": _DATABASES_FULL}), encoding="utf-8")

    code = drift.main(["--spec", str(spec_path), "--live-spec", str(live_path)])
    out = capsys.readouterr().out

    assert code == 1
    assert "[FAIL]" in out
    assert "databases MUTILADO" in out
    postgres_lines = [line for line in out.splitlines() if "databases postgres" in line]
    assert postgres_lines, out
    assert any("cluster_name='shopman-staging-postgres'" in line for line in postgres_lines)
    assert any("db_name='shopman'" in line for line in postgres_lines)


def test_healthy_databases_block_is_clean():
    live = drift.database_index({"databases": _DATABASES_FULL})
    assert drift.compare_records(live, dict(live), label="databases", unit="bancos") == []
    assert drift.mutilated_databases(live, live) == []


def test_cache_without_db_name_is_not_drift():
    """Compara contra o versionado, não contra um conjunto fixo de campos."""
    index = drift.database_index({"databases": _DATABASES_FULL})
    assert "db_name" not in index["cache"]
    assert drift.compare_records(index, dict(index), label="databases", unit="bancos") == []


def test_single_database_field_lost_in_the_live_app_fails():
    live_block = [dict(_DATABASES_FULL[0]), dict(_DATABASES_FULL[1])]
    del live_block[0]["cluster_name"]
    problems = drift.compare_records(
        drift.database_index({"databases": live_block}),
        drift.database_index({"databases": _DATABASES_FULL}),
        label="databases",
        unit="bancos",
    )
    assert any("postgres" in line and "cluster_name" in line for line in problems)


def test_database_only_in_the_live_app_is_reported_as_deleting():
    problems = drift.compare_records(
        drift.database_index({"databases": _DATABASES_FULL}),
        drift.database_index({"databases": _DATABASES_FULL[:1]}),
        label="databases",
        unit="bancos",
    )
    assert any("SUMIRIAM" in line for line in problems)
    assert any(line.strip() == "cache" for line in problems)


def test_blind_token_refuses_instead_of_reporting_false_drift(tmp_path, capsys, monkeypatch):
    """Token sem escopo de database lê o bloco mutilado num app sadio.

    Medido em 30/09: o contexto de deploy devolve `databases` só com `name`
    mesmo depois da correção. O check recusa a leitura (2) em vez de acusar.
    """
    import yaml

    spec_path = tmp_path / "versionado.yaml"
    spec_path.write_text(
        yaml.safe_dump({"name": "app", "databases": _DATABASES_FULL}), encoding="utf-8"
    )
    monkeypatch.setattr(drift, "app_id_for", lambda name, context=None: "uuid")
    monkeypatch.setattr(
        drift,
        "fetch_live_spec",
        lambda app_id, context=None: {"name": "app", "databases": _DATABASES_MUTILATED},
    )
    monkeypatch.setattr(drift, "token_reads_databases", lambda context=None: False)

    assert drift.main(["--spec", str(spec_path)]) == 2
    assert "leitura cega" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Componentes: imagem e dimensionamento
# ---------------------------------------------------------------------------


def _component(name: str, tag: str = "web", **extra) -> dict:
    return {
        "name": name,
        "instance_count": 1,
        "instance_size_slug": "apps-s-1vcpu-1gb",
        "image": {
            "registry_type": "DOCR",
            "repository": "shopman",
            "tag": tag,
            "deploy_on_push": {"enabled": True},
            **extra,
        },
    }


def test_registry_filled_by_the_platform_is_not_drift():
    live = {"services": [_component("web", registry="nelsonboulangerie")]}
    versioned = {"services": [_component("web")]}
    assert (
        drift.compare_records(
            drift.component_index(live), drift.component_index(versioned), label="c", unit="c"
        )
        == []
    )


def test_image_tag_divergence_is_reported():
    problems = drift.compare_records(
        drift.component_index({"workers": [_component("directive-worker", tag="web-old")]}),
        drift.component_index({"workers": [_component("directive-worker", tag="web")]}),
        label="componente",
        unit="componentes",
    )
    assert any("workers/directive-worker" in line and "image.tag" in line for line in problems)


@pytest.mark.parametrize("field", ["instance_count", "instance_size_slug"])
def test_sizing_lost_in_the_live_app_fails(field):
    live_component = _component("web")
    del live_component[field]
    problems = drift.compare_records(
        drift.component_index({"services": [live_component]}),
        drift.component_index({"services": [_component("web")]}),
        label="componente",
        unit="componentes",
    )
    assert any("services/web" in line and field in line for line in problems)


def test_component_only_in_the_live_app_is_reported_as_deleting():
    problems = drift.compare_records(
        drift.component_index({"workers": [_component("ifood-poll-worker")]}),
        drift.component_index({}),
        label="componente",
        unit="componentes",
    )
    assert any("SUMIRIAM" in line for line in problems)
    assert any("workers/ifood-poll-worker" in line for line in problems)


def test_deploy_on_push_turned_off_is_a_divergence():
    live_component = _component("web")
    live_component["image"]["deploy_on_push"] = {"enabled": False}
    problems = drift.compare_records(
        drift.component_index({"services": [live_component]}),
        drift.component_index({"services": [_component("web")]}),
        label="componente",
        unit="componentes",
    )
    assert any("deploy_on_push" in line for line in problems)


def test_run_command_divergence_is_reported():
    """O caso real de 01/10/2026: o vivo sem o `--access-log=/dev/null` do arquivo."""
    live_component = _component("web")
    live_component["run_command"] = "daphne -b 0.0.0.0 -p 8000 config.asgi:application"
    versioned_component = _component("web")
    versioned_component["run_command"] = "daphne -b 0.0.0.0 -p 8000 --access-log=/dev/null config.asgi:application"
    problems = drift.compare_records(
        drift.component_index({"services": [live_component]}),
        drift.component_index({"services": [versioned_component]}),
        label="componente",
        unit="componentes",
    )
    assert any("services/web" in line and "run_command" in line and "access-log" in line for line in problems)


def test_run_command_lost_in_the_live_app_fails():
    versioned_component = _component("web")
    versioned_component["run_command"] = "daphne -b 0.0.0.0 -p 8000 --access-log=/dev/null config.asgi:application"
    problems = drift.compare_records(
        drift.component_index({"services": [_component("web")]}),
        drift.component_index({"services": [versioned_component]}),
        label="componente",
        unit="componentes",
    )
    assert any("services/web" in line and "run_command" in line for line in problems)


# ---------------------------------------------------------------------------
# Sondas e alertas: entraram depois dos 503 do Admin (13/10/2026)
# ---------------------------------------------------------------------------

_ALERTS = [
    {"operator": "GREATER_THAN", "rule": "CPU_UTILIZATION", "value": 80, "window": "FIVE_MINUTES"},
    {"operator": "GREATER_THAN", "rule": "MEM_UTILIZATION", "value": 85, "window": "FIVE_MINUTES"},
    {"operator": "GREATER_THAN", "rule": "RESTART_COUNT", "value": 2, "window": "TEN_MINUTES"},
]


def _probed(name: str = "web-operator", *, ready: str = "/health/database/", alerts=None) -> dict:
    component = _component(name)
    component["health_check"] = {"http_path": ready, "failure_threshold": 5, "period_seconds": 10}
    component["liveness_health_check"] = {"http_path": "/health/live/", "failure_threshold": 3}
    component["alerts"] = list(_ALERTS if alerts is None else alerts)
    return component


def _component_problems(live: dict, versioned: dict) -> list[str]:
    return drift.compare_records(
        drift.component_index({"services": [live]}),
        drift.component_index({"services": [versioned]}),
        label="componente",
        unit="componentes",
    )


def test_readiness_probe_pending_apply_is_a_divergence():
    """O delta deste PR visto pelo drift: o vivo ainda com a liveness como readiness."""
    problems = _component_problems(_probed(ready="/health/live/"), _probed())
    assert any(
        "services/web-operator" in line and "health_check" in line and "/health/database/" in line
        for line in problems
    )
    assert not any("liveness_health_check" in line for line in problems)


def test_alert_removed_in_the_panel_is_reported():
    problems = _component_problems(_probed(alerts=_ALERTS[:2]), _probed())
    assert any("alerts" in line and "RESTART_COUNT" in line for line in problems)


def test_alerts_only_in_the_live_app_would_vanish():
    live, versioned = _probed(), _probed()
    del versioned["alerts"]
    problems = _component_problems(live, versioned)
    assert any("SUMIRIAM" in line and "alerts" in line for line in problems)


def test_alert_order_is_not_drift():
    assert _component_problems(_probed(alerts=list(reversed(_ALERTS))), _probed()) == []


def test_app_level_alert_only_in_the_live_app_fails_main(tmp_path, capsys):
    import yaml

    live = {"name": "app", "alerts": [{"rule": "DEPLOYMENT_FAILED"}, {"rule": "DOMAIN_FAILED"}]}
    versioned = {"name": "app", "alerts": [{"rule": "DEPLOYMENT_FAILED"}]}
    live_path, spec_path = tmp_path / "vivo.yaml", tmp_path / "versionado.yaml"
    live_path.write_text(yaml.safe_dump(live), encoding="utf-8")
    spec_path.write_text(yaml.safe_dump(versioned), encoding="utf-8")

    assert drift.main(["--spec", str(spec_path), "--live-spec", str(live_path)]) == 1
    out = capsys.readouterr().out
    assert "SUMIRIAM" in out and "DOMAIN_FAILED" in out


@pytest.mark.parametrize("spec_name", ["app.alpha-subdomains.yaml", "app.subdomains.yaml"])
def test_every_django_service_has_restart_and_memory_alerts(spec_name):
    """Instância única que reinicia sem ninguém ver foi o 503 do Admin de 13/10."""
    import yaml

    spec = yaml.safe_load((_SCRIPT.parents[1] / ".do" / spec_name).read_text(encoding="utf-8"))
    services = {service["name"]: service for service in spec["services"]}
    for name in ("web-operator", "web-storefront"):
        signature = drift.alerts_signature(services[name].get("alerts"))
        assert "RESTART_COUNT GREATER_THAN 2 TEN_MINUTES" in signature, name
        assert any(line.startswith("MEM_UTILIZATION GREATER_THAN") for line in signature), name
        assert any(line.startswith("CPU_UTILIZATION GREATER_THAN") for line in signature), name


#: O vivo de 17/12/2026 (``doctl --context shopman-do-app-admin apps spec get``, só leitura)
#: nas quatro chaves que o update aprovado pelo dono em 17/12 NÃO pode mudar (retrato em
#: docs/coordination/EVIDENCE/DEV-2026-1375/). Literais de propósito: montar o vivo
#: copiando o próprio arquivo esconderia a diferença.
_LIVE_DECEMBER_17 = {
    "SHOPMAN_MARKETING_INSTAGRAM_PUBLICATION_ENABLED": "true",
    "SHOPMAN_MARKETING_FACEBOOK_PUBLICATION_ENABLED": "true",
    "SHOPMAN_MARKETING_GOOGLE_PUBLICATION_ENABLED": "true",
    "SHOPMAN_FISCAL_EMISSION_RESOLVER": (
        "shopman.shop.fiscal_resolvers.on_request_or_tax_id,shopman.shop.fiscal_resolvers.eletronic_payment,"
        "shopman.shop.fiscal_resolvers.deferred_settlement,shopman.shop.fiscal_resolvers.on_requested_receipt"
    ),
}


def test_applying_the_alpha_file_does_not_change_what_the_owner_did_not_release():
    """O ``apps update`` com o arquivo não desliga a publicação nem liga a NFC-e do iFood sem CPF.

    O drift de 17/12 listava as quatro como "esperadas": o arquivo dizia `false` nas
    publicações armadas no vivo e trazia o ``intermediated_sale`` que o dono deixou para
    o go-live (#2327). Aplicar o arquivo é o arquivo ganhar, então nenhuma delas pode
    divergir, nem declarada.
    """
    import yaml

    spec = yaml.safe_load((_SCRIPT.parents[1] / ".do" / "app.alpha-subdomains.yaml").read_text(encoding="utf-8"))
    in_file = {e["key"]: e for e in spec["envs"] if e["key"] in _LIVE_DECEMBER_17}
    live = {key: _env(key, value) for key, value in _LIVE_DECEMBER_17.items()}
    problems, expected = _compare_app_envs(live, in_file)
    assert problems == []
    assert expected == []


# ---------------------------------------------------------------------------
# Chaves que saíram do código e o vivo ainda tem (DEV-2026-285, #3554)
# ---------------------------------------------------------------------------
#
# A #3554 mediu cinco envs só no vivo, que um ``apps update`` com o arquivo
# apagaria. Nenhum código lê nenhuma delas: os PRs #2306, #2833 e #2207 as
# tiraram do código e do arquivo sem declarar a remoção no drift. As três comuns
# viram remoção declarada; as duas secretas voltam ao arquivo sem valor, para o
# update não apagar a cópia cifrada do painel. A declaração só vale enquanto
# nada as lê: se alguém voltar a ler uma delas, estes casos caem.
#
# O inverso, no nível de serviço: os atalhos do B.I. estão no arquivo
# (``test_nuxt_deploy_config.py``) e faltam no vivo; a declaração é do
# ``operator-office`` e de mais nenhum serviço. Limpeza das duas: #4651.
#
# O mesmo caso no ``operator-floor`` e no ``operator-office``: as três envs de Nuxt
# do PR #5109 entraram no arquivo em 13/12 sem update nem declaração, e o Watchman
# Infrastructure ficou vermelho de 14/12 em diante (DEV-2026-1336). O vivo daqui é
# montado a partir do arquivo, então nenhuma chave nova no arquivo aparecia como
# "nasceriam": o vivo medido em 16/12 as tira à mão. Limpeza: #4651.

_ALPHA_SPEC = _SCRIPT.parents[1] / ".do" / "app.alpha-subdomains.yaml"

#: O vivo de 09/12 (gate no app 40b86e35): os dois valores que o arquivo não descrevia.
#: Literais de propósito. Montar o vivo copiando o próprio arquivo esconderia a volta
#: de qualquer um dos dois, que é exatamente o defeito medido na #4663.
_LIVE_MERCHANT = "0c7b8e5f-de76-42e5-b5b3-d24a726b66f7"
_LIVE_MEDIA_HOSTS = "img.nelsonboulangerie.com.br,sistema.boulangerie.com.br"

#: Chave comum → o PR que a tirou do código.
_DEAD_KEYS = {
    "CONCIERGE_TRIAGE_CLASSIFIER": "#2833",
    "IFOOD_CANCELLATION_CODE": "#2207",
    "SHOPMAN_INTENT_PILOT_PROVIDERS_APPROVED": "#2306",
}
_DEAD_SECRETS = ("AI_ASSIST_API_KEY", "JEV_API_KEY")
_BI_SHORTCUTS = ("BI__NUXT_PUBLIC_PRODUCTION_URL", "BI__NUXT_PUBLIC_ORDERS_URL")
#: Serviço → as envs do PR #5109 que o vivo medido em 16/12 não tem.
_PR_5109_NOT_LIVE = {
    "operator-floor": ("NUXT_PUBLIC_RAIL_DEFAULT_STATE", "ORDERS__NUXT_PUBLIC_POS_URL"),
    "operator-office": ("NUXT_PUBLIC_RAIL_DEFAULT_STATE",),
}
#: A credencial do disparo dos workflows (#5405): no arquivo sem valor, criada pelo dono no painel.
_DISPATCH_TOKEN = "GITHUB_ACTIONS_DISPATCH_TOKEN"
#: As chaves HMAC que o `check --deploy` do job `release` exige (SHOPMAN_E025), medidas no vivo em 17/12.
_RELEASE_HMAC = {
    "SHOPMAN_PRIVACY_RECEIPT_HMAC_KEY": "SECRET",
    "SHOPMAN_PRIVACY_RECEIPT_HMAC_KEY_VERSION": "GENERAL",
    "SHOPMAN_PRIVACY_RECEIPT_HMAC_PREVIOUS_KEYS": "SECRET",
}


def _alpha_spec() -> dict:
    import yaml

    return yaml.safe_load(_ALPHA_SPEC.read_text(encoding="utf-8"))


def test_dead_keys_are_declared_with_the_pr_that_removed_them():
    for key, pr in _DEAD_KEYS.items():
        reason = drift.EXPECTED_ONLY_LIVE.get(key, "")
        assert "nenhum código lê" in reason, key
        assert f"({pr})" in reason, key


def test_dead_secrets_stay_in_the_file_without_value():
    app_envs = {entry["key"]: entry for entry in _alpha_spec()["envs"]}
    for key in _DEAD_SECRETS:
        assert app_envs[key] == {"key": key, "scope": "RUN_TIME", "type": "SECRET"}, key
        assert key not in drift.EXPECTED_ONLY_LIVE, key
        assert key not in drift.EXPECTED_ONLY_VERSIONED, key


def test_dead_keys_are_not_in_the_alpha_spec_at_any_level():
    spec = _alpha_spec()
    keys = {entry["key"] for entry in spec.get("envs", [])}
    for section in drift.COMPONENT_SECTIONS:
        for component in spec.get(section, []) or []:
            keys |= {entry["key"] for entry in component.get("envs", []) or []}
    assert not keys & set(_DEAD_KEYS)


def test_no_code_reads_the_dead_keys():
    """Python: entre aspas (env, getattr) ou `settings.<CHAVE>`; superfícies e scripts: o nome."""
    import re

    root = _SCRIPT.parents[1]
    names = "|".join((*_DEAD_KEYS, *_DEAD_SECRETS))
    reads = re.compile(rf"[\"']({names})[\"']|settings\.({names})\b")
    offenders = [
        str(path.relative_to(root))
        for top in ("config", "shopman", "packages")
        for path in (root / top).rglob("*.py")
        if "/tests/" not in path.as_posix() and reads.search(path.read_text(encoding="utf-8", errors="ignore"))
    ]
    mention = re.compile(names)
    skip = {"node_modules", ".nuxt", ".output", ".git", "__pycache__"}
    for top in ("surfaces", "scripts"):
        for path in (root / top).rglob("*"):
            if not path.is_file() or skip & set(path.relative_to(root).parts) or path == _SCRIPT:
                continue
            if mention.search(path.read_text(encoding="utf-8", errors="ignore")):
                offenders.append(str(path.relative_to(root)))
    assert offenders == []


def test_dead_keys_only_in_the_live_app_are_not_drift():
    problems, expected = _compare_app_envs({key: _env(key, "x") for key in _DEAD_KEYS}, {})
    assert problems == []
    assert len(expected) == len(_DEAD_KEYS)


def test_bi_shortcuts_are_declared_only_for_operator_office():
    versioned = {key: _env(key, "x") for key in _BI_SHORTCUTS}
    declared = drift.EXPECTED_ONLY_VERSIONED_BY_SERVICE["operator-office"]
    problems, expected = drift.compare({}, versioned, label="serviço operator-office", expected_only_versioned=declared)
    assert problems == []
    assert len(expected) == len(_BI_SHORTCUTS)

    third = {**versioned, "BI__NUXT_PUBLIC_NEW_URL": _env("BI__NUXT_PUBLIC_NEW_URL", "x")}
    problems, _ = drift.compare({}, third, label="serviço operator-office", expected_only_versioned=declared)
    assert any("BI__NUXT_PUBLIC_NEW_URL" in line for line in problems)

    other = drift.EXPECTED_ONLY_VERSIONED_BY_SERVICE.get("operator-floor")
    problems, _ = drift.compare({}, versioned, label="serviço operator-floor", expected_only_versioned=other)
    assert any("nasceriam" in line for line in problems)


def test_alpha_spec_pins_the_live_merchant_and_media_hosts_of_december_9():
    """O arquivo tem os dois valores do vivo, não os antigos da loja de ensaio e da ordem."""
    app_envs = {entry["key"]: entry for entry in _alpha_spec()["envs"]}
    assert app_envs["IFOOD_MERCHANT_ID"]["value"] == _LIVE_MERCHANT
    assert app_envs["SHOPMAN_MARKETING_MEDIA_HOSTS"]["value"] == _LIVE_MEDIA_HOSTS


#: As chaves de env de cada componente no vivo de 17/12, literais (`make deploy-spec-drift
#: context=shopman-do-app-admin` e `apps spec get`, só os nomes). Montar o vivo do próprio arquivo
#: faria toda chave nova do arquivo aparecer no "vivo" e o drift nunca a acusaria.
_HMAC_KEYS = tuple(_RELEASE_HMAC)
_DJANGO_WEB = ("SHOPMAN_ACCESS_LOG", "SHOPMAN_BFF_PROXY_SECRET", *_HMAC_KEYS,
               "VAPID_CLAIMS_EMAIL", "VAPID_PRIVATE_KEY", "VAPID_PUBLIC_KEY")
_OPERATOR_KIT = ("NUXT_DJANGO_BASE_URL", "NUXT_DJANGO_PROXY_SECRET", "NUXT_OPERATOR_SERVICE_NAME",
                 "NUXT_PUBLIC_DJANGO_BASE_URL", "SHOPMAN_CONTAINER_CPU_CORES", "SHOPMAN_CONTAINER_MEMORY_LIMIT_BYTES")
_LIVE_COMPONENT_KEYS_DECEMBER_17 = {
    "web-operator": _DJANGO_WEB,
    "web-storefront": _DJANGO_WEB,
    "storefront-nuxt": ("NUXT_APP_BASE_URL", "NUXT_DJANGO_BASE_URL", "NUXT_DJANGO_PROXY_SECRET",
                        "NUXT_PUBLIC_CONTINUUM_CATALOG_ENABLED"),
    "operator-floor": (*_OPERATOR_KIT, "HUB__NUXT_PUBLIC_ORDERS_URL", "HUB__NUXT_PUBLIC_POS_URL",
                       "HUB__NUXT_PUBLIC_PRODUCTION_URL", "KDS__NUXT_PUBLIC_OPERATOR_HUB_URL",
                       "KDS__NUXT_PUBLIC_ORDERS_URL", "ORDERS__NUXT_PUBLIC_ADMIN_BASE_URL",
                       "ORDERS__NUXT_PUBLIC_OPERATOR_HUB_URL", "POS__NUXT_PUBLIC_ADMIN_BASE_URL",
                       "POS__NUXT_PUBLIC_OPERATOR_HUB_URL", "POS__NUXT_PUBLIC_ORDERS_URL",
                       "POS__NUXT_PUBLIC_PRODUCTION_URL", "PRODUCTION__NUXT_PUBLIC_OPERATOR_HUB_URL"),
    "operator-office": (*_OPERATOR_KIT, "NUXT_PUBLIC_OPERATOR_HUB_URL", "PURCHASE__NUXT_PUBLIC_ORDERS_URL",
                        "PURCHASE__NUXT_PUBLIC_PRODUCTION_URL"),
    "directive-worker": ("VAPID_CLAIMS_EMAIL", "VAPID_PRIVATE_KEY", "VAPID_PUBLIC_KEY"),
    "maintenance-worker": (),
    "ifood-poll-worker": (),
    "release": _HMAC_KEYS,
}


def _live_of_december_17() -> dict:
    """O vivo de 17/12: o de 09/12 nas envs de app (literais do vivo, três comuns a mais) e, por
    componente, só as chaves medidas nesse dia (o arquivo empresta o formato de cada uma)."""
    live = _alpha_spec()
    live_envs = {entry["key"]: entry for entry in live["envs"]}
    live_envs["IFOOD_MERCHANT_ID"]["value"] = _LIVE_MERCHANT
    live_envs["SHOPMAN_MARKETING_MEDIA_HOSTS"]["value"] = _LIVE_MEDIA_HOSTS
    live["envs"] = [*live["envs"], *(_env(key, "x") for key in _DEAD_KEYS)]
    for section in drift.COMPONENT_SECTIONS:
        for component in live.get(section) or []:
            in_file = {entry["key"]: entry for entry in component.get("envs") or []}
            measured = _LIVE_COMPONENT_KEYS_DECEMBER_17[component["name"]]
            component["envs"] = [in_file.get(key) or _env(key, "medido") for key in measured]
    return live


def test_a_key_added_to_a_component_of_the_file_is_not_hidden_by_the_live_snapshot(tmp_path, capsys):
    """O retrato do vivo não copia o arquivo: chave nova num componente do arquivo nasce no relatório."""
    spec = _alpha_spec()
    [release] = [job for job in spec["jobs"] if job["name"] == "release"]
    release.setdefault("envs", []).append(_env("NOT_MEASURED_ON_DECEMBER_17", "x"))
    code, out = _run(tmp_path, capsys, _live_of_december_17(), spec)
    assert code == 1, out
    assert "nasceriam — existem no spec versionado e não no vivo (componente release)" in out


def test_pr_5109_envs_are_declared_only_where_the_live_app_lacks_them():
    """A declaração é do serviço que mediu a falta: a homônima em outro serviço segue acusando."""
    for name, keys in _PR_5109_NOT_LIVE.items():
        declared = drift.EXPECTED_ONLY_VERSIONED_BY_SERVICE.get(name)
        versioned = {key: _env(key, "x") for key in keys}
        problems, expected = drift.compare({}, versioned, label=f"serviço {name}", expected_only_versioned=declared)
        assert problems == [], name
        assert all("#4651" in line for line in expected), name
    office = drift.EXPECTED_ONLY_VERSIONED_BY_SERVICE["operator-office"]
    assert "ORDERS__NUXT_PUBLIC_POS_URL" not in office
    pr_keys = {key for keys in _PR_5109_NOT_LIVE.values() for key in keys}
    for name, declared in drift.EXPECTED_ONLY_VERSIONED_BY_SERVICE.items():
        if name not in _PR_5109_NOT_LIVE:
            assert not pr_keys & set(declared), name


def test_rail_state_declared_in_the_file_is_the_operator_kit_default():
    """A razão diz "aplicar não muda comportamento": o valor do arquivo é o padrão do kit."""
    kit = (_SCRIPT.parents[1] / "surfaces" / "operator-kit" / "nuxt.config.ts").read_text(encoding="utf-8")
    assert 'process.env.NUXT_PUBLIC_RAIL_DEFAULT_STATE || "compact"' in kit
    services = {service["name"]: service for service in _alpha_spec()["services"]}
    for name in _PR_5109_NOT_LIVE:
        envs = {entry["key"]: entry for entry in services[name]["envs"]}
        assert envs["NUXT_PUBLIC_RAIL_DEFAULT_STATE"]["value"] == "compact", name


def test_main_is_clean_against_the_live_app_of_december_17(tmp_path, capsys):
    import yaml

    live_path = tmp_path / "vivo.yaml"
    live_path.write_text(yaml.safe_dump(_live_of_december_17()), encoding="utf-8")

    code = drift.main(["--spec", str(_ALPHA_SPEC), "--live-spec", str(live_path)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "SUMIRIAM" not in out


# ---------------------------------------------------------------------------
# Segredo que o update regrava: o provedor externo precisa acompanhar (#3960)
# ---------------------------------------------------------------------------


def _with_secret_values(spec: dict, value: str) -> dict:
    components = (c for section in drift.COMPONENT_SECTIONS for c in spec.get(section) or [])
    for entry in [*spec["envs"], *(e for c in components for e in c.get("envs") or [])]:
        if drift.is_secret(entry):
            entry["value"] = value
    return spec


def _run(tmp_path, capsys, live: dict, versioned: dict, *extra: str) -> tuple[int, str]:
    import yaml

    (tmp_path / "vivo.yaml").write_text(yaml.safe_dump(live), encoding="utf-8")
    (tmp_path / "arquivo.yaml").write_text(yaml.safe_dump(versioned), encoding="utf-8")
    code = drift.main(["--spec", str(tmp_path / "arquivo.yaml"), "--live-spec", str(tmp_path / "vivo.yaml"), *extra])
    return code, capsys.readouterr().out


def test_committed_spec_reapplies_every_secret_without_changing_its_value(tmp_path, capsys):
    """Sem `value` no arquivo, o update regrava o cifrado do painel: nada a confirmar, e o relatório diz quais."""
    code, out = _run(tmp_path, capsys, _with_secret_values(_live_of_december_17(), "EV[1:cifrado]"), _alpha_spec())
    assert code == 0, out
    assert "segredos regravados com o cifrado que já está no painel" in out
    assert "CONCIERGE_API_KEY" in out
    assert "EV[1:" not in out


def test_rotation_spec_asks_the_provider_to_follow_before_applying(tmp_path, capsys):
    """O spec de rotação traz o valor novo: o update troca o segredo e só passa depois da confirmação."""
    live = _with_secret_values(_live_of_december_17(), "EV[1:antigo]")
    rotation = _alpha_spec()
    next(e for e in rotation["envs"] if e["key"] == "CONCIERGE_API_KEY")["value"] = "novo-valor-secreto"
    code, out = _run(tmp_path, capsys, live, rotation)
    assert code == 1, out
    assert "esta aplicação regrava CONCIERGE_API_KEY com o valor do arquivo" in out
    assert "confirme que o provedor externo acompanha" in out
    assert "--confirmo-segredo CONCIERGE_API_KEY" in out
    code, out = _run(tmp_path, capsys, live, rotation, "--confirmo-segredo", "CONCIERGE_API_KEY")
    assert code == 0, out
    assert "novo-valor-secreto" not in out and "EV[1:" not in out


def test_rotation_pair_and_optional_secret():
    """`X_PREVIOUS` vai junto de `X`; a chave de rotação e o opcional podem esvaziar sem confirmação."""
    assert hasattr(drift, "rewrite_report"), "o drift não lê os segredos que o update troca"
    key, prev = "CONCIERGE_API_KEY", "CONCIERGE_API_KEY_PREVIOUS"
    live = {key: _env(key, "EV[1:a]", secret=True), prev: _env(prev, secret=True)}
    problems, notes = drift.rewrite_report(
        live, {key: _env(key, "b", secret=True), prev: _env(prev, "a", secret=True)}, label="app", confirmed=set()
    )
    assert len(problems) == 1 and "recebe o valor anterior" in problems[0]
    problems, _ = drift.rewrite_report(
        live, {key: _env(key, "b", secret=True), prev: _env(prev, secret=True)}, label="app", confirmed=set()
    )
    assert "recusado na hora" in problems[0]
    problems, notes = drift.rewrite_report(
        live, {key: _env(key, secret=True), prev: _env(prev, "", secret=True)}, label="app", confirmed=set()
    )
    assert problems == [] and any("fica vazia, de propósito" in line for line in notes)
    problems, _ = drift.rewrite_report(live, {key: _env(key, "", secret=True)}, label="app", confirmed=set())
    assert "apaga o valor de CONCIERGE_API_KEY" in problems[0]
    problems, _ = drift.rewrite_report(
        live, {key: _env(key, secret=True), prev: _env(prev, "a", secret=True)}, label="app", confirmed=set()
    )
    assert len(problems) == 1 and f"regrava {prev}" in problems[0]
    sentry = {"SENTRY_DSN": _env("SENTRY_DSN", "", secret=True)}
    problems, _ = drift.rewrite_report({}, sentry, label="app", confirmed=set())
    assert problems == []


def test_every_component_secret_is_listed_and_a_worker_rotation_asks_confirmation(tmp_path, capsys):
    """Todo componente com SECRET entra no relatório, não só os serviços; o worker também pede confirmação (#5303)."""
    live, spec = _with_secret_values(_live_of_december_17(), "EV[1:antigo]"), _alpha_spec()
    code, out = _run(tmp_path, capsys, live, spec)
    assert code == 0, out
    sections = set()
    live_envs = drift.service_env_index(live)
    for section in drift.COMPONENT_SECTIONS:
        for component in spec.get(section) or []:
            in_live = live_envs.get(component["name"], {})
            secrets = [entry for entry in component.get("envs") or [] if drift.is_secret(entry) and entry["key"] in in_live]
            if secrets:
                sections.add(section)
                assert f"{section}/{component['name']}: {len(secrets)} segredos regravados" in out, out
    assert "workers" in sections, "o spec do alpha deixou de ter worker com SECRET: o aceite não prova mais nada"

    worker = next(c for c in spec["workers"] if any(drift.is_secret(e) for e in c.get("envs") or []))
    entry = next(e for e in worker["envs"] if drift.is_secret(e))
    entry["value"] = "novo-valor-secreto"
    code, out = _run(tmp_path, capsys, live, spec)
    assert code == 1, out
    assert f"{entry['key']} (workers/{worker['name']}): esta aplicação regrava {entry['key']}" in out
    code, out = _run(tmp_path, capsys, live, spec, "--confirmo-segredo", entry["key"])
    assert code == 0, out
    assert "novo-valor-secreto" not in out and "EV[1:" not in out


# ---------------------------------------------------------------------------
# Env de worker e de job: o update apaga do mesmo jeito (#5405)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("section", "name"), [("workers", "maintenance-worker"), ("jobs", "release")])
def test_env_only_in_the_live_worker_or_job_would_vanish(tmp_path, capsys, section, name):
    """Antes só a env de serviço era comparada: a do worker e a do job sumiam no update sem linha nenhuma."""
    live = {"name": "app", section: [{"name": name, "envs": [_env("ONLY_IN_THE_PANEL", secret=True)]}]}
    versioned = {"name": "app", section: [{"name": name}]}
    code, out = _run(tmp_path, capsys, live, versioned)
    assert code == 1, out
    assert f"SUMIRIAM no `apps update` — existem no vivo e NÃO no spec versionado (componente {name})" in out
    assert "ONLY_IN_THE_PANEL" in out


def test_release_job_keeps_the_hmac_keys_that_check_deploy_demands(tmp_path, capsys):
    """O `check --deploy` do release recusa a versão sem a chave HMAC: o arquivo a declara, sem valor."""
    spec = _alpha_spec()
    [release] = [job for job in spec["jobs"] if job["name"] == "release"]
    assert "check --deploy" in release["run_command"]
    envs = {entry["key"]: entry for entry in release.get("envs") or []}
    for key, kind in _RELEASE_HMAC.items():
        assert envs.get(key, {}).get("type") == kind and envs[key]["scope"] == "RUN_TIME", key
        assert (kind == "SECRET") == ("value" not in envs[key]), key
    code, out = _run(tmp_path, capsys, _with_secret_values(_live_of_december_17(), "EV[1:hmac]"), spec)
    assert code == 0, out
    assert "jobs/release: 2 segredos regravados com o cifrado que já está no painel" in out


def test_dispatch_token_lives_only_on_the_maintenance_worker_without_value():
    """A credencial do disparo é do worker que dispara, sem valor no arquivo e declarada até nascer no painel."""
    spec = _alpha_spec()
    holders = {
        name: envs[_DISPATCH_TOKEN] for name, envs in drift.service_env_index(spec).items() if _DISPATCH_TOKEN in envs
    }
    assert holders == {"maintenance-worker": {"key": _DISPATCH_TOKEN, "scope": "RUN_TIME", "type": "SECRET"}}
    assert _DISPATCH_TOKEN not in drift.env_index(spec)
    declared = drift.EXPECTED_ONLY_VERSIONED_BY_SERVICE["maintenance-worker"]
    problems, expected = drift.compare(
        {}, {_DISPATCH_TOKEN: holders["maintenance-worker"]}, label="componente maintenance-worker",
        expected_only_versioned=declared,
    )
    assert problems == [] and "#5405" in expected[0]


def test_secret_scope_divergence_is_reported_without_the_value():
    """O update troca o escopo do segredo como troca o de uma env comum: o painel com outro escopo acusa."""
    live = {"TOKEN": _env("TOKEN", "EV[1:cifrado]", secret=True) | {"scope": "RUN_AND_BUILD_TIME"}}
    problems, _ = drift.compare(live, {"TOKEN": _env("TOKEN", secret=True)}, label="componente maintenance-worker")
    assert problems == ["  ⚠️ TOKEN: `scope` diverge — vivo='RUN_AND_BUILD_TIME' versionado='RUN_TIME'"]
