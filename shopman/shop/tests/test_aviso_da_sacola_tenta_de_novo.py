"""A fornada que a sacola esperava ficou pronta: o aviso não se perde calado.

A reserva ganha prazo quando a fornada fica pronta. O envio era direto, uma vez só, com
o resultado ignorado: se o WhatsApp recusasse, o cliente perdia a reserva sem saber dela,
e ninguém na loja também.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.guestman.contrib.consent import ConsentService
from shopman.guestman.models import Customer
from shopman.offerman.models import Product
from shopman.orderman.models import Directive, Session
from shopman.stockman import HoldStatus
from shopman.stockman.models import Hold

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers._stock_receivers import on_holds_materialized
from shopman.shop.notifications import NotificationResult

pytestmark = pytest.mark.django_db

TOPIC = "stock.cart_arrival_notice"


@pytest.fixture
def cart():
    customer = Customer.objects.create(ref="CLI-SACOLA", first_name="Ana", phone="5543999990055")
    ConsentService.grant_consent(customer.ref, "whatsapp", source="test")
    Product.objects.create(sku="CROI", name="Croissant", base_price_q=1200, is_published=True, is_sellable=True)
    session = Session.objects.create(
        session_key="sacola-1", channel_ref="web", data={"customer_id": str(customer.uuid)},
    )
    hold = Hold.objects.create(
        sku="CROI", quantity=Decimal("1"), target_date=timezone.localdate(), status=HoldStatus.PENDING,
        expires_at=timezone.now() + timedelta(minutes=30),
        metadata={"reference": session.session_key, "planned": True},
    )
    return session, hold


def _batch_is_ready(hold) -> list[Directive]:
    """A fornada ficou pronta: as tarefas de aviso que nasceram."""
    with patch("shopman.shop.notifications.notify", return_value=NotificationResult(success=False, error="fora")):
        on_holds_materialized(sender=None, hold_ids=[hold.hold_id], sku=hold.sku, target_date=timezone.localdate())
    return list(Directive.objects.filter(topic=TOPIC))


def _notice(hold) -> Directive:
    tasks = _batch_is_ready(hold)
    assert len(tasks) == 1, "o aviso da sacola tem de virar tarefa com nova tentativa"
    return tasks[0]


def _run(directive, result=None, *, attempts=1):
    """Uma passada do worker. Devolve (transporte, erro que o handler levantou)."""
    from shopman.shop.handlers._stock_receivers import CartArrivalNoticeHandler

    directive.refresh_from_db()
    directive.attempts = attempts
    error = None
    with patch("shopman.shop.notifications.notify", return_value=result) as notify:
        try:
            CartArrivalNoticeHandler().handle(message=directive, ctx={})
        except Exception as exc:  # noqa: BLE001 - o teste confere o tipo
            error = exc
    directive.refresh_from_db()
    return notify, error


def test_o_aviso_que_o_canal_recusou_fica_na_fila_e_tenta_de_novo(cart):
    _session, hold = cart
    task = _notice(hold)

    from shopman.orderman.exceptions import DirectiveTransientError

    _notify, error = _run(task, NotificationResult(success=False, error="fora"))
    assert isinstance(error, DirectiveTransientError)
    assert task.payload["notification_delivery"]["status"] == "failed"

    notify, error = _run(task, NotificationResult(success=True, message_id="m-1"), attempts=2)
    assert error is None
    assert notify.call_args.kwargs["context"]["deadline_note"].startswith(" Confirme até as ")
    assert task.payload["notification_delivery"]["status"] == "accepted"

    notify, _error = _run(task, NotificationResult(success=True), attempts=3)
    notify.assert_not_called()


def test_esgotou_as_tentativas_o_gestor_avisa_com_o_prazo(cart):
    from shopman.orderman.exceptions import DirectiveTerminalError

    _session, hold = cart
    task = _notice(hold)

    _notify, error = _run(task, NotificationResult(success=False, error="fora"), attempts=6)

    assert isinstance(error, DirectiveTerminalError)
    alert = OperatorAlert.objects.get(type="notification_failed")
    assert "Ana (CLI-SACOLA)" in alert.message
    assert "Croissant" in alert.message
    assert "A reserva vale até as " in alert.message


def test_resposta_perdida_nao_manda_duas_vezes_e_avisa_a_loja(cart):
    _session, hold = cart
    task = _notice(hold)

    _run(task, NotificationResult(success=False, error="x", outcome_unknown=True))
    notify, _error = _run(task, NotificationResult(success=True), attempts=2)

    notify.assert_not_called()
    assert OperatorAlert.objects.filter(type="notification_failed").count() == 1


def test_contato_ocupado_volta_depois_sem_gastar_tentativa(cart):
    _session, hold = cart
    task = _notice(hold)

    _notify, error = _run(task, NotificationResult(success=False, error="subscriber_busy", retry_after_seconds=90))

    assert error is None
    assert task.status == "queued"
    assert task.attempts == 0
    assert task.available_at > timezone.now() + timedelta(seconds=60)


@pytest.mark.parametrize("reason", ["reservation_over", "cart_closed", "no_consented_channel"])
def test_aviso_que_nao_cabe_mais_nao_sai_e_diz_por_que(cart, reason):
    session, hold = cart
    task = _notice(hold)
    if reason == "reservation_over":
        Hold.objects.filter(pk=hold.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    elif reason == "cart_closed":
        Session.objects.filter(pk=session.pk).update(state="committed")
    else:
        ConsentService.revoke_consent("CLI-SACOLA", "whatsapp")

    notify, error = _run(task, NotificationResult(success=True))

    notify.assert_not_called()
    assert error is None
    assert task.payload["notification_delivery"]["reason"] == reason


def test_o_seed_nao_enfileira_aviso_para_telefone_de_cenario(cart):
    _session, hold = cart
    with patch("shopman.shop.adapters._external.suppressed_reason", return_value="seed"):
        assert _batch_is_ready(hold) == []
