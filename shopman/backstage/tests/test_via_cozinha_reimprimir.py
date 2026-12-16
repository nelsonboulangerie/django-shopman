"""Reimprimir a Via Cozinha da estação sem tela, pelo PDV e pelo Gestor (#1685, DEV-2026-1252).

O papel que não saiu, saiu manchado ou não se sabe se saiu volta à bancada por
um gesto: "Reimprimir". O que esta suíte prende:

- o PDV (card do ticket) e o Gestor (pílula da estação no cartão) mandam uma
  cópia nova da mesma série, marcada REIMPRESSÃO, para a mesma impressora, com
  quem pediu registrado;
- repetir o gesto com a cópia ainda na fila não dobra o papel;
- o Gestor e o PDV passam a ler a cópia nova ("na fila da impressora");
- recusa com o porquê e o que fazer: pedido que já saiu da estação, estação de
  tela, impressora sem agente pareado, pedido de teste;
- o alerta do papel manda reimprimir, menos o do CANCELADO (avise a bancada);
- quem não opera o balcão, a cozinha nem os pedidos não reimprime.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from shopman.cashman.models import Terminal
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket, PrintAgentCredential, PrintJob
from shopman.backstage.services import kitchen_ticket_print
from shopman.backstage.services.receipt_escpos import ENCODING

pytestmark = pytest.mark.django_db

ITENS = [{"sku": "MISTO", "name": "Misto quente", "qty": 1, "notes": "", "line_id": "L1"}]


@pytest.fixture
def lanches(db):
    terminal = Terminal.objects.create(ref="lanches-printer", label="Impressora Lanches")
    PrintAgentCredential.issue(terminal=terminal)
    return KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep", print_terminal=terminal)


@pytest.fixture
def pedido(db):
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
    return client.post(
        f"/api/v1/backstage/kds/expedition/{order.pk}/printed-stations/{station_ref}/reprint/",
        content_type="application/json",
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


def test_quem_nao_opera_balcao_cozinha_nem_pedidos_nao_reimprime(client, ticket):
    client.force_login(_operator("so-staff"))

    assert _pdv(client, ticket.pk).status_code == 403
    assert len(_copies()) == 1
