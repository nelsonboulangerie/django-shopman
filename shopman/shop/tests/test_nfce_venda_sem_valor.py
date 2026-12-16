"""Venda sem valor (desconto de 100%) e a NFC-e (item 3 do lote Fiscal do balcão, DEV-2026-1254).

O PDV ensina "Para dar o item, use desconto de 100%". A NFC-e exige pagamento
com valor (o adapter recusa ``amount_q`` zero; o "sem pagamento", tPag 90, a
SEFAZ recusa na NFC-e). Quando o cliente pedia a nota, a emissão entrava na
fila, caía em recusa terminal e virava o alerta crítico "toque em Reprocessar",
que recusava de novo: beco sem saída. Agora a venda sem valor não entra na
fila, a tela não a promete, a emissão avulsa diz por quê, e quem prometeu a
nota é avisado.
"""

from __future__ import annotations

import pytest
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
    yield
    fiscal_pool.reset()


def _sale(ref, *, total_q, channels=("print",)):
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


def test_cortesia_com_nota_pedida_nao_entra_na_fila_e_avisa_por_que(fiscal_backend):
    order = _sale("PDV-CORTESIA-1", total_q=0)

    fiscal.emit(order)

    assert not _emissions(order).exists(), "a venda sem valor entrou na fila e vai recusar"
    alert = OperatorAlert.objects.filter(type="fiscal_receipt_promised", order_ref=order.ref).first()
    assert alert is not None
    assert "sem valor" in alert.message and "Avise o cliente" in alert.message


def test_cortesia_sem_nota_pedida_fica_em_silencio(fiscal_backend):
    order = _sale("PDV-CORTESIA-2", total_q=0, channels=())

    fiscal.emit(order)

    assert not _emissions(order).exists()
    assert not OperatorAlert.objects.filter(order_ref=order.ref).exists()
    # A tela não promete nota que não vem: nem "na fila", nem DANFE a oferecer.
    assert fiscal.fiscal_state(order) == fiscal.FISCAL_STATE_NOT_EXPECTED
    assert fiscal.emission_expected(order) is False


def test_emissao_avulsa_da_cortesia_diz_por_que_nao_sai(fiscal_backend):
    order = _sale("PDV-CORTESIA-3", total_q=0, channels=())

    assert "sem valor" in fiscal.issue_override_refusal(order)


def test_venda_com_valor_segue_para_a_fila(fiscal_backend):
    order = _sale("PDV-VENDA-1", total_q=1200)

    fiscal.emit(order)

    assert _emissions(order).exists()


def test_cortesia_com_regra_que_nao_le_o_comprovante_avisa_a_causa_certa(fiscal_backend, settings):
    """A regra de emissão que diz não (pagamento eletrônico, por exemplo) não muda a causa."""
    settings.SHOPMAN_FISCAL_EMISSION_RESOLVER = "shopman.shop.fiscal_resolvers.eletronic_payment"
    order = _sale("PDV-CORTESIA-4", total_q=0)

    fiscal.emit(order)

    alert = OperatorAlert.objects.filter(type="fiscal_receipt_promised", order_ref=order.ref).first()
    assert alert is not None
    assert "sem valor" in alert.message and "Avise o cliente" in alert.message


def test_reprocessar_cortesia_que_ja_falhou_recusa_sem_reabrir_a_fila(fiscal_backend):
    """A cortesia que falhou antes deste conserto: o Reprocessar diz por quê e não reergue a recusa."""
    from shopman.backstage.services.exceptions import OrderError
    from shopman.backstage.services.orders import requeue_fiscal_emission

    order = _sale("PDV-CORTESIA-5", total_q=0)
    Directive.objects.filter(topic="fiscal.emit_nfce", payload__order_ref=order.ref).delete()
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


def test_emissao_avulsa_da_cortesia_de_ontem_diz_que_e_sem_valor(fiscal_backend):
    from datetime import timedelta

    from django.utils import timezone

    order = _sale("PDV-CORTESIA-6", total_q=0, channels=())
    yesterday = timezone.now() - timedelta(days=1)
    Order.objects.filter(pk=order.pk).update(created_at=yesterday, completed_at=yesterday)
    order.refresh_from_db()

    assert "sem valor" in fiscal.issue_override_refusal(order)
