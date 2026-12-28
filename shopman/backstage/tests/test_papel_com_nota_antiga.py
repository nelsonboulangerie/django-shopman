"""A nota que chega depois do papel sai sozinha num papel curto (DEV-2026-1845, #6057).

Na estação com tela, a nota nova chega com som e Visto (DEV-2026-1743). Na que só tem
impressora, "Cliente alérgico a nozes" escrito no Gestor com o papel já na bancada não
chegava a ninguém. Sai o papel NOTA NOVA, uma vez por nota; o alerta da Via Cozinha abre
se ele não sair, e também quando o prato muda de comanda com o papel já impresso.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.cashman.models import Terminal
from shopman.orderman.models import Order, Session

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert, PrintAgentCredential, PrintJob
from shopman.backstage.services import kitchen_ticket_print, print_jobs
from shopman.backstage.services.receipt_escpos import ENCODING
from shopman.shop.adapters import kds as kds_adapter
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

    def papel(self, status: str = "spooled") -> str | None:
        """O agente busca o próximo papel e responde por ele. Devolve o texto, ou ``None`` sem papel na fila."""
        with self.capture(execute=True):
            claimed = print_jobs.claim_next_job(credential=self.credential, telemetry={})
            if claimed is None:
                return None
            job, _attempt, lease = claimed
            print_jobs.acknowledge_job(
                credential=self.credential, job_ref=job.ref, status=status, spooler_job_id="Lanches-1", detail="",
                payload_sha256=job.payload_sha256, lease_token=lease, telemetry={},
            )
        return bytes(job.payload).decode(ENCODING, "replace")

    def imprime(self) -> None:
        assert self.papel() is not None

    def varredura(self, depois: timedelta = timedelta(0)) -> None:
        """O passo rápido da manutenção, que roda a cada 30 s."""
        sweep = getattr(kitchen_ticket_print, "sweep_new_notes", None)
        assert sweep is not None, "nada confere a nota que ainda não virou papel"
        with self.capture(execute=True):
            sweep(now=timezone.now() + depois)

    def comanda(self, nome: str, chave: str, linhas: tuple[str, ...] = ("L2",)) -> Session:
        """Comanda aberta no PDV, com o papel dela já na bancada."""
        session = Session.objects.create(
            session_key=chave, channel_ref="pdv", handle_type="pos_tab", handle_ref=nome, state="open",
        )
        if linhas:
            with self.capture(execute=True):
                KDSTicket.objects.create(
                    session_key=chave, kds_instance=self.station, status="pending",
                    items=[{"sku": "CROQUE", "name": "Croque", "qty": 1, "line_id": linha} for linha in linhas],
                )
        while self.papel():
            pass
        return session

    def nota(self, texto: str) -> None:
        with self.capture(execute=True):
            operator_orders.save_kitchen_note(self.order, notes=texto, actor="gestor")

    def alertas(self) -> list[str]:
        return list(
            OperatorAlert.objects.filter(type=kitchen_ticket_print.ALERT_TYPE, resolved_at__isnull=True)
            .values_list("message", flat=True)
        )

    def alerta(self) -> str:
        abertos = self.alertas()
        assert len(abertos) == 1, f"esperava um alerta da Via Cozinha, há {len(abertos)}"
        return abertos[0]


@pytest.fixture
def cozinha(db, django_capture_on_commit_callbacks):
    return Cozinha(django_capture_on_commit_callbacks)


def test_nota_nova_sai_sozinha_num_papel_curto(cozinha):
    cozinha.imprime()

    cozinha.nota("Cliente alérgico a nozes")

    papel = cozinha.papel()
    assert papel is not None, "a nota mudou com o papel na bancada, e ela não saiu em papel"
    assert "NOTA NOVA" in papel
    assert "WEB-1" in papel
    assert "Cliente alérgico a nozes" in papel
    # Só o pedido e a nota: com os itens, o papel seria lido como outro pedido.
    assert "Croque" not in papel
    assert "sem pressa" not in papel
    assert cozinha.alertas() == []


def test_a_mesma_nota_nao_sai_duas_vezes(cozinha):
    cozinha.imprime()
    cozinha.nota("Sem nozes")
    assert "Sem nozes" in (cozinha.papel() or "")

    cozinha.nota("Sem nozes")
    cozinha.varredura()

    assert cozinha.papel() is None


def test_cada_nota_nova_ganha_o_seu_papel_inclusive_a_que_volta(cozinha):
    cozinha.imprime()
    for nota in ("Sem nozes", "Sem leite", "Sem nozes"):
        cozinha.nota(nota)
        assert nota in (cozinha.papel() or "")

    cozinha.nota("")

    assert "Nota para a cozinha retirada" in (cozinha.papel() or "")


def test_nota_que_muda_com_o_papel_na_fila_sai_logo_depois_dele(cozinha):
    cozinha.nota("Sem nozes")

    assert "Croque" in (cozinha.papel() or "")
    assert "Sem nozes" in (cozinha.papel() or "")


def test_impressora_que_recusa_a_nota_abre_o_alerta_e_a_reimpressao_o_fecha(cozinha):
    cozinha.imprime()
    cozinha.nota("Sem nozes")
    cozinha.papel(status="failed")

    alerta = cozinha.alerta()
    assert "O papel da nota nova do pedido WEB-1 não saiu na impressora da estação Lanches" in alerta
    assert "nozes" not in alerta
    # Outra nota que sai bem não apaga a falha da anterior.
    cozinha.nota("Sem leite")
    cozinha.papel()
    assert len(cozinha.alertas()) == 1

    kitchen_ticket_print.reprint(cozinha.ticket.pk, actor="balcao")

    assert "Sem leite" in (cozinha.papel() or "")
    assert cozinha.alertas() == []


def test_sem_agente_a_nota_abre_o_alerta_e_sai_quando_ele_volta(cozinha):
    cozinha.imprime()
    PrintAgentCredential.objects.update(is_active=False)
    cozinha.nota("Sem nozes")

    alerta = cozinha.alerta()
    assert "está com a nota antiga" in alerta
    assert "Reimprima" in alerta

    PrintAgentCredential.objects.update(is_active=True)
    cozinha.varredura()

    assert "Sem nozes" in (cozinha.papel() or "")
    assert cozinha.alertas() == []


def test_pedido_cancelado_leva_embora_a_nota_que_esperava_na_fila(cozinha):
    cozinha.imprime()
    cozinha.nota("Sem nozes")
    with cozinha.capture(execute=True):
        cozinha.ticket.refresh_from_db()
        cozinha.ticket.status = "cancelled"
        cozinha.ticket.save(update_fields=["status"])

    assert "CANCELADO" in (cozinha.papel() or "")
    assert cozinha.papel() is None


def test_a_nota_da_comanda_so_sai_depois_que_param_de_digitar(cozinha):
    """O PDV grava a comanda aberta enquanto a pessoa digita: meia nota não vira papel."""
    session = cozinha.comanda("5", "sk-mesa-5")
    session.data = {"order_notes": "sem lac"}
    session.save()

    cozinha.varredura()
    assert cozinha.papel() is None

    session.data = {"order_notes": "sem lactose"}
    session.save()
    cozinha.varredura(depois=timedelta(minutes=1))

    papel = cozinha.papel()
    assert papel is not None, "a nota da comanda aberta não saiu"
    assert "sem lactose" in papel


def test_prato_que_muda_de_comanda_abre_o_alerta_de_reimprimir(cozinha):
    cozinha.comanda("5", "sk-mesa-5", linhas=("L2", "L3"))
    cozinha.comanda("8", "sk-mesa-8", linhas=())

    with cozinha.capture(execute=True):
        kds_adapter.carry_lines_to_session(
            from_session_key="sk-mesa-5", to_session_key="sk-mesa-8", line_map={"L2": "L9"},
        )

    alerta = cozinha.alerta()
    assert "O papel da comanda 8 na estação Lanches ainda diz 5: o prato mudou de comanda" in alerta
    assert "Reimprima" in alerta

    movido = KDSTicket.objects.get(session_key="sk-mesa-8")
    kitchen_ticket_print.reprint(movido.pk, actor="balcao")

    assert "Era a comanda 5" in (cozinha.papel() or "")
    assert cozinha.alertas() == []


def test_ticket_inteiro_que_muda_de_comanda_so_fecha_o_alerta_com_o_papel_novo(cozinha):
    cozinha.comanda("5", "sk-mesa-5")
    cozinha.comanda("8", "sk-mesa-8", linhas=())
    with cozinha.capture(execute=True):
        kds_adapter.carry_lines_to_session(
            from_session_key="sk-mesa-5", to_session_key="sk-mesa-8", line_map={"L2": "L9"},
        )
    assert len(cozinha.alertas()) == 1

    # A nota nova que sai não conserta o nome no papel do prato.
    Session.objects.filter(session_key="sk-mesa-8").update(data={"order_notes": "sem sal"})
    cozinha.varredura(depois=timedelta(minutes=1))
    assert "Era a comanda 5" in (cozinha.papel() or "")
    assert len(cozinha.alertas()) == 1


def test_estacao_de_tela_nao_ganha_papel_nem_alerta(cozinha):
    KDSInstance.objects.filter(pk=cozinha.station.pk).update(print_terminal=None)
    PrintJob.objects.all().delete()

    cozinha.nota("Sem nozes")
    cozinha.varredura()

    assert not PrintJob.objects.exists()
    assert cozinha.alertas() == []
