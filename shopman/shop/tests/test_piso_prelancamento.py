"""Aceite da DEV-2026-1147 (#4238, item 3): o piso das superfícies entende pré-lançamento."""

from __future__ import annotations

import json
from pathlib import Path

from shopman.shop.tests.test_surface_versions_gate import PISOS, abaixo_do_piso


def _locks(root: Path, terser_pos: str) -> None:
    apps = {app for _, (_, of) in PISOS.items() for app in of}
    for app in apps:
        terser = terser_pos if app == "pos-nuxt" else "5.51.5"
        packages = {"node_modules/terser": {"version": terser}, "node_modules/node-forge": {"version": "1.4.10"}}
        (root / "surfaces" / app).mkdir(parents=True, exist_ok=True)
        (root / "surfaces" / app / "package-lock.json").write_text(json.dumps({"packages": packages}))


def _resultado(root: Path) -> list[str] | str:
    try:
        return abaixo_do_piso(root)
    except Exception as exc:  # o aceite afirma sobre o resultado, não sobre a exceção
        return f"quebrou: {exc!r}"


def test_pre_lancamento_acima_do_piso_passa(tmp_path: Path) -> None:
    _locks(tmp_path, "5.52.0-beta.1")
    assert _resultado(tmp_path) == []


def test_pre_lancamento_do_proprio_piso_fica_abaixo(tmp_path: Path) -> None:
    _locks(tmp_path, "5.51.4-beta.1")  # 5.51.4-beta.1 < 5.51.4 pela ordem do semver
    resultado = _resultado(tmp_path)
    assert isinstance(resultado, list) and len(resultado) == 1
    assert "pos-nuxt" in resultado[0] and "5.51.4-beta.1" in resultado[0]


def test_versao_do_piso_com_ou_sem_build_passa(tmp_path: Path) -> None:
    _locks(tmp_path, "5.51.4")
    assert _resultado(tmp_path) == []
    _locks(tmp_path, "5.51.4+build.7")
    assert _resultado(tmp_path) == []
