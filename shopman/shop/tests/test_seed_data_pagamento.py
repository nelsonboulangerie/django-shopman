"""O seed grava a data do pagamento no insert, sem trocar o relógio do processo (#5667)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db.models.signals import pre_save
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.payman.models import PaymentIntent, PaymentTransaction

from config.management.commands.seed import Command

pytestmark = pytest.mark.django_db


def _pedido_pago():
    """Cria um pedido de 3 horas atrás e anexa a cobrança capturada pelo seed."""
    agora = timezone.now()
    order = Order.objects.create(
        ref="SEED-DATA-PAGAMENTO",
        channel_ref="pdv",
        status=Order.Status.COMPLETED,
        total_q=1000,
    )
    Order.objects.filter(pk=order.pk).update(created_at=agora - timedelta(hours=3))
    order.refresh_from_db()
    captured_at = order.created_at + timedelta(minutes=5)
    Command()._attach_edge_payment_intent(
        order,
        method=PaymentIntent.Method.PIX,
        status=PaymentIntent.Status.CAPTURED,
        gateway="mock",
        gateway_id="seed-data-pagamento",
        captured_at=captured_at,
    )
    intent = PaymentIntent.objects.get(order_ref=order.ref)
    transaction = PaymentTransaction.objects.get(intent=intent)
    return order, intent, transaction, captured_at


def test_seed_data_o_pagamento_sem_trocar_o_relogio():
    original = timezone.now
    vistos = []

    def confere_relogio(sender, instance, raw=False, **kwargs):
        # O seed antigo trocava timezone.now por mock.patch aqui dentro.
        assert timezone.now is original
        vistos.append(sender.__name__)

    pre_save.connect(confere_relogio, sender=PaymentIntent, weak=False)
    pre_save.connect(confere_relogio, sender=PaymentTransaction, weak=False)
    try:
        order, intent, transaction, captured_at = _pedido_pago()
    finally:
        pre_save.disconnect(confere_relogio, sender=PaymentIntent)
        pre_save.disconnect(confere_relogio, sender=PaymentTransaction)

    assert PaymentIntent.__name__ in vistos
    assert PaymentTransaction.__name__ in vistos
    assert intent.created_at == order.created_at
    assert transaction.created_at == captured_at


def test_transacao_do_seed_continua_imutavel():
    _order, _intent, transaction, _captured_at = _pedido_pago()
    with pytest.raises(ValueError, match="imutáveis"):
        transaction.save()
    with pytest.raises(ValueError, match="imutáveis"):
        PaymentTransaction.objects.filter(pk=transaction.pk).update(created_at=timezone.now())
