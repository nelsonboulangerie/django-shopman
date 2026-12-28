"""Com pagamento na porta, "entregue" só vai ao cliente depois da conferência (DEV-2026-1962).

O fim da corrida (``F``) não diz que o cliente recebeu: o entregador pode estar
voltando com a sacola. O dono decidiu em 28/12/2026: espera o "Conferido" da loja
ou o "Recebi" do cliente. O pedido já pago avisa na hora, como sempre.
"""

from __future__ import annotations

import pytest
from django.utils import timezone
from shopman.orderman.models import Directive

from shopman.backstage.services.closing import pending_open_orders
from shopman.backstage.tests.test_conclusao_espera_a_volta import (  # noqa: F401
    PAYMENTS,
    _by_customer,
    _by_deadline,
    _courier_back,
    _on_the_road,
    _run_phases,
    _webhook,
    machine,
    operator,
)
from shopman.shop.services import operator_orders

pytestmark = pytest.mark.django_db

AT_THE_DOOR = [name for name in PAYMENTS if name != "pago, com maquininha"]


def _told_delivered(order) -> int:
    return Directive.objects.filter(
        topic="notification.send", payload__order_ref=order.ref, payload__template="order_delivered").count()


def _finished(operator, machine, payment="débito"):  # noqa: F811
    order = _on_the_road(operator, machine, PAYMENTS[payment])
    _webhook(order)
    _run_phases(order)
    return order


@pytest.mark.parametrize("payment", AT_THE_DOOR)
def test_a_corrida_acabou_e_o_cliente_so_e_avisado_depois_do_conferido(client, operator, machine, payment):  # noqa: F811
    order = _finished(operator, machine, payment)
    assert (order.status, _told_delivered(order)) == ("dispatched", 0)

    assert _courier_back(client, order.ref) == [order.ref]
    _run_phases(order)
    assert (order.status, _told_delivered(order)) == ("completed", 1)


def test_o_recebi_do_cliente_avisa_sem_esperar_a_loja(operator, machine):  # noqa: F811
    order = _finished(operator, machine)
    _by_customer(order)
    _run_phases(order)
    assert (order.status, _told_delivered(order)) == ("delivered", 1)


def test_pedido_ja_pago_avisa_na_hora(operator, machine):  # noqa: F811
    order = _finished(operator, machine, "pago, com maquininha")
    assert (order.status, _told_delivered(order)) == ("delivered", 1)


def test_o_prazo_nao_avisa_sozinho_e_volta_a_perguntar(operator, machine):  # noqa: F811
    order = _finished(operator, machine)
    _by_deadline(order)
    _run_phases(order)
    assert (order.status, _told_delivered(order)) == ("dispatched", 0)
    task = Directive.objects.get(topic="delivery.auto_complete", payload__order_ref=order.ref)
    assert task.status == "queued"
    assert task.available_at > timezone.now()


def test_o_acerto_avulso_depois_da_corrida_tambem_avisa(operator, machine):  # noqa: F811
    order = _finished(operator, machine)
    operator_orders.settle_delivery_cash(order, cash_shift=operator.test_shift, actor="marina")
    _run_phases(order)
    assert (order.status, _told_delivered(order)) == ("delivered", 1)


def test_o_ifood_segue_como_era(operator, machine):  # noqa: F811
    from shopman.orderman.models import Order

    order = _on_the_road(operator, machine, PAYMENTS["dinheiro"])
    Order.objects.filter(pk=order.pk).update(channel_ref="ifood")
    order.refresh_from_db()
    _webhook(order)
    order.refresh_from_db()
    assert order.status in ("delivered", "completed")


def test_o_fechamento_do_dia_manda_conferir_a_volta(operator, machine):  # noqa: F811
    order = _finished(operator, machine)
    rows = {row["ref"]: row["path"] for row in pending_open_orders(timezone.localdate())}
    assert rows == {order.ref: "courier_back"}
