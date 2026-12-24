"""A NCM nova passa a valer sem deploy, e só quando a diferença é do tamanho que a norma costuma ter (DEV-2026-1624)."""

from __future__ import annotations

import importlib
import json
from datetime import date, timedelta
from importlib.resources import files

import pytest
from django.utils import timezone
from shopman.fiscalman import cest_table, models

pytestmark = pytest.mark.django_db
CHOCOLATE, NEW = "18069000", "18069010"


def _module():
    # O modelo, e não só o módulo: na prova da CI a árvore de antes enxerga o módulo novo, que está instalado.
    assert hasattr(models, "FiscalTableVersion"), "a NCM só muda com deploy"
    return importlib.import_module("shopman.fiscalman.table_versions")


@pytest.fixture(autouse=True)
def _nothing_remembered():
    """O que um teste gravou some com a transação; a memória do processo tem de sumir junto."""
    yield
    if hasattr(models, "FiscalTableVersion"):
        versions = _module()
        versions.forget()
        versions._Active.pk = None
        cest_table._ncm_version.cache_clear()  # o SQLite reusa o pk que o rollback devolveu


@pytest.fixture
def versions(django_capture_on_commit_callbacks):
    class Api:
        """Procura o módulo só quando o teste o usa: sem ele, falha o teste, e não o fixture."""

        def __getattr__(self, name):
            return getattr(_module(), name)

        def ingest(self, raw, day=None):
            with django_capture_on_commit_callbacks(execute=True):
                return _module().ingest_ncm(raw, day or timezone.localdate())

        def reactivate(self, version, by):
            with django_capture_on_commit_callbacks(execute=True):
                return _module().reactivate(version, by=by)

    return Api()


def source(*, drop=(), texts=None, add=(), act="Resolução Gecex nº 999/2027"):
    """O JSON do Siscomex com a tabela do pacote e as mudanças pedidas."""
    texts = texts or {}
    lines = (files("shopman.fiscalman") / "data/ncm.tsv").read_text(encoding="utf-8").splitlines()[1:]
    rows = [line.split("\t") for line in lines if line.split("\t")[0] not in drop]
    rows = [(code, start, end, texts.get(code, text)) for code, start, end, text in rows] + list(add)
    day = lambda iso: "/".join(reversed(iso.split("-"))) if iso else "31/12/9999"  # noqa: E731
    return json.dumps({"Ato": act, "Nomenclaturas": [
        {"Codigo": code, "Descricao": text, "Data_Inicio": day(start), "Data_Fim": day(end)} for code, start, end, text in rows]})


def codes(size):
    lines = (files("shopman.fiscalman") / "data/ncm.tsv").read_text(encoding="utf-8").splitlines()[1:]
    return [line.split("\t")[0] for line in lines if len(line.split("\t")[0]) == 8][:size]


def _warnings(ncm):
    return cest_table.ncm_warnings(ncm)


def _one_more():
    return source(add=[(NEW, "2026-01-01", "", "Chocolate de teste")])


def test_the_same_table_saves_nothing(versions):
    assert versions.ingest(source()).outcome == "same"
    assert not versions.FiscalTableVersion.objects.exists()


def test_a_sane_change_is_in_use_right_away_and_says_what_changed(versions):
    assert _warnings(NEW)
    done = versions.ingest(source(add=[(NEW, "2026-01-01", "", "Chocolate de teste")], texts={CHOCOLATE: "Outro"}))
    assert (done.outcome, done.changes) == ("applied", {"added": [NEW], "gone": [], "changed": [CHOCOLATE]})
    assert _warnings(NEW) == []
    version = done.version
    assert (version.status, version.act, version.activated_by) == ("current", "Resolução Gecex nº 999/2027", "")
    assert version.source_url.startswith("https://portalunico.siscomex.gov.br/") and len(version.sha256) == 64


def test_another_process_sees_the_change_within_a_minute_without_a_restart(versions, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(versions.time, "monotonic", lambda: clock[0])
    versions.forget()
    assert _warnings(NEW)
    asked = versions._Active.asked_at
    _module().ingest_ncm(_one_more(), timezone.localdate())  # sem o aviso do commit: é o que o outro processo vive
    versions._Active.asked_at, versions._Active.pk = asked, None
    clock[0] += versions.REFRESH_SECONDS - 1
    assert _warnings(NEW)
    clock[0] += 1
    assert _warnings(NEW) == []


def test_reading_the_table_asks_the_database_once_a_minute_and_not_per_product(versions, django_assert_num_queries):
    _warnings(NEW)
    versions.forget()
    with django_assert_num_queries(1):
        for _ in range(200):
            _warnings(CHOCOLATE)


@pytest.mark.parametrize("change", [
    lambda: source(drop=codes(61)),  # tabela cortada
    lambda: source(texts=dict.fromkeys(codes(160), "Outro texto")),  # mais de 1% das linhas
])
def test_a_difference_too_big_is_held_and_the_table_in_use_stays(versions, change):
    first = versions.ingest(change())
    assert first.outcome == "suspect" and first.version.status == "suspect"
    assert _warnings(CHOCOLATE) == [] and _warnings(codes(1)[0]) == []
    assert versions.ingest(change()).version == first.version
    assert versions.FiscalTableVersion.objects.count() == 1


@pytest.mark.parametrize("row", [
    (NEW, "2026-01-01", "", "Chocolate <script src=x"),
    (NEW, "2026-01-01", "", "a" * 5000),
    (NEW, "2027-01-01", "2026-12-31", "Acaba antes de começar"),
    (NEW, "2026-12-31", "2026-12-30", "Acaba antes de começar, no mesmo ano"),
    (NEW, "0026-01-01", "", "Ano com dois dígitos"),
    ("1806.90.1X", "2026-01-01", "", "Código torto"),
])
def test_what_does_not_look_like_a_code_with_plain_text_never_enters(versions, row):
    from shopman.fiscalman.official_sources import Suspicious

    with pytest.raises(Suspicious):
        versions.ingest(source(add=[row]), date(2026, 12, 24))
    assert not versions.FiscalTableVersion.objects.exists()


@pytest.mark.parametrize("act", [123, ["x"], "", "Resolução <b>999"])
def test_an_act_that_is_not_plain_text_refuses_the_table(versions, act):
    from shopman.fiscalman.official_sources import Suspicious

    with pytest.raises(Suspicious):
        versions.ingest(source(add=[(NEW, "2026-01-01", "", "Chocolate de teste")], act=act))
    assert not versions.FiscalTableVersion.objects.exists()


def test_a_version_seen_again_keeps_what_was_written_and_is_in_use_from_the_new_reading(versions):
    day = timezone.localdate()
    first = versions.ingest(source(texts={CHOCOLATE: "Um"}), day).version
    versions.ingest(source(texts={CHOCOLATE: "Um", "19059090": "Dois"}), day + timedelta(days=7))
    again = versions.ingest(source(texts={CHOCOLATE: "Um"}), day + timedelta(days=14))
    assert (again.outcome, again.version.pk, again.changes["changed"]) == ("applied", first.pk, ["19059090"])
    kept = versions.FiscalTableVersion.objects.get(pk=first.pk)
    assert (kept.read_on, kept.changes["changed"]) == (day, [CHOCOLATE])
    assert (kept.status, kept.activated_on) == ("current", day + timedelta(days=14))


@pytest.mark.parametrize("chosen", [False, True])
def test_a_reading_older_than_what_is_in_use_changes_nothing(versions, chosen):
    """O que vale é o pacote, ou a versão que uma pessoa escolheu: a leitura de ontem não derruba nenhum dos dois."""
    since = date.fromisoformat(cest_table.table_sources()["ncm"]["read_on"])
    picked = None
    if chosen:
        picked = versions.reactivate(versions.ingest(source(drop=codes(61))).version, by="gerente")
        since = picked.activated_on
    before = versions.FiscalTableVersion.objects.count()
    assert versions.ingest(_one_more(), since - timedelta(days=1)).outcome == "older"
    assert versions.current_version("ncm") == picked and versions.FiscalTableVersion.objects.count() == before


def test_a_version_that_lost_to_a_newer_package_can_be_put_back_in_use(versions, monkeypatch):
    version = versions.ingest(_one_more()).version
    ahead = {"ncm": {"read_on": (timezone.localdate() + timedelta(days=1)).isoformat()}}
    monkeypatch.setattr(cest_table, "table_sources", lambda: ahead)
    versions.forget()
    assert version.status == "current" and versions.current_version("ncm") is None and _warnings(NEW)
    assert versions.reactivate(version, by="gerente").activated_by == "gerente"
    assert versions.current_version("ncm") == version and _warnings(NEW) == []


def test_a_person_can_go_back_and_the_same_reading_does_not_undo_it(versions):
    first = versions.ingest(_one_more()).version
    bad = source(add=[(NEW, "2026-01-01", "", "Chocolate de teste")], texts={CHOCOLATE: "Errado"})
    versions.ingest(bad)
    with pytest.raises(ValueError):
        versions.reactivate(first, by="")
    back = versions.reactivate(first, by="gerente")
    assert (back.status, back.activated_by) == ("current", "gerente")
    assert versions.ingest(bad).outcome == "refused"
    assert versions.current_version("ncm") == first
    third = versions.ingest(source(texts={CHOCOLATE: "Certo"}))
    assert third.outcome == "applied" and third.version.activated_by == ""
    assert versions.FiscalTableVersion.objects.filter(status="current").count() == 1


def test_a_held_version_enters_when_a_person_says_so(versions):
    gone = codes(61)
    held = versions.ingest(source(drop=gone)).version
    versions.reactivate(held, by="gerente")
    assert _warnings(gone[0])


def test_a_newer_package_wins_over_the_database(versions, monkeypatch):
    versions.ingest(_one_more())
    newer = {"ncm": {"read_on": (timezone.localdate() + timedelta(days=1)).isoformat()}}
    monkeypatch.setattr(cest_table, "table_sources", lambda: newer)
    versions.forget()
    assert _warnings(NEW)


def test_with_the_database_down_the_warning_still_answers_and_the_log_says_so(versions, monkeypatch, caplog):
    from django.db import OperationalError

    def down(*args):
        raise OperationalError("fora")

    versions.forget()
    with monkeypatch.context() as patch:
        patch.setattr(_module(), "current_version", down)
        assert _warnings(CHOCOLATE) == [] and "current_unreadable" in caplog.text
    versions.ingest(_one_more())
    assert versions.active_ncm_pk()
    monkeypatch.setattr(_module(), "content", down)
    assert _warnings(CHOCOLATE) == [] and "ncm_version_unreadable" in caplog.text
