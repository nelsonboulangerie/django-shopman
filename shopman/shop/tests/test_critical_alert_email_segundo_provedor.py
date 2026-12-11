"""Aceite do lote Recusa em série (#4376): um e-mail crítico por provedor na mesma janela.

Duas séries de provedores diferentes em 15 min deixavam um só ``Directive`` de e-mail: o
debounce do aviso sem pedido era só o tipo. Esta prova exige as duas Directives, uma por
provedor, com o alerta que cada uma aponta.
"""

from __future__ import annotations

import pytest
from django.core.cache import cache
from shopman.orderman.models import Directive

from shopman.shop.services import observability

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def limpa_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def paging(settings, monkeypatch):
    settings.SHOPMAN_ALERT_EMAIL = "owner@example.com"
    monkeypatch.setattr("shopman.orderman.dispatch._on_commit_callback", lambda *args: None)
    monkeypatch.setattr("shopman.shop.adapters.notification_email.is_available", lambda *args: True)


def test_dois_provedores_em_serie_na_mesma_janela_cada_um_gera_o_seu_email(paging):
    for _ in range(5):
        observability.observe_webhook_response("efi", 401)
    for _ in range(5):
        observability.observe_webhook_response("stripe", 401)

    tasks = list(Directive.objects.filter(payload__event="operator_critical").order_by("pk"))
    assert len(tasks) == 2
    assert len({task.payload["alert_id"] for task in tasks}) == 2
    assert all(task.payload["recipient"] == "owner@example.com" for task in tasks)
    assert all(task.payload["backends"] == ["email"] for task in tasks)
