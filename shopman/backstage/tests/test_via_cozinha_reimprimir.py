"""Reimprimir a Via Cozinha da estação sem tela, pelo PDV e pelo Gestor (#1685, DEV-2026-1252).

O papel que não saiu, saiu manchado ou não se sabe se saiu volta à bancada por
um gesto: "Reimprimir". O que esta suíte prende:

- o PDV (card do ticket) e o Gestor (pílula da estação no cartão) mandam uma
  cópia nova da mesma série, marcada REIMPRESSÃO, para a mesma impressora, com
  quem pediu registrado;
- repetir o gesto com a cópia ainda na fila não dobra o papel;
- o Gestor e o PDV passam a ler a cópia nova ("na fila da impressora");
- recusa com o porquê e o que fazer, no PDV e no Gestor: pedido que já saiu da
  estação (ou foi cancelado), estação de tela, terminal desativado, impressora
  sem agente pareado, pedido de teste;
- sem papel nenhum na série, o gesto manda o primeiro papel (cópia 1);
- a cópia nova impressa fecha o alerta; cancelar o pedido sem papel também;
- o alerta do papel manda reimprimir, menos o do CANCELADO (avise a bancada);
- quem não opera o balcão, a cozinha nem os pedidos não reimprime.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission, User
from shopman.cashman.models import Terminal
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket, PrintAgentCredential, PrintJob
from shopman.backstage.services import kitchen_ticket_print
from shopman.backstage.services.receipt_escpos import ENCODING
from shopman.shop.models import Channel
from shopman.shop.services import operator_orders

pytestmark = pytest.mark.django_db

ITENS = [{"sku": "MISTO", "name": "Misto quente", "qty": 1, "notes": "", "line_id": "L1"}]


@pytest.fixture
def lanches(db):
    terminal = Terminal.objects.create(ref="lanches-printer", label="Impressora Lanches")
    PrintAgentCredential.issue(terminal=terminal)
    return KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep", print_terminal=terminal)


@pytest.fixture
def pedido(db):
    Channel.objects.get_or_create(ref="web", defaults={"name": "Loja"})
    return Order.objects.create(
        ref="WEB-20261215-0003",
        channel_ref="web",
        session_key="sess-reimprimir",
        status=Order.Status.PREPARING,
        total_q=1500,
        data={"customer": {"name": "Ana"}},
    )


@pytest.fixture
def ticket(lanches, pedido, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        ticket = KDSTicket.objects.create(
            session_key=pedido.session_key, kds_instance=lanches, items=ITENS, status="pending"
        )
    # O agente pegou o papel e caiu antes de responder: ninguém sabe se saiu.
    PrintJob.objects.filter(kind=PrintJob.Kind.KITCHEN_TICKET).update(status=PrintJob.Status.UNCERTAIN)
    return ticket


def _operator(username: str, *perms: tuple[str, str]) -> User:
    user = User.objects.create_user(username, is_staff=True)
    for app_label, codename in perms:
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label=app_label, codename=codename)
        )
    return user


def _caixa(client):
    client.force_login(_operator("caixa", ("cashman", "operate_pos")))


def _pdv(client, ticket_pk: int):
    return client.post(f"/api/v1/backstage/kds/printed-tickets/{ticket_pk}/reprint/", content_type="application/json")


def _gestor(client, order: Order, station_ref: str):
    """O "Reimprimir" da pílula da estação no cartão do Gestor, pela intenção (#5452)."""
    return client.post(
        f"/api/v1/backstage/orders/{order.ref}/station-reprint/",
        {
            "expected_actor_id": int(client.session["_auth_user_id"]),
            "base_revision": operator_orders.operational_revision(order),
            "station_ref": station_ref,
        },
        content_type="application/json",
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )


def _copies():
    return list(PrintJob.objects.filter(kind=PrintJob.Kind.KITCHEN_TICKET).order_by("copy_number"))


def test_o_pdv_reimprime_o_papel_incerto_numa_copia_nova(client, ticket, lanches):
    _caixa(client)

    response = _pdv(client, ticket.pk)

    assert response.status_code == 200, response.content
    assert response.json()["message"] == "Via Cozinha enviada de novo para a impressora de Lanches."
    first, again = _copies()
    assert again.copy_number == 2
    assert again.series_ref == first.series_ref
    assert again.reprint_of_id == first.pk
    assert again.status == PrintJob.Status.QUEUED
    assert again.target_terminal_id == lanches.print_terminal_id
    assert again.requested_by_ref == "caixa"
    assert again.document["reprint"] is True
    assert "REIMPRESS" in bytes(again.payload).decode(ENCODING, "replace")
    # A leitura segue a cópia nova, que é a que está a caminho da bancada.
    assert kitchen_ticket_print.paper_states([ticket.pk])[ticket.pk].label == "na fila da impressora"


def test_repetir_com_a_copia_na_fila_nao_dobra_o_papel(client, ticket):
    _caixa(client)
    assert _pdv(client, ticket.pk).status_code == 200

    replay = _pdv(client, ticket.pk)

    assert replay.status_code == 200
    assert replay.json()["message"] == "O papel já está na fila da impressora de Lanches. Confira na bancada."
    assert len(_copies()) == 2


def test_o_gestor_reimprime_pela_pilula_da_estacao(client, ticket, pedido, lanches):
    client.force_login(_operator("gestor", ("shop", "manage_orders")))

    response = _gestor(client, pedido, lanches.ref)

    assert response.status_code == 200, response.content
    assert [job.copy_number for job in _copies()] == [1, 2]


def test_pedido_que_ja_saiu_da_estacao_nao_reimprime(client, ticket):
    KDSTicket.objects.filter(pk=ticket.pk).update(status="done")
    _caixa(client)

    response = _pdv(client, ticket.pk)

    assert response.status_code == 400
    assert response.json()["detail"] == "Este pedido já saiu de Lanches: não há papel para reimprimir."
    assert len(_copies()) == 1


def test_impressora_sem_agente_pareado_diz_o_que_fazer(client, ticket, lanches):
    PrintAgentCredential.objects.filter(terminal=lanches.print_terminal).delete()
    _caixa(client)

    response = _pdv(client, ticket.pk)

    assert response.status_code == 400
    assert "emita a credencial do agente" in response.json()["detail"]
    assert len(_copies()) == 1


def test_estacao_de_tela_nao_tem_papel_para_reimprimir(client, pedido):
    cafes = KDSInstance.objects.create(ref="cafes", name="Cafés", type="prep")
    tela = KDSTicket.objects.create(session_key=pedido.session_key, kds_instance=cafes, items=ITENS, status="pending")
    _caixa(client)

    response = _pdv(client, tela.pk)

    assert response.status_code == 400
    assert response.json()["detail"] == "Cafés tem tela: o pedido aparece lá, sem papel para reimprimir."


def test_o_alerta_do_papel_diz_como_reimprimir(ticket, django_capture_on_commit_callbacks):
    from shopman.backstage.models import OperatorAlert

    job = PrintJob.objects.get(kind=PrintJob.Kind.KITCHEN_TICKET)
    with django_capture_on_commit_callbacks(execute=True):
        kitchen_ticket_print.on_job_changed(job)

    alerta = OperatorAlert.objects.get(type=kitchen_ticket_print.ALERT_TYPE)
    assert alerta.message.endswith("Reimprima pelo PDV ou pelo cartão do pedido, ou avise a bancada.")


def test_o_alerta_do_papel_cancelado_manda_avisar_a_bancada(ticket):
    """O CANCELADO não se reimprime (o ticket já saiu da estação): o alerta não manda reimprimir."""
    from shopman.backstage.models import OperatorAlert

    KDSTicket.objects.filter(pk=ticket.pk).update(status="cancelled")
    kitchen_ticket_print._alert_not_printed(ticket.pk, "A impressora recusou o papel.")

    alerta = OperatorAlert.objects.get(type=kitchen_ticket_print.ALERT_TYPE)
    assert "Reimprima" not in alerta.message
    assert alerta.message.endswith("Avise a bancada.")


def test_pedido_de_teste_nao_reimprime(client, ticket, pedido):
    """Pedido de teste do marketplace não vai para a cozinha: o gesto também não manda papel."""
    pedido.data = {**pedido.data, "ifood": {"is_test": True}}
    pedido.save(update_fields=["data"])
    _caixa(client)

    response = _pdv(client, ticket.pk)

    assert response.status_code == 400
    assert response.json()["detail"] == "Pedido de teste não vai para a cozinha: não há papel para reimprimir."
    assert len(_copies()) == 1


def _gerente(client):
    client.force_login(_operator("gestor", ("shop", "manage_orders")))


def test_o_gestor_repete_sem_dobrar_o_papel(client, ticket, pedido, lanches):
    _gerente(client)
    assert _gestor(client, pedido, lanches.ref).status_code == 200

    replay = _gestor(client, pedido, lanches.ref)

    assert replay.status_code == 200
    assert replay.json()["message"] == "O papel já está na fila da impressora de Lanches. Confira na bancada."
    assert len(_copies()) == 2


def test_o_gestor_recusa_com_o_porque(client, ticket, pedido):
    cafes = KDSInstance.objects.create(ref="cafes", name="Cafés", type="prep")
    _gerente(client)

    tela = _gestor(client, pedido, cafes.ref)
    inexistente = _gestor(client, pedido, "nao-existe")
    KDSTicket.objects.filter(pk=ticket.pk).update(status="done")
    saiu = _gestor(client, pedido, "lanches")

    assert tela.status_code == 400
    assert tela.json()["detail"] == "Cafés tem tela: o pedido aparece lá, sem papel para reimprimir."
    assert inexistente.status_code == 400
    assert inexistente.json()["detail"] == "Estação não encontrada."
    assert saiu.status_code == 400
    assert saiu.json()["detail"] == "Este pedido já saiu de Lanches: não há papel para reimprimir."
    assert len(_copies()) == 1


def test_terminal_desativado_diz_como_ativar(client, ticket, lanches):
    Terminal.objects.filter(pk=lanches.print_terminal_id).update(is_active=False)
    _caixa(client)

    response = _pdv(client, ticket.pk)

    assert response.status_code == 400
    assert response.json()["detail"].endswith("No gestor, em Terminais do PDV, ative o terminal.")
    assert len(_copies()) == 1


def test_ticket_cancelado_nao_reimprime(client, ticket):
    KDSTicket.objects.filter(pk=ticket.pk).update(status="cancelled")
    _caixa(client)

    response = _pdv(client, ticket.pk)

    assert response.status_code == 400
    assert response.json()["detail"] == "Este pedido já saiu de Lanches: não há papel para reimprimir."


def test_papel_que_nunca_saiu_vai_como_primeiro_papel(client, lanches, pedido, django_capture_on_commit_callbacks):
    """Sem papel nenhum na série (a impressora chegou depois do disparo): o gesto manda o
    primeiro papel, cópia 1 e sem REIMPRESSÃO, porque nada foi impresso antes."""
    lanches.print_terminal, terminal = None, lanches.print_terminal
    lanches.save(update_fields=["print_terminal"])
    with django_capture_on_commit_callbacks(execute=True):
        sem_papel = KDSTicket.objects.create(
            session_key=pedido.session_key, kds_instance=lanches, items=ITENS, status="pending"
        )
    lanches.print_terminal = terminal
    lanches.save(update_fields=["print_terminal"])
    assert _copies() == []
    _caixa(client)

    assert _pdv(client, sem_papel.pk).status_code == 200

    (only,) = _copies()
    assert only.copy_number == 1
    assert only.reprint_of_id is None
    assert only.document["reprint"] is False


def test_a_copia_nova_impressa_fecha_o_alerta(client, ticket, django_capture_on_commit_callbacks):
    from shopman.backstage.models import OperatorAlert

    first = PrintJob.objects.get(kind=PrintJob.Kind.KITCHEN_TICKET)
    with django_capture_on_commit_callbacks(execute=True):
        kitchen_ticket_print.on_job_changed(first)
    _caixa(client)
    assert _pdv(client, ticket.pk).status_code == 200
    again = _copies()[-1]
    again.status = PrintJob.Status.CONFIRMED
    again.save(update_fields=["status"])

    with django_capture_on_commit_callbacks(execute=True):
        kitchen_ticket_print.on_job_changed(again)

    assert not OperatorAlert.objects.filter(type=kitchen_ticket_print.ALERT_TYPE, resolved_at__isnull=True).exists()
    assert kitchen_ticket_print.paper_states([ticket.pk])[ticket.pk].label.startswith("impresso")


def test_cancelar_o_pedido_sem_papel_fecha_o_alerta(ticket, django_capture_on_commit_callbacks):
    """O papel do pedido falhou e o pedido foi cancelado: não há o que desdizer na bancada,
    e o alerta que mandava reimprimir perde a causa."""
    from shopman.backstage.models import OperatorAlert

    job = PrintJob.objects.get(kind=PrintJob.Kind.KITCHEN_TICKET)
    job.status = PrintJob.Status.FAILED
    job.save(update_fields=["status"])
    with django_capture_on_commit_callbacks(execute=True):
        kitchen_ticket_print.on_job_changed(job)
    assert OperatorAlert.objects.filter(type=kitchen_ticket_print.ALERT_TYPE, resolved_at__isnull=True).exists()

    KDSTicket.objects.filter(pk=ticket.pk).update(status="cancelled")
    with django_capture_on_commit_callbacks(execute=True):
        kitchen_ticket_print.enqueue(ticket.pk, created=False)

    assert not OperatorAlert.objects.filter(type=kitchen_ticket_print.ALERT_TYPE, resolved_at__isnull=True).exists()


def test_cancelar_com_a_reimpressao_na_fila_nao_imprime_o_pedido(client, ticket, django_capture_on_commit_callbacks):
    """A cópia 1 saiu e a reimpressão está na fila: cancelado o pedido, ela não sai mais;
    sai o papel CANCELADO."""
    PrintJob.objects.filter(kind=PrintJob.Kind.KITCHEN_TICKET).update(status=PrintJob.Status.CONFIRMED)
    _caixa(client)
    assert _pdv(client, ticket.pk).status_code == 200

    KDSTicket.objects.filter(pk=ticket.pk).update(status="cancelled")
    with django_capture_on_commit_callbacks(execute=True):
        kitchen_ticket_print.enqueue(ticket.pk, created=False)

    fired = PrintJob.objects.filter(series_ref=kitchen_ticket_print.series_ref_for(ticket.pk, moment=kitchen_ticket_print.MOMENT_FIRED)).order_by("copy_number")
    assert [job.status for job in fired] == [PrintJob.Status.CONFIRMED, PrintJob.Status.CANCELLED]
    cancelled = kitchen_ticket_print.series_ref_for(ticket.pk, moment=kitchen_ticket_print.MOMENT_CANCELLED)
    assert PrintJob.objects.filter(series_ref=cancelled, status=PrintJob.Status.QUEUED).exists()


def test_reimprimir_grava_o_vencido_e_o_sweep_nao_reabre_o_alerta(client, ticket, django_capture_on_commit_callbacks):
    """A cópia 1 venceu na fila (agente fora): o gesto grava o vencimento e manda a 2; depois
    que a 2 sai, o sweep não reabre o alerta pela 1."""
    from django.utils import timezone

    from shopman.backstage.models import OperatorAlert

    PrintJob.objects.filter(kind=PrintJob.Kind.KITCHEN_TICKET).update(
        status=PrintJob.Status.QUEUED, expires_at=timezone.now() - kitchen_ticket_print.AUTO_PRINT_WINDOW
    )
    _caixa(client)
    assert _pdv(client, ticket.pk).status_code == 200
    first, again = _copies()
    assert first.status == PrintJob.Status.EXPIRED
    again.status = PrintJob.Status.CONFIRMED
    again.save(update_fields=["status"])
    with django_capture_on_commit_callbacks(execute=True):
        kitchen_ticket_print.on_job_changed(again)

    with django_capture_on_commit_callbacks(execute=True):
        kitchen_ticket_print.sweep_stale_jobs()

    assert not OperatorAlert.objects.filter(type=kitchen_ticket_print.ALERT_TYPE, resolved_at__isnull=True).exists()


def test_quem_nao_opera_balcao_cozinha_nem_pedidos_nao_reimprime(client, ticket):
    client.force_login(_operator("so-staff"))

    assert _pdv(client, ticket.pk).status_code == 403
    assert len(_copies()) == 1
