"""Quem decide o prazo da cobrança que falhou relê o pedido travado (DEV-2026-1884).

A varredura, e quem acabou de registrar a falha, leram o pedido antes. O cliente pode ter gerado
o Pix nesse meio, e o prazo do Pix dele não pode sair da fila por causa de um dado velho.
"""

from __future__ import annotations

from unittest.mock import DEFAULT, patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils.dateparse import parse_datetime
from shopman.orderman.models import Directive, Order

from shopman.shop.adapters import payment_mock
from shopman.shop.directives import PAYMENT_TIMEOUT
from shopman.shop.models import Channel, Shop
from shopman.shop.services import payment as payment_service
from shopman.shop.services import pos_sale_recovery as recovery

pytestmark = pytest.mark.django_db


@pytest.fixture
def order():
    Shop.objects.get_or_create(name="Loja de teste", defaults={"brand_name": "Loja de teste"})
    Channel.objects.get_or_create(ref="web", defaults={"name": "web", "is_active": True})
    return Order.objects.create(
        ref="TRAVADO-1", channel_ref="web", status=Order.Status.NEW, total_q=1500,
        handle_type="phone", handle_ref="+5543999990000",
        data={"origin_channel": "web", "payment": {"method": "pix"}},
    )


def _failed(order: Order) -> Order:
    order.data["payment"]["error"] = "gateway fora"
    order.save(update_fields=["data"])
    return order


def _customer_retries(order: Order) -> None:
    payment_service.initiate(Order.objects.get(pk=order.pk))


def _queued(order: Order):
    return Directive.objects.filter(
        topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref, status=Directive.Status.QUEUED,
    )


def _assert_only_the_pix_deadline(order: Order) -> None:
    order.refresh_from_db()
    charge = order.data["payment"]
    assert charge.get("copy_paste") and not charge.get("error"), "o cliente ficou sem o Pix"
    assert [d.payload["intent_ref"] for d in _queued(order)] == [charge["intent_ref"]], "o prazo do Pix saiu da fila"
    assert _queued(order).get().available_at == parse_datetime(charge["expires_at"])


def _sweep(order: Order) -> None:
    _failed(order)
    recovery.rearm_charge_deadlines()


def _failure_being_recorded(order: Order) -> None:
    real = payment_mock.create_intent
    with patch.object(payment_mock, "create_intent", wraps=real) as create:
        create.side_effect = [RuntimeError("gateway fora"), DEFAULT]
        payment_service.initiate(order)


@pytest.mark.parametrize("stale_reader", [_sweep, _failure_being_recorded])
def test_revisor_o_pix_gerado_entre_a_leitura_e_a_gravacao_fica_com_o_prazo_dele(order, stale_reader):
    hold = recovery.hold_until_charge_deadline

    def retry_then_hold(stale, **kwargs):
        _customer_retries(order)
        return hold(stale, **kwargs)

    with patch.object(recovery, "hold_until_charge_deadline", side_effect=retry_then_hold) as decided:
        stale_reader(order)

    assert decided.called
    _assert_only_the_pix_deadline(order)


def test_a_varredura_chega_primeiro_e_o_pix_gerado_depois_troca_o_prazo(order):
    _failed(order)
    assert recovery.rearm_charge_deadlines() == 1
    assert [d.payload["reason"] for d in _queued(order)] == ["charge_not_created"]

    _customer_retries(order)

    _assert_only_the_pix_deadline(order)
    assert recovery.rearm_charge_deadlines() == 0
    _assert_only_the_pix_deadline(order)


@pytest.mark.parametrize("gone", ["cancelado", "pago na retirada"])
def test_o_pedido_que_deixou_de_esperar_a_cobranca_nao_ganha_prazo(order, gone):
    stale = Order.objects.get(pk=_failed(order).pk)
    if gone == "cancelado":
        Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    else:
        order.data["payment"] = {"method": "cash", "collection": "on_delivery"}
        order.save(update_fields=["data"])

    recovery.hold_until_charge_deadline(stale)

    assert not _queued(order).exists(), "o prazo foi armado com o dado velho"


@pytest.mark.skipif(not connection.features.has_select_for_update, reason="só o PostgreSQL tem a trava de linha")
def test_a_decisao_e_o_prazo_do_pix_sao_gravados_com_o_pedido_travado(order):
    """Nas duas pontas, o pedido é travado antes de o prazo ser gravado, e não é solto no meio."""
    _failed(order)
    for write in (recovery.rearm_charge_deadlines, lambda: _customer_retries(order)):
        with CaptureQueriesContext(connection) as captured:
            write()
        sql = [q["sql"] for q in captured]
        saved = next(i for i, q in enumerate(sql) if q.startswith("INSERT") and Directive._meta.db_table in q)
        locks = [i for i, q in enumerate(sql[:saved]) if "FOR UPDATE" in q and f'FROM "{Order._meta.db_table}"' in q]
        assert locks, "o prazo foi gravado sem travar o pedido"
        depth = 0
        for query in sql[locks[-1]:saved]:
            depth += query.startswith("SAVEPOINT") - query.startswith("RELEASE")
            assert depth >= 0, "o pedido foi solto antes de o prazo ser gravado"
