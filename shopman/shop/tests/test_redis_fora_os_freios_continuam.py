"""Com o Redis fora, o limite de tentativas segue contando, na memória do processo.

Antes, o django-ratelimit e o DRF subiam o erro do cache: entrar com PIN, usar cupom, finalizar
pedido e toda leitura anônima da loja respondiam 500. O servidor aqui recusa de verdade: a porta 1
não tem ninguém.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.cache import caches
from django.test import RequestFactory
from redis.exceptions import ConnectionError as RedisConnectionError

from shopman.shop import cache as shared_cache

NOBODY = "redis://127.0.0.1:1/0"


@pytest.fixture
def redis_fora(settings, monkeypatch):
    settings.CACHES = {
        "default": {"BACKEND": "shopman.shop.cache.SharedPoolRedisCache", "LOCATION": NOBODY},
        "ratelimit": {"BACKEND": "shopman.shop.cache.RateLimitCache", "LOCATION": NOBODY},
    }
    settings.RATELIMIT_USE_CACHE = "ratelimit"
    settings.RATELIMIT_ENABLE = True
    monkeypatch.setattr(shared_cache, "_reads_paused_until", 0.0)
    yield
    caches["ratelimit"]._local.clear()


def _request():
    request = RequestFactory().post("/api/v1/teste/", REMOTE_ADDR="203.0.113.9")
    request.user = AnonymousUser()
    return request


def test_o_freio_de_tentativas_conta_e_barra(redis_fora):
    from django_ratelimit.core import is_ratelimited

    barred = [
        is_ratelimited(_request(), group="freio-de-teste", key="ip", rate="3/h", method="POST", increment=True)
        for _ in range(5)
    ]

    assert barred == [False, False, False, True, True]


def test_a_leitura_anonima_da_loja_passa_ate_o_teto(redis_fora, monkeypatch):
    from shopman.shop.api_throttles import ClientIpAnonRateThrottle

    monkeypatch.setattr(ClientIpAnonRateThrottle, "rate", "2/minute", raising=False)

    assert [ClientIpAnonRateThrottle().allow_request(_request(), None) for _ in range(3)] == [True, True, False]


def test_a_conta_que_ja_corria_no_redis_continua_na_memoria(redis_fora):
    """A queda no meio da janela: ``incr`` de chave que só o Redis conhecia não vira erro nem trava."""
    counter = caches["ratelimit"]

    assert [counter.incr("so-o-redis-sabia"), counter.incr("so-o-redis-sabia")] == [1, 2]


def test_trava_e_uso_unico_continuam_recusando(redis_fora):
    """Fingir que ``add`` gravou deixaria uma aprovação valer duas vezes: só o freio cai para a memória."""
    with pytest.raises(RedisConnectionError):
        caches["default"].add("uso-unico", 1, 60)
