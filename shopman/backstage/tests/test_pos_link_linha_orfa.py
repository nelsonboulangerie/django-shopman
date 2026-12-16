"""Receber de outra forma solta a encomenda cujo link não nasceu, e a cobrança sem URL morre junto.

Quando a sessão do Stripe não nasce, o Payman já guardou a linha ``pending`` da
cobrança, sem ``checkout_url``. Soltar a venda cancela o pedido; a linha tem de ser
cancelada na mesma hora, como a do Pix, para não ficar uma cobrança viva sem dono.
"""

from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from shopman.cashman.models import Shift
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.backstage.tests.test_pos_gateway_handoff_boundary import close_counter  # noqa: F401 (fixture)
from shopman.backstage.tests.test_pos_link_nao_gerado import _close_link
from shopman.shop.adapters import payment_stripe
from shopman.shop.services.pos_intent import PosCommittedSaleError

pytestmark = pytest.mark.django_db(transaction=True)


def test_receber_de_outra_forma_cancela_a_cobranca_do_link_que_nao_nasceu(close_counter, client, settings):  # noqa: F811
    settings.SHOPMAN_PAYMENT_ADAPTERS = {**settings.SHOPMAN_PAYMENT_ADAPTERS, "link": "shopman.shop.adapters.payment_stripe"}
    sdk = MagicMock()
    sdk.checkout.Session.create.side_effect = RuntimeError("Stripe fora do ar")
    with patch.object(payment_stripe, "_get_stripe", return_value=sdk):
        refusal = _close_link(close_counter)
    assert isinstance(refusal, PosCommittedSaleError), refusal
    assert PaymentService.get_by_order(refusal.order_ref).get().status == "pending"
    user = get_user_model().objects.create_user(username="pos-link-orfa", password="x", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(content_type=ContentType.objects.get_for_model(Shift), codename="operate_pos"),
    )
    client.force_login(user)

    response = client.post(f"/api/v1/backstage/pos/orders/{refusal.order_ref}/pay-another-way/")

    assert response.status_code == 200, response.content
    assert Order.objects.get(ref=refusal.order_ref).status == Order.Status.CANCELLED
    rows = list(PaymentService.get_by_order(refusal.order_ref).values_list("status", flat=True))
    assert rows == ["cancelled"], f"a cobrança do link que não nasceu ficou viva sem dono: {rows}"
