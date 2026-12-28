"""Etiqueta que não saiu avisa no topo da tela, com o diálogo fechado (#6340, DEV-2026-1989)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from shopman.backstage.models import OperatorAlert, PrintJob
from shopman.backstage.services import print_jobs
from shopman.backstage.tests.test_etiquetas_em_lotes import _keys, balcao  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("na_hora")]


@pytest.fixture
def na_hora(monkeypatch):
    """O que se anuncia no commit roda na hora: o teste vive dentro de uma transação."""
    monkeypatch.setattr(print_jobs.transaction, "on_commit", lambda run, *args, **kwargs: run())


def _open():
    return list(OperatorAlert.objects.filter(type="production_labels_not_printed", resolved_at__isnull=True))


def _message():
    assert len(_open()) == 1, "a etiqueta não saiu e ninguém foi avisado"
    return _open()[0].message


def _sweep_after(**minutes):
    past = timezone.now() - timedelta(**minutes)
    PrintJob.objects.filter(status__in=("queued", "prepared")).update(expires_at=past, updated_at=past)
    call_command("sweep_label_print_jobs")


def test_a_impressora_recusou_e_o_topo_diz_o_que_faltou_e_abre_o_trabalho(balcao, client):  # noqa: F811
    job = balcao.print_all()
    balcao.agent()
    balcao.agent(status="failed")

    assert "Não saiu: etiquetas 51 a 68 de 68 de pesagem" in _message()
    assert "Quem pediu: forneiro" in _message()
    client.force_login(balcao.actor)
    row = client.get(reverse("api-backstage-alerts")).json()["alerts"][0]
    context = next(action for action in row["actions"] if action["kind"] == "open_alert_context")
    assert (row["on_screen"], context["label"]) == (True, "Imprimir de novo")
    assert context["href"] == f"/mise-en-place?print_job={print_jobs.current_job(job).ref}"


def test_ninguem_reimprime_sozinho_e_o_gesto_da_pessoa_encerra_o_aviso(balcao):  # noqa: F811
    job = balcao.print_all()
    balcao.agent(status="failed")
    call_command("sweep_label_print_jobs")
    assert (len(_open()), balcao.agent(), PrintJob.objects.count()) == (1, None, 2)

    print_jobs.retry_job(job=print_jobs.current_job(job), actor=balcao.actor, idempotency_key=next(_keys))
    assert _open() == []
    balcao.agent(status="failed")
    assert len(_open()) == 1, "falhou de novo: avisa de novo"


@pytest.mark.parametrize(
    ("transport", "lead", "reason"),
    [
        ("relay", "Não saiu: etiquetas 1 a 50", "A impressora não buscou o papel"),
        ("browser", "Não se sabe se saiu: etiquetas 1 a 50", "O dispositivo não respondeu"),
    ],
)
def test_o_papel_que_ficou_calado_vira_um_aviso_so(balcao, transport, lead, reason):  # noqa: F811
    balcao.print_all(transport=transport)
    call_command("sweep_label_print_jobs")
    assert _open() == [], "o papel ainda está a caminho"

    _sweep_after(minutes=6)
    call_command("sweep_label_print_jobs")
    assert lead in _message() and reason in _message()
    assert balcao.agent() is None, "papel vencido não sai sozinho depois"

    OperatorAlert.objects.update(resolved_at=timezone.now())
    call_command("sweep_label_print_jobs")
    assert _open() == [], "quem encerrou o aviso não o vê voltar"


def test_o_aviso_do_dia_que_passou_se_encerra(balcao, monkeypatch):  # noqa: F811
    balcao.print_all()
    balcao.agent(status="failed")
    assert len(_open()) == 1

    tomorrow = timezone.localdate() + timedelta(days=1)
    monkeypatch.setattr("shopman.backstage.services.label_print_alerts.timezone.localdate", lambda: tomorrow)
    call_command("sweep_label_print_jobs")
    assert _open() == []
