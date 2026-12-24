"""As tabelas oficiais de CEST e NCM vêm no pacote, inteiras e só com o que está em vigor (DEV-2026-1610).

Rodam também a partir do wheel instalado (``scripts/wheel_suite.py``, o job Wheel Sovereignty): sem o
``package-data`` do ``pyproject``, a leitura quebra ali.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from importlib.resources import files

import pytest

DATA = files("shopman.fiscalman") / "data"


def _rows(name):
    path = DATA / f"{name}.tsv"
    assert path.is_file(), f"{name}.tsv não veio no pacote"
    header, *lines = path.read_text(encoding="utf-8").splitlines()
    return [dict(zip(header.split("\t"), line.split("\t"), strict=True)) for line in lines]


def test_the_data_ships_with_the_package_and_nobody_edited_it_by_hand():
    assert (DATA / "sources.json").is_file(), "sources.json não veio no pacote"
    sources = json.loads((DATA / "sources.json").read_text(encoding="utf-8"))
    assert set(sources) == {"cest", "ncm"}
    for name, source in sources.items():
        digest = hashlib.sha256((DATA / f"{name}.tsv").read_bytes()).hexdigest()
        assert digest == source["sha256"], f"{name}.tsv não é o que o gerador gravou"
        assert source["rows"] == len(_rows(name))
        assert source["url"] and source["act"] and date.fromisoformat(source["read_on"])


def _dates_hold(source, today):
    """A última conferência não é anterior à leitura nem está no futuro: qualquer das duas calaria o aviso de tabela
    velha. O dia é o do UTC, com um de folga para o fuso de quem conferiu."""
    read_on = date.fromisoformat(source["read_on"])
    checked_on = date.fromisoformat(source.get("checked_on", source["read_on"]))
    return read_on <= checked_on <= today + timedelta(days=1)


def test_the_last_check_is_neither_before_the_reading_nor_in_the_future():
    sources = json.loads((DATA / "sources.json").read_text(encoding="utf-8"))
    assert all(_dates_hold(source, datetime.now(UTC).date()) for source in sources.values())


@pytest.mark.parametrize("checked_on, holds", [
    ("2026-12-24", True), ("2027-01-25", True), ("2027-01-26", True), ("2026-12-23", False), ("2027-01-27", False),
])
def test_the_date_rule_refuses_both_ends(checked_on, holds):
    assert _dates_hold({"read_on": "2026-12-24", "checked_on": checked_on}, date(2027, 1, 25)) is holds


def test_every_annex_from_ii_to_xxvi_is_there():
    annexes = {row["annex"] for row in _rows("cest") if row["status"] == "in_force"}
    sources = json.loads((DATA / "sources.json").read_text(encoding="utf-8"))
    assert annexes == set(sources["cest"]["annexes"]) and len(annexes) == 25


def test_the_wording_in_force_is_the_one_kept_and_the_revoked_code_is_marked():
    """O CONFAZ mostra as duas redações; em 17.024.00 e 17.011.00 pinta a antiga como se valesse."""
    rows = {row["cest"]: row for row in _rows("cest") if not row["valid_until"]}
    assert rows["0301000"]["description"] == "Refrigerante em vidro descartável"
    assert "17.024.05" in rows["1702400"]["description"]
    assert rows["1701100"]["ncm"] == "2009.89.2"
    assert (rows["0300100"]["status"], rows["0300100"]["valid_from"]) == ("revoked", "2021-06-01")


def test_the_nomenclature_goes_from_chapter_to_item():
    codes = {row["ncm"]: row["description"] for row in _rows("ncm")}
    assert {"04", "0406", "04069020", "19059090", "22021000"} <= set(codes)
    assert "19059099" not in codes
