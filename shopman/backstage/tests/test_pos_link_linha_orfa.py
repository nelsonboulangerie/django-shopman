"""Soltar a encomenda cujo link não nasceu cancela junto a cobrança ``pending`` sem URL, ou nada muda."""

from contextlib import nullcontext
from unittest.mock import MagicMock, patch

import pytest
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.backstage.tests.test_pos_gateway_handoff_boundary import close_counter  # noqa: F401 (fixture)
from shopman.backstage.tests.test_pos_link_nao_gerado import _close_link
from shopman.shop.adapters import payment_stripe
from shopman.shop.services.pos_sale_recovery import release_charge_not_created

pytestmark = pytest.mark.django_db(transaction=True)


def _release_unborn_link(close_counter, settings, *, payman_down=False):  # noqa: F811
    settings.SHOPMAN_PAYMENT_ADAPTERS = {**settings.SHOPMAN_PAYMENT_ADAPTERS, "link": "shopman.shop.adapters.payment_stripe"}
    sdk = MagicMock()
    sdk.checkout.Session.create.side_effect = RuntimeError("Stripe fora do ar")
    with patch.object(payment_stripe, "_get_stripe", return_value=sdk):
        ref = _close_link(close_counter).order_ref
    assert PaymentService.get_by_order(ref).get().status == "pending"
    down = patch.object(PaymentService, "cancel", side_effect=RuntimeError("Payman fora do ar"))
    with down if payman_down else nullcontext():
        try:
            release_charge_not_created(ref, actor="pos-link-orfa")
        except RuntimeError:
            pass
    return Order.objects.get(ref=ref).status, list(PaymentService.get_by_order(ref).values_list("status", flat=True))


def test_receber_de_outra_forma_cancela_a_cobranca_do_link_que_nao_nasceu(close_counter, settings):  # noqa: F811
    status, rows = _release_unborn_link(close_counter, settings)

    assert status == Order.Status.CANCELLED
    assert rows == ["cancelled"], f"a cobrança do link que não nasceu ficou viva sem dono: {rows}"


def test_a_baixa_que_falha_nao_solta_a_encomenda(close_counter, settings):  # noqa: F811
    status, rows = _release_unborn_link(close_counter, settings, payman_down=True)

    assert status != Order.Status.CANCELLED or rows == ["cancelled"], f"a encomenda saiu e a cobrança ficou: {rows}"
