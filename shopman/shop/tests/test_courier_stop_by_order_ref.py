"""A parada da corrida agrupadora casa com o pedido pelo ``numero_pedido`` (#4564).

Laudo da sonda do Admin, 16/12/2026: na agrupadora 802562401 a listagem v1
(``GET /solicitacao?id=``) traz duas paradas, ``id 139039047`` com
``numero_pedido`` ``PDV-261208-N02`` e ``id 139038854`` com ``PDV-261208-Z83``;
``obterLinkRastreio`` responde 400. O N02 tinha a própria corrida (802562465),
que a TaOn juntou na agrupadora. Em 08/12 o ``ER`` da parada do N02 chegou
21 min antes do F da agrupadora, e o N02 esperava o F para ser entregue.

Os testes usam o adaptador de verdade, com a rede trocada por respostas no
formato medido.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.test import override_settings
from shopman.orderman.models import Order

from shopman.shop.models import Shop
from shopman.shop.services import courier
from shopman.shop.tests.test_machine_webhook import API_KEY, _client, _url

pytestmark = pytest.mark.django_db

GROUPER, OWN = "802562401", "802562465"
N02, Z83 = "PDV-261208-N02", "PDV-261208-Z83"
STOP_N02, STOP_Z83 = "139039047", "139038854"
MACHINE = {
    "base_url": "https://api.machine.test/api/integracao",
    "details_base": "https://api.machine.test/api/integracao/v1",
    "username": "user-1", "password": "pass-1", "api_key": API_KEY,
    "webhook_token": "tok-machine-1", "timeout": 5,
}
SETTINGS = {"DEBUG": False, "SHOPMAN_MACHINE": MACHINE,
            "SHOPMAN_COURIER_ADAPTER": "shopman.shop.adapters.courier_machine"}


class _Response:
    def __init__(self, status_code, payload):
        self.status_code, self._payload, self.headers = status_code, payload, {}
        self.text = str(payload)

    def json(self):
        return self._payload


def _taon(stops, links=None, own_links=None):
    """A TaOn: a listagem com as paradas; os links, ou o 400 medido."""

    def request(method, url, params=None, **kwargs):
        if own_links is not None and url.endswith(f"/obterLinkRastreio/{OWN}"):
            return _Response(200, {"success": True, "response": own_links})
        if method == "GET" and url.endswith("/solicitacao") and str((params or {}).get("id")) == GROUPER:
            return _Response(200, {"success": True, "response": [
                {"id": int(GROUPER), "status_solicitacao": "E", "paradas": stops}]})
        if links is not None and url.endswith(f"/obterLinkRastreio/{GROUPER}"):
            return _Response(200, {"success": True, "response": links})
        return _Response(400, {"success": False, "errors": [{"code": 1, "message": "Recusado."}]})

    return patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=request)


def _stop(stop_id, ref, link=""):
    return {"id": int(stop_id), "numero_pedido": ref, "link_rastreio_pedido": link}


MEASURED = [_stop(STOP_N02, N02), _stop(STOP_Z83, Z83)]


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def shop():
    return Shop.objects.create(name="Nelson", city="Londrina", state_code="PR", latitude=-23.34, longitude=-51.15)


def _order(ref, **block) -> Order:
    return Order.objects.create(
        ref=ref, channel_ref="pdv", session_key=f"S-{ref}", status=Order.Status.READY, snapshot={"items": []},
        total_q=5000,
        data={"fulfillment_type": "delivery", "customer": {"name": "Ana", "phone": "5543999990000"},
              "delivery_address_structured": {"latitude": -23.31, "longitude": -51.16},
              "courier": {"provider": "machine", "status": "D", "requested_at": "2026-12-08T15:20:00-03:00",
                          **block}},
    )


def _grouped_ride():
    """O Z83 é dono da agrupadora; o N02 foi juntado nela, com a própria corrida em U."""
    lead = _order(Z83, ride_ref=GROUPER, ride_orders=[Z83], grouped_orders=[N02])
    joined = _order(N02, ride_ref=OWN, ride_orders=[N02], grouped_into=GROUPER)
    return lead, joined


def _stop_finished(stop_id):
    return {"datetime": "2026-12-08T18:53:00Z", "event_id": f"ev-er-{stop_id}", "company_id": 8,
            "request_id": int(GROUPER), "status_code": "ER", "status_label": "STOP_FINISHED",
            **({"stop_id": int(stop_id)} if stop_id else {})}


@override_settings(**SETTINGS)
def test_the_stop_finished_delivers_the_joined_order_before_the_grouper_ends(shop):
    lead, joined = _grouped_ride()
    for order in (lead, joined):
        courier.apply_status(order, "E", source="poll", at="2026-12-08T18:31:00Z")

    with _taon(MEASURED):
        assert _client().post(_url(), _stop_finished(""), format="json").status_code == 200
        joined.refresh_from_db()
        assert courier.get_block(joined)["status"] == "E", "sem stop_id não há prova de qual parada terminou"

        _client().post(_url(), _stop_finished(STOP_Z83), format="json")
        lead.refresh_from_db()
        assert courier.get_block(lead)["status"] == "E", "o dono da agrupadora espera o F da corrida"
        assert lead.status == Order.Status.DISPATCHED

        resp = _client().post(_url(), _stop_finished(STOP_N02), format="json")
    assert resp.status_code == 200
    joined.refresh_from_db()
    lead.refresh_from_db()
    assert courier.get_block(joined)["status"] == "F"
    assert courier.get_block(joined)["status_at"]["F"] == "2026-12-08T18:53:00Z"
    assert joined.status in (Order.Status.DELIVERED, Order.Status.COMPLETED)
    assert courier.get_block(lead)["status"] == "E"


@override_settings(**SETTINGS)
def test_a_stop_named_by_no_order_of_the_ride_delivers_nothing(shop):
    lead, joined = _grouped_ride()
    courier.apply_status(joined, "E", source="poll", at="2026-12-08T18:31:00Z")
    with _taon([_stop(STOP_N02, ""), _stop(STOP_Z83, Z83)]):
        _client().post(_url(), _stop_finished(STOP_N02), format="json")
    joined.refresh_from_db()
    assert courier.get_block(joined)["status"] == "E"


@override_settings(**SETTINGS)
def test_each_order_of_the_grouped_ride_gets_the_link_of_its_own_stop(shop):
    lead, joined = _grouped_ride()
    stops = [_stop(STOP_N02, N02, "https://rastreio.taon.test/n02"),
             _stop(STOP_Z83, Z83, "https://rastreio.taon.test/z83")]
    with _taon(stops):
        for order in (joined, lead):
            courier.apply_status(order, "A", source="poll", details={"driver": {}})
    for order, url in ((joined, "https://rastreio.taon.test/n02"), (lead, "https://rastreio.taon.test/z83")):
        order.refresh_from_db()
        assert courier.proven_tracking(courier.get_block(order))["url"] == url
        assert courier.get_block(order)["tracking_match"] == "id"


@override_settings(**SETTINGS)
def test_the_stop_id_from_the_listing_picks_the_link_by_stop(shop):
    lead, joined = _grouped_ride()
    links = [{"parada_id": STOP_Z83, "link_rastreio": "https://rastreio.taon.test/z83", "codigo_confirmacao": 4321},
             {"parada_id": STOP_N02, "link_rastreio": "https://rastreio.taon.test/n02", "codigo_confirmacao": 1234}]
    with _taon(MEASURED, links):
        courier.apply_status(joined, "A", source="poll", details={"driver": {}})
    joined.refresh_from_db()
    assert courier.proven_tracking(courier.get_block(joined)) == {"url": "https://rastreio.taon.test/n02",
                                                                   "code": "1234"}
    assert courier.get_block(joined)["tracking_match"] == "stop"


@override_settings(**SETTINGS)
def test_without_the_order_named_in_the_listing_the_grouped_order_stays_without_link(shop):
    lead, joined = _grouped_ride()
    with _taon([_stop(STOP_N02, "", "https://rastreio.taon.test/n02"), _stop(STOP_Z83, Z83)]):
        courier.apply_status(joined, "A", source="poll", details={"driver": {}})
    joined.refresh_from_db()
    assert courier.proven_tracking(courier.get_block(joined))["url"] == ""


@override_settings(**SETTINGS)
def test_the_joined_order_never_keeps_the_old_link_of_its_own_ride(shop):
    lead, joined = _grouped_ride()
    old = [{"id_externo": N02, "link_rastreio": "https://rastreio.taon.test/velho"}]
    with _taon([_stop(STOP_N02, N02, "https://rastreio.taon.test/n02")], own_links=old):
        courier.apply_status(joined, "A", source="poll", details={"driver": {}})
    joined.refresh_from_db()
    assert courier.proven_tracking(courier.get_block(joined))["url"] == "https://rastreio.taon.test/n02"


def _accepted_own_ride():
    """O N02 aceito na própria corrida, com o link e o código provados dela (#5379)."""
    return _order(N02, ride_ref=OWN, ride_orders=[N02], status="A",
                  tracking_url="https://rastreio.taon.test/velho", confirmation_code="9999", tracking_match="id")


@override_settings(**SETTINGS)
def test_joining_another_ride_drops_the_link_of_the_own_ride(shop):
    joined = _accepted_own_ride()
    assert courier.record_grouped(joined, GROUPER) is True
    joined.refresh_from_db()
    assert courier.proven_tracking(courier.get_block(joined)) == {"url": "", "code": ""}


@override_settings(**SETTINGS)
def test_after_joining_the_next_reading_gives_the_link_of_the_order_stop_in_the_grouper(shop):
    joined = _accepted_own_ride()
    courier.record_grouped(joined, GROUPER)
    joined.refresh_from_db()
    with _taon([_stop(STOP_N02, N02, "https://rastreio.taon.test/n02"), _stop(STOP_Z83, Z83)]):
        courier.apply_snapshot(joined, {"status": "A", "via": "status"}, source="poll")
    joined.refresh_from_db()
    assert courier.proven_tracking(courier.get_block(joined))["url"] == "https://rastreio.taon.test/n02"


def _joined_with_the_grouper_link():
    """O N02 juntado na agrupadora, com o link e o código provados da parada dele nela."""
    return _order(N02, ride_ref=OWN, ride_orders=[N02], status="A", grouped_into=GROUPER,
                  tracking_url="https://rastreio.taon.test/n02", confirmation_code="1234", tracking_match="id")


@override_settings(**SETTINGS)
def test_undoing_the_grouping_drops_the_link_of_the_grouper_stop(shop):
    joined = _joined_with_the_grouper_link()
    assert courier.record_ungrouped(joined) is True
    joined.refresh_from_db()
    assert courier.proven_tracking(courier.get_block(joined)) == {"url": "", "code": ""}


@override_settings(**SETTINGS)
def test_after_the_undoing_the_next_reading_gives_the_own_link_without_waiting_the_retry(
        shop, monkeypatch, django_capture_on_commit_callbacks):
    joined = _order(N02, ride_ref=OWN, ride_orders=[N02], status="A", grouped_into=GROUPER)
    grouper_link = [{"id_externo": N02, "link_rastreio": "https://rastreio.taon.test/n02", "codigo_confirmacao": 1234}]
    with _taon([], links=grouper_link):
        courier.apply_snapshot(joined, {"status": "A", "via": "status"}, source="poll")
    joined.refresh_from_db()
    assert courier.proven_tracking(courier.get_block(joined))["url"] == "https://rastreio.taon.test/n02"
    save = courier._save_block
    # Uma batida da rota velha arma a trava de novo antes do commit do desfazer.
    monkeypatch.setattr(courier, "_save_block", lambda *args, **kwargs: (
        save(*args, **kwargs), cache.add(f"courier:tracking_retry:{OWN}", 1, 300))[0])
    with django_capture_on_commit_callbacks(execute=True):
        courier.record_ungrouped(joined)
    monkeypatch.undo()
    joined.refresh_from_db()
    own = [{"id_externo": N02, "link_rastreio": "https://rastreio.taon.test/propria", "codigo_confirmacao": 5678}]
    with _taon([], own_links=own):
        courier.apply_snapshot(joined, {"status": "A", "via": "status"}, source="poll")
    joined.refresh_from_db()
    assert courier.proven_tracking(courier.get_block(joined)) == {"url": "https://rastreio.taon.test/propria",
                                                                   "code": "5678"}


# ── A batida do link e a mudança de rota no meio dela (#5389, origem #4573) ──
#
# A batida (leitura, webhook ou tentativa do link) lê o link FORA do lock do
# pedido e grava DEPOIS. Se a TaOn junta ou desfaz o agrupamento nesse meio, a
# mudança de rota comita primeiro e apaga o link (``_forget_tracking``); a batida
# grava em seguida o link da rota de antes. Aqui a mudança comita de verdade
# (``transaction=True``, como em ``test_courier_grouped_concurrency``), na hora
# em que a batida está lendo o link na TaOn.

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
    return Order.objects.create(
        ref=N02, channel_ref="pdv", session_key=f"S-{N02}", status=Order.Status.READY, snapshot={"items": []},
        total_q=5000, data={"fulfillment_type": "delivery", "courier": {
            "provider": "machine", "ride_ref": OWN, "ride_orders": [N02], "status": "A", **block}},
    )


@override_settings(**SETTINGS)
@pytest.mark.django_db(transaction=True)
def test_the_reading_that_ends_after_the_undoing_never_puts_back_the_grouper_link(shop):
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
@pytest.mark.django_db(transaction=True)
def test_the_reading_that_ends_after_the_joining_never_puts_back_the_own_ride_link(shop):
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
@pytest.mark.django_db(transaction=True)
def test_the_accept_webhook_that_ends_after_the_undoing_never_puts_back_the_grouper_link(shop):
    """O aceite pelo webhook lê o link na agrupadora; o desfazer comita no meio: o link dela não volta."""
    joined = _n02(grouped_into=GROUPER, status="D")
    links = {GROUPER: _link("https://rastreio.taon.test/n02", 1234)}
    with _taon_while_reading(links, lambda: courier.record_ungrouped(Order.objects.get(pk=joined.pk))):
        assert courier.apply_status(joined, "A", source="webhook", details={"driver": {}}) == "applied"
    joined.refresh_from_db()
    block = courier.get_block(joined)
    assert "grouped_into" not in block
    assert courier.proven_tracking(block) == {"url": "", "code": ""}
