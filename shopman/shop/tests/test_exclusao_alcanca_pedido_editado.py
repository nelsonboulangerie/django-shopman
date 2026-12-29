"""Excluir a conta alcança TODO lugar onde a edição do pedido grava texto do cliente.

A edição (``order_edit.edit``) copia a observação de cada item para a lista final, para o
ticket da Cozinha e para a Via Cozinha; a observação do pedido, para o registro da edição
(antes e depois); o endereço novo, para a frase do aviso ao cliente; e o CPF da entrega,
para o pedido. O pedido traz ainda o que a venda gravou: quem compra, quem recebe, a
comanda com o nome dele e as notas da equipe. O teste edita pelo caminho real, mede no
banco inteiro onde cada texto ficou e prova que a exclusão apaga todos. ``LUGARES`` é a lista medida: gravar num lugar novo
reprova aqui.

O outro lado é provado no mesmo banco: só some valor que tem o texto do cliente. Venda,
pagamento, reserva de estoque, quem da equipe fez o quê, comanda numerada e o pedido de
outra pessoa com o mesmo nome e o mesmo nome de comanda ficam como estavam.
"""

from __future__ import annotations

import json

import pytest
from django.apps import apps
from shopman.cashman.models import Terminal
from shopman.fiscalman.models import FiscalDocument
from shopman.guestman.models import Customer
from shopman.orderman.models import Directive, Order, OrderEvent, Session, SessionEvent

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
    # O que a estação já viu das notas do pedido: antes e depois da edição, e a da equipe.
    ("backstage_kdsticket.known_notes", NOTA_ANTES),
    ("backstage_kdsticket.known_notes", NOTA_DEPOIS),
    ("backstage_kdsticket.known_notes", EQUIPE),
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
    ("orderman_sessionevent.payload", COMANDA),
    ("orderman_directive.payload", EQUIPE),
}
OUTRA = "ED-OUTRA"


def _onde() -> set[tuple[str, str]]:
    """Onde está cada texto DESTA cliente. A outra pessoa sai antes da medição (ela tem os mesmos)."""
    outra = Order.objects.get(ref=OUTRA)
    for model in (KDSTicket, SessionEvent, Session):
        model.objects.filter(session_key=outra.session_key).delete()
    OrderEvent.objects.filter(order=outra).delete()
    outra.items.all().delete()
    Order.objects.filter(pk=outra.pk).delete()
    return {(hit.split(" <- ")[0], needle) for needle in AGULHAS for hit in _sweep((needle,))}


@pytest.fixture
def editado(vitrine, django_capture_on_commit_callbacks):  # noqa: F811
    """A encomenda de uma cliente, já na Cozinha com papel, editada no balcão e entregue."""
    terminal = Terminal.objects.create(ref="lanches-printer", label="Impressora Lanches")
    PrintAgentCredential.issue(terminal=terminal)
    KDSInstance.objects.create(ref="separacao", name="Separação", type="picking", print_terminal=terminal)
    _outra_pessoa(vitrine)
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
        tab_number=COMANDA,
        transferred_from={"tab_ref": COMANDA, "tab_display": COMANDA, "at": "2026-12-28T10:00:00-03:00"},
        pos={"terminal_ref": "balcao", "offline_duplicates": [{"operator": "ana", "tab_ref": COMANDA, "tab_display": COMANDA}]},
        pos_operator="ana",
    )
    session = Session.objects.create(
        session_key=order.session_key, channel_ref=order.channel_ref, state="committed",
        handle_type="pos_tab", handle_ref=COMANDA, data=order.data,
    )
    session.emit_event("tab_renamed", actor="ana", payload={"from_ref": "00000013", "to_ref": COMANDA})
    session.emit_event(
        "lines_transferred_in", actor="ana",
        payload={"from_tab_ref": COMANDA, "to_tab_ref": "00000013", "items": [{"sku": BAGUETE, "qty": "2"}]},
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
    KDSTicket.objects.filter(session_key=order.session_key).update(known_ref=COMANDA)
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
    Directive.objects.create(
        topic="return.process", status=Directive.Status.DONE,
        payload={"order_ref": order.ref, "reason": EQUIPE, "refund_total_q": 0, "return_index": 0},
    )
    order.refresh_from_db()
    return customer, order


def _outra_pessoa(vitrine) -> None:  # noqa: F811
    """Mesmo nome e mesmo nome de comanda, outra cliente: nada dela pode sair."""
    other = Customer.objects.create(ref="CLI-OUTRA", first_name="Titular", phone="+5543991110000")
    _plan(BAGUETE, 4, 10, vitrine)
    order = _encomenda(
        OUTRA, 4, status="completed",
        customer={"ref": other.ref, "name": NOME, "phone": other.phone}, customer_ref=other.ref,
        order_notes=NOTA_ANTES, tab_ref=COMANDA, tab_display=COMANDA, kitchen_note=EQUIPE, fiscal={"tax_id": CPF},
    )
    Order.objects.filter(pk=order.pk).update(handle_type="pos_tab", handle_ref=COMANDA)
    order.items.update(meta={"notes": ITEM})
    order.emit_event("order_edited", actor="ana", payload={"notes": NOTA_ANTES})
    session = Session.objects.create(
        session_key=order.session_key, channel_ref=order.channel_ref, state="committed",
        handle_type="pos_tab", handle_ref=COMANDA, data=order.data,
    )
    session.emit_event("tab_opened", actor="ana", payload={"tab_ref": COMANDA})
    KDSTicket.objects.create(
        session_key=order.session_key, kds_instance=KDSInstance.objects.get(ref="separacao"),
        items=[{"sku": BAGUETE, "qty": 2, "notes": ITEM}], known_ref=COMANDA, status="done",
    )


def _folhas(value, path=""):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _folhas(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _folhas(item, f"{path}[{index}]")
    else:
        yield path, value


def _banco() -> dict[tuple, str]:
    """Cada valor da venda, da cozinha, do estoque, do caixa e do pagamento, um por um."""
    out = {}
    for app in ("orderman", "backstage", "stockman", "payman", "cashman", "fiscalman"):
        for model in apps.get_app_config(app).get_models() if apps.is_installed(f"shopman.{app}") else ():
            for row in model._default_manager.values():
                for path, value in _folhas(row):
                    out[(model.__name__, row[model._meta.pk.attname], path)] = json.dumps(value, default=str)
    return out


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


def test_so_some_o_que_tem_o_texto_do_cliente(editado):
    """O outro lado: o que sai é a pessoa. O resto do banco fica valor por valor."""
    customer, order = editado
    Order.objects.filter(pk=order.pk).update(
        data={**order.data, "payment": {"method": "pix", "amount_q": 4400}},
    )
    FiscalDocument.objects.create(reference=order.ref, status="authorized", access_key="4" * 44)
    antes = _banco()
    assert {"Order", "OrderItem", "Session", "SessionEvent", "KDSTicket", "PrintJob", "Hold", "Quant"} <= {
        model for model, _pk, _path in antes
    }

    anonymize_customer(customer)

    depois = _banco()
    da_pessoa = (*AGULHAS, "+5543991230000", "+5543991239999", customer.ref)
    sumiu = {
        chave for chave, valor in antes.items()
        if depois.get(chave) != valor
        and not any(agulha in valor for agulha in da_pessoa)
        and "delivery_address_structured" not in chave[2]
    }
    papel = {("PrintJob", job, campo) for job in PrintJob.objects.values_list("pk", flat=True)
             for campo in (".payload", ".payload_size", ".status")}
    vinculo = {("Order", order.pk, ".handle_type"),
               ("Session", Session.objects.get(session_key=order.session_key).pk, ".handle_type")}
    # O Core já declara os dois lados do renomear como pessoais (``PERSONAL_SESSION_EVENT_KEYS``).
    renomear = {chave for chave in sumiu if chave[0] == "SessionEvent" and chave[2] in (".payload.from_ref", ".payload.to_ref")}
    assert sumiu - papel - vinculo - renomear == set()


def test_a_outra_pessoa_com_o_mesmo_nome_fica_inteira(editado):
    customer, _order = editado

    def retrato():
        outra = Order.objects.get(ref=OUTRA)
        rows = [Order.objects.filter(pk=outra.pk), outra.items, outra.events]
        rows += [m.objects.filter(session_key=outra.session_key) for m in (Session, SessionEvent, KDSTicket)]
        return [list(row.order_by("pk").values()) for row in rows]

    antes = retrato()
    assert all(antes)

    anonymize_customer(customer)

    assert retrato() == antes


def test_o_telefone_usado_como_nome_de_comanda_sai(editado):
    """Onze dígitos não são número de comanda (``is_numeric_tab_ref``)."""
    customer, order = editado
    phone = "43991230077"
    Order.objects.filter(pk=order.pk).update(
        handle_ref=phone, data={**order.data, "tab_ref": phone, "tab_display": phone, "tab_number": phone},
    )

    anonymize_customer(customer)

    assert _sweep((phone,)) == []


@pytest.mark.parametrize("ref", ["ED-EXCLUI", "0013"])
def test_o_ticket_guarda_o_numero_do_pedido_e_o_da_comanda(editado, ref):
    customer, order = editado
    tickets = KDSTicket.objects.filter(session_key=order.session_key)
    tickets.update(known_ref=ref)

    anonymize_customer(customer)

    assert set(tickets.values_list("known_ref", flat=True)) == {ref}


@pytest.mark.parametrize(("status", "key"), [("authorized", "4" * 44), ("cancelled", "4" * 44), ("pending", "")])
def test_com_nota_o_cpf_fica_so_no_pedido_que_a_nota_documenta(editado, status, key):
    """A página de privacidade diz: a nota emitida com o CPF continua com ele. A DANFE sai do pedido.

    A que espera o provedor pode já existir lá, e apagar o CPF não tem volta: também fica.
    """
    customer, order = editado
    FiscalDocument.objects.create(reference=order.ref, status=status, access_key=key)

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
