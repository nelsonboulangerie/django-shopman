"""A nota que chega depois do papel sai sozinha num papel curto (DEV-2026-1845, #6057)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import transaction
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
        item = {"sku": "CROQUE", "name": "Croque", "qty": 1, "line_id": "L1"}
        with self.capture(execute=True):
            return KDSTicket.objects.create(session_key=venda, kds_instance=estacao, status="pending", items=[item])

    def status(self, ticket, novo: str) -> None:
        with self.capture(execute=True):
            ticket.refresh_from_db()
            ticket.status = novo
            ticket.save(update_fields=["status"])

    def papel(self, status: str = "spooled", credential=None, entre=lambda: None) -> str | None:
        """O agente busca o próximo papel e responde por ele: o texto, ou ``None`` sem papel na fila."""
        with self.capture(execute=True):
            credential = credential or self.credential
            claimed = print_jobs.claim_next_job(credential=credential, telemetry={})
            if claimed is None:
                return None
            job, _attempt, lease = claimed
            entre()
            print_jobs.acknowledge_job(
                credential=credential, job_ref=job.ref, status=status, spooler_job_id="Lanches-1", detail="",
                payload_sha256=job.payload_sha256, lease_token=lease, telemetry={},
            )
        return bytes(job.payload).decode(ENCODING, "replace")

    def papeis(self, credential=None) -> list[str]:
        return list(iter(lambda: self.papel(credential=credential), None))

    def varredura(self, depois: timedelta = timedelta(0)) -> None:
        with self.capture(execute=True):
            kitchen_ticket_print.sweep_stale_jobs(now=timezone.now() + depois)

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
    cozinha.nota(depois, campo)  # A mesma nota gravada de novo não sai outra vez.
    cozinha.varredura()
    assert (cozinha.papel(), cozinha.alertas()) == (None, [])


def test_cada_impressora_do_pedido_recebe_a_nota_uma_vez(cozinha):
    """Duas estações na mesma impressora dividem o papel; a de outra impressora tem o seu."""
    cafes = KDSInstance.objects.create(ref="cafes", name="Bebidas", print_terminal=cozinha.station.print_terminal)
    forno, outra = cozinha.estacao("Forno", Terminal.objects.create(ref="forno", label="Forno"))
    for estacao in (cafes, forno):
        cozinha.leva(estacao)
    cozinha.papeis()
    cozinha.papeis(outra)

    cozinha.nota("Sem nozes")
    assert ["LANCHES - BEBIDAS" in papel for papel in cozinha.papeis()] == [True]
    assert ["FORNO" in papel for papel in cozinha.papeis(outra)] == [True]


class Eventos:
    """Aplica eventos à cozinha e confere, depois de cada um, o aviso da nota contra a regra.

    A regra, calculada à parte sobre os papéis: há aviso se, e só se, o último papel da nota atual naquela
    impressora falhou (e nenhuma cópia do pedido a levou depois) e há ticket do pedido aberto nela.
    """

    def __init__(self, cozinha, impressoras: int):
        self.cozinha = cozinha
        outra = cozinha.estacao("Forno", Terminal.objects.create(ref="forno", label="Forno"))
        self.postos = [(cozinha.station, cozinha.credential), outra][:impressoras]
        self.tickets = [cozinha.ticket, cozinha.leva(self.postos[-1][0])]
        [cozinha.papeis(credential) for _estacao, credential in self.postos]
        self.todos = ["nota Sem nozes", "nota Sem leite", "nota ", "troca 0", "troca 1", "reimprime 0"]
        self.todos += [f"{papel} {n}" for papel in ("spooled", "failed", "vence") for n in range(impressoras)]

    def aplica(self, evento: str) -> None:
        gesto, alvo = evento.split(" ", 1)
        if gesto == "nota":
            self.cozinha.nota(alvo)
        elif gesto in ("troca", "reimprime"):
            ticket = self.tickets[int(alvo)]
            ticket.refresh_from_db()
            if gesto == "troca":
                self.cozinha.status(ticket, "in_progress" if ticket.status == "done" else "done")
            elif ticket.status != "done":
                with self.cozinha.capture(execute=True):
                    kitchen_ticket_print.reprint(ticket.pk, actor="balcao")
        elif gesto == "vence":
            antes = timezone.now() - timedelta(hours=1)
            fila = PrintJob.objects.filter(status="queued", target_terminal=self.postos[int(alvo)][0].print_terminal)
            fila.update(created_at=antes, expires_at=antes)
            self.cozinha.varredura()
        else:
            self.cozinha.papel(gesto, self.postos[int(alvo)][1])

    def confere(self, caminho) -> tuple:
        nota = Order.objects.get(pk=self.cozinha.order.pk).data.get("kitchen_note", "")
        retrato = [nota, str(KDSTicket.objects.order_by("pk").values_list("status", "known_notes"))]
        for estacao, _credential in self.postos:
            aberto = KDSTicket.objects.filter(kds_instance=estacao).exclude(status="done").exists()
            jobs = PrintJob.objects.filter(target_terminal=estacao.print_terminal).exclude(status="cancelled").order_by("pk")
            papeis = [(j.document["moment"], (j.document.get("notes") or {}).get("kitchen_note"), j.status) for j in jobs]
            desta = [p for p in papeis if p[1] == nota and (p[0] == "note" or p[2] == "spooled")]
            regra = aberto and bool(desta) and desta[-1][2] in ("failed", "expired")
            texto = f"O papel da nota do pedido WEB-1 não saiu na impressora da estação {estacao.name}"
            avisos = sum(texto in aviso for aviso in self.cozinha.alertas())
            assert avisos == regra, f"{caminho}: {estacao.name} tem {avisos} aviso(s)"
            retrato += [regra, str(papeis[-3:])]
        return tuple(retrato)

    def percorre(self, passos: int, vistos: dict, caminho=()) -> None:
        """Toda sequência de até ``passos`` eventos; estado já visitado com a mesma folga não se repete."""
        estado = self.confere(caminho)
        if vistos.get(estado, -1) >= passos:
            return
        vistos[estado] = passos
        for evento in self.todos if passos else ():
            with transaction.atomic():
                self.aplica(evento)
                self.percorre(passos - 1, vistos, (*caminho, evento))
                transaction.set_rollback(True)


@pytest.mark.parametrize(("impressoras", "passos"), [(1, 4), (2, 3)])
def test_o_aviso_da_nota_segue_a_regra_em_toda_sequencia(cozinha, monkeypatch, impressoras, passos):
    # Relógio parado: papel na fila só envelhece no evento "vence", nunca pela demora do teste.
    monkeypatch.setattr(timezone, "now", lambda agora=timezone.now(): agora)
    Eventos(cozinha, impressoras).percorre(passos, vistos := {})
    assert any(True in estado for estado in vistos), "nenhuma sequência abriu o aviso"


def test_reabrir_a_primeira_leva_nao_fecha_o_aviso(cozinha):
    eventos = Eventos(cozinha, 1)
    for evento in ("nota Sem nozes", "failed 0", "troca 0", "troca 0"):
        eventos.aplica(evento)
    cozinha.varredura()
    assert len(cozinha.alertas()) == 1


def test_leva_aberta_sem_papel_do_pedido_segura_o_aviso(cozinha):
    cozinha.papeis()
    KDSInstance.objects.update(print_terminal=None)
    cozinha.leva(cozinha.station)
    cozinha.nota("Sem leite")
    assert (cozinha.papeis(), cozinha.alertas()) == ([], []), "a estação de tela não ganha papel"
    KDSInstance.objects.update(print_terminal=cozinha.station.print_terminal)
    cozinha.nota("Sem nozes")
    cozinha.papel("failed")
    cozinha.status(cozinha.ticket, "done")
    assert len(cozinha.alertas()) == 1


def test_falha_numa_impressora_nao_acusa_a_outra(cozinha):
    """O agente da Lanches já tinha pegado a nota quando o ticket de lá terminou."""
    Eventos(cozinha, 2)
    cozinha.nota("Sem nozes")
    cozinha.papel("failed", entre=lambda: cozinha.status(cozinha.ticket, "done"))
    assert cozinha.alertas() == []
    # Reaberto, o ticket volta a esperar a nota: o aviso é da impressora que falhou.
    cozinha.status(cozinha.ticket, "in_progress")
    assert ["estação Lanches" in alerta for alerta in cozinha.alertas()] == [True]


def test_a_nota_na_fila_sai_com_o_cancelado_e_volta_com_o_ticket_reaberto(cozinha):
    segunda = cozinha.leva(cozinha.station)
    cozinha.papeis()
    cozinha.nota("Sem leite")
    cozinha.nota("Sem nozes")
    cozinha.status(cozinha.ticket, "done")
    cozinha.status(segunda, "cancelled")
    assert ["CANCELADO" in papel for papel in cozinha.papeis()] == [True]
    cozinha.status(cozinha.ticket, "in_progress")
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
