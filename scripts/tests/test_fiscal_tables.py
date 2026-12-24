"""O gerador das tabelas de CEST e NCM (DEV-2026-1604 e DEV-2026-1610): só o que está em vigor, e recusa em vez de tabela menor.

A página é sintética, com a marcação do CONFAZ: a cor da célula é A7 (em vigor) ou A9 (antiga).
"""

from __future__ import annotations

import json
from datetime import date

import pytest

try:
    from scripts import build_fiscal_tables as tables
except ImportError:

    class _Missing:  # reprova por asserção dentro do teste, não na coleta nem na fixture
        def __getattr__(self, name):
            raise AssertionError("o leitor das fontes oficiais não mora no fiscalman")

    tables = _Missing()

# O leitor mora no pacote: o check-fast escolhe este teste quando ele muda.
EXERCISES = ("packages/fiscalman/shopman/fiscalman/official_sources.py",)
TODAY = date(2026, 12, 24)
ANNEXES = "II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX XXI XXII XXIII XXIV XXV XXVI".split()
NEW, OLD = "A7-2Tabelajustificado", "A9-2Tabelajustificadoverde"


def row(*cells, css=NEW):
    return "<tr>" + "".join(f'<td><p class="{css}">{c}</p></td>' for c in cells) + "</tr>"


def note(text):
    return f'<tr><td colspan="4"><p class="A8-1Remissao">{text}</p></td></tr>'


def page(**extra):
    """Os 25 anexos, cada um com um item em vigor; `extra` troca as linhas de um anexo (None o tira)."""
    parts = []
    for number, annex in enumerate(ANNEXES, start=1):
        rows = extra.get(annex, [row("1.0", f"{number:02d}.001.00", "2202.10.00", f"Item do anexo {annex}")])
        if rows is not None:
            table = "".join([row("ITEM", "CEST", "NCM/SH", "DESCRIÇÃO"), *rows])
            parts.append(f"<p>ANEXO {annex}</p><p>TÍTULO {annex}</p><table>{table}</table><p>&nbsp;</p>")
    return "<p>ANEXO I</p><p>SEGMENTOS</p>" + "".join(parts) + "<p>ANEXO XXVII</p><p>fora da tabela</p>"


def ncm(*entries):
    items = [{"Codigo": code, "Descricao": text, "Data_Inicio": start, "Data_Fim": end}
             for code, text, start, end in entries or [("2202.10.00", "- Águas", "01/04/2022", "31/12/9999")]]
    return json.dumps({"Ato": "Resolução Gecex nº 1/2026", "Nomenclaturas": items})


def cest(rows_iv):
    rows, *_ = tables.read_cest(page(IV=rows_iv), TODAY.isoformat())
    return [r for r in rows if r.annex == "IV"]


def test_the_note_decides_even_when_the_page_paints_the_old_row_as_current():
    rows = cest([
        note("Nova redação dada ao item 24.0 do Anexo IV pelo Conv. ICMS 108/22, efeitos a partir de 01.09.22."),
        row("24.0", "03.024.00", "0406", "Queijos, texto novo"),
        note("Redação original, efeitos até 31.08.22."),
        row("24.0", "03.024.00", "0406", "Queijos, texto antigo"),
        row("24.1", "03.024.01", "0406.10.10", "Queijo muçarela"),
    ])
    assert [(r.cest, r.valid_from, r.description) for r in rows] == [
        ("0302400", "2022-09-01", "Queijos, texto novo"), ("0302401", "", "Queijo muçarela")]


def test_revoked_code_is_marked_and_keeps_the_last_text_it_had():
    (revoked, _) = cest([
        note("Revogado o item 35.1 do Anexo IV pelo Conv. ICMS 38/19, efeitos a partir de 01.07.19."),
        row("35.1", "REVOGADO"),
        note("Redação original, efeitos até 30.06.19."),
        row("35.1", "03.035.01", "3401.19.00", "Lenços umedecidos", css=OLD),
        row("36.0", "03.036.00", "3401.20.10", "Sabões"),
    ])
    assert (revoked.cest, revoked.status, revoked.valid_from, revoked.description, revoked.ncm) == (
        "0303501", "revoked", "2019-07-01", "Lenços umedecidos", "3401.19.00")


def test_a_change_published_ahead_keeps_both_texts_each_with_its_dates():
    rows = cest([
        note("Nova redação dada ao item 1.0 do Anexo IV pelo Conv. ICMS 1/26, efeitos a partir de 01.02.27."),
        row("1.0", "03.001.00", "2202", "Texto que ainda vai valer"),
        note("Redação original, efeitos até 31.01.27."),
        row("1.0", "03.001.00", "2202", "Texto de hoje", css=OLD),
    ])
    assert [(r.valid_from, r.valid_until, r.description) for r in rows] == [
        ("", "2027-01-31", "Texto de hoje"), ("2027-02-01", "", "Texto que ainda vai valer")]


def test_chapters_become_their_numbers():
    (only,) = cest([row("1.0", "03.001.00", "Capítulos 13 e 15 a 17", "Outros")])
    assert only.ncm == "13 15 16 17"


@pytest.mark.parametrize("scope", ["1.0 a 3.0", "1.0 ao 3.0", "1.0 até 3.0", "1.0, 2.0, 2.1 e 3.0", "1.0 a 2.1 e 3.0"])
def test_a_note_for_a_range_of_items_dates_every_item_in_it(scope):
    rows = cest([
        note(f"Nova redação dada aos itens {scope} do Anexo IV pelo Conv. ICMS 1/26, efeitos a partir de 01.02.27."),
        *(row(item, cest, "2202", "Novo") for item, cest in (
            ("1.0", "03.001.00"), ("2.0", "03.002.00"), ("2.1", "03.002.01"), ("3.0", "03.003.00"))),
        row("4.0", "03.004.00", "2202", "Fora da nota"),
    ])
    assert {r.item: r.valid_from for r in rows} == {
        "1.0": "2027-02-01", "2.0": "2027-02-01", "2.1": "2027-02-01", "3.0": "2027-02-01", "4.0": ""}


@pytest.mark.parametrize("scope", ["01.085.00", "03.085.00 e 03.086.00", "03.085.00 a 03.086.00"])
def test_a_note_that_cites_the_whole_cest_dates_its_items_and_is_reported(scope):
    rows, _, _, odd = tables.read_cest(page(IV=[
        note(f"Nova redação dada ao item {scope} do Anexo IV pelo Conv. ICMS 1/26, efeitos a partir de 01.02.27."),
        row("85.0", "03.085.00", "2202", "A"), row("86.0", "03.086.00", "2202", "B")]), TODAY.isoformat())
    dates = {r.item: r.valid_from for r in rows if r.annex == "IV"}
    assert dates == {"85.0": "2027-02-01", "86.0": "2027-02-01" if "086" in scope else ""}
    assert odd == ["03.085.00"]


@pytest.mark.parametrize("cell", ["Capítulos 01 a 03", "Capítulos 01 ao 03", "Capítulos 1 até 3", "Capítulos 1, 2 e 3"])
def test_a_range_of_chapters_keeps_the_ones_in_the_middle(cell):
    (only,) = cest([row("1.0", "03.001.00", cell, "Outros")])
    assert only.ncm == "01 02 03"


@pytest.mark.parametrize(("html", "says"), [
    (page(IV=[row("1.0", "03.001.00", "Capítulos", "sem número")]), "lista de números que não sei ler"),
    (page(IV=[row("1.0", "03.001.00", "Capítulos 1 exceto 3", "palavra nova")]), "lista de números que não sei ler"),
    (page(IV=[row("1.0", "03.001.00", "Capítulos 5 a 3", "invertida")]), "de trás para a frente"),
    (page(IV=[row("1.0", "03.001.00", "Capítulo 00", "inexistente")]), "capítulo que não existe"),
    (page(IV=[row("1.0", "03.001.00", "Capítulo 22.02", "posição, não capítulo")]), "lista de números que não sei ler"),
    (page(IV=[note("Nova redação dada ao item 1.0 do Anexo IV pelo Conv. ICMS 1/26, efeitos a partir de 31.02.27."),
              row("1.0", "03.001.00", "2202", "A")]), "data que não existe"),
    (page(IV=[note("Nova redação dada ao item 1.0.0 do Anexo IV pelo Conv. ICMS 1/26, efeitos a partir de 01.02.27."),
              row("1.0", "03.001.00", "2202", "A")]), "lista de números que não sei ler"),
    (page(IV=[note("Nova redação dada aos itens 1.0 exceto 1.1 do Anexo IV pelo Conv. ICMS 1/26, efeitos a partir de "
                   "01.02.27."), row("1.0", "03.001.00", "2202", "A")]), "lista de números que não sei ler"),
    (page(XVII=None), "anexo faltando na página do CONFAZ: XVII"),
    (page(IV=[row("1.0", "03.001.0", "2202", "CEST torto")]), "linha que não sei ler"),
    (page(IV=[row("1.0", "03.001.00", "02202", "NCM torto")]), "NCM que não sei ler"),
    (page(IV=[row("1.0", "03.002.00", "2202", "item e CEST diferentes")]), "não bate com o CEST"),
    (page(IV=[row("1.0", "03.001.00", "2202", "A"), row("1.0", "03.001.00", "2202", "B")]), "duas redações"),
    (page(IV=[row("1.0", "03.001.00", "2202", "antiga sem nota", css=OLD)]), "pinta de antiga"),
    (page(IV=[note("Item 1.0: ver o Convênio."), row("1.0", "03.001.00", "2202", "A")]), "nota que não sei ler"),
    (page(IV=[note("Nova redação dada ao item 1.0 do Anexo IV pelo Conv. ICMS 1/26."),
              row("1.0", "03.001.00", "2202", "A")]), "vigência que não sei ler"),
    ("<html>Serviço indisponível</html>", "anexo faltando"),
])
def test_what_it_cannot_read_stops_with_the_reason_and_writes_nothing(tmp_path, html, says):
    with pytest.raises(tables.Suspicious, match=says):
        tables.generate(html, ncm(), TODAY, tmp_path / "data")
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize("raw", [
    "<html>", "[]", '{"Ato": "x", "Nomenclaturas": []}', '{"Ato": "x"}',
    ncm(("2202.10.00", "Águas", "2022-04-01", "31/12/9999")),
    ncm((22021000, "Águas", "01/04/2022", "31/12/9999")), ncm(("2202.10.00", "Águas", 1042022, "31/12/9999")),
    ncm(("2202.10.00", "A", "01/04/2022", "31/12/9999"), ("2202.10.00", "B", "01/04/2023", "31/12/9999")),
])
def test_the_nomenclature_in_another_shape_stops_too(tmp_path, raw):
    with pytest.raises(tables.Suspicious):
        tables.generate(page(), raw, TODAY, tmp_path)
    assert not list(tmp_path.iterdir())


def test_a_table_that_shrinks_needs_a_confirmed_reason(tmp_path):
    many = [row(f"{n}.0", f"03.{n:03d}.00", "2202", f"Item {n}") for n in range(1, 21)]
    tables.generate(page(IV=many), ncm(), TODAY, tmp_path)
    before = (tmp_path / "cest.tsv").read_text(encoding="utf-8")
    with pytest.raises(tables.Suspicious, match="Anexo IV: caiu de 20 para 10"):
        tables.generate(page(IV=many[:10]), ncm(), TODAY, tmp_path)
    assert (tmp_path / "cest.tsv").read_text(encoding="utf-8") == before
    assert tables.generate(page(IV=many[:10]), ncm(), TODAY, tmp_path, confirm_drop="Conv. 9/27")["cest"]


def test_the_same_source_gives_the_same_files_and_keeps_the_date(tmp_path):
    assert tables.generate(page(), ncm(), TODAY, tmp_path) == {"cest": True, "ncm": True}
    first = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert tables.generate(page(), ncm(), date(2027, 1, 7), tmp_path) == {"cest": False, "ncm": False}
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == first
    assert json.loads(first["sources.json"])["cest"]["annexes"]["IV"] == "TÍTULO IV"


def test_a_dated_change_of_ncm_is_two_wordings_and_not_an_overlap():
    rows = cest([
        note("Nova redação dada ao item 1.0 do Anexo IV pelo Conv. ICMS 1/26, efeitos a partir de 01.02.27."),
        row("1.0", "03.001.00", "2103", "Água"),
        note("Redação original, efeitos até 31.01.27."),
        row("1.0", "03.001.00", "2202", "Água", css=OLD),
    ])
    assert [(r.ncm, r.valid_from, r.valid_until) for r in rows] == [
        ("2202", "", "2027-01-31"), ("2103", "2027-02-01", "")]


def test_a_small_annex_that_shrinks_stops_too(tmp_path):
    few = [row(f"{n}.0", f"03.{n:03d}.00", "2202", f"Item {n}") for n in range(1, 10)]
    tables.generate(page(IV=few), ncm(), TODAY, tmp_path)
    with pytest.raises(tables.Suspicious, match="Anexo IV: caiu de 9 para 4"):
        tables.generate(page(IV=few[:4]), ncm(), TODAY, tmp_path)


def test_the_provenance_is_always_written_and_readable(tmp_path):
    tables.generate(page(), ncm(), TODAY, tmp_path)
    first = (tmp_path / "sources.json").read_text(encoding="utf-8")
    assert json.loads(first)["cest"]["act"] == "sem alteração anotada na página"
    (tmp_path / "sources.json").unlink()
    tables.generate(page(), ncm(), TODAY, tmp_path)
    assert (tmp_path / "sources.json").read_text(encoding="utf-8") == first
