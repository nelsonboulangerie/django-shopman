"""A encomenda que chega à hora e não vai para a Cozinha deixa o aviso e o gesto.

Antes, o ``preorder.activate`` que esgotava as tentativas (em 30 segundos) ficava ``failed`` em
silêncio: o pedido seguia aceito, sem ticket, e ninguém sabia. O aceite passa pelo despacho de
verdade (``_process_directive``).
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.orderman.dispatch import _process_directive
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert

pytestmark = pytest.mark.django_db

ALERT_TYPE = "preorder_activation_failed"
ACTIVATE = "shopman.shop.lifecycle.activate_preorder"


def _order(ref: str, **extra) -> Order:
    return Order.objects.create(
        ref=ref, channel_ref="web", status=Order.Status.ACCEPTED, total_q=2400,
        data={"payment": {"method": "cash"}, **extra},
    )


def _alarm(order: Order) -> Directive:
    return Directive.objects.create(
        topic="preorder.activate", payload={"order_ref": order.ref, "channel_ref": "web"},
    )


def _run_until_it_settles(directive: Directive, *, rounds: int = 20) -> list[float]:
    """Roda o despertador até ele parar de voltar à fila; devolve as esperas entre as tentativas."""
    waits = []
    with patch(ACTIVATE, side_effect=RuntimeError("conexão com o banco caiu")):
        for _ in range(rounds):
            started = timezone.now()
            _process_directive(directive)
            directive.refresh_from_db()
            if directive.status != "queued":
                break
            waits.append((directive.available_at - started).total_seconds())
    return waits


def _open_alerts(order: Order) -> list[OperatorAlert]:
    return list(OperatorAlert.objects.filter(type=ALERT_TYPE, order_ref=order.ref, resolved_at__isnull=True))


def test_encomenda_que_nao_chega_a_cozinha_avisa_com_o_gesto():
    order = _order("WEB-DESPERTADOR-1")
    directive = _alarm(order)

    waits = _run_until_it_settles(directive)

    assert directive.status == "failed"
    alerts = _open_alerts(order)
    assert len(alerts) == 1, f"esperava um aviso {ALERT_TYPE} de {order.ref}, achei {len(alerts)}"
    alert = alerts[0]
    assert (alert.severity, alert.audience) == ("critical", "orders")
    for part in (order.ref, "não foi para a Cozinha", "Iniciar preparo"):
        assert part in alert.message
    assert "—" not in alert.message and "–" not in alert.message
    assert "conexão com o banco caiu" in alert.technical_detail
    assert "conexão com o banco caiu" not in alert.message
    # Uma troca de servidor do banco leva minutos: a régua a atravessa antes de desistir.
    assert 300 <= sum(waits) <= 900


def test_o_aviso_leva_ao_pedido_e_fecha_quando_o_preparo_comeca(django_capture_on_commit_callbacks):
    from shopman.backstage.projections.alerts import alert_context_href

    order = _order("WEB-DESPERTADOR-2")
    _run_until_it_settles(_alarm(order))
    alerts = _open_alerts(order)
    assert alerts, "sem aviso não há o que fechar"
    assert alert_context_href(alerts[0], surface="") == (f"/{order.ref}", "Abrir e iniciar preparo")

    with patch("shopman.shop.lifecycle.dispatch"), django_capture_on_commit_callbacks(execute=True):
        order.transition_status(Order.Status.PREPARING, actor="gestor")

    assert not _open_alerts(order)


def test_encomenda_que_a_cozinha_ja_recebeu_nao_avisa():
    order = _order("WEB-DESPERTADOR-3", kitchen_released_at=timezone.now().isoformat())
    directive = _alarm(order)

    _run_until_it_settles(directive)

    assert directive.status == "failed"
    assert not _open_alerts(order)


def test_encomenda_iniciada_a_mao_durante_as_tentativas_nao_avisa():
    order = _order("WEB-DESPERTADOR-4")
    directive = _alarm(order)

    _run_until_it_settles(directive, rounds=2)
    Order.objects.filter(pk=order.pk).update(status=Order.Status.PREPARING)
    _run_until_it_settles(directive)

    assert directive.status == "failed"
    assert not _open_alerts(order)


def test_tentativa_que_ainda_tem_volta_nao_avisa():
    order = _order("WEB-DESPERTADOR-5")
    directive = _alarm(order)

    _run_until_it_settles(directive, rounds=1)

    assert directive.status == "queued"
    assert not _open_alerts(order)
