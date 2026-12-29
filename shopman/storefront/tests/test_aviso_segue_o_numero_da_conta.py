"""O "Me avise" vai para o número que a conta tem na hora do envio.

A assinatura guardava uma cópia do telefone do dia do pedido e o envio usava a cópia.
Quem troca de número passa a receber no novo; número que saiu da conta não recebe mais
nada dela; quem herda o número não vê os avisos de quem o tinha.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from shopman.guestman.models import Customer

from shopman.shop.services import auth as auth_service
from shopman.storefront.models import StockAlertSubscription
from shopman.storefront.services import stock_alerts
from shopman.storefront.tests.identity_fakes import proven

pytestmark = pytest.mark.django_db

ANTIGO = "+5543999990961"
NOVO = "+5543999990962"


@pytest.fixture(autouse=True)
def configured_channel():
    from shopman.shop.models import Channel

    Channel.objects.get_or_create(ref="web", defaults={"name": "Web", "is_active": True})


@pytest.fixture
def lia():
    return proven(Customer.objects.create(ref="CUS-AVISO", first_name="Lia", phone=ANTIGO))


def _assina(customer=None, *, phone=ANTIGO, sku="SKU-AVISO") -> StockAlertSubscription:
    ref = customer.ref if customer else ""
    return StockAlertSubscription.objects.create(
        sku=sku,
        customer_ref=ref,
        contact_phone=phone,
        target_key=stock_alerts._target_key(customer_ref=ref, phone=phone),
        evidence_hash=f"{sku}:{ref or phone}",
        proof_status="verified",
        adult_declared=True,
    )


def _envia(sub):
    with patch("shopman.shop.notifications.notify", return_value=MagicMock(success=True)) as notify:
        result = stock_alerts._deliver(sub, product_name="Croissant")
    return notify, result


def test_quem_trocou_de_numero_recebe_no_numero_novo(lia):
    sub = _assina(lia)
    Customer.objects.filter(pk=lia.pk).update(phone=NOVO)

    notify, _result = _envia(sub)

    assert notify.call_args.kwargs["recipient"] == NOVO


def test_conta_que_ficou_sem_numero_nao_manda_para_o_antigo(lia):
    sub = _assina(lia)
    assert auth_service.release_number_not_me(customer_uuid=lia.uuid, phone=ANTIGO)

    notify, result = _envia(sub)

    notify.assert_not_called()
    assert result.error == "missing_recipient"


def test_quem_herda_o_numero_nao_ve_os_avisos_de_quem_o_tinha(lia):
    sub = _assina(lia)
    assert auth_service.release_number_not_me(customer_uuid=lia.uuid, phone=ANTIGO)

    novo_titular = SimpleNamespace(ref="CUS-NOVO-TITULAR", phone=ANTIGO)

    assert stock_alerts.subscribed_skus(customer=novo_titular) == set()
    # O aviso segue sendo da Lia, à espera do número que ela tiver.
    assert stock_alerts.subscribed_skus(customer=SimpleNamespace(ref=lia.ref, phone="")) == {sub.sku}


def test_assinatura_sem_conta_usa_o_numero_que_veio_com_ela(lia):
    sub = _assina(None, phone=NOVO)

    notify, _result = _envia(sub)

    assert notify.call_args.kwargs["recipient"] == NOVO
