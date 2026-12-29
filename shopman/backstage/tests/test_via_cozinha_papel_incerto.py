"""O papel incerto da Via Cozinha nunca se passa por impresso, e sempre alerta.

O agente do posto sem tela pega o papel (lease) e cai antes de responder: o
papel pode ter saído ou não. O que esta suíte prende (DEV-2026-1239):

- o Gestor (chip da Saída) e o PDV (card do ticket) dizem "não se sabe se
  imprimiu", nunca "impresso às HH:MM", e marcam o papel como incerto;
- o lease vencido já é incerto na leitura, antes de a manutenção gravar;
- o agente que volta e reivindica o próximo trabalho grava o incerto E abre o
  alerta ``kitchen_print_failed`` (antes, esse caminho mudava o estado calado e
  a varredura, que só olha fila e lease, nunca mais o via); o alerta diz que não
  se sabe se o papel saiu, nunca que não saiu;
- só o papel que o agente confirmou é "impresso".
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.cashman.models import Terminal
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert, PrintAgentCredential, PrintJob
from shopman.backstage.models.print_job import PrintAttempt
from shopman.backstage.projections.pos import _kitchen_tickets_by_line
from shopman.backstage.services import kitchen_ticket_print, print_jobs

pytestmark = pytest.mark.django_db

ITENS = [{"sku": "X-BURGUER", "name": "X-Burguer da casa", "qty": 1, "notes": "", "line_id": "L1"}]


@pytest.fixture
def impressora(db):
    terminal = Terminal.objects.create(ref="lanches-printer", label="Impressora Lanches")
    credential, _bearer = PrintAgentCredential.issue(terminal=terminal)
    return terminal, credential


@pytest.fixture
def ticket(impressora, django_capture_on_commit_callbacks):
    terminal, _credential = impressora
    posto = KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep", print_terminal=terminal)
    Order.objects.create(
        ref="WEB-20261215-0001",
        channel_ref="web",
        session_key="sess-papel-incerto",
        status=Order.Status.PREPARING,
        total_q=2500,
        data={},
    )
    with django_capture_on_commit_callbacks(execute=True):
        return KDSTicket.objects.create(
            session_key="sess-papel-incerto", kds_instance=posto, items=ITENS, status="pending"
        )


def _job() -> PrintJob:
    return PrintJob.objects.get(kind=PrintJob.Kind.KITCHEN_TICKET)


def _lease_vencido() -> None:
    PrintAttempt.objects.filter(job__kind=PrintJob.Kind.KITCHEN_TICKET).update(
        lease_expires_at=timezone.now() - timedelta(seconds=1)
    )


def _alertas_abertos():
    return OperatorAlert.objects.filter(type=kitchen_ticket_print.ALERT_TYPE, resolved_at__isnull=True)


def test_o_agente_que_volta_grava_o_incerto_e_abre_o_alerta(ticket, impressora, django_capture_on_commit_callbacks):
    _terminal, credential = impressora
    assert print_jobs.claim_next_job(credential=credential, telemetry={}) is not None
    _lease_vencido()

    # O agente reinicia e pede o próximo trabalho: o papel de antes fica incerto.
    with django_capture_on_commit_callbacks(execute=True):
        assert print_jobs.claim_next_job(credential=credential, telemetry={}) is None

    assert _job().status == PrintJob.Status.UNCERTAIN
    alertas = list(_alertas_abertos())
    assert len(alertas) == 1
    assert f"Via Cozinha #{ticket.pk}:" in alertas[0].message
    # O alerta diz que não se sabe, nunca que o papel não saiu.
    assert "Não se sabe se o papel do pedido WEB-20261215-0001 saiu na impressora da estação Lanches." in (
        alertas[0].message
    )
    assert "não saiu" not in alertas[0].message


def test_papel_incerto_nao_aparece_como_impresso(ticket):
    PrintJob.objects.filter(pk=_job().pk).update(status=PrintJob.Status.UNCERTAIN)

    paper = kitchen_ticket_print.paper_states([ticket.pk])[ticket.pk]
    assert paper.label == "não se sabe se imprimiu"
    assert paper.failed is True
    assert getattr(paper, "uncertain", False) is True


def test_lease_vencido_ja_e_incerto_na_leitura(ticket, impressora):
    _terminal, credential = impressora
    print_jobs.claim_next_job(credential=credential, telemetry={})
    _lease_vencido()

    # Ninguém gravou ainda (a manutenção não passou): a leitura já é honesta.
    assert _job().status == PrintJob.Status.LEASED
    assert kitchen_ticket_print.paper_states([ticket.pk])[ticket.pk].label == "não se sabe se imprimiu"


def test_papel_que_o_agente_acabou_de_pegar_ainda_nao_e_impresso(ticket, impressora):
    _terminal, credential = impressora
    print_jobs.claim_next_job(credential=credential, telemetry={})

    assert kitchen_ticket_print.paper_states([ticket.pk])[ticket.pk].label == "na fila da impressora"


def test_o_pdv_le_o_papel_incerto(ticket):
    PrintJob.objects.filter(pk=_job().pk).update(status=PrintJob.Status.UNCERTAIN)

    [card] = _kitchen_tickets_by_line(ticket.session_key)["L1"]
    assert card["paper_label"] == "não se sabe se imprimiu"
    assert card["paper_failed"] is True
    assert card.get("paper_uncertain") is True


def test_so_o_papel_confirmado_pelo_agente_e_impresso(ticket):
    PrintJob.objects.filter(pk=_job().pk).update(status=PrintJob.Status.SPOOLED)

    paper = kitchen_ticket_print.paper_states([ticket.pk])[ticket.pk]
    assert paper.label.startswith("impresso às ")
    assert paper.failed is False


def test_papel_preso_na_fila_diz_para_conferir_a_impressora(ticket, impressora, django_capture_on_commit_callbacks):
    """O agente respondeu: quem não confirmou foi a impressora, e o alerta não culpa o agente (DEV-2026-1823)."""
    _terminal, credential = impressora
    job, _attempt, lease = print_jobs.claim_next_job(credential=credential, telemetry={})
    with django_capture_on_commit_callbacks(execute=True):
        print_jobs.acknowledge_job(
            credential=credential, job_ref=job.ref, status="uncertain", spooler_job_id="Cozinha-Lanches-42",
            detail="O trabalho ficou parado na fila. Confira se a impressora está ligada.",
            payload_sha256=job.payload_sha256, lease_token=lease, telemetry={},
        )

    [alerta] = _alertas_abertos()
    assert "Confira se ela está ligada e na rede." in alerta.message, alerta.message
    assert "parou antes de responder" not in alerta.message
    assert kitchen_ticket_print.paper_states([ticket.pk])[ticket.pk].label == "não se sabe se imprimiu"
