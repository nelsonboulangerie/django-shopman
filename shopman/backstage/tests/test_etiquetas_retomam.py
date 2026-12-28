"""Repetir o gesto de imprimir continua do que falta: o que já saiu não sai de novo (DEV-2026-1988)."""

from __future__ import annotations

import pytest

from shopman.backstage.models import PrintJob
from shopman.backstage.services import print_jobs
from shopman.backstage.tests.test_etiquetas_em_lotes import INSUMOS, _keys, balcao  # noqa: F401

pytestmark = pytest.mark.django_db


def _skus(job):
    return [label["ingredients"][0]["sku"] for label in job.document["tickets"]]


def test_fechou_o_dialogo_e_imprimiu_por_outro_caminho(balcao):  # noqa: F811
    balcao.print_all()
    balcao.agent()
    balcao.agent(status="failed")

    again = balcao.print_all(transport="browser")

    assert _skus(again) == INSUMOS[50:]
    assert (again.status, again.transport, PrintJob.objects.count()) == ("prepared", "browser", 2)
    assert balcao.agent() is None


def test_saiu_e_falta_confirmar_o_gesto_devolve_a_confirmacao(balcao):  # noqa: F811
    balcao.print_all()
    balcao.agent()
    balcao.agent()

    assert balcao.screen(balcao.print_all())["can_confirm"] is True
    assert balcao.agent() is None


def test_pedido_confirmado_e_novo_toque_e_impressao_nova(balcao):  # noqa: F811
    job = balcao.print_all()
    balcao.agent()
    balcao.agent()
    balcao.confirm(job)
    balcao.confirm(job)

    assert balcao.print_all().status == "queued"
    assert PrintJob.objects.count() == 4


def test_ate_50_o_que_ficou_na_fila_nao_vira_dois_papeis(balcao, monkeypatch):  # noqa: F811
    monkeypatch.setattr(print_jobs, "MAX_LABELS_PER_JOB", len(INSUMOS))
    balcao.print_all()

    assert balcao.print_all(transport="browser").transport == "browser"
    assert (balcao.agent(), PrintJob.objects.count()) == (None, 1)


def test_ate_50_o_que_ja_saiu_pode_ser_pedido_de_novo(balcao, monkeypatch):  # noqa: F811
    monkeypatch.setattr(print_jobs, "MAX_LABELS_PER_JOB", len(INSUMOS))
    balcao.print_all()
    balcao.agent()

    balcao.print_all()
    assert balcao.agent() == INSUMOS


def test_papel_incerto_reimpresso_por_outro_caminho_leva_o_resto_junto(balcao):  # noqa: F811
    job = balcao.print_all()
    balcao.agent(status="uncertain")
    assert balcao.agent() is None
    assert "confira antes de reimprimir" in balcao.screen(job)["message"]

    copy = print_jobs.reprint_job(
        job=job, actor=balcao.actor, station_ref="", transport="browser", idempotency_key=next(_keys)
    )
    print_jobs.record_browser_result(job=copy, actor=balcao.actor, result="agent_spooled", idempotency_key=next(_keys))
    following = print_jobs.current_job(job)
    assert (_skus(following), following.transport, following.status) == (INSUMOS[50:], "browser", "prepared")
