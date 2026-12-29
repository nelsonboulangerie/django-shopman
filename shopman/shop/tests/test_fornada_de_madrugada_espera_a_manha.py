"""Fornada pronta de madrugada: o aviso espera as 8h e a reserva vale até as 9h (dono, 29/12/2026).

A fornada das 5h acordava a pessoa, e a reserva de 30 minutos caía antes de ela levantar.
"""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.http import QueryDict
from shopman.guestman.contrib.consent import ConsentService
from shopman.guestman.models import Customer
from shopman.offerman.models import Product
from shopman.orderman.models import Directive, Session
from shopman.stockman import HoldStatus
from shopman.stockman.models import Hold

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers import _stock_receivers
from shopman.shop.models import Shop
from shopman.shop.notifications import NotificationResult
from shopman.shop.services import marketing_time
from shopman.storefront import stock_alert_delivery

try:
    from shopman.shop.policies import quiet_hours
except ImportError:  # antes deste PR a régua não lia a loja, e o aceite reprova pelo que afirma
    quiet_hours = None

pytestmark = pytest.mark.django_db

REGUA_REAL = getattr(quiet_hours, "quiet_wait", None)


def _hora(dia, hora, minuto=0):
    """Hora de Brasília em janeiro de 2027, em UTC."""
    return datetime(2027, 1, dia, hora, minuto, tzinfo=UTC) + timedelta(hours=3)


CINCO, OITO, NOVE = _hora(4, 5), _hora(4, 8), _hora(4, 9)


@pytest.fixture(autouse=True)
def _regua_de_verdade(monkeypatch, settings):
    settings.TIME_ZONE = "America/Sao_Paulo"
    if quiet_hours is not None:
        monkeypatch.setattr(quiet_hours, "quiet_wait", REGUA_REAL)


def _as(quando):
    return patch("django.utils.timezone.now", return_value=quando)


def _fornada_pronta(quando, *, aceita_aviso=True):
    """A reserva da Ana ganha 30 minutos e o aviso nasce. Devolve (tarefa, reserva)."""
    customer = Customer.objects.create(ref="CLI-SACOLA", first_name="Ana", phone="5543999990055")
    if aceita_aviso:
        ConsentService.grant_consent(customer.ref, "whatsapp", source="test")
    Product.objects.create(sku="CROI", name="Croissant", base_price_q=1200, is_published=True, is_sellable=True)
    Session.objects.create(session_key="sacola-1", channel_ref="web", data={"customer_id": str(customer.uuid)})
    hold = Hold.objects.create(
        sku="CROI", quantity=Decimal("1"), target_date=quando.date(), status=HoldStatus.PENDING,
        expires_at=quando + timedelta(minutes=30), metadata={"reference": "sacola-1", "planned": True},
    )
    with _as(quando), patch("shopman.shop.notifications.notify", return_value=NotificationResult(success=True)) as direto:
        _stock_receivers.on_holds_materialized(None, hold_ids=[hold.hold_id], sku="CROI", target_date=quando.date())
    assert not direto.called, "o aviso saiu na hora em que a fornada ficou pronta"
    task = Directive.objects.filter(topic="stock.cart_arrival_notice").first()
    assert task is not None, "o aviso tem de ficar na fila até a manhã"
    hold.refresh_from_db()
    return task, hold


def _worker(task, quando):
    task.attempts = 1
    with _as(quando), patch(
        "shopman.shop.notifications.notify", return_value=NotificationResult(success=True, message_id="m1"),
    ) as notify:
        _stock_receivers.CartArrivalNoticeHandler().handle(message=task, ctx={})
    task.refresh_from_db()
    return notify


def test_a_fornada_das_5h_avisa_as_8h_e_guarda_ate_as_9h():
    task, hold = _fornada_pronta(CINCO)
    assert (task.available_at, hold.expires_at) == (OITO, NOVE)

    notify = _worker(task, OITO)
    assert notify.call_count == 1
    assert "até as 9h" in str(notify.call_args)


def test_a_tentativa_que_cai_depois_das_20h_tambem_espera():
    task, hold = _fornada_pronta(_hora(3, 19, 50))
    assert hold.expires_at == _hora(3, 20, 20)

    assert not _worker(task, _hora(3, 20, 5)).called
    hold.refresh_from_db()
    assert (task.status, task.available_at, hold.expires_at) == ("queued", OITO, NOVE)


def test_quem_nao_pode_ser_avisado_nao_segura_o_pao_a_noite_toda():
    _task, hold = _fornada_pronta(CINCO, aceita_aviso=False)
    assert hold.expires_at == CINCO + timedelta(minutes=30)


def test_a_loja_muda_os_horarios():
    Shop.objects.create(
        name="Casa", defaults={"quiet_hours": {"start": "21:00", "end": "07:30", "reservation_until": "08:15"}},
    )
    task, hold = _fornada_pronta(CINCO)
    assert (task.available_at, hold.expires_at) == (_hora(4, 7, 30), _hora(4, 8, 15))


def test_o_me_avise_espera_igual_e_nao_vira_atraso():
    from shopman.storefront.models import StockAlertDelivery
    from shopman.storefront.services import stock_alerts

    with _as(CINCO), patch("shopman.storefront.services.sku_state.resolve") as state:
        state.return_value.can_add_to_cart, state.return_value.available_qty = True, None
        stock_alerts.subscribe("CROI", phone="+5543999990001", adult_declared=True)
        stock_alerts.notify_back_in_stock("CROI", source_ref="move-1")
    delivery = StockAlertDelivery.objects.get()
    StockAlertDelivery.objects.filter(pk=delivery.pk).update(updated_at=CINCO)
    task = Directive.objects.get(pk=delivery.directive_id)
    task.attempts = 1
    with _as(CINCO), patch.object(stock_alert_delivery, "_claim", return_value="") as claim:
        stock_alert_delivery.StockAlertDeliveryHandler().handle(message=task, ctx={})
        assert not claim.called, "o Me avise não pode sair de madrugada"
    task.refresh_from_db()
    assert (task.status, task.available_at) == ("queued", OITO)

    atrasos = OperatorAlert.objects.filter(type="stock_alert_delivery_stuck")
    with _as(_hora(4, 6)):
        call_command("check_stock_alert_delivery_sla")
    assert not atrasos.exists()
    with _as(_hora(4, 8, 11)):
        call_command("check_stock_alert_delivery_sla")
    assert atrasos.exists()


@pytest.mark.parametrize(("digitado", "gravado"), [
    (("21:00", "07:30", ""), {"start": "21:00", "end": "07:30"}),
    (("", "", ""), None),
    (("20:00", "08:00", "07:00"), "erro"),
])
def test_o_dono_muda_no_admin(digitado, gravado):
    from shopman.shop.admin.shop import _MENU_FIELDSETS, _section_form

    shop = Shop.objects.create(name="Casa", defaults={"quiet_hours": {"start": "19:00"}})
    campos = ("start", "end", "reservation_until")
    data = QueryDict(mutable=True)
    data.update({f"defaults_quiet_hours_{campo}": valor for campo, valor in zip(campos, digitado, strict=True)})
    data["history_change_reason"] = "silêncio"
    form = _section_form(_MENU_FIELDSETS)(data=data, instance=shop)
    if gravado == "erro":
        assert "defaults_quiet_hours_start" in form.errors
    else:
        assert form.is_valid(), form.errors
        assert form.save().defaults.get("quiet_hours") == gravado


def test_configuracao_ilegivel_nao_libera_a_madrugada():
    Shop.objects.create(name="Casa", defaults={"quiet_hours": {"start": "tarde", "end": "02:00"}})
    janela = marketing_time.delivery_window(CINCO, timezone_name="America/Sao_Paulo")
    assert (janela.allowed, janela.next_allowed_at) == (False, OITO)
