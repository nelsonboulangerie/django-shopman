"""Com o Redis fora, o PDV abre, guarda a comanda e fecha a venda em dinheiro, pela API de verdade.

O servidor de cache aqui recusa a conexão (a porta 1 não tem ninguém), como na troca de máquina do
Valkey. Antes, a primeira leitura da loja ou das regras já respondia 500.
"""

from __future__ import annotations

import pytest
from django.urls import reverse
from shopman.orderman.models import Order

from shopman.backstage.projections.pos import build_open_tab
from shopman.backstage.tests.pos_test_runtime import bind_station, with_screen_total
from shopman.shop import cache as shared_cache
from shopman.shop.services import pos
from shopman.shop.tests.test_pos_cash_ledger import _Counter

pytestmark = pytest.mark.django_db(transaction=True)

NOBODY = "redis://127.0.0.1:1/0"


@pytest.fixture
def tab(client):
    counter = _Counter()
    counter.operator.is_staff = counter.operator.is_superuser = True
    counter.operator.save()
    client.force_login(counter.operator)
    bind_station(client, counter.shift.terminal.ref)
    return pos.open_pos_tab(
        channel_ref="pdv", tab_ref="77", actor="test", operator_username=counter.operator.username,
    )


@pytest.fixture
def redis_fora(tab, settings, monkeypatch):  # depois da comanda: o balcão já estava aberto quando caiu
    settings.CACHES = {
        "default": {"BACKEND": "shopman.shop.cache.SharedPoolRedisCache", "LOCATION": NOBODY},
        "ratelimit": {"BACKEND": "shopman.shop.cache.RateLimitCache", "LOCATION": NOBODY},
    }
    settings.RATELIMIT_USE_CACHE = "ratelimit"
    monkeypatch.setattr(shared_cache, "_reads_paused_until", 0.0, raising=False)


def test_a_venda_em_dinheiro_fecha_com_o_redis_fora(client, tab, redis_fora):
    client.raise_request_exception = False

    def post(name, body):
        return client.post(reverse(name), body, content_type="application/json")

    body = {
        "tab_session_key": tab.session_key, "expected_revision": build_open_tab(tab)["revision"],
        "items": [{"line_id": "L-1", "sku": "PAO", "qty": 1, "unit_price_q": 1200}], "payment_method": "cash",
    }

    assert client.get(reverse("api-backstage-pos")).status_code == 200
    saved = post("api-backstage-pos-tab-save", body)
    assert saved.status_code == 200, saved.content[:300]
    closed = post(
        "api-backstage-pos-close-sale",
        with_screen_total({**body, "expected_revision": saved.json()["revision"], "client_request_id": "redis-fora"}),
    )
    assert closed.status_code == 200, closed.content[:300]
    assert Order.objects.get().total_q == 1200
