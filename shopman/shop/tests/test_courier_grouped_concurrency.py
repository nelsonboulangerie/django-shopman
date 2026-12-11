"""Duas batidas simultâneas na mesma agrupadora não perdem uma relação.

A auditoria da ficha DEV-2026-274 (#4571) levantou a corrida: a TaOn junta dois
pedidos na mesma agrupadora, e cada batida grava a própria ref em
``courier.grouped_orders``. Sem a trava da linha da agrupadora, as duas leem a
mesma lista e a última gravação sobrescreve a primeira, então uma das relações
some e o link de "um pedido só" continua valendo.

O ``main`` já serializa: ``record_grouped`` trava a linha do pedido absorvido e
``_set_grouped_member`` trava a linha de cada agrupadora com ``select_for_update``
e relê com ``refresh_from_db`` dentro da mesma transação antes de acrescentar a
ref. Este teste prova o caso no PostgreSQL real, onde a trava de linha existe;
no SQLite ele é pulado pelo gate de runtime (``requires_postgres``).
"""

from __future__ import annotations

import threading

import pytest
from django.conf import settings
from django.db import connections
from shopman.orderman.models import Order

from shopman.shop.services import courier

pytestmark = pytest.mark.django_db(transaction=True)

requires_postgres = pytest.mark.skipif(
    "sqlite" in settings.DATABASES["default"]["ENGINE"],
    reason="Trava de linha real (SELECT FOR UPDATE) exige PostgreSQL",
)

ROUNDS = 10


def _order(ref: str, ride_ref: str, status: str) -> Order:
    return Order.objects.create(
        ref=ref,
        channel_ref="web",
        session_key=f"S-{ref}",
        status=Order.Status.READY,
        snapshot={"items": []},
        data={"courier": {"provider": "machine", "ride_ref": ride_ref, "status": status}},
        total_q=0,
    )


def _join_at_once(first: Order, second: Order, grouper_ref: str) -> None:
    """As duas batidas na mesma agrupadora, em conexões próprias, no mesmo instante."""
    gate = threading.Barrier(2)

    def press(order: Order) -> None:
        try:
            gate.wait(timeout=10)
            courier.record_grouped(order, grouper_ref)
        except Exception:  # noqa: BLE001 — quem julga o resultado é a asserção
            pass
        finally:
            connections.close_all()

    threads = [threading.Thread(target=press, args=(order,)) for order in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)


@requires_postgres
def test_two_joined_orders_at_once_keep_both_in_the_grouper():
    """A agrupadora termina com as duas refs, não com a última que gravou."""
    for round_number in range(ROUNDS):
        grouper_ref = f"G-{round_number}"
        grouper = _order(f"GR-{round_number}", grouper_ref, "A")
        first = _order(f"N02-{round_number}", f"R-N02-{round_number}", "U")
        second = _order(f"N03-{round_number}", f"R-N03-{round_number}", "U")

        _join_at_once(first, second, grouper_ref)

        grouper.refresh_from_db()
        members = courier.get_block(grouper).get("grouped_orders") or []
        assert sorted(members) == sorted([first.ref, second.ref]), (
            round_number,
            members,
        )
