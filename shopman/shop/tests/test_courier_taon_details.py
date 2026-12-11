"""Detalhes da TaOn lidos pela v2 quando a v1 responde 404 (#4553).

O aceite prova três fatos medidos na corrida real de 08/12/2026: a v1 de detalhes
responde 404 nesta conta e a v2 responde o mesmo detalhe; o valor final e a
distância percorrida chegam ao bloco da corrida; e o erro esperado da central
não vira traceback no log do webhook de uma corrida com várias paradas.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient
from shopman.orderman.models import Order

from shopman.shop.adapters import courier_machine
from shopman.shop.adapters.courier_machine import CourierError
from shopman.shop.models import Shop
from shopman.shop.services import courier
from shopman.shop.webhooks import machine
from shopman.shop.webhooks.machine import signature_for

MACHINE = {
    "base_url": "https://api.machine.test/api/integracao",
    "details_base": "https://api.machine.test/api/integracao/v1",
    "username": "user-1",
    "password": "pass-1",
    "api_key": "key-1",
    "webhook_token": "tok-machine-1",
    "timeout": 5,
}

#: A resposta que a v2 devolveu para a corrida 802425912, com os campos que a
#: v1 não responde e o valor final que o F da corrida perdeu.
V2_DETAILS = {
    "short_code": "F",
    "full_code": "FINISHED",
    "driver": {"name": "Carlos", "phone": "(43) 99876-5432", "vehicle_plate": "ABC1D23"},
    "progress": {
        "accepted_at": "2026-12-08T18:20:00Z",
        "pickup_arrival": "2026-12-08T18:28:00Z",
        "start_trip": "2026-12-08T18:30:00Z",
        "estimated_distance_km": 3.4,
    },
    "finished": {"finished_at": "2026-12-08T18:58:00Z", "final_value": 12.4},
    "traveled_distance_km": 6.7,
}


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text or (str(payload) if payload is not None else "")

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class _FailingAdapter:
    def get_details(self, courier_ref):
        raise CourierError("Machine HTTP 404: resposta não-JSON", transient=False)


class _SignedClient(APIClient):
    def post(self, path, data=None, format=None, content_type=None, **extra):
        body = json.dumps(data if data is not None else {}).encode("utf-8")
        extra.setdefault("HTTP_SIGNATURE_V2", signature_for(body, MACHINE["api_key"]))
        return super().post(path, body, content_type="application/json", **extra)


@pytest.fixture
def shop():
    return Shop.objects.create(
        name="Nelson",
        city="Londrina",
        state_code="PR",
        latitude=-23.34,
        longitude=-51.15,
    )


def _order_with_ride(ref="WH-1") -> Order:
    from shopman.shop.adapters import courier_mock

    order = Order.objects.create(
        ref=ref,
        channel_ref="web",
        session_key=f"S-{ref}",
        status=Order.Status.READY,
        snapshot={"items": []},
        data={
            "fulfillment_type": "delivery",
            "customer": {"name": "Ana", "phone": "5543999990000"},
            "delivery_address_structured": {"latitude": -23.31, "longitude": -51.16},
            "courier": {
                "provider": "machine",
                "ride_ref": "184532",
                "status": "D",
                "requested_at": "2026-12-08T18:00:00-03:00",
            },
        },
        total_q=5000,
    )
    courier_mock.dispatch({"paradas": [{"id_externo": ref}]})
    courier_mock.rides()["184532"] = courier_mock.rides().pop(f"MOCK-{ref}")
    return order


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_details_reads_v2_when_v1_answers_404():
    """A v1 desta conta responde 404 em HTML; a v2 responde o detalhe que importa."""

    def fake(method, url, **kwargs):
        if url.endswith("/v1/request/802425912"):
            return _FakeResponse(404, None, "<html>404 Not Found</html>")
        if url.endswith("/v2/integracao/entregas/802425912/detalhes"):
            return _FakeResponse(200, {"success": True, "data": V2_DETAILS})
        raise AssertionError(f"chamada inesperada: {url}")

    with patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=fake):
        try:
            details = courier_machine.get_details("802425912")
        except CourierError:
            # No main de antes a v1 levanta e nenhuma outra via é tentada.
            details = {}
    snap = courier_machine.snapshot_from_details(details)
    assert snap["status"] == "F"
    assert snap["final_value_q"] == 1240
    assert snap["progress"]["trip_km"] == 6.7


def test_v2_traveled_distance_is_the_trip_km():
    """A distância percorrida da v2 vale mais que a estimativa da v1."""
    snap = courier_machine.snapshot_from_details(V2_DETAILS)
    assert snap["progress"]["trip_km"] == 6.7


@pytest.mark.django_db
@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE,
                   SHOPMAN_COURIER_ADAPTER="shopman.shop.adapters.courier_mock")
def test_finished_ride_persists_final_value_and_distance(shop):
    """O detalhe do F grava o valor cobrado e a distância no bloco da corrida."""
    order = _order_with_ride()
    courier.apply_status(order, "F", source="webhook", details=V2_DETAILS)
    block = courier.get_block(order)
    assert block["final_value_q"] == 1240
    assert (block.get("progress") or {}).get("trip_km") == 6.7


@pytest.mark.django_db
@override_settings(SHOPMAN_MACHINE=MACHINE)
def test_multi_stop_detail_failure_logs_one_line_without_traceback(shop):
    """A 404 esperada da central em corrida de várias paradas não imprime traceback."""
    _order_with_ride("WH-1")
    _order_with_ride("WH-2")
    client = _SignedClient()
    url = reverse("webhooks:machine-webhook") + "?token=tok-machine-1"

    with patch("shopman.shop.services.delivery_services.courier_backend", return_value=_FailingAdapter()), \
            patch.object(machine.logger, "warning") as webhook_warning, \
            patch.object(courier.logger, "warning") as courier_warning:
        client.post(url, {"id_mch": "184532", "status": "E"}, format="json")
        resp = client.post(url, {"id_mch": "184532", "status": "F"}, format="json")

    assert resp.status_code == 200
    # A leitura única falhou: uma linha para a corrida, não uma por pedido.
    lines = [call for call in webhook_warning.call_args_list + courier_warning.call_args_list
             if "Machine HTTP 404" in str(call)]
    assert len(lines) == 1, lines
    machine_lines = [call for call in webhook_warning.call_args_list
                     if "detalhes da corrida" in str(call.args)]
    assert machine_lines
    assert all(not call.kwargs.get("exc_info") for call in machine_lines), machine_lines
