"""Excluir a conta alcança TODO lugar onde a edição do pedido grava texto do cliente.

A edição (``order_edit.edit``) copia a observação de cada item para a lista final, para o
ticket da Cozinha e para a Via Cozinha; a observação do pedido, para o registro da edição
(antes e depois); o endereço novo, para a frase do aviso ao cliente; e o CPF da entrega,
para o pedido. O pedido traz ainda o que a venda gravou: quem compra, quem recebe, a
comanda com o nome dele e as notas da equipe. O teste edita pelo caminho real, mede no
banco inteiro onde cada texto ficou e prova que a exclusão apaga todos. ``LUGARES`` é a lista medida: gravar num lugar novo reprova aqui.
"""

from __future__ import annotations

import pytest
from shopman.cashman.models import Terminal
from shopman.guestman.models import Customer
from shopman.orderman.models import Directive, Order, OrderEvent, Session

from shopman.backstage.models import KDSInstance, KDSTicket, PrintAgentCredential, PrintJob
from shopman.shop.services import kds, order_composition, order_edit
from shopman.shop.services.account import anonymize_customer
from shopman.shop.tests.test_anonymize_reaches_orders import _sweep
from shopman.shop.tests.test_order_edit import (  # noqa: F401 - fixtures da casa e da vitrine
    BAGUETE,
    _encomenda,
    _noop_sku_validator,
    _plan,
    casa,
    vitrine,
)

pytestmark = pytest.mark.django_db

ITEM = "OBSITEMMARINA"
NOTA_ANTES = "OBSANTESMARINA"
NOTA_DEPOIS = "OBSDEPOISMARINA"
RUA = "RUADAMARINA"
INSTRUCAO = "PORTAODAMARINA"
NOME = "MARINATITULAR"
RECEBE = "QUEMRECEBEMARINA"
COMANDA = "COMANDAMARINA"
EQUIPE = "NOTADAEQUIPEMARINA"
CPF = "52998224725"
AGULHAS = (ITEM, NOTA_ANTES, NOTA_DEPOIS, RUA, INSTRUCAO, NOME, RECEBE, COMANDA, EQUIPE, CPF)

LUGARES = {
    ("orderman_orderitem.meta", ITEM),
    ("orderman_order.data", ITEM),
    ("backstage_kdsticket.items", ITEM),
    ("backstage_printjob.document", ITEM),
    ("orderman_order.data", NOTA_DEPOIS),
    ("orderman_orderevent.payload", NOTA_ANTES),
    ("orderman_orderevent.payload", NOTA_DEPOIS),
    ("orderman_order.data", RUA),
    ("orderman_orderevent.payload", RUA),
    ("orderman_directive.payload", RUA),
    ("orderman_order.data", INSTRUCAO),
    ("orderman_order.data", NOME),
    ("orderman_order.data", RECEBE),
    ("orderman_order.data", CPF),
    ("orderman_order.data", COMANDA),
    ("orderman_order.data", EQUIPE),
    ("orderman_order.handle_ref", COMANDA),
    ("backstage_kdsticket.known_ref", COMANDA),
    # As cópias da venda: a sacola e o retrato selado do pedido.
    ("orderman_order.snapshot", NOTA_ANTES),
    ("orderman_order.snapshot", NOME),
    ("orderman_order.snapshot", RECEBE),
    ("orderman_order.snapshot", COMANDA),
    ("orderman_session.data", NOTA_ANTES),
    ("orderman_session.data", NOME),
    ("orderman_session.data", RECEBE),
    ("orderman_session.data", COMANDA),
    ("orderman_session.handle_ref", COMANDA),
}


def _onde() -> set[tuple[str, str]]:
    return {(hit.split(" <- ")[0], needle) for needle in AGULHAS for hit in _sweep((needle,))}


@pytest.fixture
def editado(vitrine, django_capture_on_commit_callbacks):  # noqa: F811
    """A encomenda de uma cliente, já na Cozinha com papel, editada no balcão e entregue."""
    terminal = Terminal.objects.create(ref="lanches-printer", label="Impressora Lanches")
    PrintAgentCredential.issue(terminal=terminal)
    KDSInstance.objects.create(ref="separacao", name="Separação", type="picking", print_terminal=terminal)
    customer = Customer.objects.create(ref="CLI-EDITA", first_name="Titular", phone="+5543991230000")
    _plan(BAGUETE, 3, 10, vitrine)
    order = _encomenda(
        "ED-EXCLUI",
        customer={"ref": customer.ref, "name": NOME, "phone": customer.phone},
        customer_ref=customer.ref,
        order_notes=NOTA_ANTES,
        recipient={"name": RECEBE, "phone": "+5543991239999"},
        tab_ref=COMANDA,
        tab_display=COMANDA,
        transferred_from={"tab_ref": COMANDA, "tab_display": COMANDA, "at": "2026-12-28T10:00:00-03:00"},
    )
    Session.objects.create(
        session_key=order.session_key, channel_ref=order.channel_ref, state="committed",
        handle_type="pos_tab", handle_ref=COMANDA, data=order.data,
    )
    Order.objects.filter(pk=order.pk).update(
        snapshot={**order.snapshot, "data": order.data}, handle_type="pos_tab", handle_ref=COMANDA,
        data={
            **order.data, "kitchen_note": EQUIPE, "cancellation_internal_note": EQUIPE,
            "returns": [{"reason": EQUIPE, "refund_total_q": 0, "items": []}],
        },
    )
    order.refresh_from_db()
    order.items.update(meta={"notes": ITEM, "customer_note": ITEM, "gift_wrap": True})
    with django_capture_on_commit_callbacks(execute=True):
        assert kds.dispatch(order)
    # O envio antes do pagamento grava no ticket o nome da comanda.
    KDSTicket.objects.update(known_ref=COMANDA)
    with django_capture_on_commit_callbacks(execute=True):
        order_edit.edit(
            order,
            lines=[{"line_id": "L1", "sku": BAGUETE, "qty": 3}],
            notes=NOTA_DEPOIS,
            fulfillment={
                "type": "delivery",
                "delivery_address_structured": {
                    "formatted_address": f"{RUA}, 100 - Centro, Londrina - PR", "route": RUA,
                    "street_number": "100", "neighborhood": "Centro", "city": "Londrina",
                    "state_code": "PR", "postal_code": "86010-000", "delivery_instructions": INSTRUCAO,
                },
                "delivery_fee_override_q": 800,
                "fiscal_tax_id": CPF,
                "delivery_payment_method": "cash",
            },
            actor="pos:marina",
        )
    # O pedido termina: a exclusão espera o que ainda está em aberto.
    Order.objects.filter(pk=order.pk).update(status="completed")
    Directive.objects.exclude(topic="notification.send").delete()
    order.refresh_from_db()
    return customer, order


def _papel() -> bytes:
    """Os bytes da Via Cozinha: binário, que a varredura por texto não lê."""
    return b"".join(bytes(payload) for payload in PrintJob.objects.values_list("payload", flat=True))


def test_a_edicao_grava_texto_do_cliente_so_nos_lugares_conhecidos(editado):
    assert _onde() == LUGARES
    assert ITEM.encode() in _papel()


def test_a_exclusao_alcanca_cada_lugar_e_guarda_a_venda(editado):
    customer, order = editado
    linhas = [(item.line_id, item.qty, item.line_total_q) for item in order_composition.effective_items(order)]
    total_q = order_composition.effective_total_q(order)

    anonymize_customer(customer)

    assert _onde() == set()
    assert _papel() == b""
    order.refresh_from_db()
    # O que foi vendido, preparado e editado continua contado.
    assert [(i.line_id, i.qty, i.line_total_q) for i in order_composition.effective_items(order)] == linhas
    assert order_composition.effective_total_q(order) == total_q == 4400
    assert order.data[order_composition.KEY]["items"][0]["meta"]["gift_wrap"] is True
    trilha = OrderEvent.objects.get(order=order, type=order_edit.EVENT_TYPE).payload
    assert trilha["total_q"] == 4400 and trilha["diff"]["changed"]
    assert all(item["sku"] == BAGUETE for ticket in KDSTicket.objects.all() for item in ticket.items)
    assert order.data["returns"] == [{"reason": "", "refund_total_q": 0, "items": []}]
    assert not PrintJob.objects.filter(status=PrintJob.Status.QUEUED).exists()


def test_com_nota_emitida_o_cpf_fica_so_no_pedido_que_a_nota_documenta(editado):
    """A página de privacidade diz: a nota emitida com o CPF continua com ele. A DANFE sai do pedido."""
    customer, order = editado
    Order.objects.filter(pk=order.pk).update(data={**order.data, "nfce_access_key": "4" * 44})

    anonymize_customer(customer)

    assert _onde() == {("orderman_order.data", CPF)}


def test_a_comanda_numerada_nao_diz_quem_e_e_fica(editado):
    customer, order = editado
    Order.objects.filter(pk=order.pk).update(
        handle_ref="00000013", data={**order.data, "tab_ref": "00000013", "tab_display": "13"},
    )

    anonymize_customer(customer)

    order.refresh_from_db()
    assert (order.handle_ref, order.data["tab_ref"], order.data["tab_display"]) == ("00000013", "00000013", "13")
