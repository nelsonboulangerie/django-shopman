"""Aceite do #5807: a poda do `main` não espera 24 h pelo que já se sabe morto.

Medido em 24/12/2026, 08h14 UTC: o `main` tinha 9.605 MB, alvo 8.000. O #5808
mudou 12 locks e as chaves npm velhas ficaram ao lado das novas; cada deploy só
do `web` deixava ~80 MB de blob que nenhum índice citava. Falha por assertion no
`main` de antes: a limpeza não apaga nenhum dos dois.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

MB = 1_000_000
ROOT = Path(__file__).resolve().parents[2]
NOW = "2026-12-24T08:14:00+00:00"


def _key(*locks: bytes) -> str:
    return "npm-Linux-X64-" + hashlib.sha256(b"".join(hashlib.sha256(x).digest() for x in locks)).hexdigest()


APP, KIT = b"lock do pos", b"lock do kit"
LIVE = [_key(APP, KIT), _key(KIT)]
OLD = "npm-Linux-X64-" + "0" * 64


def _row(id_, key, created, accessed=None):
    return {"id": id_, "key": key, "ref": "refs/heads/main", "size_in_bytes": 100 * MB,
            "created_at": created, "last_accessed_at": accessed or created}


def _blob(id_, hexa, created, accessed=None):
    return _row(id_, "buildkit-blob-1-sha256:" + hexa * 64, created, accessed)


ROWS = [
    # npm: a velha foi lida há 15 h, ainda dentro das 24 h da regra antiga.
    _row(1, LIVE[0], "2026-12-23T17:26:00Z", "2026-12-24T06:14:00Z"),
    _row(2, LIVE[1], "2026-12-23T17:26:00Z", "2026-12-24T06:15:00Z"),
    _row(3, OLD, "2026-12-21T16:19:00Z", "2026-12-23T16:53:00Z"),
    # buildkit: o `nuxt` exportou às 17:30 e não mais; o `web`, duas vezes depois.
    _row(10, "index-nuxt-1-aaaa#1", "2026-12-23T17:30:00Z"),
    _row(11, "index-web-1-aaaa#2", "2026-12-24T01:03:00Z"),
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
            "--live-queue", str(tmp_path / "vazio"), "--now", NOW]
    try:
        main([*args, "--surfaces", str(tmp_path / "surfaces"), "--npm-dirs", "operator-kit", "pos-nuxt"])
    except SystemExit:
        raise AssertionError("a limpeza ainda não sabe qual chave npm é a de hoje (#5807)") from None
    return {int(line.split()[0]) for line in capsys.readouterr().out.splitlines()}


def test_sai_o_npm_de_lock_antigo_e_o_blob_que_nenhum_indice_cita(tmp_path: Path, capsys):
    assert _deleted(tmp_path, capsys, ROWS) == {3, 20}


def test_sem_todas_as_chaves_de_hoje_o_npm_antigo_fica(tmp_path: Path, capsys):
    sem_uma = [r for r in ROWS if r["id"] != 1]

    assert 3 not in _deleted(tmp_path, capsys, sem_uma)


def test_o_workflow_diz_a_limpeza_quais_apps_o_main_aquece():
    workflow = (ROOT / ".github" / "workflows" / "cache-cleanup.yml").read_text(encoding="utf-8")

    assert "--npm-dirs $npm_dirs" in workflow and "surface_contract.mjs matrix quality" in workflow
