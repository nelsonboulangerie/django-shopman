"""O link do balcão e o turno que fecha antes de ele nascer; o prazo de um link que o cliente nunca recebeu.

O link vive de 30 min a 24 h, e o caixa em que a encomenda começou pode fechar
antes de a URL nascer. "Gerar de novo" não pede turno aberto enquanto a venda não
tem linha no livro; a URL que nasce depois do fechamento vai à tela, e o recibo é a
nota no turno fechado com o alerta ao gerente. E o prazo de um link cuja URL nunca
nasceu não diz ao cliente que "o prazo para pagar acabou": ele nunca teve onde pagar.
"""

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from shopman.cashman.models import Entry, Shift
from shopman.orderman.models import Directive, Order

from shopman.backstage.tests.test_pos_gateway_handoff_boundary import close_counter  # noqa: F401 (fixture)
from shopman.shop.adapters import payment_mock
from shopman.shop.directives import PAYMENT_TIMEOUT
from shopman.shop.handlers.payment_timeout import PaymentTimeoutHandler
from shopman.shop.services.pos_intent import PosCommittedSaleError

pytestmark = pytest.mark.django_db(transaction=True)


def _close_link(close_counter):  # noqa: F811
    """A encomenda paga por link; a recusa vira valor, para o teste dizer o que veio."""
    from django.utils import timezone
    from shopman.guestman.models import Customer

    Customer.objects.get_or_create(ref="ana-link", defaults={"first_name": "Ana", "phone": "43999990000"})
    try:
        return close_counter(
            "link", client_request_id="link-turno", sales_mode="order", customer_ref="ana-link",
            delivery_date=timezone.localdate().isoformat(), fiscal_tax_id="", customer_phone="43999990000",
        )
    except PosCommittedSaleError as exc:
        return exc


def _without_link(close_counter):  # noqa: F811
    with patch.object(payment_mock, "create_intent", side_effect=RuntimeError("gateway fora do ar")):
        refusal = _close_link(close_counter)
    return Order.objects.get(ref=refusal.order_ref)


def test_gerar_de_novo_com_o_caixa_ja_fechado_entrega_a_url(close_counter):  # noqa: F811
    from shopman.cashman import services as cash

    order = _without_link(close_counter)
    shift = Shift.objects.get(status="open")
    cash.close_shift(shift, counted_q=0, actor=shift.opened_by)

    again = _close_link(close_counter)
    replay = _close_link(close_counter)

    assert not isinstance(again, PosCommittedSaleError), f"o reenvio foi recusado: {again.code}"
    assert again[1].payment.get("checkout_url")
    assert not isinstance(replay, PosCommittedSaleError), f"o reenvio seguinte foi recusado: {replay.code}"
    assert replay[1].payment["checkout_url"] == again[1].payment["checkout_url"]
    assert not Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).exists()
    assert Entry.objects.filter(shift=shift, kind=Entry.Kind.NOTE, payload__order_ref=order.ref).count() == 1


def test_o_alerta_que_falhou_volta_no_reenvio_sem_outra_nota(close_counter):  # noqa: F811
    from shopman.cashman import services as cash

    from shopman.backstage.models import OperatorAlert

    order = _without_link(close_counter)
    shift = Shift.objects.get(status="open")
    cash.close_shift(shift, counted_q=0, actor=shift.opened_by)
    with patch("shopman.shop.adapters.alert.create", side_effect=RuntimeError("alerta fora do ar")):
        _close_link(close_counter)

    again = _close_link(close_counter)

    assert not isinstance(again, PosCommittedSaleError), f"o reenvio foi recusado: {again.code}"
    assert OperatorAlert.objects.filter(type="cash_sale_after_shift_close", order_ref=order.ref).count() == 1
    assert Entry.objects.filter(shift=shift, kind=Entry.Kind.NOTE, payload__order_ref=order.ref).count() == 1


def test_o_prazo_de_um_link_que_nunca_nasceu_nao_avisa_o_cliente(close_counter):  # noqa: F811
    order = _without_link(close_counter)
    deadline = Directive.objects.get(
        topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref, payload__reason="charge_not_created",
    )

    at = datetime.fromisoformat(deadline.payload["expires_at"]) + timedelta(minutes=1)
    with patch("django.utils.timezone.now", return_value=at):
        PaymentTimeoutHandler().handle(message=deadline, ctx={})

    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
    assert not Directive.objects.filter(
        payload__order_ref=order.ref, payload__template="order_cancelled",
    ).exists(), "o cliente soube que o prazo de um link que nunca recebeu acabou"
