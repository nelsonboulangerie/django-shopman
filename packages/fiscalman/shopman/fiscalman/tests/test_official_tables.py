"""A conferência fiscal lê as tabelas oficiais de CEST e NCM (DEV-2026-1603), sem lista à mão."""

from __future__ import annotations

from datetime import date

import pytest
from shopman.fiscalman import cest_table
from shopman.fiscalman.classification import ProductFiscalClassification

pytestmark = pytest.mark.django_db  # a NCM pode vir do banco (table_versions)
TODAY = date(2026, 12, 24)


def _api(name):
    function = getattr(cest_table, name, None)
    assert function is not None, f"cest_table não oferece {name}"
    return function


def _warnings(ncm, cest, on=None):
    return cest_table.cest_ncm_warnings(ncm, cest, *([on] if on else []))


@pytest.mark.parametrize(
    ("ncm", "cest"),
    [
        ("22021000", "0300700"),  # água aromatizada: a lista à mão não tinha
        ("22021000", "0301100"),  # demais refrigerantes: idem
        ("22011000", "0300504"),  # água em demais embalagens descartáveis
        ("04061010", "1702401"),  # muçarela
        ("48202000", "1902100"),  # papelaria: fora do que a casa vende
        ("02109920", "1708701"),  # o Anexo cita 0210.99.00, que a NCM já dividiu
    ],
)
def test_any_official_cest_is_accepted_without_a_code_change(ncm, cest):
    assert _warnings(ncm, cest) == []


def test_revoked_cest_says_when_and_what_it_was():
    warnings = _warnings("22011000", "0300100")
    assert len(warnings) == 1
    assert "revogado em 01/06/2021" in warnings[0]
    assert "garrafa de vidro" in warnings[0]


def test_cest_in_force_carries_the_current_wording_not_the_old_one():
    """A página do CONFAZ traz as duas; em 17.024.00 e 17.011.00 pinta a antiga como se valesse."""
    entry = _api("cest_entry")
    assert entry("0301000", TODAY).description == "Refrigerante em vidro descartável"
    assert "17.024.05" in entry("1702400", TODAY).description
    assert entry("1701100", TODAY).ncm == "2009.89.2"
    assert entry("0300700", TODAY).annex == "IV"


def test_ncm_out_of_the_nomenclature_is_a_warning_not_an_error():
    product = ProductFiscalClassification(ncm="19059099")
    assert product.errors() == []
    assert any("NCM 19059099" in w for w in product.warnings())
    assert ProductFiscalClassification(ncm="19059090").warnings() == []


def test_options_for_an_ncm_come_with_the_official_text():
    options = {entry.cest: entry for entry in _api("cest_options")("22021000", TODAY)}
    assert {"0300700", "0301000", "0301001", "0301002", "0301100"} <= set(options)
    assert "0301003" not in options, "revogado não é opção"
    assert options["0301002"].description == "Refrigerante em lata"
    assert _api("cest_options")("", TODAY) == []


def test_ncm_description_goes_from_chapter_to_item():
    describe = _api("ncm_description")
    assert describe("04069020", TODAY).startswith("Leite e laticínios")
    assert "Queijos e requeijão" in describe("0406.90.20", TODAY)
    assert describe("19059099", TODAY) == ""


def test_a_change_with_a_future_date_only_counts_on_its_day(monkeypatch):
    entry = _api("CestEntry")
    versions = (
        entry("0399900", "IV", "999.0", "2202", "", "2027-01-31", "in_force", "Texto de hoje"),
        entry("0399900", "IV", "999.0", "2202", "2027-02-01", "", "revoked", "Texto de hoje"),
    )
    upcoming = (entry("0399800", "IV", "998.0", "2202", "2027-02-01", "", "in_force", "Código novo"),)
    monkeypatch.setattr(cest_table, "_cest_table", lambda: {"0399900": versions, "0399800": upcoming})
    assert _warnings("22021000", "0399900", date(2027, 1, 31)) == []
    assert "revogado em 01/02/2027" in _warnings("22021000", "0399900", date(2027, 2, 1))[0]
    assert "só vale a partir de 01/02/2027" in _warnings("22021000", "0399800", date(2027, 1, 31))[0]
    assert _warnings("22021000", "0399800", date(2027, 2, 1)) == []
