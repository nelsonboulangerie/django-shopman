"""O "Me avise" na hora do envio, quando a consulta às mensagens do cliente falha: espera, não some."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
from django.core.management import call_command
from django.utils import timezone
from shopman.guestman.contrib.consent import ConsentService
from shopman.guestman.models import Customer

from shopman.backstage.models import OperatorAlert
from shopman.shop.notifications import NotificationResult
from shopman.storefront.models import StockAlertDelivery, StockAlertSubscription
from shopman.storefront.services import stock_alerts
from shopman.storefront.stock_alert_delivery import StockAlertDeliveryHandler
from shopman.storefront.tests.test_stock_alerts import configured_channel  # noqa: F401 — fixture

pytestmark = pytest.mark.django_db

SKU = "SKU-NAO-SEI"
REAL_LOOKUP = ConsentService.get_consents


@pytest.fixture
def house():
    """A casa em volta do envio: o produto, a consulta às mensagens e o provedor, cada um sob controle."""
    lookup = MagicMock(side_effect=REAL_LOOKUP)
    state = MagicMock(can_add_to_cart=True, available_qty=3)
    with (
        patch.object(ConsentService, "get_consents", lookup),
        patch("shopman.storefront.services.sku_state.resolve", return_value=state),
        patch("shopman.shop.notifications.notify", return_value=NotificationResult(success=True, message_id="m1")) as notify,
    ):
        yield MagicMock(lookup=lookup, state=state, notify=notify)


def _ask(number=1):
    person = Customer.objects.create(ref=f"CUS-NAO-SEI-{number}", first_name="Ana", phone=f"+554399999702{number}")
    return stock_alerts.subscribe(SKU, customer=person, adult_declared=True)


def _is_back():
    stock_alerts.notify_back_in_stock(SKU, source_ref="chegada")


def _try(sub, capture):
    """Uma volta do trabalhador da fila. Devolve a entrega e a mensagem, para ver se ela voltou à fila."""
    message = MagicMock(payload={"delivery_id": sub.deliveries.get().pk}, attempts=1, status="running")
    with capture(execute=True):
        StockAlertDeliveryHandler().handle(message=message, ctx={})
    return sub.deliveries.get(), message


def _down(house):
    house.lookup.side_effect = TimeoutError


def test_nao_sei_espera_na_fila_sem_gastar_tentativa_e_sai_quando_a_consulta_volta(
    house, django_capture_on_commit_callbacks
):
    sub = _ask()
    _is_back()
    _down(house)

    before = timezone.now()
    for _ in range(7):  # mais voltas do que as cinco tentativas da fila
        delivery, message = _try(sub, django_capture_on_commit_callbacks)
        assert (delivery.status, delivery.last_error_code) == ("queued", "consent_unknown")
        assert (message.status, message.attempts) == ("queued", 0)
        assert message.available_at > before + timedelta(seconds=30)
    house.notify.assert_not_called()

    house.lookup.side_effect = REAL_LOOKUP
    delivery, message = _try(sub, django_capture_on_commit_callbacks)
    assert (delivery.status, delivery.last_error_code) == ("accepted", "")
    house.notify.assert_called_once()


def test_consulta_que_cai_entre_assumir_e_enviar_tambem_espera(house, django_capture_on_commit_callbacks):
    sub = _ask()
    _is_back()
    house.lookup.side_effect = [[], TimeoutError]

    delivery, message = _try(sub, django_capture_on_commit_callbacks)

    assert (delivery.status, delivery.claimed_at, message.status) == ("queued", None, "queued")
    house.notify.assert_not_called()


def test_a_espera_de_mais_de_dez_minutos_aparece_para_a_equipe(house, django_capture_on_commit_callbacks):
    sub = _ask()
    _is_back()
    _down(house)
    _try(sub, django_capture_on_commit_callbacks)
    StockAlertDelivery.objects.update(updated_at=timezone.now() - timedelta(minutes=11))
    _try(sub, django_capture_on_commit_callbacks)

    call_command("check_stock_alert_delivery_sla", stdout=StringIO())

    assert OperatorAlert.objects.filter(type="stock_alert_delivery_stuck", resolved_at=None).count() == 1


def test_produto_que_acaba_durante_a_espera_vence_o_aviso_e_a_equipe_ve_uma_vez(
    house, django_capture_on_commit_callbacks
):
    subs = [_ask(1), _ask(2)]
    _is_back()
    _down(house)
    for sub in subs:
        _try(sub, django_capture_on_commit_callbacks)
    house.state.can_add_to_cart = False
    house.lookup.side_effect = REAL_LOOKUP  # a resposta voltou, tarde demais

    for sub in subs:
        delivery, message = _try(sub, django_capture_on_commit_callbacks)
        assert (delivery.status, delivery.last_error_code) == ("suppressed", "consent_unknown_expired")
        assert message.status == "running"  # não volta à fila
    house.notify.assert_not_called()
    assert StockAlertSubscription.objects.active().count() == 2
    alert = OperatorAlert.objects.get(type="stock_alert_delivery_stuck")
    assert "não enviado a quem pediu" in alert.message

    call_command("check_stock_alert_delivery_sla", stdout=StringIO())
    alert.refresh_from_db()
    assert alert.resolved_at is None  # fica até alguém ver


@pytest.mark.parametrize("waited", [False, True], ids=["desde o começo", "depois da espera"])
def test_desligado_continua_nao_enviando_e_nao_chama_a_equipe(house, django_capture_on_commit_callbacks, waited):
    sub = _ask()
    _is_back()
    if waited:
        _down(house)
        _try(sub, django_capture_on_commit_callbacks)
        house.lookup.side_effect = REAL_LOOKUP
    ConsentService.revoke_consent(sub.customer_ref, "whatsapp")

    delivery, message = _try(sub, django_capture_on_commit_callbacks)

    assert (delivery.status, delivery.last_error_code) == ("suppressed", "consent_not_allowed")
    house.notify.assert_not_called()
    assert not OperatorAlert.objects.exists()
