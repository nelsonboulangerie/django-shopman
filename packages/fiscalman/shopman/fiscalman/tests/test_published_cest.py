"""O ``cest.json`` publicado por uma máquina no Brasil é dado de fora: o que não confere não entra (DEV-2026-1621)."""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta

import pytest
from django.utils import timezone
from shopman.fiscalman import cest_table, table_versions
from shopman.fiscalman.official_sources import CEST_URL, Suspicious

pytestmark = pytest.mark.django_db
WATER = "0300100"


@pytest.fixture(autouse=True)
def _nothing_remembered():
    yield
    table_versions._active.clear()
    cest_table._version.cache_clear()


def published(*, drop=0, change=0, day=None, edit=None, **fields):
    """O arquivo com a tabela do pacote e as mudanças pedidas; ``edit`` mexe na tabela, ``fields`` nos campos."""
    assert hasattr(table_versions, "ingest_cest"), "o CEST não chega sem deploy"
    header, *lines = cest_table.shipped_table("cest").splitlines()
    lines = [f"{line} (nova redação)" if n < change else line for n, line in enumerate(lines[drop:])]
    table = [header, *(edit(lines) if edit else lines)]
    return json.dumps({"url": CEST_URL, "act": "Convênio ICMS 1/27", "checked_on": (day or timezone.localdate()).isoformat(),
                       "rows": len(table) - 1, "sha256": hashlib.sha256(("\n".join(table) + "\n").encode()).hexdigest(),
                       "table": table} | fields)


def ingest(raw):
    return table_versions.ingest_cest(raw, timezone.localdate())


def test_the_same_table_saves_nothing_and_tells_the_day_it_was_checked():
    done = ingest(published())
    assert (done.outcome, done.read_on) == ("same", timezone.localdate())
    assert not table_versions.FiscalTableVersion.objects.exists()


def test_a_new_wording_is_in_use_and_the_ncm_does_not_move(django_capture_on_commit_callbacks):
    code = cest_table.shipped_table("cest").splitlines()[1].split("\t")[0]
    before = cest_table._ncm_table()
    with django_capture_on_commit_callbacks(execute=True):
        done = ingest(published(change=1))
    assert (done.outcome, done.changes["changed"], done.version.source_url) == ("applied", [code], CEST_URL)
    assert cest_table._cest_table()[code][-1].description.endswith("(nova redação)")
    assert cest_table._ncm_table() is before


@pytest.mark.parametrize("change", [{"drop": 1}, {"change": 43}])
def test_a_code_that_vanishes_or_too_many_changes_wait_for_a_person(change):
    done = ingest(published(**change))
    assert done.outcome == "suspect" and table_versions.current_version("cest") is None
    table_versions.reactivate(done.version, by="dono")
    assert table_versions.current_version("cest") == done.version


def test_an_older_file_does_not_undo_a_newer_one():
    first = ingest(published(change=1)).version
    assert ingest(published(day=timezone.localdate() - timedelta(days=1))).outcome == "older"
    assert table_versions.current_version("cest") == first


def _swap(column, value):
    def edit(lines):
        cells = lines[0].split("\t")
        cells[column] = value
        return ["\t".join(cells), *lines[1:]]
    return edit


@pytest.mark.parametrize("wrong", [
    {"day": date(2999, 1, 1)},
    {"url": "https://exemplo.test/tabela"},
    {"rows": 3},
    {"sha256": "0" * 64},
    {"act": "Convênio <b>1/27"},
    {"act": None},
    {"checked_on": "ontem"},
    {"table": []},
    {"table": "cest"},
    {"edit": _swap(0, "01.001.00")},
    {"edit": _swap(1, "XXX")},
    {"edit": _swap(3, "qualquer")},
    {"edit": _swap(4, "2027-13-01")},
    {"edit": _swap(5, "0001-01-01x")},
    {"edit": _swap(6, "talvez")},
    {"edit": _swap(7, "Texto <script src=x")},
    {"edit": _swap(7, "")},
    {"edit": lambda lines: [lines[0], *lines]},
    {"edit": lambda lines: ["poucas\tcolunas", *lines]},
    {"edit": lambda lines: [line for line in lines if "\tXXVI\t" not in line]},
], ids=lambda wrong: next(iter(wrong)))
def test_what_does_not_check_out_never_enters(wrong):
    with pytest.raises(Suspicious):
        ingest(published(**wrong))
    assert not table_versions.FiscalTableVersion.objects.exists()


@pytest.mark.parametrize("raw", ["", "[]", "null", "<html>", "[" * 100_000, '{"table": [1, 2]}'])
def test_what_is_not_the_file_is_refused_with_a_reason(raw):
    assert hasattr(table_versions, "ingest_cest"), "o CEST não chega sem deploy"
    with pytest.raises(Suspicious):
        ingest(raw)
