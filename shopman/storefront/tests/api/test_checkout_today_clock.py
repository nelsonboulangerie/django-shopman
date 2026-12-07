"""O checkout de hoje dos testes anda no relógio do atendimento, a qualquer hora (#4177)."""

from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone

from shopman.storefront.tests._checkout_auth import authenticate_checkout
from shopman.storefront.tests._checkout_baseline import with_baseline
from shopman.storefront.tests._pickup_today import today_pickup_slot
from shopman.storefront.tests.api.test_storefront_surface import _seed_surface

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def clear_request_throttle():
    """O limite de checkouts por minuto conta no cache e vaza para o próximo módulo."""
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


def test_o_relogio_do_atendimento_anda_com_o_de_parede(monkeypatch, request):
    wall = [timezone.now()]
    monkeypatch.setattr("django.utils.timezone.now", lambda: wall[0])
    request.getfixturevalue("service_hours_clock")
    first = timezone.now()
    wall[0] += timedelta(seconds=2)
    assert timezone.now() == first + timedelta(seconds=2)


def test_a_retirada_de_hoje_sem_o_relogio_do_atendimento_reprova_a_qualquer_hora():
    with pytest.raises(AssertionError, match="use a fixture service_hours_clock"):
        today_pickup_slot()


def test_o_pedido_de_hoje_as_23h59_passa_no_relogio_do_atendimento(client, monkeypatch, request):
    wall = timezone.make_aware(datetime.combine(timezone.localdate(), time(23, 59, 10)))
    monkeypatch.setattr("django.utils.timezone.now", lambda: wall)
    request.getfixturevalue("service_hours_clock")
    assert timezone.localdate() == wall.date()
    assert timezone.localtime().time() >= time(10, 0)

    authenticate_checkout(client)
    _seed_surface()
    assert client.put("/api/v1/cart/skus/PAO-FRANCES/", {"qty": 1}, content_type="application/json").status_code == 200
    payload = with_baseline(
        client,
        {
            "name": "Ana",
            "phone": "+5543999990001",
            "fulfillment_type": "pickup",
            "delivery_time_slot": today_pickup_slot(),
            "delivery_date": timezone.localdate().isoformat(),
            "payment_method": "cash",
        },
    )
    response = client.post("/api/v1/checkout/", payload, content_type="application/json")
    assert response.status_code == 201, response.content
