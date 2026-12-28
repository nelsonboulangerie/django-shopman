"""A impressora da cozinha falha no pico: o papel vai para onde a estação imprime agora (DEV-2026-1972).

- A impressora quebra e a gerente troca a da estação. O papel espera na fila da antiga, e o
  "Reimprimir" respondia "já está na fila": a cozinha ficava sem papel por dez minutos.
- O pedido tem duas levas na mesma estação. A primeira não imprimiu, a segunda sim, e a
  pílula do Gestor dizia "impresso": o que faltava sumia atrás do que saiu.
"""

from __future__ import annotations

import pytest
from shopman.cashman.models import Terminal
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket, PrintAgentCredential, PrintJob
from shopman.backstage.projections.kds import kitchen_station_chips
from shopman.backstage.services import kitchen_ticket_print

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


def test_reimprimir_depois_de_trocar_a_impressora_vai_para_a_nova(leva, lanches):
    ticket, parado = leva("L1")
    lanches.print_terminal = _impressora("nova")
    lanches.save(update_fields=["print_terminal"])

    job, saiu_agora = kitchen_ticket_print.reprint(ticket.pk, actor="gerente")

    assert saiu_agora is True, "o papel ficou esperando na impressora que ninguém usa mais"
    assert job.target_terminal.ref == "nova"
    parado.refresh_from_db()
    # Se a impressora antiga voltar, ela não solta o mesmo pedido outra vez.
    assert parado.status == PrintJob.Status.CANCELLED


def test_na_mesma_impressora_repetir_continua_sem_dobrar_o_papel(leva):
    ticket, na_fila = leva("L1")

    job, saiu_agora = kitchen_ticket_print.reprint(ticket.pk, actor="gerente")

    assert (job.pk, saiu_agora) == (na_fila.pk, False)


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
