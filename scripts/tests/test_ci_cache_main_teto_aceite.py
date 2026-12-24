"""Aceite do #5132: o `main` tem teto próprio e passar do alvo vira issue.

Medido em 14/12/2026, 11h50: o `main` sozinho tinha 9.272 MB de 10.148 MB, 5.464 MB
em blobs do buildkit que cada deploy deixa. A limpeza do #5121 nunca tocava no
`main` e só avisava no log. Falha por assertion no `main` de antes: não há poda
do `main` nem issue quando ele sozinho passa do alvo.

#5807, 24/12/2026, 08h14 UTC: 9.605 MB no `main`. O #5808 mudou 12 locks e as
chaves npm velhas ficaram ao lado das novas; cada deploy só do `web` deixava
~80 MB de blob que nenhum índice citava, e a limpeza não apagava nenhum dos dois.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CLEANUP = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "cache-cleanup.yml"
MB = 1_000_000
MAIN = "refs/heads/main"


def _row(id_, key, mb, created, accessed, ref=MAIN):
    return {"id": id_, "key": key, "ref": ref, "size_in_bytes": mb * MB,
            "created_at": created, "last_accessed_at": accessed}


# Recorte da listagem real de 14/12: dois escopos do buildkit, cada um com o
# índice velho (#1) e o novo (#2); blob só do build velho; blob reusado; a chave
# do Playwright mais velha do main, de 29/11.
ROWS = [
    _row(1, "index-web-1-f921bd05#1", 0, "2026-12-14T05:07:45Z", "2026-12-14T06:05:48Z"),
    _row(2, "index-web-1-f921bd05#2", 0, "2026-12-14T06:05:49Z", "2026-12-14T06:05:49Z"),
    _row(3, "index-storefront-nuxt-1-f921bd05#1", 0, "2026-12-14T05:44:55Z", "2026-12-14T14:40:57Z"),
    _row(4, "index-storefront-nuxt-1-f921bd05#2", 0, "2026-12-14T14:40:58Z", "2026-12-14T14:40:58Z"),
    _row(10, "buildkit-blob-1-sha256:" + "a" * 64, 293, "2026-12-14T05:44:54Z", "2026-12-14T05:44:54Z"),
    _row(11, "buildkit-blob-1-sha256:" + "b" * 64, 41, "2026-12-14T05:07:45Z", "2026-12-14T05:07:45Z"),
    _row(12, "buildkit-blob-1-sha256:" + "c" * 64, 56, "2026-12-07T17:39:54Z", "2026-12-14T14:40:30Z"),
    _row(13, "buildkit-blob-1-sha256:" + "d" * 64, 113, "2026-12-14T05:07:40Z", "2026-12-14T06:05:38Z"),
    _row(14, "buildkit-blob-1-sha256:" + "e" * 64, 293, "2026-12-14T14:40:54Z", "2026-12-14T14:40:54Z"),
    _row(20, "playwright-ubuntu26-X64-1.63.0-chromium-webkit-deps", 567, "2026-12-12T09:42:31Z", "2026-12-14T14:48:49Z"),
    _row(21, "playwright-ubuntu26-X64-1.63.0-chromium", 284, "2026-11-29T03:01:15Z", "2026-11-30T00:00:00Z"),
    _row(30, "npm-Linux-X64-" + "1" * 64, 183, "2026-12-10T09:33:29Z", "2026-12-12T05:29:47Z"),
    _row(31, "npm-Linux-X64-" + "2" * 64, 175, "2026-12-14T05:43:32Z", "2026-12-14T14:47:31Z"),
]
NOW = datetime(2026, 12, 14, 14, 50, tzinfo=UTC)


def _plan_main():
    try:
        from scripts.ci_cache_cleanup import _load_caches, plan_main
    except ImportError:
        raise AssertionError("a limpeza ainda não poda o main (#5132)") from None
    return _load_caches, plan_main


def test_main_perde_o_que_nenhuma_leitura_usa_e_guarda_o_vivo(tmp_path: Path):
    load, plan_main = _plan_main()
    path = tmp_path / "caches.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in ROWS))

    prune = {c.id for c in plan_main(load(path), now=NOW)}

    assert prune == {10, 11, 30}, "blob sem índice novo e npm substituído saem; o resto é vivo"
    assert not prune & {20, 21}, "chave do Playwright do main nunca sai"
    assert not prune & {1, 2, 3, 4}, "índice do buildkit nunca sai"


def test_main_acima_do_alvo_sai_com_codigo_3_e_relatorio(tmp_path: Path):
    try:
        from scripts.ci_cache_cleanup import main
    except ImportError:
        raise AssertionError("a limpeza não existe (#4791)") from None
    path = tmp_path / "caches.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in ROWS))
    (tmp_path / "prs").write_text("")
    (tmp_path / "fila").write_text("")
    report = tmp_path / "main.md"
    base = ["--caches", str(path), "--open-prs", str(tmp_path / "prs"),
            "--live-queue", str(tmp_path / "fila"), "--limit-mb", "9000",
            "--report", str(report), "--now", NOW.isoformat()]

    def run(target: str) -> int:
        try:
            return main([*base, "--target-mb", target])
        except SystemExit as exc:
            raise AssertionError(f"a limpeza não aceita o relatório do main: {exc}") from None

    assert run("8000") == 0
    assert not report.exists()
    assert run("1000") == 3, "main sozinho acima do alvo tem de virar fato"
    assert "acima do alvo" in report.read_text(encoding="utf-8")


def test_limpeza_abre_issue_quando_o_main_passa_do_alvo():
    workflow = yaml.safe_load(CLEANUP.read_text(encoding="utf-8"))
    steps = [s for job in workflow["jobs"].values() for s in job.get("steps", [])]
    runs = "\n".join(str(s.get("run", "")) for s in steps)
    titles = [str(s.get("env", {}).get("TITLE", "")) for s in steps]

    assert workflow["permissions"].get("issues") == "write", "a limpeza precisa abrir a issue"
    assert "Cache do main passou do alvo da limpeza" in titles
    assert "--report" in runs and "gh issue create" in runs and "gh issue close" in runs


AGORA = "2026-12-24T08:14:00+00:00"


def _key(*locks: bytes) -> str:
    return "npm-Linux-X64-" + hashlib.sha256(b"".join(hashlib.sha256(x).digest() for x in locks)).hexdigest()


APP, KIT = b"lock do pos", b"lock do kit"
LIVE = [_key(APP, KIT), _key(KIT)]
OLD = "npm-Linux-X64-" + "0" * 64


def _linha(id_, key, created, accessed=None):
    return {"id": id_, "key": key, "ref": "refs/heads/main", "size_in_bytes": 100 * MB,
            "created_at": created, "last_accessed_at": accessed or created}


def _blob(id_, hexa, created, accessed=None):
    return _linha(id_, "buildkit-blob-1-sha256:" + hexa * 64, created, accessed)


LINHAS = [
    # npm: a velha foi lida há 15 h, ainda dentro das 24 h da regra antiga.
    _linha(1, LIVE[0], "2026-12-23T17:26:00Z", "2026-12-24T06:14:00Z"),
    _linha(2, LIVE[1], "2026-12-23T17:26:00Z", "2026-12-24T06:15:00Z"),
    _linha(3, OLD, "2026-12-21T16:19:00Z", "2026-12-23T16:53:00Z"),
    # buildkit: o `nuxt` exportou às 17:30 e não mais; o `web`, duas vezes depois.
    _linha(10, "index-nuxt-1-aaaa#1", "2026-12-23T17:30:00Z"),
    _linha(11, "index-web-1-aaaa#2", "2026-12-24T01:03:00Z"),
    _blob(20, "a", "2026-12-23T19:45:00Z"),  # web velho, ninguém releu
    _blob(21, "b", "2026-12-24T01:02:50Z"),  # web de agora
    _blob(22, "c", "2026-12-23T17:29:50Z"),  # nuxt de agora
    _blob(23, "d", "2026-12-23T19:45:00Z", "2026-12-23T20:22:00Z"),  # relido: fica
    _blob(24, "e", "2026-12-24T08:10:00Z"),  # export em curso
]


def _deleted(tmp_path: Path, capsys, rows) -> set[int]:
    from scripts.ci_cache_cleanup import main

    for app, lock in (("pos-nuxt", APP), ("operator-kit", KIT)):
        (tmp_path / "surfaces" / app).mkdir(parents=True, exist_ok=True)
        (tmp_path / "surfaces" / app / "package-lock.json").write_bytes(lock)
    (tmp_path / "caches.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    (tmp_path / "vazio").write_text("")
    args = ["--caches", str(tmp_path / "caches.jsonl"), "--open-prs", str(tmp_path / "vazio"),
            "--live-queue", str(tmp_path / "vazio"), "--now", AGORA]
    try:
        main([*args, "--surfaces", str(tmp_path / "surfaces"), "--npm-dirs", "operator-kit", "pos-nuxt"])
    except SystemExit:
        raise AssertionError("a limpeza ainda não sabe qual chave npm é a de hoje (#5807)") from None
    return {int(line.split()[0]) for line in capsys.readouterr().out.splitlines()}


def test_sai_o_npm_de_lock_antigo_e_o_blob_que_nenhum_indice_cita(tmp_path: Path, capsys):
    assert _deleted(tmp_path, capsys, LINHAS) == {3, 20}


def test_sem_todas_as_chaves_de_hoje_o_npm_antigo_fica(tmp_path: Path, capsys):
    sem_uma = [r for r in LINHAS if r["id"] != 1]

    assert 3 not in _deleted(tmp_path, capsys, sem_uma)


def test_o_workflow_diz_a_limpeza_quais_apps_o_main_aquece():
    workflow = CLEANUP.read_text(encoding="utf-8")

    assert "--npm-dirs $npm_dirs" in workflow and "surface_contract.mjs matrix quality" in workflow
