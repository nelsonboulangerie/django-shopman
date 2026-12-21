"""O gate do corte confere o pool PgBouncer do banco do app (L152, #5584).

Todos os processos Django do app (web-operator com o PDV, web-storefront, os workers e o
release) dividem as conexões de SERVIDOR do pool PgBouncer, em modo transaction. A conta do
pico do balcão (``docs/guides/deploy-digitalocean.md``) pede 10; o alpha tem 5. O passo de
subir é de infraestrutura (``go-live-preflight.md`` §2), e o ``production-readiness
target=1`` reprova o corte enquanto o pool não estiver no tamanho, com o comando exato.
"""

from __future__ import annotations

import json
import subprocess

from scripts import check_release_readiness as readiness
from scripts import release_readiness_target as target
from shopman.backstage.tests.test_release_readiness_target import _FLIPPED, _healthy, _spec


def _gate(tmp_path, monkeypatch, capsys, spec: dict, read_pool) -> dict:
    import yaml

    spec_file = tmp_path / "vivo.yaml"
    spec_file.write_text(yaml.safe_dump(spec), encoding="utf-8")
    monkeypatch.setattr(target, "http_get", _healthy)
    monkeypatch.setattr(target, "read_db_pool", read_pool, raising=False)
    readiness.main(["--target", "--target-spec", str(spec_file), "--doctl-context", "ctx-do", "--json"])
    return {check["id"]: check for check in json.loads(capsys.readouterr().out)["checks"]}


def test_pool_de_5_reprova_o_corte_com_o_comando_que_acerta(tmp_path, monkeypatch, capsys):
    lidos = []

    def pool_de_hoje(cluster, pool, **_):
        lidos.append((cluster, pool))
        return {"cluster_id": "dd2c", "size": 5, "mode": "transaction", "db": "shopman", "user": "shopman"}

    checks = _gate(tmp_path, monkeypatch, capsys, _spec(_FLIPPED), pool_de_hoje)

    assert checks.get("target.db_pool", {}).get("status") == "failed", checks.get("target.db_pool")
    assert lidos == [("shopman-staging-postgres", "shopman-staging-pool")]
    comando = checks["target.db_pool"]["details"]["change"]
    assert comando == [
        "doctl --context ctx-do databases pool update dd2c shopman-staging-pool --size=10 --mode=transaction "
        "--db=shopman --user=shopman"
    ]
    assert checks["target.db_pool"]["details"]["today"] == ["shopman-staging-postgres/shopman-staging-pool: 5 conexões, modo transaction"]
    # Pronto para colar: o shell lê o comando inteiro como argumentos, nada de redirecionamento ou glob.
    assert subprocess.run(["sh", "-c", f'printf "%s\\n" {comando[0].removeprefix("doctl ")}'], capture_output=True,
                          text=True, check=True).stdout.split() == comando[0].split()[1:]


def test_pool_de_10_em_transaction_passa(tmp_path, monkeypatch, capsys):
    checks = _gate(
        tmp_path, monkeypatch, capsys, _spec(_FLIPPED),
        lambda cluster, pool, **_: {"cluster_id": "dd2c", "size": 10, "mode": "transaction"},
    )

    assert checks.get("target.db_pool", {}).get("status") == "passed", checks.get("target.db_pool")


def test_pool_em_modo_session_reprova_mesmo_grande(tmp_path, monkeypatch, capsys):
    checks = _gate(
        tmp_path, monkeypatch, capsys, _spec(_FLIPPED),
        lambda cluster, pool, **_: {"cluster_id": "dd2c", "size": 20, "mode": "session"},
    )

    assert checks.get("target.db_pool", {}).get("status") == "failed", checks.get("target.db_pool")


def test_componente_que_vai_direto_ao_banco_reprova(tmp_path, monkeypatch, capsys):
    spec = _spec(_FLIPPED, service_envs={"DATABASE_URL": "${postgres.DATABASE_URL}"})
    checks = _gate(
        tmp_path, monkeypatch, capsys, spec,
        lambda cluster, pool, **_: {"cluster_id": "dd2c", "size": 10, "mode": "transaction"},
    )

    assert checks.get("target.db_pool", {}).get("status") == "failed", checks.get("target.db_pool")
    assert checks["target.db_pool"]["details"]["components"] == ["web-storefront"]


def test_pool_que_nao_se_le_reprova(tmp_path, monkeypatch, capsys):
    def sem_acesso(cluster, pool, **_):
        raise RuntimeError("doctl databases pool falhou: 403")

    checks = _gate(tmp_path, monkeypatch, capsys, _spec(_FLIPPED), sem_acesso)

    assert checks.get("target.db_pool", {}).get("status") == "failed", checks.get("target.db_pool")
    assert "403" in checks["target.db_pool"]["message"]


def test_a_leitura_do_pool_nao_deixa_sair_a_senha(monkeypatch):
    ler = getattr(target, "read_db_pool", None)
    assert callable(ler), "o gate não lê o pool do banco"
    respostas = {
        "list": [{"id": "dd2c", "name": "shopman-staging-postgres"}, {"id": "outro", "name": "outro"}],
        "get": {"name": "shopman-staging-pool", "mode": "transaction", "size": 5, "db": "shopman", "user": "shopman",
                "connection": {"uri": "postgresql://shopman:segredo-do-pool@h:25061/shopman", "password": "segredo-do-pool"}},
    }
    chamadas = []

    def run(args, **_):
        chamadas.append(args)
        corpo = respostas["get" if "pool" in args else "list"]
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(corpo), stderr="")

    monkeypatch.setattr(target.subprocess, "run", run)

    lido = ler("shopman-staging-postgres", "shopman-staging-pool", context="ctx")

    assert lido == {"cluster_id": "dd2c", "size": 5, "mode": "transaction", "db": "shopman", "user": "shopman"}
    assert "segredo-do-pool" not in json.dumps(lido)
    assert chamadas[-1][:8] == ["doctl", "--context", "ctx", "databases", "pool", "get", "dd2c", "shopman-staging-pool"]
