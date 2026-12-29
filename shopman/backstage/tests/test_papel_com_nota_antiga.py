"""A nota que chega depois do papel sai sozinha num papel curto (DEV-2026-1845, #6057)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.cashman.models import Terminal
from shopman.orderman.models import Order, Session

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert, PrintAgentCredential, PrintJob
from shopman.backstage.projections.alerts import alert_context_href
from shopman.backstage.services import kitchen_ticket_print, print_jobs
from shopman.backstage.services.receipt_escpos import ENCODING

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


class Cozinha:
    """O posto Lanches, sem tela, com o papel de um pedido já na fila da impressora."""

    def __init__(self, capture):
        self.capture = capture
        self.station, self.credential = self.estacao("Lanches", Terminal.objects.create(ref="lanches", label="Lanches"))
        self.order = Order.objects.create(
            ref="WEB-1", channel_ref="web", session_key="sk-web-1", status=Order.Status.PREPARING, total_q=1000,
        )
        self.ticket = self.leva(self.station)

    def estacao(self, nome: str, terminal: Terminal):
        station = KDSInstance.objects.create(ref=nome.lower(), name=nome, type="prep", print_terminal=terminal)
        return station, PrintAgentCredential.issue(terminal=terminal)[0]

    def leva(self, estacao, venda: str = "sk-web-1") -> KDSTicket:
        with self.capture(execute=True):
            item = {"sku": "CROQUE", "name": "Croque", "qty": 1, "line_id": "L1"}
            return KDSTicket.objects.create(session_key=venda, kds_instance=estacao, status="pending", items=[item])

    def status(self, ticket, novo: str) -> None:
        with self.capture(execute=True):
            ticket.refresh_from_db()
            ticket.status = novo
            ticket.save(update_fields=["status"])

    def papel(self, status: str = "spooled", credential=None) -> str | None:
        """O agente busca o próximo papel e responde por ele: o texto, ou ``None`` sem papel na fila."""
        credential = credential or self.credential
        with self.capture(execute=True):
            claimed = print_jobs.claim_next_job(credential=credential, telemetry={})
            if claimed is None:
                return None
            job, _attempt, lease = claimed
            print_jobs.acknowledge_job(
                credential=credential, job_ref=job.ref, status=status, spooler_job_id="Lanches-1", detail="",
                payload_sha256=job.payload_sha256, lease_token=lease, telemetry={},
            )
        return bytes(job.payload).decode(ENCODING, "replace")

    def papeis(self, credential=None) -> list[str]:
        return list(iter(lambda: self.papel(credential=credential), None))

    def varredura(self, depois: timedelta = timedelta(0)) -> None:
        sweep = getattr(kitchen_ticket_print, "sweep_new_notes", None)
        assert sweep is not None, "nada confere a nota que ainda não virou papel"
        with self.capture(execute=True):
            sweep(now=timezone.now() + depois)

    def nota(self, texto: str, campo: str = "kitchen_note") -> None:
        with self.capture(execute=True):
            self.order.data = {**self.order.data, campo: texto}
            self.order.save(update_fields=["data"])
            evento = "kitchen_note_changed" if campo == "kitchen_note" else "order_edited"
            self.order.emit_event(event_type=evento, actor="gestor")

    def alertas(self) -> list[str]:
        abertos = OperatorAlert.objects.filter(type=kitchen_ticket_print.ALERT_TYPE, resolved_at__isnull=True)
        return list(abertos.values_list("message", flat=True))


@pytest.fixture
def cozinha(db, django_capture_on_commit_callbacks):
    return Cozinha(django_capture_on_commit_callbacks)


@pytest.mark.parametrize("concluido", [False, True], ids=["ticket aberto", "concluído antes de sair"])
@pytest.mark.parametrize("levas", [1, 2], ids=["uma leva", "duas levas"])
@pytest.mark.parametrize(
    ("antes", "depois", "titulo"),
    [("", "Sem nozes", "NOTA NOVA"), ("Sem leite", "Sem nozes", "NOTA NOVA"), ("Sem leite", "", "NOTA RETIRADA")],
    ids=["nova", "mudou", "retirada"],
)
@pytest.mark.parametrize("campo", ["order_notes", "kitchen_note"], ids=["do cliente", "da cozinha"])
def test_uma_nota_um_papel_por_pedido_e_impressora(cozinha, campo, antes, depois, titulo, levas, concluido):
    cozinha.nota(antes, campo)
    cozinha.nota("Embalar junto", "kitchen_note" if campo == "order_notes" else "order_notes")
    tickets = [cozinha.ticket, *(cozinha.leva(cozinha.station) for _ in range(levas - 1))]
    cozinha.papeis()

    cozinha.nota(depois, campo)
    for ticket in tickets if concluido else ():
        cozinha.status(ticket, "done")

    papeis = cozinha.papeis()
    assert len(papeis) == (0 if concluido else 1), f"saíram {len(papeis)} papéis de nota"
    for papel in papeis:
        # Só o pedido e a nota que mudou: nem os itens, nem a outra nota, que segue valendo.
        assert titulo in papel and "WEB-1" in papel and (depois or "retirada") in papel, papel
        assert "Croque" not in papel and "Embalar junto" not in papel, papel
    # A mesma nota gravada de novo não sai outra vez.
    cozinha.nota(depois, campo)
    cozinha.varredura()
    assert (cozinha.papel(), cozinha.alertas()) == (None, [])


def test_cada_impressora_do_pedido_recebe_a_nota_uma_vez(cozinha):
    """Duas estações na mesma impressora dividem o papel; a de outra impressora tem o seu."""
    cafes = KDSInstance.objects.create(ref="cafes", name="Bebidas", print_terminal=cozinha.station.print_terminal)
    forno, outra = cozinha.estacao("Forno", Terminal.objects.create(ref="forno", label="Forno"))
    cozinha.leva(cafes)
    cozinha.leva(forno)
    cozinha.papeis()
    cozinha.papeis(outra)

    cozinha.nota("Sem nozes")
    assert ["LANCHES - BEBIDAS" in papel for papel in cozinha.papeis()] == [True]
    assert ["FORNO" in papel for papel in cozinha.papeis(outra)] == [True]


def test_nota_recusada_abre_um_aviso_que_segue_a_leva_ainda_aberta(cozinha):
    segunda = cozinha.leva(cozinha.station)
    cozinha.papeis()
    cozinha.nota("Sem nozes")
    cozinha.papel(status="failed")

    alerta = " ".join(cozinha.alertas())
    assert "O papel da nota do pedido WEB-1 não saiu na impressora da estação Lanches" in alerta
    assert "nozes" not in alerta
    # Outra nota que sai bem não apaga a falha da anterior.
    cozinha.nota("Sem leite")
    cozinha.papel()
    assert len(cozinha.alertas()) == 1
    cozinha.status(cozinha.ticket, "done")
    assert [f"#{segunda.pk}:" in alerta for alerta in cozinha.alertas()] == [True]
    kitchen_ticket_print.reprint(segunda.pk, actor="balcao")
    assert "Sem leite" in (cozinha.papel() or "") and cozinha.alertas() == []


def test_sem_agente_a_nota_abre_o_alerta_e_sai_quando_ele_volta(cozinha):
    cozinha.papeis()
    PrintAgentCredential.objects.update(is_active=False)
    cozinha.nota("Sem nozes")
    assert "não tem o agente de impressão pareado" in " ".join(cozinha.alertas())

    PrintAgentCredential.objects.update(is_active=True)
    cozinha.varredura()
    assert "Sem nozes" in (cozinha.papel() or "") and cozinha.alertas() == []


def test_a_nota_na_fila_sai_com_o_cancelado_e_volta_com_o_ticket_reaberto(cozinha):
    segunda = cozinha.leva(cozinha.station)
    cozinha.papeis()
    cozinha.nota("Sem leite")
    cozinha.nota("Sem nozes")
    cozinha.status(cozinha.ticket, "done")
    cozinha.status(segunda, "cancelled")
    assert ["CANCELADO" in papel for papel in cozinha.papeis()] == [True]

    cozinha.status(cozinha.ticket, "in_progress")
    cozinha.varredura()
    assert ["Sem nozes" in papel for papel in cozinha.papeis()] == [True]


def test_a_nota_da_comanda_espera_a_digitacao_e_o_aviso_dela_abre_a_comanda(cozinha):
    """O PDV grava a comanda aberta enquanto a pessoa digita: meia nota não vira papel."""
    session = Session.objects.create(
        session_key="sk-5", channel_ref="pdv", handle_type="pos_tab", handle_ref="Mesa 5", state="open",
    )
    cozinha.leva(cozinha.station, "sk-5")
    cozinha.papeis()
    session.data = {"order_notes": "sem lactose"}
    session.save()
    cozinha.varredura()
    assert cozinha.papel() is None
    cozinha.varredura(depois=timedelta(minutes=1))
    assert "sem lactose" in (cozinha.papel(status="failed") or "")

    alerta = OperatorAlert.objects.get(type=kitchen_ticket_print.ALERT_TYPE)
    assert "da comanda Mesa 5" in alerta.message
    assert alert_context_href(alerta, surface="pos") == ("/?tab=Mesa+5", "Abrir a comanda")
    # Paga a comanda, o Reimprimir passa a morar no pedido.
    Order.objects.create(ref="PDV-9", channel_ref="pdv", session_key="sk-5", total_q=1000)
    assert alert_context_href(alerta, surface="orders") == ("/PDV-9", "Abrir o pedido")


def test_estacao_de_tela_nao_ganha_papel_nem_alerta(cozinha):
    cozinha.papeis()
    KDSInstance.objects.update(print_terminal=None)
    cozinha.nota("Sem nozes")
    cozinha.varredura()
    assert (PrintJob.objects.count(), cozinha.alertas()) == (1, [])
