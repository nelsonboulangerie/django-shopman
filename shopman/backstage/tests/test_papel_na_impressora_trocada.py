"""A impressora da cozinha falha no pico: o papel vai para onde a estação imprime agora (DEV-2026-1972).

- A impressora quebra e a gerente troca a da estação. O papel espera na fila da antiga, e o
  "Reimprimir" respondia "já está na fila": a cozinha ficava sem papel por dez minutos.
- O pedido tem duas levas na mesma estação. A primeira não imprimiu, a segunda sim, e a
  pílula do Gestor dizia "impresso": o que faltava sumia atrás do que saiu.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.cashman.models import Terminal
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert, PrintAgentCredential, PrintAttempt, PrintJob
from shopman.backstage.projections.kds import kitchen_station_chips
from shopman.backstage.services import kds, kitchen_ticket_print, print_jobs

pytestmark = pytest.mark.django_db


def _impressora(ref: str) -> Terminal:
    terminal = Terminal.objects.create(ref=ref, label=ref)
    PrintAgentCredential.issue(terminal=terminal)
    return terminal


@pytest.fixture
def lanches(db):
    return KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep", print_terminal=_impressora("velha"))


@pytest.fixture
def order(db):
    return Order.objects.create(
        ref="WEB-1", channel_ref="web", session_key="sk-web-1", status=Order.Status.PREPARING, total_q=1000, data={},
    )


@pytest.fixture
def leva(lanches, order, django_capture_on_commit_callbacks):
    """Dispara uma leva do pedido para a estação e devolve (ticket, papel)."""

    def fire(line_id: str):
        with django_capture_on_commit_callbacks(execute=True):
            ticket = KDSTicket.objects.create(
                session_key=order.session_key, kds_instance=lanches, status="pending",
                items=[{"sku": "MISTO", "name": "Misto", "qty": 1, "line_id": line_id}],
            )
        return ticket, PrintJob.objects.get(document__kds_ticket=ticket.pk)

    return fire


def _responde(papel, token, status):
    """A resposta do agente que pegou o papel, chegue quando chegar."""
    return print_jobs.acknowledge_job(
        credential=PrintAgentCredential.objects.get(terminal=papel.target_terminal), job_ref=papel.ref, status=status,
        spooler_job_id="42", detail="", payload_sha256=papel.payload_sha256, lease_token=token, telemetry={},
    )


@pytest.mark.parametrize("trocada", [False, True], ids=["mesma impressora", "impressora trocada"])
@pytest.mark.parametrize("copia", ["na fila", "reservada", "reserva vencida", "impressa", "falhou"])
def test_reimprimir_encerra_a_copia_sem_confirmacao(copia, trocada, leva, lanches, django_capture_on_commit_callbacks):
    ticket, antiga = leva("L1")
    token = ""
    if copia != "na fila":
        _job, _attempt, token = print_jobs.claim_next_job(
            credential=PrintAgentCredential.objects.get(terminal=antiga.target_terminal), telemetry={}
        )
    if copia == "reserva vencida":
        PrintAttempt.objects.update(lease_expires_at=timezone.now() - timedelta(seconds=1))
    if copia in ("impressa", "falhou"):
        _responde(antiga, token, "spooled" if copia == "impressa" else "failed")
    if trocada:
        lanches.print_terminal = _impressora("nova")
        lanches.save(update_fields=["print_terminal"])

    aviso = kds.reprint_printed_ticket(ticket_pk=ticket.pk, actor="gerente")

    antiga.refresh_from_db()
    nova = PrintJob.objects.filter(series_ref=antiga.series_ref).latest("copy_number")
    if not trocada and copia in ("na fila", "reservada"):
        # A impressora de agora vai imprimir: repetir o gesto não dobra o papel.
        assert nova.pk == antiga.pk, "o mesmo papel saiu duas vezes"
        return
    destino = (nova.copy_number, nova.target_terminal)
    assert destino == (2, lanches.print_terminal), "o papel ficou na impressora que ninguém usa mais"
    encerrada = {"impressa": PrintJob.Status.SPOOLED, "falhou": PrintJob.Status.FAILED}.get(copia, PrintJob.Status.CANCELLED)
    assert antiga.status == encerrada, "a cópia substituída ainda vale"
    # O que o agente já pegou não se desfaz: quem reimprime fica sabendo onde ele pode sair.
    assert ("ainda pode sair em velha" in aviso) is (copia in ("reservada", "reserva vencida"))
    if copia not in ("reservada", "reserva vencida"):
        return

    # A impressora nova falha e a antiga volta: a resposta atrasada não apaga o alerta nem reabre a cópia.
    PrintJob.objects.filter(pk=nova.pk).update(status=PrintJob.Status.FAILED)
    nova.refresh_from_db()
    kitchen_ticket_print.on_job_changed(nova)
    with django_capture_on_commit_callbacks(execute=True):
        _responde(antiga, token, "spooled")
    antiga.refresh_from_db()
    assert antiga.status == PrintJob.Status.CANCELLED
    assert antiga.attempts.get().status == PrintAttempt.Status.SPOOLED, "o que o agente contou se perdeu"
    assert OperatorAlert.objects.filter(type=kitchen_ticket_print.ALERT_TYPE, resolved_at__isnull=True).exists()


def test_cancelar_o_pedido_desdiz_o_papel_que_a_impressora_antiga_pegou(leva, lanches, django_capture_on_commit_callbacks):
    ticket, antiga = leva("L1")
    print_jobs.claim_next_job(credential=PrintAgentCredential.objects.get(terminal=antiga.target_terminal), telemetry={})
    lanches.print_terminal = _impressora("nova")
    lanches.save(update_fields=["print_terminal"])
    kitchen_ticket_print.reprint(ticket.pk, actor="gerente")

    ticket.status = "cancelled"
    with django_capture_on_commit_callbacks(execute=True):
        ticket.save(update_fields=["status"])

    cancelado = PrintJob.objects.filter(document__moment="cancelled")
    assert cancelado.count() == 1, "o papel antigo pode estar na bancada, e ninguém avisa que o pedido caiu"


def _pilula(order):
    [chip] = kitchen_station_chips([order])[order.ref]
    return chip


def test_a_pilula_mostra_a_leva_que_nao_imprimiu_e_nao_a_que_saiu(leva, order):
    _ticket, primeira = leva("L1")
    _ticket, segunda = leva("L2")
    PrintJob.objects.filter(pk=primeira.pk).update(status=PrintJob.Status.FAILED)
    PrintJob.objects.filter(pk=segunda.pk).update(status=PrintJob.Status.SPOOLED)

    chip = _pilula(order)
    assert (chip.paper_label, chip.paper_failed) == ("não imprimiu", True)

    PrintJob.objects.filter(pk=primeira.pk).update(status=PrintJob.Status.UNCERTAIN)
    assert _pilula(order).paper_uncertain is True

    PrintJob.objects.filter(pk=primeira.pk).update(status=PrintJob.Status.SPOOLED)
    chip = _pilula(order)
    assert chip.paper_label.startswith("impresso às ")
    assert chip.paper_failed is False
