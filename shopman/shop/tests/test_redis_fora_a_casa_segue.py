"""Com o Redis fora, a loja, as regras e os atributos vêm do banco, e ninguém espera muito.

Antes, ``Shop.load()`` e ``get_active_rules()`` subiam o erro do cache: toda página de PDV, Gestor e
loja que as lê respondia 500. E cada evento de tela publicado segurava o gesto por 3,8 s (Redis
recusando) ou 58 s (pendurado), medido em 28/12/2026.
"""

from __future__ import annotations

import socket
import time

import pytest
from django.core.cache import cache
from redis.exceptions import ConnectionError as RedisConnectionError

from shopman.shop import cache as shared_cache
from shopman.shop import eventstream
from shopman.shop.models import RuleConfig, Shop


class _RedisFora:
    """O cache que recusa tudo, contando quantas vezes foi procurado."""

    def __init__(self):
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        raise RedisConnectionError("Error 111 connecting to valkey. Connection refused.")


@pytest.fixture
def shop(db):
    return Shop.objects.create(name="Casa", brand_name="Casa")


@pytest.fixture
def redis_fora(shop, monkeypatch):  # a loja se grava antes da queda: o ``save`` esvazia o cache
    fora = _RedisFora()
    monkeypatch.setattr(shared_cache, "_reads_paused_until", 0.0, raising=False)
    with pytest.MonkeyPatch.context() as queda:  # o cache volta antes da faxina da suíte, que o usa
        for operation in ("get", "set", "add", "incr", "delete", "get_many", "has_key", "touch"):
            queda.setattr(cache, operation, fora)
        yield fora


def _ou_erro(operation):
    try:
        return operation()
    except Exception as exc:  # noqa: BLE001  # o defeito é a exceção que sobe: vira valor para a conferência
        return type(exc).__name__


def test_a_loja_e_as_regras_vem_do_banco(shop, redis_fora):
    RuleConfig.objects.update(enabled=False)
    # Direto na tabela, sem sinal: gravar pelo ``save`` esvazia o cache, que está fora.
    RuleConfig.objects.bulk_create([RuleConfig(ref="regra.de.teste", rule_path="x.Y", label="Teste", enabled=True)])

    from shopman.shop.rules.engine import get_active_rules
    from shopman.shop.services import attributes

    assert _ou_erro(lambda: Shop.load().pk) == shop.pk
    assert _ou_erro(lambda: [rule.ref for rule in get_active_rules()]) == ["regra.de.teste"]
    assert isinstance(_ou_erro(attributes.registry), tuple)


def test_o_request_paga_uma_espera_e_nao_uma_por_leitura(shop, redis_fora):
    assert [_ou_erro(lambda: Shop.load().name) for _ in range(20)] == ["Casa"] * 20
    assert redis_fora.calls == 1


def test_o_cache_que_volta_e_usado_de_novo(shop, redis_fora, monkeypatch):
    assert _ou_erro(lambda: Shop.load().pk) == shop.pk

    monkeypatch.setattr(shared_cache, "_reads_paused_until", 0.0, raising=False)  # a pausa venceu
    stored = {}
    with pytest.MonkeyPatch.context() as volta:  # desfeito antes da queda; depois dela, o cache ficaria trocado
        volta.setattr(cache, "get", stored.get)
        volta.setattr(cache, "set", lambda key, value, timeout: stored.__setitem__(key, value))
        Shop.load()

    assert "shop_singleton" in stored


@pytest.fixture
def publisher(monkeypatch):
    """O cliente com que a biblioteca publica, montado como no arranque do app."""
    from django_eventstream import eventstream as library
    from redis import Redis

    def build(port: int):
        options = {"host": "127.0.0.1", "port": port, "db": 0}
        monkeypatch.setattr("django.conf.settings.EVENTSTREAM_REDIS", options, raising=False)
        monkeypatch.setattr(library, "redis_client", Redis(**options))
        getattr(eventstream, "connect_publisher", lambda: None)()
        return library.redis_client

    return build


def _seconds(operation) -> float:
    started = time.monotonic()
    _ou_erro(operation)
    return time.monotonic() - started


def test_publicar_com_o_redis_recusando_nao_segura_o_gesto(publisher):
    client = publisher(1)  # ninguém escuta na porta 1: o sistema recusa na hora, no Linux e no macOS
    assert _seconds(lambda: client.publish("events_channel", "{}")) < 2


def test_publicar_com_o_redis_pendurado_espera_uma_vez_so(publisher):
    assert hasattr(eventstream, "connect_publisher"), "o cliente da biblioteca espera 58 s por evento"
    with socket.create_server(("127.0.0.1", 0)) as mute:  # aceita a conexão e nunca responde
        client = publisher(mute.getsockname()[1])
        assert _seconds(lambda: client.publish("events_channel", "{}")) < 5
        assert _seconds(lambda: [client.publish("events_channel", "{}") for _ in range(30)]) < 0.5


def test_o_cache_pendurado_espera_pouco(monkeypatch):
    monkeypatch.setattr(shared_cache, "_pools", {})
    with socket.create_server(("127.0.0.1", 0)) as mute:
        backend = shared_cache.SharedPoolRedisCache(f"redis://127.0.0.1:{mute.getsockname()[1]}/0", {})
        assert _seconds(lambda: backend.get("shop_singleton")) < 4.5
