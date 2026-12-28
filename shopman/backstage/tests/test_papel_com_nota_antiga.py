"""A nota que muda depois da impressão avisa: o papel da estação está com a antiga (DEV-2026-1845, #6057).

Na estação com tela, a nota nova chega com som e Visto (DEV-2026-1743). Na que só tem
impressora, "Cliente alérgico a nozes" escrito no Gestor com o papel já na bancada não
chegava a ninguém. O alerta da Via Cozinha abre, e a reimpressão leva a nota de agora.
"""

from __future__ import annotations

import pytest
from shopman.cashman.models import Terminal
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert, PrintAgentCredential, PrintJob
from shopman.backstage.services import kitchen_ticket_print, print_jobs
from shopman.shop.services import operator_orders

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


class Cozinha:
    """O posto Lanches, sem tela, com um pedido já disparado para ele."""

    def __init__(self, capture):
        self.capture = capture
        terminal = Terminal.objects.create(ref="lanches", label="Impressora Lanches")
        self.credential, _bearer = PrintAgentCredential.issue(terminal=terminal)
        self.station = KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep", print_terminal=terminal)
        self.order = Order.objects.create(
            ref="WEB-1", channel_ref="web", session_key="sk-web-1", status=Order.Status.PREPARING, total_q=1000,
            data={"order_notes": "sem pressa"},
        )
        with capture(execute=True):
            self.ticket = KDSTicket.objects.create(
                session_key="sk-web-1", kds_instance=self.station, status="pending",
                items=[{"sku": "CROQUE", "name": "Croque", "qty": 1, "line_id": "L1"}],
            )

    def imprime(self) -> bytes:
        """O agente busca o próximo papel e o entrega à impressora. Devolve o papel."""
        with self.capture(execute=True):
            job, _attempt, lease = print_jobs.claim_next_job(credential=self.credential, telemetry={})
            print_jobs.acknowledge_job(
                credential=self.credential, job_ref=job.ref, status="spooled", spooler_job_id="Lanches-1", detail="",
                payload_sha256=job.payload_sha256, lease_token=lease, telemetry={},
            )
        return bytes(job.payload)

    def nota(self, texto: str) -> None:
        with self.capture(execute=True):
            operator_orders.save_kitchen_note(self.order, notes=texto, actor="gestor")

    def alertas(self) -> list[str]:
        return list(
            OperatorAlert.objects.filter(type=kitchen_ticket_print.ALERT_TYPE, resolved_at__isnull=True)
            .values_list("message", flat=True)
        )


@pytest.fixture
def cozinha(db, django_capture_on_commit_callbacks):
    return Cozinha(django_capture_on_commit_callbacks)


def test_nota_nova_com_o_papel_na_bancada_abre_o_alerta(cozinha):
    cozinha.imprime()
    assert cozinha.alertas() == []

    cozinha.nota("Cliente alérgico a nozes")

    alertas = cozinha.alertas()
    assert len(alertas) == 1, "a nota mudou com o papel na bancada, e ninguém foi avisado"
    assert "O papel do pedido WEB-1 na estação Lanches está com a nota antiga" in alertas[0]
    assert "Reimprima" in alertas[0]
    # A nota pode mudar de novo com o alerta aberto: o texto não a repete.
    assert "nozes" not in alertas[0]


def test_a_reimpressao_leva_a_nota_nova_e_fecha_o_alerta(cozinha):
    cozinha.imprime()
    cozinha.nota("Sem nozes")

    kitchen_ticket_print.reprint(cozinha.ticket.pk, actor="balcao")

    assert b"Sem nozes" in cozinha.imprime()
    assert cozinha.alertas() == []
    # Outra mudança depois da reimpressão avisa de novo.
    cozinha.nota("Sem nozes e sem leite")
    assert len(cozinha.alertas()) == 1


def test_nota_que_muda_com_o_papel_na_fila_nao_se_perde_quando_ele_sai(cozinha):
    cozinha.nota("Sem nozes")

    assert b"Sem nozes" not in cozinha.imprime()
    assert any("está com a nota antiga" in texto for texto in cozinha.alertas())


def test_nota_que_volta_ao_que_era_fecha_o_alerta(cozinha):
    cozinha.imprime()
    cozinha.nota("Sem nozes")
    cozinha.nota("")

    assert cozinha.alertas() == []


def test_ticket_pronto_fecha_o_alerta(cozinha):
    cozinha.imprime()
    cozinha.nota("Sem nozes")
    with cozinha.capture(execute=True):
        cozinha.ticket.status = "done"
        cozinha.ticket.save(update_fields=["status"])

    assert cozinha.alertas() == []


def test_a_nota_da_comanda_ainda_nao_paga_tambem_avisa(cozinha):
    """No PDV, a comanda enviada ganha observação antes de virar pedido."""
    from shopman.orderman.models import Session

    session = Session.objects.create(
        session_key="sk-mesa-5", channel_ref="pdv", handle_type="pos_tab", handle_ref="5", state="open",
    )
    with cozinha.capture(execute=True):
        KDSTicket.objects.create(
            session_key="sk-mesa-5", kds_instance=cozinha.station, status="pending",
            items=[{"sku": "CROQUE", "name": "Croque", "qty": 1, "line_id": "L2"}],
        )
    cozinha.imprime()
    cozinha.imprime()
    session.data = {"order_notes": "sem lactose"}
    session.save(update_fields=["data"])

    review = getattr(kitchen_ticket_print, "review_paper_notes", None)
    assert review is not None, "ninguém confere a nota do papel já impresso"
    review("sk-mesa-5")

    [alerta] = cozinha.alertas()
    assert "O papel da comanda 5 na estação Lanches" in alerta, alerta


def test_estacao_de_tela_nao_ganha_alerta_de_papel(cozinha):
    KDSInstance.objects.filter(pk=cozinha.station.pk).update(print_terminal=None)
    PrintJob.objects.all().delete()

    cozinha.nota("Sem nozes")

    assert cozinha.alertas() == []
