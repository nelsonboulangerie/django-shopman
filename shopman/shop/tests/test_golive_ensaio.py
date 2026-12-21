"""Ensaio geral da virada: o spec do dia D, o reapontar e o env local, fora do vivo.

``scripts/golive_ensaio.py`` escreve arquivos que NUNCA vão para o app vivo:
o spec como fica depois da gravação única do dono, o spec com o banco
reapontado para o cluster restaurado (com a volta) e o env de um componente com
segredos sintéticos. Estes testes prendem as três promessas que tornam o ensaio
honesto: o "depois" fecha o delta inteiro (a mesma tabela do dia D), o
reapontar muda só o banco e a referência a ele (o aceite mora em
``test_golive_ensaio_reapontar.py``), e nenhum valor de segredo do spec sai do
arquivo.
"""

from __future__ import annotations

import copy
import os
import re
import stat
from pathlib import Path

import pytest
import yaml

from scripts import golive_ensaio as ensaio
from scripts import golive_spec_delta as delta
from shopman.shop.tests.test_golive_spec_delta import _env, _today

_ROOT = Path(__file__).resolve().parents[3]
_RUNBOOK = _ROOT / "docs" / "runbooks" / "ensaio-geral-da-virada.md"


def _with_databases(spec: dict) -> dict:
    spec["databases"] = [
        {"cluster_name": "shopman-staging-postgres", "db_name": "shopman", "engine": "PG", "name": "postgres"},
        {"cluster_name": "shopman-staging-cache", "engine": "VALKEY", "name": "cache"},
    ]
    return spec


# ── depois ───────────────────────────────────────────────────────────────────


def test_depois_fecha_o_delta_inteiro_contra_o_spec_de_antes():
    antes = _today()
    depois, changes = ensaio.apply_delta(antes)

    findings = delta.evaluate(depois, baseline_spec=antes)
    assert {f.row.key: f.status for f in findings if f.status != "ok"} == {}
    _, code = delta.render(findings, etapa="dia-d", has_baseline=True)
    assert code == 0
    assert "SHOPMAN_ENVIRONMENT = production" in changes
    assert "apagar SHOPMAN_EXPOSE_MOCK_CAPTURE" in changes


def test_depois_nao_mexe_no_antes():
    antes = _today()
    frozen = copy.deepcopy(antes)

    ensaio.apply_delta(antes)

    assert antes == frozen


def test_segredo_trocado_vira_marcador_secreto_e_o_resto_fica_intacto():
    antes = _today()
    depois, _ = ensaio.apply_delta(antes)
    envs = {entry["key"]: entry for entry in depois["envs"]}

    assert envs["STRIPE_SECRET_KEY"]["value"] == f"{ensaio.MARK}-STRIPE_SECRET_KEY"
    assert envs["STRIPE_SECRET_KEY"]["type"] == "SECRET"
    assert envs["STRIPE_PUBLISHABLE_KEY"]["value"].startswith("pk_live_")
    # Segredo que o dia D não troca segue com o cifrado de antes.
    assert envs["DJANGO_SECRET_KEY"]["value"] == "EV[1:antes-DJANGO_SECRET_KEY]"


def test_override_de_componente_tambem_vira():
    antes = _today()
    for component in antes["workers"]:
        component["envs"].append(_env("SHOPMAN_ENVIRONMENT", "staging"))

    depois, _ = ensaio.apply_delta(antes)

    findings = {f.row.key: f for f in delta.evaluate(depois, baseline_spec=antes)}
    assert findings["SHOPMAN_ENVIRONMENT"].status == "ok"


def test_chave_que_falta_no_antes_nao_e_inventada():
    antes = _today()
    antes["envs"] = [entry for entry in antes["envs"] if entry["key"] != "COMTELE_ROUTE"]

    depois, changes = ensaio.apply_delta(antes)

    assert "COMTELE_ROUTE: FALTA no spec (o ensaio não inventa)" in changes
    status = {f.row.key: f.status for f in delta.evaluate(depois, baseline_spec=antes)}
    assert status["COMTELE_ROUTE"] == "virar"


def test_spec_escrito_volta_igual_com_o_cabecalho_de_ensaio():
    """O texto de cada valor para o doctl mora em ``test_golive_ensaio_value_string.py`` (DEV-2026-1388)."""
    spec = _today()
    spec["envs"].append(_env("FOCUS_NFE_CNPJ_EMITENTE", "02119381000158"))

    text = ensaio.dump_spec(spec)

    assert text.startswith("# ENSAIO GERAL DA VIRADA")
    assert yaml.safe_load(text) == spec


# ── reapontar ────────────────────────────────────────────────────────────────


def test_reapontar_troca_a_referencia_tambem_no_override_de_componente():
    """O aceite (`test_golive_ensaio_reapontar.py`) prende o DATABASE_URL de app; o override de componente vem junto."""
    antes = _with_databases(_today())
    antes["workers"][0]["envs"].append(_env("DATABASE_URL", "${postgres.DATABASE_URL}"))

    novo, changes = ensaio.repoint(antes, cluster="drill")

    assert novo["workers"][0]["envs"][-1]["value"] == "${postgres-restaurado.DATABASE_URL}"
    assert "DATABASE_URL (directive-worker): ${postgres.DATABASE_URL} → ${postgres-restaurado.DATABASE_URL}" in changes
    assert ensaio.pools_required(novo, name="postgres-restaurado") == ["shopman-staging-pool"]


def test_reapontar_recusa_spec_em_que_nada_usa_o_banco():
    """Sem referência a trocar, a ida repetiria 21/12: deploy ACTIVE e o app no cluster de antes."""
    antes = _with_databases(_today())
    antes["envs"] = [entry for entry in antes["envs"] if entry["key"] != "DATABASE_URL"]

    with pytest.raises(ensaio.EnsaioError, match="nenhuma env usa"):
        ensaio.repoint(antes, cluster="drill")


def test_reapontar_recusa_referencia_fora_das_envs():
    antes = _with_databases(_today())
    antes["jobs"][0]["run_command"] = "psql ${postgres.DATABASE_URL} -c 'select 1'"

    with pytest.raises(ensaio.EnsaioError, match=r"fora das envs.*jobs\[0\]\.run_command"):
        ensaio.repoint(antes, cluster="drill")


@pytest.mark.parametrize(
    ("cluster", "database", "new_name", "message"),
    [
        ("shopman-staging-postgres", "postgres", "postgres-restaurado", "já aponta"),
        ("x", "nao-existe", "postgres-restaurado", "não tem banco"),
        ("  ", "postgres", "postgres-restaurado", "vazio"),
        ("x", "postgres", "postgres", "inválido"),
        ("x", "postgres", "Postgres_Novo", "inválido"),
        ("x", "postgres", "cache", "já tem banco"),
    ],
)
def test_reapontar_recusa_o_que_nao_e_troca(cluster, database, new_name, message):
    with pytest.raises(ensaio.EnsaioError, match=message):
        ensaio.repoint(_with_databases(_today()), cluster=cluster, database=database, new_name=new_name)


def test_reapontar_nao_mexe_no_antes():
    antes = _with_databases(_today())
    frozen = copy.deepcopy(antes)

    ensaio.repoint(antes, cluster="drill")

    assert antes == frozen


# ── env ──────────────────────────────────────────────────────────────────────


def _build(spec: dict, **kwargs):
    defaults = {
        "component": "release",
        "database_url": "postgres://shopman@127.0.0.1:37201/shopman",
        "redis_url": "redis://127.0.0.1:37202/0",
        "efi_cert_path": "/tmp/efi-sintetico.pem",
    }
    return ensaio.build_env(spec, **{**defaults, **kwargs})


def test_env_nunca_carrega_valor_de_segredo_do_spec():
    depois, _ = ensaio.apply_delta(_today())

    values, report = _build(depois)
    text = ensaio.render_env(values, report, component="release")

    assert "EV[" not in text
    assert ensaio.MARK not in text
    assert values["STRIPE_SECRET_KEY"].startswith("sk_live_ensaio_")
    assert values["STRIPE_PUBLISHABLE_KEY"].startswith("pk_live_")
    assert values["DJANGO_SECRET_KEY"].startswith("ensaio-sintetico-")
    assert values["SHOPMAN_PRIVACY_RECEIPT_HMAC_KEY"].startswith("ensaio-sintetico-")
    assert "EFI_CERTIFICATE_PEM_BASE64" not in values
    assert values["EFI_CERTIFICATE_PATH"] == "/tmp/efi-sintetico.pem"


def test_env_do_spec_de_antes_continua_em_modo_teste():
    values, _ = _build(_today())

    assert values["STRIPE_SECRET_KEY"].startswith("sk_test_ensaio_")
    assert values["SHOPMAN_ENVIRONMENT"] == "staging"


def test_env_troca_as_referencias_do_app_platform_pelas_do_ensaio():
    values, report = _build(_today(), extra_hosts=("127.0.0.1",))

    assert values["DATABASE_URL"] == "postgres://shopman@127.0.0.1:37201/shopman"
    assert values["REDIS_URL"] == "redis://127.0.0.1:37202/0"
    assert sorted(report["referencia"]) == ["DATABASE_URL", "REDIS_URL"]
    assert values["DJANGO_ALLOWED_HOSTS"].endswith(",127.0.0.1")


def test_env_exige_certificado_sintetico_quando_o_spec_tem_o_da_efi():
    with pytest.raises(ensaio.EnsaioError, match="--efi-cert-path"):
        _build(_today(), efi_cert_path="")


def test_env_recusa_componente_que_nao_roda_django():
    with pytest.raises(ensaio.EnsaioError, match="storefront-nuxt"):
        _build(_today(), component="storefront-nuxt")


# ── CLI ──────────────────────────────────────────────────────────────────────


def _write_spec(path: Path, spec: dict) -> Path:
    path.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
    return path


def test_cli_recusa_escrever_dentro_do_repositorio(tmp_path, capsys):
    antes = _write_spec(tmp_path / "antes.yaml", _today())

    code = ensaio.main(["depois", "--antes", str(antes), "--saida", str(_ROOT / "docs" / "depois.yaml")])

    assert code == 2
    assert "dentro do repositório" in capsys.readouterr().err
    assert not (_ROOT / "docs" / "depois.yaml").exists()


def test_cli_escreve_fora_do_repositorio_so_para_o_dono_do_arquivo(tmp_path):
    antes = _write_spec(tmp_path / "antes.yaml", _with_databases(_today()))
    depois = tmp_path / "depois.ensaio.yaml"
    env = tmp_path / "release.env"
    novo = tmp_path / "reapontado.ensaio.yaml"
    volta = tmp_path / "volta.ensaio.yaml"

    assert ensaio.main(["depois", "--antes", str(antes), "--saida", str(depois)]) == 0
    assert delta.main(["--live-spec", str(depois), "--baseline", str(antes)]) == 0
    assert (
        ensaio.main(
            ["reapontar", "--antes", str(antes), "--cluster", "drill", "--saida", str(novo), "--saida-volta", str(volta)]
        )
        == 0
    )
    assert (
        ensaio.main(
            [
                "env",
                "--spec",
                str(depois),
                "--database-url",
                "postgres://shopman@127.0.0.1:37201/shopman",
                "--redis-url",
                "redis://127.0.0.1:37202/0",
                "--efi-cert-path",
                str(tmp_path / "efi.pem"),
                "--host-extra",
                "127.0.0.1",
                "--saida",
                str(env),
            ]
        )
        == 0
    )
    for path in (depois, env, novo, volta):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "export SHOPMAN_ENVIRONMENT=production" in env.read_text(encoding="utf-8")


def test_cli_reapontar_escreve_a_volta_que_desfaz_a_ida(tmp_path, capsys):
    """A volta é o spec guardado, em JSON; entre ida e volta só o banco e a referência mudam."""
    spec = _with_databases(_today())
    antes = _write_spec(tmp_path / "antes.yaml", spec)
    ida, volta = tmp_path / "ida.json", tmp_path / "volta.json"

    code = ensaio.main(
        ["reapontar", "--antes", str(antes), "--cluster", "drill", "--saida", str(ida), "--saida-volta", str(volta)]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "pool que o cluster restaurado tem de ter, com o mesmo nome: shopman-staging-pool" in out
    ida_spec, volta_spec = yaml.safe_load(ida.read_text()), yaml.safe_load(volta.read_text())
    assert volta_spec == spec
    assert ensaio._changed_paths(ida_spec, volta_spec) == ensaio._changed_paths(spec, ensaio.repoint(spec, cluster="drill")[0])
    assert "EV[" in volta.read_text() and "EV[" in ida.read_text()


def test_cli_reapontar_exige_o_arquivo_da_volta(tmp_path):
    antes = _write_spec(tmp_path / "antes.yaml", _with_databases(_today()))

    with pytest.raises(SystemExit):
        ensaio.main(["reapontar", "--antes", str(antes), "--cluster", "drill", "--saida", str(tmp_path / "ida.json")])


@pytest.mark.parametrize("which", ["volta", "antes", "link"])
def test_cli_reapontar_recusa_ida_por_cima_de_outro_arquivo(tmp_path, capsys, which):
    """Ida e volta no mesmo arquivo deixariam só um deles; ida por cima do guardado perde a volta (achado do revisor)."""
    antes = _write_spec(tmp_path / "antes.yaml", _with_databases(_today()))
    ida = antes if which == "antes" else tmp_path / "ida.json"
    volta = ida if which == "volta" else tmp_path / "volta.json"
    if which == "link":  # link físico: caminhos diferentes, o mesmo arquivo
        os.link(antes, volta)
    frozen = antes.read_text()

    code = ensaio.main(["reapontar", "--antes", str(antes), "--cluster", "drill", "--saida", str(ida), "--saida-volta", str(volta)])

    assert code == 2 and "três arquivos diferentes" in capsys.readouterr().err
    assert antes.read_text() == frozen and not (tmp_path / "ida.json").exists()


# ── runbook ──────────────────────────────────────────────────────────────────


def test_runbook_cita_os_tres_subcomandos_e_a_porta_direta():
    text = _RUNBOOK.read_text(encoding="utf-8")

    for command in ("depois", "reapontar", "env"):
        assert re.search(rf'golive_ensaio\.py"? {command} ', text), command
    assert ":25060/" in text
    # O pool (25061) só aparece como proibição, nunca num comando.
    for line in text.splitlines():
        if "25061" in line:
            assert "nunca" in line.lower() or "não" in line.lower(), line
