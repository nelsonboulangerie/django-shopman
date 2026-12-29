"""Venda de balcão cuja NFC-e nem entrou na fila não aparece como "em emissão".

O fechamento avisava com ``integration_failed``, que o estado da nota não lê: a venda
ficava "em emissão" para sempre e o Reprocessar NFC-e não aparecia.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.test import override_settings
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.directives import FISCAL_EMIT_NFCE
from shopman.shop.tests.test_silencio_de_dinheiro_e_nota import _Counter

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _house_emits():
    with (
        override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER="shopman.shop.fiscal_resolvers.always"),
        patch("shopman.shop.services.fiscal.fiscal_pool.get_backend", return_value=object()),
    ):
        yield


@pytest.fixture
def sale() -> Order:
    """Venda fechada com a fila da nota fora do ar."""
    with patch("shopman.shop.services.fiscal.directives.create_deduped", side_effect=RuntimeError("fila fora do ar")):
        result = _Counter().close(client_request_id="fora-da-fila-1")
    assert not Directive.objects.filter(topic=FISCAL_EMIT_NFCE).exists()
    return Order.objects.get(ref=result.order_ref)


def test_a_venda_aparece_como_nao_autorizada_nas_ultimas_vendas(sale):
    from shopman.backstage.projections.pos import build_pos_recent_sales

    row = next(row for row in build_pos_recent_sales()["sales"] if row["order_ref"] == sale.ref)

    assert (row["fiscal_state"], row["fiscal_label"]) == ("failed", "NFC-e não autorizada")


def test_reprocessar_poe_a_nota_na_fila_e_fecha_o_aviso(sale, django_capture_on_commit_callbacks):
    from shopman.backstage.services.orders import requeue_fiscal_emission
    from shopman.shop.services import fiscal

    assert fiscal.fiscal_state(sale) == "failed"
    with django_capture_on_commit_callbacks(execute=True):
        requeue_fiscal_emission(sale, actor="marina")

    assert Directive.objects.get(topic=FISCAL_EMIT_NFCE).status == "queued"
    assert not OperatorAlert.objects.filter(order_ref=sale.ref, resolved_at__isnull=True).exists()
    assert fiscal.fiscal_state(sale) == "queued"
