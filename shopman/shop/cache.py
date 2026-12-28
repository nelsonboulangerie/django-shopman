"""Cache Redis com UM pool de conexões por processo.

Por que existe: sob ASGI (daphne) o ``CacheHandler`` do Django guarda a instância
do backend num ``asgiref.local.Local``, que é por contexto. Cada request monta um
``RedisCache`` novo, e o ``RedisCacheClient`` do Django guarda o ``ConnectionPool``
na própria instância (``self._pools``): pool novo por request, logo conexão TCP
nova (e handshake TLS no ``rediss://`` do Valkey gerenciado) por request. Medido
no alpha em 01/10/2026: ~25 ms por chamada ao cache, o maior custo fixo do request.

Aqui o pool sai de um dicionário do módulo, um por processo e por configuração
(servidor + opções). O ``ConnectionPool`` do redis-py é thread-safe, então as
threads do ``sync_to_async`` dividem o mesmo pool sem lock nosso no caminho
quente. A chave inclui ``os.getpid()``: depois de um ``fork`` o filho monta o
próprio pool em vez de usar sockets herdados do pai.

Comportamento de cache, serialização, timeouts e opções é o do Django. Mudam
duas coisas: o dono do pool e a repetição única da leitura ou do ``set`` cuja
conexão o servidor fechou (:meth:`SharedPoolRedisCacheClient._again_if_dropped`).

:func:`read_through` é a leitura do que o banco também sabe (a loja, as regras, os
atributos): com o cache fora, responde pelo banco. Trava, contagem e batimento não
passam por ela, porque ali "não achei" e "não consegui perguntar" são respostas diferentes.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from typing import Any

from django.core.cache.backends.base import DEFAULT_TIMEOUT
from django.core.cache.backends.locmem import LocMemCache
from django.core.cache.backends.redis import RedisCache, RedisCacheClient

logger = logging.getLogger(__name__)

#: Caminho deste backend em ``CACHES["default"]["BACKEND"]``.
SHARED_POOL_REDIS_BACKEND = "shopman.shop.cache.SharedPoolRedisCache"
#: O dos freios de tentativas (``CACHES["ratelimit"]``).
RATE_LIMIT_BACKEND = "shopman.shop.cache.RateLimitCache"
#: Backends Redis que os checks e gates do Shopman aceitam como cache compartilhado.
REDIS_CACHE_BACKENDS = frozenset({
    "django.core.cache.backends.redis.RedisCache",
    SHARED_POOL_REDIS_BACKEND,
})

_pools: dict[tuple, object] = {}
_pools_lock = threading.Lock()

#: Espera por uma resposta do Redis. O padrão do redis-py é 5 s, e um request faz várias
#: leituras: com o Redis pendurado, a tela parava por meio minuto. Ele mora na mesma rede
#: do app e responde em milissegundos; ``OPTIONS`` do ``CACHES`` vence estes valores.
CONNECT_TIMEOUT_SECONDS = 1.0
RESPONSE_TIMEOUT_SECONDS = 2.0

#: Depois de uma falha, :func:`read_through` vai direto ao banco por este tempo: com o Redis
#: pendurado, só uma leitura a cada 5 s paga a espera da conexão, e não todas de todo request.
READ_PAUSE_SECONDS = 5.0
_reads_paused_until = 0.0
_UNREACHABLE = "cache.unreachable key=%s: leitura pelo banco por %ds"


def read_through(key: str, load: Callable[[], Any], timeout: int) -> Any:
    """O valor de ``key`` no cache; na falta dele, ou do próprio cache, o de ``load`` (o banco).

    Só para valor que ``load`` reconstrói inteiro. ``None`` não se guarda. A falha do cache
    sai no log uma vez por pausa e nunca sobe; a falha de ``load`` sobe como sempre.
    """
    from django.core.cache import cache

    if time.monotonic() < _reads_paused_until:
        return load()
    try:
        value = cache.get(key)
    except Exception:
        logger.warning(_UNREACHABLE, key, READ_PAUSE_SECONDS, exc_info=True)
        _pause_reads()
        return load()
    if value is not None:
        return value
    value = load()
    if value is not None:
        try:
            cache.set(key, value, timeout)
        except Exception:
            logger.warning(_UNREACHABLE, key, READ_PAUSE_SECONDS, exc_info=True)
            _pause_reads()
    return value


def _pause_reads() -> None:
    global _reads_paused_until
    _reads_paused_until = time.monotonic() + READ_PAUSE_SECONDS


def is_redis_cache_backend(backend: str) -> bool:
    """O caminho de backend é o Redis nativo do Django (ou o nosso, com pool por processo)?"""
    return backend in REDIS_CACHE_BACKENDS


def _options_key(options: dict) -> tuple:
    return tuple(sorted((name, repr(value)) for name, value in options.items()))


class SharedPoolRedisCacheClient(RedisCacheClient):
    def __init__(self, servers, serializer=None, pool_class=None, parser_class=None, **options):
        options = {
            "socket_connect_timeout": CONNECT_TIMEOUT_SECONDS,
            "socket_timeout": RESPONSE_TIMEOUT_SECONDS,
            **options,
        }
        super().__init__(
            servers,
            serializer=serializer,
            pool_class=pool_class,
            parser_class=parser_class,
            **options,
        )
        # A identidade do pool: o que muda a conexão. ``driver_info`` (montado
        # pelo Django a cada instância) fica de fora de propósito: é só o nome do
        # cliente reportado ao servidor.
        self._pool_identity = (
            repr(self._pool_class),
            repr(parser_class),
            _options_key(options),
        )

    def _again_if_dropped(self, operation):
        """Repete UMA vez, em conexão nova, a operação cuja conexão o servidor fechou no meio (#5441).

        O redis-py não repete nada num pool montado por ``from_url`` (0 tentativas), e em 16/12/2026 uma conexão
        fechada pelo Valkey virou erro 500 na página pública de um produto. Só serve a operação que dá o mesmo
        resultado feita duas vezes: ``add`` e ``incr`` ficam de fora, porque o servidor pode ter executado a
        primeira antes de cair, e a repetição diria "já existe" ou contaria em dobro.
        """
        try:
            return operation()
        except self._lib.ConnectionError:
            logger.warning("cache.connection_dropped retrying=1", exc_info=True)
            return operation()

    def get(self, key, default):
        return self._again_if_dropped(lambda: super(SharedPoolRedisCacheClient, self).get(key, default))

    def get_many(self, keys):
        keys = list(keys)
        return self._again_if_dropped(lambda: super(SharedPoolRedisCacheClient, self).get_many(keys))

    def has_key(self, key):
        return self._again_if_dropped(lambda: super(SharedPoolRedisCacheClient, self).has_key(key))

    def set(self, key, value, timeout):
        return self._again_if_dropped(lambda: super(SharedPoolRedisCacheClient, self).set(key, value, timeout))

    def _get_connection_pool(self, write):
        index = self._get_connection_pool_index(write)
        key = (os.getpid(), self._servers[index], *self._pool_identity)
        pool = _pools.get(key)
        if pool is not None:
            return pool
        with _pools_lock:
            pool = _pools.get(key)
            if pool is None:
                pid = key[0]
                # Pools herdados de outro processo (fork) não são deste: solta a
                # referência sem fechar os sockets, que são do pai.
                for stale in [k for k in _pools if k[0] != pid]:
                    del _pools[stale]
                pool = self._pool_class.from_url(self._servers[index], **self._pool_options)
                _pools[key] = pool
        return pool


class SharedPoolRedisCache(RedisCache):
    """``RedisCache`` do Django com o pool de conexões por processo (ver o módulo)."""

    def __init__(self, server, params):
        super().__init__(server, params)
        self._class = SharedPoolRedisCacheClient


class RateLimitCache(SharedPoolRedisCache):
    """Onde os freios contam tentativas; com o Redis fora, a conta segue na memória do processo.

    O django-ratelimit e o DRF não tratam a falha do cache: sem isto, entrar com PIN, usar cupom,
    finalizar pedido e toda leitura anônima da loja viravam erro 500 enquanto o Redis estivesse
    fora. Aqui o freio não abre nem some: cada processo conta sozinho, então o teto passa a valer
    por processo, e a conta recomeça na queda e na volta. Só serve para freio. Trava, uso único e
    batimento ficam no ``default``, que continua recusando.
    """

    #: Chave que só o Redis conhecia quando caiu: vale até o fim da maior janela de freio (1 h).
    LOCAL_TTL_SECONDS = 3600

    def __init__(self, server, params):
        super().__init__(server, params)
        # O padrão de 300 chaves descarta contas quando enche: trocar de IP zeraria a dos outros.
        self._local = LocMemCache("shopman-ratelimit", {"OPTIONS": {"MAX_ENTRIES": 20_000}})

    def _count(self, name: str, key, *args, **kwargs):
        if time.monotonic() >= _reads_paused_until:
            try:
                return getattr(super(), name)(key, *args, **kwargs)
            except self._cache._lib.RedisError:
                logger.warning(_UNREACHABLE, key, READ_PAUSE_SECONDS, exc_info=True)
                _pause_reads()
        return getattr(self._local, name)(key, *args, **kwargs)

    def get(self, key, default=None, version=None):
        return self._count("get", key, default, version=version)

    def set(self, key, value, timeout=DEFAULT_TIMEOUT, version=None):
        return self._count("set", key, value, timeout, version=version)

    def add(self, key, value, timeout=DEFAULT_TIMEOUT, version=None):
        return self._count("add", key, value, timeout, version=version)

    def incr(self, key, delta=1, version=None):
        if time.monotonic() >= _reads_paused_until:
            try:
                return super().incr(key, delta, version=version)
            except self._cache._lib.RedisError:
                logger.warning(_UNREACHABLE, key, READ_PAUSE_SECONDS, exc_info=True)
                _pause_reads()
        self._local.add(key, 0, self.LOCAL_TTL_SECONDS, version=version)
        return self._local.incr(key, delta, version=version)
