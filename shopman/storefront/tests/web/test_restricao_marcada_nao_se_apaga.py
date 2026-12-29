"""Marcar a restrição de novo (outra aba, outro telefone, reenvio) não a apaga: só desmarcar apaga."""
from __future__ import annotations

import pytest

from shopman.storefront.tests.api.test_auth_session import _login_as_customer

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


def _send(client, **body):
    return client.post("/api/v1/account/preferences/food/", body, content_type="application/json")


def _marked(client) -> list[str]:
    return [p["key"] for p in client.get("/api/v1/account/summary/").json()["food_preferences"] if p["is_active"]]


@pytest.fixture(autouse=True)
def signed_in(client, customer):
    _login_as_customer(client, customer)


def test_marking_again_keeps_the_restriction(client):
    _send(client, key="sem_nozes", enabled=True)
    assert _marked(client) == ["sem_nozes"]

    again = _send(client, key="sem_nozes", enabled=True)
    assert again.status_code == 200
    assert _marked(client) == ["sem_nozes"]


def test_unmarking_erases_only_that_one_and_repeating_does_not_bring_it_back(client):
    _send(client, key="sem_nozes", enabled=True)
    _send(client, key="sem_lactose", enabled=True)
    for _ in range(2):
        _send(client, key="sem_nozes", enabled=False)
        assert _marked(client) == ["sem_lactose"]


@pytest.mark.parametrize("body", [{}, {"enabled": None}, {"enabled": "false"}, {"enabled": 0}])
def test_a_request_that_does_not_say_which_changes_nothing(client, body):
    _send(client, key="sem_nozes", enabled=True)
    answer = _send(client, key="sem_nozes", **body)
    assert (answer.status_code, _marked(client)) == (400, ["sem_nozes"])
    assert answer.json()["field"] == "enabled"
