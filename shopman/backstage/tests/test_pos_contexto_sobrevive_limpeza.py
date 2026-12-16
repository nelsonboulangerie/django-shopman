"""A limpeza de chaves órfãs não apaga o contexto da venda viva do PDV (#5300).

O contexto da liquidação (``pos:committed-settlement:v1``) nasce com o pedido e fica
``in_progress`` enquanto a cobrança não se resolve. Sem ele, a venda perde o "Gerar
de novo", o "Receber de outra forma" e a varredura do prazo. O Core já guarda o
recibo que tem fingerprint (``cleanup_idempotency_keys.PERSISTENT_RECEIPTS``).
"""

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.utils import timezone
from shopman.orderman.models import IdempotencyKey, Order

from shopman.backstage.tests.test_pos_gateway_handoff_boundary import close_counter  # noqa: F401 (fixture)
from shopman.shop.adapters import payment_mock
from shopman.shop.services.pos_intent import PosCommittedSaleError

pytestmark = pytest.mark.django_db(transaction=True)

SCOPE = "pos:committed-settlement:v1"


def test_a_limpeza_das_orfas_nao_apaga_o_contexto_da_venda_que_espera_o_pix(close_counter):  # noqa: F811
    with (
        patch.object(payment_mock, "create_intent", side_effect=RuntimeError("gateway fora do ar")),
        pytest.raises(PosCommittedSaleError) as caught,
    ):
        close_counter("pix")
    order = Order.objects.get(ref=caught.value.order_ref)
    contexts = IdempotencyKey.objects.filter(scope=SCOPE, key=order.ref)
    contexts.update(created_at=timezone.now() - timedelta(hours=2))

    call_command("cleanup_idempotency_keys", include_in_progress=True, stdout=StringIO())

    assert contexts.exists(), "a limpeza apagou o contexto da venda que ainda espera o Pix"
    again, result = close_counter("pix")
    assert again.ref == order.ref
    assert result.payment.get("copy_paste") or result.payment.get("qr_code")
