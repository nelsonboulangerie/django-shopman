"""Venda sem valor (desconto de 100%) não vai à fila da NFC-e nem promete nota (DEV-2026-1254)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Channel
from shopman.shop.services import fiscal

pytestmark = pytest.mark.django_db


@pytest.fixture
def fiscal_backend(settings):
    from shopman.shop.fiscal import fiscal_pool

    settings.SHOPMAN_FISCAL_ADAPTER = "shopman.shop.tests.test_fiscal_handlers.FakeBackend"
    settings.SHOPMAN_FISCAL_EMISSION_RESOLVER = ""
    fiscal_pool.reset()
    yield settings
    fiscal_pool.reset()


def _sale(ref, *, total_q=0, channels=("print",)):
    Channel.objects.get_or_create(ref="pdv", defaults={"name": "PDV"})
    return Order.objects.create(
        ref=ref, channel_ref="pdv", status=Order.Status.COMPLETED, total_q=total_q,
        data={
            "fiscal": {"issue_document": True},
            "receipt": {"channels": list(channels)},
            "payment": {"method": "cash", "amount_q": total_q},
        },
    )


def _emissions(order):
    return Directive.objects.filter(topic="fiscal.emit_nfce", payload__order_ref=order.ref)


@pytest.mark.parametrize("resolver", ["", "shopman.shop.fiscal_resolvers.eletronic_payment"])
def test_cortesia_com_nota_pedida_nao_entra_na_fila_e_avisa_a_causa(fiscal_backend, resolver):
    fiscal_backend.SHOPMAN_FISCAL_EMISSION_RESOLVER = resolver
    order = _sale(f"PDV-CORTESIA-{len(resolver)}")

    fiscal.emit(order)

    assert not _emissions(order).exists(), "a venda sem valor entrou na fila e vai recusar"
    alert = OperatorAlert.objects.filter(type="fiscal_receipt_promised", order_ref=order.ref).first()
    assert alert is not None and "sem valor" in alert.message and "Avise o cliente" in alert.message


def test_cortesia_sem_nota_pedida_nao_promete_nota(fiscal_backend):
    order = _sale("PDV-CORTESIA-SEM", channels=())

    fiscal.emit(order)

    assert not _emissions(order).exists()
    assert not OperatorAlert.objects.filter(order_ref=order.ref).exists()
    assert fiscal.fiscal_state(order) == fiscal.FISCAL_STATE_NOT_EXPECTED
    assert fiscal.emission_expected(order) is False


@pytest.mark.parametrize("days_ago", [0, 1])
def test_emissao_avulsa_da_cortesia_diz_que_e_sem_valor(fiscal_backend, days_ago):
    order = _sale(f"PDV-CORTESIA-AVULSA-{days_ago}", channels=())
    when = timezone.now() - timedelta(days=days_ago)
    Order.objects.filter(pk=order.pk).update(created_at=when, completed_at=when)
    order.refresh_from_db()

    assert "sem valor" in fiscal.issue_override_refusal(order)


def test_reprocessar_cortesia_que_ja_falhou_recusa_sem_reabrir_a_fila(fiscal_backend):
    from shopman.backstage.services.exceptions import OrderError
    from shopman.backstage.services.orders import requeue_fiscal_emission

    order = _sale("PDV-CORTESIA-REPROC")
    _emissions(order).delete()
    failed = Directive.objects.create(
        topic="fiscal.emit_nfce", payload={"order_ref": order.ref}, status="failed",
        last_error="Pagamento fiscal exige payment.amount_q > 0.", dedupe_key=f"nfce:{order.ref}",
    )
    try:
        requeue_fiscal_emission(order, actor="balcao")
        answer = "reprocessou"
    except OrderError as exc:
        answer = str(exc)

    assert "sem valor" in answer
    failed.refresh_from_db()
    assert failed.status == "failed"


def test_venda_com_valor_segue_para_a_fila(fiscal_backend):
    order = _sale("PDV-VENDA-1", total_q=1200)

    fiscal.emit(order)

    assert _emissions(order).exists()
