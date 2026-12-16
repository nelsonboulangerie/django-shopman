"""O Pix sozinho do balcão que a Efí não gerou: o operador sabe na hora e tem saída.

A venda de Pix sozinho commita antes de o gateway responder. Se o Pix não nascia,
o pedido ficava aceito segurando o estoque, sem cobrança e sem prazo, e a tela
travava em "resultado não confirmado": a única saída era o gerente cancelar.
Agora a recusa diz que o Pix não foi gerado e que nada foi cobrado; "Gerar o Pix de
novo" (o reenvio da mesma venda) tenta na mesma cobrança; "Receber de outra forma"
solta a venda e o estoque; e, sem ninguém tocar em nada, o prazo do Pix solta tudo.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from shopman.cashman.models import Shift
from shopman.orderman.models import Directive, Order
from shopman.stockman import HoldStatus
from shopman.stockman.models import Quant

from shopman.backstage.tests.test_pos_gateway_handoff_boundary import (  # noqa: F401 (fixture)
    assert_waiting_for_payment,
    close_counter,
)
from shopman.backstage.tests.test_pos_link_sale_expiry_integration import _hold_rows
from shopman.shop.adapters import payment_mock
from shopman.shop.directives import PAYMENT_TIMEOUT
from shopman.shop.handlers.payment_timeout import PaymentTimeoutHandler
from shopman.shop.services.pos_intent import PosCommittedSaleError

pytestmark = pytest.mark.django_db(transaction=True)


def _gateway_down():
    return patch.object(payment_mock, "create_intent", side_effect=RuntimeError("gateway fora do ar"))


def _close_without_pix(close_counter):  # noqa: F811
    with _gateway_down(), pytest.raises(PosCommittedSaleError) as caught:
        close_counter("pix")
    return Order.objects.get(ref=caught.value.order_ref), caught.value


def _run_deadline(order):
    deadlines = Directive.objects.filter(
        topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref, payload__reason="pix_not_created",
    )
    assert deadlines.count() == 1, "a reserva do Pix que não nasceu ficou sem prazo"
    directive = deadlines.get()
    deadline = datetime.fromisoformat(directive.payload["expires_at"])
    with patch("django.utils.timezone.now", return_value=deadline + timedelta(minutes=1)):
        PaymentTimeoutHandler().handle(message=directive, ctx={})
    order.refresh_from_db()


def test_pix_que_nao_nasce_diz_o_que_houve_e_o_que_fazer(close_counter):  # noqa: F811
    order, refusal = _close_without_pix(close_counter)

    assert refusal.code == "sale_pix_not_created"
    assert "Pix" in refusal.message and "não foi gerado" in refusal.message
    assert "Nada foi cobrado" in refusal.message
    assert "de novo" in refusal.recovery and "outra forma" in refusal.recovery
    assert refusal.as_dict()["order_ref"] == order.ref
    assert_waiting_for_payment(order)


def _retry(close_counter):  # noqa: F811
    """O reenvio da mesma venda; a recusa vira valor, para o teste dizer o que veio."""
    try:
        return close_counter("pix")
    except PosCommittedSaleError as exc:
        return exc


def test_gerar_de_novo_e_o_reenvio_da_mesma_venda_e_nasce_o_pix(close_counter):  # noqa: F811
    order, _ = _close_without_pix(close_counter)

    outcome = _retry(close_counter)

    assert not isinstance(outcome, PosCommittedSaleError), f"o reenvio foi recusado: {outcome.code}"
    again, result = outcome

    assert again.ref == order.ref
    assert result.payment["status"] == "pending"
    assert result.payment.get("copy_paste") or result.payment.get("qr_code")
    assert Order.objects.count() == 1


def test_sem_ninguem_tocar_o_prazo_do_pix_solta_a_venda_e_o_estoque(close_counter):  # noqa: F811
    order, _ = _close_without_pix(close_counter)

    _run_deadline(order)

    assert order.status == Order.Status.CANCELLED
    assert all(hold.status == HoldStatus.RELEASED for hold in _hold_rows(order))
    assert Quant.objects.get(sku="BREAD")._quantity == Decimal("10")


def test_o_prazo_do_pix_que_nao_nasceu_nao_derruba_o_pix_gerado_depois(close_counter):  # noqa: F811
    order, _ = _close_without_pix(close_counter)
    assert not isinstance(_retry(close_counter), PosCommittedSaleError)

    _run_deadline(order)

    assert order.status == Order.Status.ACCEPTED


def _operator_client(client):
    user = get_user_model().objects.create_user(username="pos-pix", password="x", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(content_type=ContentType.objects.get_for_model(Shift), codename="operate_pos"),
    )
    client.force_login(user)
    return client


def test_receber_de_outra_forma_solta_a_venda_que_nada_cobrou(close_counter, client):  # noqa: F811
    order, _ = _close_without_pix(close_counter)

    response = _operator_client(client).post(f"/api/v1/backstage/pos/orders/{order.ref}/pay-another-way/")

    assert response.status_code == 200, response.content
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
    assert all(hold.status == HoldStatus.RELEASED for hold in _hold_rows(order))
    assert Quant.objects.get(sku="BREAD")._quantity == Decimal("10")


def test_receber_de_outra_forma_recusa_o_pix_que_o_cliente_ja_tem(close_counter, client):  # noqa: F811
    order, result = close_counter("pix")
    assert result.payment.get("copy_paste") or result.payment.get("qr_code")

    response = _operator_client(client).post(f"/api/v1/backstage/pos/orders/{order.ref}/pay-another-way/")

    assert response.status_code == 409, response.content
    body = response.json()
    assert body["detail"]
    assert body["error"]["recovery"]
    order.refresh_from_db()
    assert order.status == Order.Status.ACCEPTED
