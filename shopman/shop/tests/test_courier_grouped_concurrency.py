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
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import connections
from django.test import override_settings
from shopman.orderman.models import Order

from shopman.shop.models import Shop
from shopman.shop.services import courier
from shopman.shop.tests.test_courier_stop_by_order_ref import GROUPER, N02, OWN, SETTINGS, _Response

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


# ── A batida do link e a mudança de rota no meio dela (#5379, origem #4573) ──
#
# A batida (leitura, webhook ou tentativa do link) lê o link FORA do lock do
# pedido e grava DEPOIS. Se a TaOn junta ou desfaz o agrupamento nesse meio, a
# mudança de rota comita primeiro e apaga o link (``_forget_tracking``); a batida
# grava em seguida o link da rota de antes. Aqui a mudança comita de verdade, na
# hora em que a batida está lendo o link na TaOn.

def _link(url: str, code: int) -> list[dict]:
    return [{"id_externo": N02, "link_rastreio": url, "codigo_confirmacao": code}]


def _taon_while_reading(links_by_ride: dict, meanwhile):
    """A TaOn devolve o link da corrida pedida; ``meanwhile`` comita no meio da primeira leitura."""
    pending = [meanwhile]

    def request(method, url, params=None, **kwargs):
        ride = url.rsplit("/", 1)[-1]
        if "/obterLinkRastreio/" not in url or ride not in links_by_ride:
            return _Response(400, {"success": False, "errors": [{"code": 1, "message": "Recusado."}]})
        while pending:
            pending.pop()()
        return _Response(200, {"success": True, "response": links_by_ride[ride]})

    return patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=request)


def _n02(**block) -> Order:
    Shop.objects.get_or_create(name="Nelson", defaults={"city": "Londrina", "state_code": "PR"})
    return Order.objects.create(
        ref=N02, channel_ref="pdv", session_key=f"S-{N02}", status=Order.Status.READY, snapshot={"items": []},
        total_q=5000, data={"fulfillment_type": "delivery", "courier": {
            "provider": "machine", "ride_ref": OWN, "ride_orders": [N02], "status": "A", **block}},
    )


@pytest.fixture
def _clean_cache():
    cache.clear()
    yield
    cache.clear()


@override_settings(**SETTINGS)
@pytest.mark.usefixtures("_clean_cache")
def test_the_reading_that_ends_after_the_undoing_never_puts_back_the_grouper_link():
    """O desfazer comita enquanto a batida lê o link na agrupadora: o link dela não volta."""
    joined = _n02(grouped_into=GROUPER)
    links = {GROUPER: _link("https://rastreio.taon.test/n02", 1234),
             OWN: _link("https://rastreio.taon.test/propria", 5678)}
    with _taon_while_reading(links, lambda: courier.record_ungrouped(Order.objects.get(pk=joined.pk))):
        courier.apply_snapshot(joined, {"status": "A", "via": "status"}, source="poll")
    joined.refresh_from_db()
    block = courier.get_block(joined)
    assert "grouped_into" not in block
    assert courier.proven_tracking(block) == {"url": "", "code": ""}

    with _taon_while_reading(links, lambda: None):
        courier.apply_snapshot(joined, {"status": "A", "via": "status"}, source="poll")
    joined.refresh_from_db()
    assert courier.proven_tracking(courier.get_block(joined)) == {
        "url": "https://rastreio.taon.test/propria", "code": "5678"}


@override_settings(**SETTINGS)
@pytest.mark.usefixtures("_clean_cache")
def test_the_reading_that_ends_after_the_joining_never_puts_back_the_own_ride_link():
    """A juntada comita enquanto a batida lê o link da corrida própria: o link velho não volta."""
    own = _n02()
    links = {OWN: _link("https://rastreio.taon.test/propria", 5678)}
    with _taon_while_reading(links, lambda: courier.record_grouped(Order.objects.get(pk=own.pk), GROUPER)):
        courier.apply_snapshot(own, {"status": "A", "via": "status"}, source="poll")
    own.refresh_from_db()
    block = courier.get_block(own)
    assert block.get("grouped_into") == GROUPER
    assert courier.proven_tracking(block) == {"url": "", "code": ""}


@override_settings(**SETTINGS)
@pytest.mark.usefixtures("_clean_cache")
def test_the_accept_webhook_that_ends_after_the_undoing_never_puts_back_the_grouper_link():
    """O aceite pelo webhook lê o link na agrupadora; o desfazer comita no meio: o link dela não volta."""
    joined = _n02(grouped_into=GROUPER, status="D")
    links = {GROUPER: _link("https://rastreio.taon.test/n02", 1234)}
    with _taon_while_reading(links, lambda: courier.record_ungrouped(Order.objects.get(pk=joined.pk))):
        assert courier.apply_status(joined, "A", source="webhook", details={"driver": {}}) == "applied"
    joined.refresh_from_db()
    block = courier.get_block(joined)
    assert "grouped_into" not in block
    assert courier.proven_tracking(block) == {"url": "", "code": ""}
