"""Política do cache do Actions (#4791): main e fila viva nunca são despejados."""

from __future__ import annotations

from pathlib import Path

from scripts.ci_cache_cleanup import Cache, plan_cleanup

MB = 1_000_000


def cache(id_: int, ref: str, mb: int, accessed: str = "2026-12-14T00:00:00Z") -> Cache:
    return Cache(id=id_, ref=ref, size=mb * MB, last_accessed=accessed)


def test_fila_morta_e_pr_fechado_saem_mesmo_abaixo_do_limite():
    caches = [
        cache(1, "refs/heads/main", 1000),
        cache(2, "refs/heads/gh-readonly-queue/main/pr-1", 500),
        cache(3, "refs/pull/2/merge", 400),
        cache(4, "refs/pull/3/merge", 300),
    ]

    delete, _, after, over_limit = plan_cleanup(
        caches, {3}, set(), limit_bytes=9000 * MB, target_bytes=8000 * MB
    )

    assert [c.id for c in delete] == [2, 3]
    assert after == 1300 * MB
    assert over_limit is False


def test_pr_aberto_fica_abaixo_do_limite():
    caches = [
        cache(1, "refs/heads/main", 1000),
        cache(2, "refs/pull/5117/merge", 500),
    ]

    delete, _, after, over_limit = plan_cleanup(
        caches, {5117}, set(), limit_bytes=9000 * MB, target_bytes=8000 * MB
    )

    assert delete == []
    assert after == 1500 * MB
    assert over_limit is False


def test_acima_do_limite_apaga_pr_mais_antigo_ate_o_alvo():
    caches = [
        cache(1, "refs/heads/main", 2000),
        cache(2, "refs/pull/10/merge", 3000, "2026-12-10T00:00:00Z"),
        cache(3, "refs/pull/11/merge", 3000, "2026-12-11T00:00:00Z"),
        cache(4, "refs/pull/12/merge", 3000, "2026-12-12T00:00:00Z"),
    ]

    delete, before, after, over_limit = plan_cleanup(
        caches, {10, 11, 12}, set(), limit_bytes=9000 * MB, target_bytes=8000 * MB
    )

    assert [c.id for c in delete] == [2]
    assert before == 11000 * MB
    assert after == 8000 * MB
    assert over_limit is True


def test_nunca_apaga_main_nem_fila_viva():
    caches = [
        cache(1, "refs/heads/main", 2000),
        cache(2, "refs/heads/gh-readonly-queue/main/pr-1", 3000),
        cache(3, "refs/pull/7/merge", 6000),
    ]

    delete, _, after, _ = plan_cleanup(
        caches, {7}, {"refs/heads/gh-readonly-queue/main/pr-1"},
        limit_bytes=9000 * MB, target_bytes=8000 * MB,
    )

    assert [c.id for c in delete] == [3]
    assert after == 5000 * MB


def test_sem_pr_para_apagar_o_que_der_fica_e_o_aviso_sai():
    caches = [
        cache(1, "refs/heads/main", 6000),
        cache(2, "refs/heads/gh-readonly-queue/main/pr-1", 4000),
    ]

    delete, before, after, over_limit = plan_cleanup(
        caches, set(), {"refs/heads/gh-readonly-queue/main/pr-1"},
        limit_bytes=9000 * MB, target_bytes=8000 * MB,
    )

    assert delete == []
    assert before == 10000 * MB
    assert after == 10000 * MB
    assert over_limit is True


def test_cli_imprime_id_e_tamanho(tmp_path: Path, capsys):
    import json

    from scripts.ci_cache_cleanup import main

    caches = tmp_path / "caches.json"
    caches.write_text(
        json.dumps(
            {
                "actions_caches": [
                    {"id": 7, "ref": "refs/pull/9/merge", "size_in_bytes": 300 * MB},
                    {"id": 8, "ref": "refs/heads/main", "size_in_bytes": 1000 * MB},
                ]
            }
        )
    )
    open_prs = tmp_path / "open.txt"
    open_prs.write_text("")
    live = tmp_path / "live.txt"
    live.write_text("")

    assert main([
        "--caches", str(caches), "--open-prs", str(open_prs), "--live-queue", str(live),
        "--limit-mb", "9000", "--target-mb", "8000",
    ]) == 0

    out = capsys.readouterr()
    assert out.out.strip() == f"7 {300 * MB}"
    assert "apagar 1 caches" in out.err


def _main_cache(id_, key, mb, created, accessed):
    return Cache(id=id_, ref="refs/heads/main", size=mb * MB, last_accessed=accessed, key=key, created=created)


def test_sem_indice_no_main_nenhum_blob_sai():
    from datetime import UTC, datetime

    from scripts.ci_cache_cleanup import plan_main

    caches = [_main_cache(1, "buildkit-blob-1-sha256:" + "a" * 64, 300, "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z")]

    assert plan_main(caches, now=datetime(2026, 12, 14, tzinfo=UTC)) == []


def test_blob_tocado_pelo_indice_mais_novo_do_escopo_atrasado_fica():
    from datetime import UTC, datetime

    from scripts.ci_cache_cleanup import plan_main

    caches = [
        _main_cache(1, "index-web-1-x#1", 0, "2026-12-14T06:05:49Z", "2026-12-14T06:05:49Z"),
        _main_cache(2, "index-pos-1-x#3", 0, "2026-12-14T14:40:58Z", "2026-12-14T14:40:58Z"),
        _main_cache(3, "buildkit-blob-1-sha256:" + "a" * 64, 30, "2026-12-14T06:05:30Z", "2026-12-14T06:05:30Z"),
        _main_cache(4, "buildkit-blob-1-sha256:" + "b" * 64, 30, "2026-12-14T05:00:00Z", "2026-12-14T05:00:00Z"),
    ]

    assert [c.id for c in plan_main(caches, now=datetime(2026, 12, 14, 15, tzinfo=UTC))] == [4]


def test_chave_de_conteudo_so_sai_sem_leitura_ha_um_dia_e_com_substituta():
    from datetime import UTC, datetime

    from scripts.ci_cache_cleanup import plan_main

    old = "codeql-trap-1-2.27.6-javascript-" + "1" * 40
    new = "codeql-trap-1-2.27.6-javascript-" + "2" * 40
    caches = [
        _main_cache(1, old, 24, "2026-12-14T05:07:44Z", "2026-12-14T05:34:11Z"),
        _main_cache(2, new, 24, "2026-12-14T14:42:18Z", "2026-12-14T14:49:29Z"),
        _main_cache(3, "npm-Linux-X64-" + "9" * 64, 170, "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z"),
    ]

    assert plan_main(caches, now=datetime(2026, 12, 14, 15, tzinfo=UTC)) == []
    assert [c.id for c in plan_main(caches, now=datetime(2026, 12, 15, 6, tzinfo=UTC))] == [1]
