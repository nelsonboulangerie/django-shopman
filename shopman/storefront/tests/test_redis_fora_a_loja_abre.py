"""Com o Redis fora, a vitrine responde a quem não entrou na conta, com o freio anônimo ligado."""

from __future__ import annotations

import pytest
from django.urls import reverse

from shopman.shop import cache as shared_cache
from shopman.shop.api_throttles import ClientIpAnonRateThrottle
from shopman.shop.models import Channel, Shop

NOBODY = "redis://127.0.0.1:1/0"
PAGES = ("api-storefront-public-home", "api-storefront-public-shell", "api-storefront-public-catalog")


@pytest.mark.django_db
def test_a_vitrine_responde_igual_com_o_redis_fora(client, settings, monkeypatch):
    Shop.objects.create(name="Casa", brand_name="Casa")
    Channel.objects.create(ref="web", name="Loja")
    monkeypatch.setattr(ClientIpAnonRateThrottle, "rate", "120/minute", raising=False)
    client.raise_request_exception = False
    before = {page: client.get(reverse(page)).status_code for page in PAGES}
    assert set(before.values()) == {200}

    settings.CACHES = {
        "default": {"BACKEND": "shopman.shop.cache.SharedPoolRedisCache", "LOCATION": NOBODY},
        "ratelimit": {"BACKEND": "shopman.shop.cache.RateLimitCache", "LOCATION": NOBODY},
    }
    settings.RATELIMIT_USE_CACHE = "ratelimit"
    monkeypatch.setattr(shared_cache, "_reads_paused_until", 0.0, raising=False)

    assert {page: client.get(reverse(page)).status_code for page in PAGES} == before
