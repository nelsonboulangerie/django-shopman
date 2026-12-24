"""Aceite do #5226: a base do overlay do CodeQL não acumula no `main`.

Medido em 16/12/2026, 22h35: o `main` tinha 9.474 MB, 4.027 MB do CodeQL, 11 bases do
overlay (~380 MB cada), uma por push no `main`. A ação restaura pelo prefixo da chave, que
devolve só a mais nova; nenhuma base foi lida depois de nascer a seguinte. A limpeza do
#5132 não reconhecia a chave (termina em ``-<run>-<tentativa>``, não no hash) e nunca a
podava. Falha por assertion no `main` de antes: nenhuma base sai e o `main` fica acima do
alvo de 8.000 MB, que não sobe.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from scripts.ci_cache_cleanup import _load_caches, main, plan_main

CLEANUP = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "cache-cleanup.yml"
MB = 1_000_000
MAIN = "refs/heads/main"
JS = "codeql-overlay-base-database-2-6da355243179ee51-javascript-2.27.7-"
PY = "codeql-overlay-base-database-2-f3515dc2db55bf23-python-2.27.7-"
NOW = datetime(2026, 12, 16, 22, 35, tzinfo=UTC)


def _row(id_, key, mb, created, accessed):
    return {"id": id_, "key": key, "ref": MAIN, "size_in_bytes": mb * MB,
            "created_at": created, "last_accessed_at": accessed}


# A listagem de 16/12, 22h35: as 11 bases do overlay como estavam (ids trocados por
# 1 a 11) e o resto do `main` com o tamanho medido por família (blob, npm, Playwright e
# pip vivos não saem). As bases 5 e 10 foram lidas há 10 min: esperam a margem.
ROWS = [
    _row(1, JS + "4975d94e0c1429c65aa7529778646a10e1317a59-49907141652-1", 381, "2026-12-16T21:21:57Z", "2026-12-16T21:24:18Z"),
    _row(2, JS + "ae27bde38500815dd8237c6a0eba06a0d4b47c30-49908154304-1", 383, "2026-12-16T21:27:32Z", "2026-12-16T21:36:18Z"),
    _row(3, JS + "15ae55e1a1dfaf0ca97a198a4531aa02cdcd1761-49910208497-1", 382, "2026-12-16T21:36:27Z", "2026-12-16T21:56:22Z"),
    _row(4, JS + "8d8bf0701e1aa01c80bfed12e73139938be2e8e9-49914325883-1", 382, "2026-12-16T21:57:18Z", "2026-12-16T22:16:53Z"),
    _row(5, JS + "534253f34c7cee76861eba96752b06fdeed8eebf-49919048507-1", 381, "2026-12-16T22:22:01Z", "2026-12-16T22:25:23Z"),
    _row(6, JS + "60bb9db518ca654e96132d33782d2cd5651c34e4-49920075621-1", 380, "2026-12-16T22:28:07Z", "2026-12-16T22:28:07Z"),
    _row(7, PY + "4975d94e0c1429c65aa7529778646a10e1317a59-49907141652-1", 343, "2026-12-16T21:22:36Z", "2026-12-16T21:24:08Z"),
    _row(8, PY + "ae27bde38500815dd8237c6a0eba06a0d4b47c30-49908154304-1", 340, "2026-12-16T21:27:28Z", "2026-12-16T21:36:27Z"),
    _row(9, PY + "15ae55e1a1dfaf0ca97a198a4531aa02cdcd1761-49910208497-1", 344, "2026-12-16T21:39:55Z", "2026-12-16T21:56:22Z"),
    _row(10, PY + "8d8bf0701e1aa01c80bfed12e73139938be2e8e9-49914325883-1", 343, "2026-12-16T21:59:54Z", "2026-12-16T22:25:23Z"),
    _row(11, PY + "60bb9db518ca654e96132d33782d2cd5651c34e4-49920075621-1", 343, "2026-12-16T22:31:30Z", "2026-12-16T22:31:30Z"),
    _row(12, "codeql-trap-1-2.27.7-javascript-fcaac3511588b00d54404d64bf84d7f4620dc091", 25, "2026-12-15T09:42:57Z", "2026-12-16T22:25:12Z"),
    _row(13, "buildkit-blob-1-sha256:" + "a" * 64, 2522, "2026-12-16T21:56:00Z", "2026-12-16T22:29:00Z"),
    _row(14, "index-web-1-f921bd05#109", 0, "2026-12-16T22:29:39Z", "2026-12-16T22:29:39Z"),
    _row(20, "npm-Linux-X64-" + "1" * 64, 1781, "2026-12-15T00:29:15Z", "2026-12-16T22:26:49Z"),
    _row(30, "playwright-ubuntu26-X64-1.63.0-chromium-webkit-deps", 852, "2026-12-12T09:42:31Z", "2026-12-16T22:27:26Z"),
    _row(40, "setup-python-Linux-x64-26.04-Ubuntu-python-3.12.16-pip-" + "b" * 64, 292, "2026-12-16T18:05:50Z", "2026-12-16T22:33:42Z"),
]


def _caches(tmp_path: Path) -> Path:
    path = tmp_path / "caches.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in ROWS))
    return path


def test_base_do_overlay_substituida_sai_e_a_mais_nova_fica(tmp_path: Path):
    prune = {c.id for c in plan_main(_load_caches(_caches(tmp_path)), now=NOW)}

    assert prune == {1, 2, 3, 4, 7, 8, 9}, "a ação só lê a base mais nova de cada linguagem"
    assert not prune & {6, 11}, "a base mais nova de cada linguagem fica"
    assert not prune & {5, 10}, "base lida há menos de 15 min não sai no meio de um download"


def test_o_main_volta_para_baixo_do_alvo_sem_subir_o_alvo(tmp_path: Path):
    (tmp_path / "prs").write_text("")
    (tmp_path / "fila").write_text("")
    report = tmp_path / "main.md"

    code = main([
        "--caches", str(_caches(tmp_path)), "--open-prs", str(tmp_path / "prs"),
        "--live-queue", str(tmp_path / "fila"), "--limit-mb", "9000", "--target-mb", "8000",
        "--report", str(report), "--now", NOW.isoformat(),
    ])

    assert code == 0, "com as bases substituídas fora, o main cabe nos 8.000 MB"
    assert not report.exists()


def test_base_ja_substituida_nao_abre_o_alerta_enquanto_espera_a_margem(tmp_path: Path):
    """#5826, 24/12: 7.254 MB vivos mais duas bases recém-substituídas davam 8.000 e uma issue por push."""
    (tmp_path / "vazio").write_text("")
    base = ["--caches", str(_caches(tmp_path)), "--open-prs", str(tmp_path / "vazio"),
            "--live-queue", str(tmp_path / "vazio"), "--limit-mb", "9000", "--now", NOW.isoformat()]

    # Ficam 6.919 MB, 724 deles nas bases 5 e 10, que saem na rodada seguinte.
    assert main([*base, "--target-mb", "6500"]) == 0, "o que já vai sair não é o main acima do alvo"
    assert main([*base, "--target-mb", "6000"]) == 3, "sem as bases ainda passa: o alerta continua"


def _roda(tmp_path: Path, rows: list[dict], target: str) -> tuple[int, str]:
    (tmp_path / "caches.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    (tmp_path / "vazio").write_text("")
    report = tmp_path / "main.md"
    code = main([
        "--caches", str(tmp_path / "caches.jsonl"), "--open-prs", str(tmp_path / "vazio"),
        "--live-queue", str(tmp_path / "vazio"), "--limit-mb", "9000", "--target-mb", target,
        "--report", str(report), "--now", NOW.isoformat(),
    ])
    return code, report.read_text(encoding="utf-8") if report.exists() else ""


@pytest.mark.parametrize("ilegivel", [None, "", "ontem"])
def test_base_mais_nova_sem_data_nao_faz_a_anterior_contar_como_de_saida(tmp_path: Path, ilegivel):
    """Revisor do #5827: a poda não apaga a anterior, então ela conta e o alerta abre."""
    rows = [
        _row(1, JS + "a" * 40 + "-1-1", 400, "2026-12-16T21:21:57Z", "2026-12-16T21:24:18Z"),
        _row(2, JS + "b" * 40 + "-2-1", 400, "2026-12-16T21:27:32Z", ilegivel),
        _row(3, "playwright-ubuntu26-X64-1.63.0-chromium", 7500, "2026-12-12T09:42:31Z", "2026-12-16T22:27:26Z"),
    ]

    code, body = _roda(tmp_path, rows, "8000")

    assert code == 3 and "8300 MB depois da poda" in body


def test_as_familias_somam_o_total_e_a_base_de_saida_aparece_a_parte(tmp_path: Path):
    rows = [
        _row(1, JS + "a" * 40 + "-1-1", 400, "2026-12-16T21:00:00Z", "2026-12-16T21:05:00Z"),
        _row(2, JS + "b" * 40 + "-2-1", 400, "2026-12-16T22:20:00Z", "2026-12-16T22:25:00Z"),
        _row(3, JS + "c" * 40 + "-3-1", 400, "2026-12-16T22:30:00Z", "2026-12-16T22:30:00Z"),
        _row(4, "setup-python-Linux-x64-pip-" + "b" * 64, 5000, "2026-12-15T00:00:00Z", "2026-12-16T22:33:00Z"),
    ]

    code, body = _roda(tmp_path, rows, "4500")

    total = int(re.search(r"está em (\d+) MB", body).group(1))
    familias = body.split("Por família:")[1].splitlines()[0]
    assert code == 3
    assert total == sum(int(mb) for mb in re.findall(r"[a-z]+ (\d+) MB", familias)) == 5400
    assert "De saída, fora da conta: 400 MB" in body


def test_o_alvo_da_limpeza_nao_subiu():
    workflow = yaml.safe_load(CLEANUP.read_text(encoding="utf-8"))
    envs = [s.get("env", {}) for job in workflow["jobs"].values() for s in job.get("steps", [])]
    target = [int(env["TARGET_MB"]) for env in envs if "TARGET_MB" in env]

    assert target and max(target) <= 8000, "o conserto é podar o que ninguém lê, não subir o alvo"
