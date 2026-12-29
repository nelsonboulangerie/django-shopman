"""O prato que muda de comanda com o papel já na bancada da estação sem tela (DEV-2026-2006, #6326)."""

from __future__ import annotations

import pytest
from shopman.cashman.models import Terminal
from shopman.orderman.models import Session

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert, PrintAgentCredential
from shopman.backstage.projections.alerts import alert_context_href
from shopman.backstage.services import kitchen_ticket_print, print_jobs
from shopman.backstage.services.receipt_escpos import ENCODING
from shopman.shop.adapters import kds as kds_adapter

pytestmark = [pytest.mark.django_db, pytest.mark.channels("pdv")]


class Cozinha:
    """O posto Lanches, sem tela, com dois pratos da comanda 5 no mesmo papel."""

    def __init__(self, capture):
        self.capture = capture
        terminal = Terminal.objects.create(ref="lanches", label="Impressora Lanches")
        self.credential, _bearer = PrintAgentCredential.issue(terminal=terminal)
        station = KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep", print_terminal=terminal)
        for nome in ("5", "8"):
            Session.objects.create(
                session_key=f"sk-{nome}", channel_ref="pdv", handle_type="pos_tab", handle_ref=nome, state="open",
            )
        itens = [{"sku": "CROQUE", "name": "Croque", "qty": 1, "line_id": linha} for linha in ("L1", "L2")]
        with capture(execute=True):
            KDSTicket.objects.create(session_key="sk-5", kds_instance=station, status="pending", items=itens)

    def papel(self, status: str = "spooled") -> str | None:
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

    def muda(self, linhas: tuple[str, ...], de: str = "5", para: str = "8") -> KDSTicket:
        with self.capture(execute=True):
            kds_adapter.carry_lines_to_session(
                from_session_key=f"sk-{de}", to_session_key=f"sk-{para}", line_map={linha: linha for linha in linhas},
            )
        return KDSTicket.objects.filter(session_key=f"sk-{para}").latest("pk")

    def reimprime(self, ticket, status: str = "spooled") -> str:
        with self.capture(execute=True):
            kitchen_ticket_print.reprint(ticket.pk, actor="balcao")
        return self.papel(status) or ""

    def alertas(self) -> list[OperatorAlert]:
        return list(OperatorAlert.objects.filter(type=kitchen_ticket_print.ALERT_TYPE, resolved_at__isnull=True))


@pytest.fixture
def cozinha(db, django_capture_on_commit_callbacks):
    return Cozinha(django_capture_on_commit_callbacks)


MUDANCAS = pytest.mark.parametrize("linhas", [("L1", "L2"), ("L1",)], ids=["o papel inteiro", "um prato do papel"])


@MUDANCAS
def test_o_aviso_abre_a_comanda_e_vale_ate_o_papel_novo_sair(cozinha, linhas):
    assert cozinha.papel() is not None
    movido = cozinha.muda(linhas)

    alertas = cozinha.alertas()
    assert len(alertas) == 1, "o papel da bancada diz a comanda de antes, e ninguém foi avisado"
    assert "O papel da comanda 8 na estação Lanches ainda diz 5: o prato mudou de comanda" in alertas[0].message
    assert alert_context_href(alertas[0], surface="pos") == ("/?tab=8", "Abrir a comanda")

    # A cópia que a impressora recusa não mudou nada na bancada.
    for status in ("failed", "failed", "spooled"):
        assert len(cozinha.alertas()) == 1
        assert "Era a comanda 5" in cozinha.reimprime(movido, status), status
    assert cozinha.alertas() == []
    # Com o papel certo na bancada, a próxima cópia não fala mais da 5.
    assert "Era a comanda" not in cozinha.reimprime(movido)


def test_papel_antigo_que_sai_depois_da_mudanca_nao_fecha_o_aviso(cozinha):
    movido = cozinha.muda(("L1", "L2"))
    assert cozinha.papel() is not None

    assert len(cozinha.alertas()) == 1
    assert "Era a comanda 5" in cozinha.reimprime(movido)
    assert cozinha.alertas() == []


@MUDANCAS
def test_prato_que_volta_para_a_comanda_do_papel_fecha_o_aviso(cozinha, linhas):
    cozinha.papel()
    cozinha.muda(linhas)
    cozinha.muda(linhas, de="8", para="5")

    assert cozinha.alertas() == []


@MUDANCAS
def test_prato_mudado_e_cancelado_sem_reimprimir_sai_cancelado(cozinha, linhas):
    cozinha.papel()
    movido = cozinha.muda(linhas)
    with cozinha.capture(execute=True):
        movido.status = "cancelled"
        movido.save(update_fields=["status"])

    papel = cozinha.papel() or ""
    assert "CANCELADO" in papel and "Era a comanda 5" in papel, "a bancada segue mandando fazer o prato"
    assert cozinha.papel() is None
    assert cozinha.alertas() == []


def test_prato_da_mesma_comanda_cancelado_na_fila_continua_sem_papel(cozinha):
    ticket = KDSTicket.objects.get()
    with cozinha.capture(execute=True):
        ticket.status = "cancelled"
        ticket.save(update_fields=["status"])

    assert cozinha.papel() is None
