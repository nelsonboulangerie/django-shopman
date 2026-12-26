"""O dia D cobra só os canais que abrem; o que espera o iFood sai dito, sem reprovar (DEV-2026-1696)."""

from __future__ import annotations

import pytest
import yaml

from scripts import check_release_readiness as readiness
from scripts import golive_ensaio as ensaio
from scripts import golive_spec_delta as delta
from scripts import release_readiness_target as target
from shopman.shop.tests.test_golive_spec_delta import _dia_d, _today

RESOLVER, SYNC = "SHOPMAN_FISCAL_EMISSION_RESOLVER", "IFOOD_MERCHANT_SYNC"
RELEASE = "sh -c 'python manage.py check --deploy && python manage.py migration_safety && python manage.py migrate --noinput'"


def _so_o_pdv(sync: str = "0") -> dict:
    """Tudo do dia D colado, menos o que só o iFood usa."""
    spec, hoje = _dia_d(), {e["key"]: e for e in _today()["envs"]}
    spec["envs"] = [hoje[RESOLVER] if e["key"] == RESOLVER else e for e in spec["envs"] if e["key"] != SYNC]
    spec["envs"].append({"key": SYNC, "value": sync})
    spec["databases"] = [{"name": "postgres", "engine": "PG", "cluster_name": "ensaio", "db_name": "shopman"}]
    for job in spec["jobs"]:
        job |= {"kind": "PRE_DEPLOY", "run_command": RELEASE}
    return spec


@pytest.fixture
def rodar(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(target, "http_get", lambda url: (200, '{"status": "ok", "checks": {"database": "ok"}}'))
    monkeypatch.setattr(target, "read_db_pool", lambda cluster, pool, **_: {"size": 10, "mode": "transaction"})

    def _rodar(main, spec: dict, *args: str, vivo: str = "--live-spec", antes: str = "--baseline") -> tuple[int, str]:
        (tmp_path / "vivo.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
        (tmp_path / "antes.yaml").write_text(yaml.safe_dump(_today()), encoding="utf-8")
        try:
            code = main([vivo, str(tmp_path / "vivo.yaml"), antes, str(tmp_path / "antes.yaml"), *args])
        except SystemExit as exc:
            code = exc.code
        saida = capsys.readouterr()
        return code, saida.out + saida.err

    return _rodar


def test_so_com_o_pdv_abrindo_o_script_libera_e_lembra_do_ifood(rodar):
    code, saida = rodar(delta.main, _so_o_pdv())
    assert code == 0, saida
    lembrete = saida.split("Quando abrir o iFood", 1)[1]
    assert f"{SYNC} = true" in lembrete and f"{RESOLVER}: acrescentar" in lembrete


def test_o_gate_libera_o_pdv_e_diz_o_que_espera_o_ifood(rodar):
    code, saida = rodar(readiness.main, _so_o_pdv(), "--target", vivo="--target-spec", antes="--target-baseline")
    [linha] = [x for x in saida.splitlines() if "target.closed_channels" in x] or [saida]
    assert "Quando abrir o iFood" in linha and SYNC in linha and RESOLVER in linha
    assert code == 0, saida


def test_no_dia_do_ifood_as_duas_chaves_voltam_a_ser_cobradas(rodar):
    code, saida = rodar(delta.main, _so_o_pdv(), "--canais", "pdv,ifood")
    assert (code, saida.count("[VIRAR]")) == (1, 2), saida
    gate = ("--target", "--target-canais", "pdv,ifood")
    code, saida = rodar(readiness.main, _so_o_pdv(), *gate, vivo="--target-spec", antes="--target-baseline")
    assert code == 1 and "[FAIL] target.cutover_switches" in saida and "[FAIL] target.money_and_fiscal" in saida


def test_com_o_ifood_fechado_a_loja_de_la_nao_pode_receber_o_horario_do_banco(rodar):
    code, saida = rodar(delta.main, _so_o_pdv(sync="1"))
    assert code == 1 and f"apagar {SYNC}" in saida, saida


def test_canal_escrito_errado_para_em_vez_de_passar_por_fechado(rodar):
    code, saida = rodar(delta.main, _so_o_pdv(), "--canais", "pdv,ifod")
    assert code == 2 and "use pdv, ifood" in saida, saida
    gate = ("--target", "--target-canais", "ifod")
    code, saida = rodar(readiness.main, _so_o_pdv(), *gate, vivo="--target-spec", antes="--target-baseline")
    assert code == 1 and "use pdv, ifood" in saida, saida


def test_o_spec_do_ensaio_so_muda_o_que_o_pdv_precisa(tmp_path, capsys):
    antes = tmp_path / "antes.yaml"
    antes.write_text(yaml.safe_dump(_today()), encoding="utf-8")
    assert ensaio.main(["depois", "--antes", str(antes), "--saida", str(tmp_path / "depois.json")]) == 0
    mudou = capsys.readouterr().out
    assert "SHOPMAN_GO_LIVE = true" in mudou and SYNC not in mudou and RESOLVER not in mudou
