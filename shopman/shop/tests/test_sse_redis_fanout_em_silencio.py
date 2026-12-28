"""Hora calma não derruba o tempo real (DEV-2026-1753).

No ar, em 27/12/2026, a assinatura do Redis caía exatos 300 s depois de abrir, três vezes
seguidas, sem nada publicado no meio: o Redis gerenciado derruba a conexão parada. Cada queda
fechava os streams e tirava KDS, PDV e Gestor do "Ao vivo".

Aqui o cliente é o ``redis-py`` de verdade, por TCP, contra um servidor mínimo do protocolo.
Ele derruba a conexão que ficou parada, emudece sem fechar ou cai, quando o teste manda.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from unittest import mock

import pytest
from django.test import override_settings

from shopman.shop import eventstream
from shopman.shop.tests.test_sse_redis_fanout_volta import _EOF, CHANNEL, _open, _open_when_back, _Reader

IDLE_CUT = 1.0  # os 300 s do ar


class _TinyRedis:
    """SUBSCRIBE, PING e publicação em RESP, com o corte por conexão parada do gerenciado."""

    def __init__(self):
        self.mute = False
        self.subscriptions = 0
        self.subscribers: dict[asyncio.StreamWriter, bool] = {}  # conexão -> fala RESP3?

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        self.drop()

    def drop(self):
        for writer in list(self.subscribers):
            writer.close()

    @staticmethod
    def _push(resp3: bool, *parts) -> bytes:
        body = b"".join(b":%d\r\n" % p if isinstance(p, int) else b"$%d\r\n%s\r\n" % (len(p), p) for p in parts)
        return (b">" if resp3 else b"*") + b"%d\r\n" % len(parts) + body

    def publish(self, event_type: str):
        payload = json.dumps({"channel": CHANNEL, "event_type": event_type, "data": {}, "pub_id": None}).encode()
        for writer, resp3 in self.subscribers.items():
            writer.write(self._push(resp3, b"message", b"events_channel", payload))

    async def _serve(self, reader, writer):
        resp3 = False
        with contextlib.suppress(TimeoutError, ConnectionError, asyncio.IncompleteReadError):
            while True:
                head = await asyncio.wait_for(reader.readline(), None if self.mute else IDLE_CUT)
                if not head:
                    break
                args = []
                for _ in range(int(head[1:])):
                    size = int((await reader.readline())[1:])
                    args.append((await reader.readexactly(size + 2))[:-2])
                command = args[0].upper()
                if self.mute:
                    continue
                if command == b"HELLO":
                    resp3 = args[1:2] == [b"3"]
                    writer.write(b"%1\r\n$5\r\nproto\r\n:3\r\n" if resp3 else b"*2\r\n$5\r\nproto\r\n:2\r\n")
                elif command == b"SUBSCRIBE":
                    self.subscriptions += 1
                    self.subscribers[writer] = resp3
                    writer.write(self._push(resp3, b"subscribe", args[1], 1))
                elif command == b"PING" and writer in self.subscribers and not resp3:
                    writer.write(self._push(False, b"pong", b""))
                else:
                    writer.write(b"+PONG\r\n" if command == b"PING" else b"+OK\r\n")
        self.subscribers.pop(writer, None)
        writer.close()


@contextlib.contextmanager
def _wired_to(server, protocol):
    """O caminho de produção apontado para o servidor do teste, com os prazos encurtados."""
    import django_eventstream.views as es_views

    with (
        override_settings(EVENTSTREAM_REDIS={"host": "127.0.0.1", "port": server.port, "protocol": protocol}),
        mock.patch.object(eventstream, "release_db_connections", lambda: None),
        # ``create``: sem o conserto as constantes não existem, e o teste cai pelo que a tela vive.
        mock.patch.object(eventstream, "_PING_AFTER_SECONDS", IDLE_CUT / 4, create=True),
        mock.patch.object(eventstream, "_PONG_WITHIN_SECONDS", IDLE_CUT / 2, create=True),
        mock.patch.object(eventstream, "_redis_answers", lambda: True),
    ):
        with mock.patch.object(es_views, "listener_manager", es_views.ListenerManager()):
            yield


async def _opened(rf) -> _Reader:
    reader = _Reader(_open(rf))
    assert await reader.until("stream-open", 2)
    return reader


async def _subscribed(server):
    for _ in range(100):
        if server.subscribers:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("o processo não assinou o Redis")


@pytest.mark.parametrize("protocol", [2, 3])
def test_silencio_mais_longo_que_o_corte_nao_derruba_a_tela(rf, protocol):
    async def scenario():
        async with _TinyRedis() as server:
            with _wired_to(server, protocol):
                reader = await _opened(rf)
                await _subscribed(server)
                assert not await reader.until(_EOF, IDLE_CUT * 3), (
                    "ninguém publicou, o Redis derrubou a assinatura parada e a tela saiu do 'Ao vivo'"
                )
                assert server.subscriptions == 1, "a assinatura caiu e voltou no silêncio"
                server.publish("ticket-depois-do-silencio")
                assert await reader.until("event: ticket-depois-do-silencio", 2), "a assinatura ficou surda"

    asyncio.run(scenario())


def test_redis_que_emudece_sem_fechar_a_conexao_e_percebido(rf):
    async def scenario():
        async with _TinyRedis() as server:
            with _wired_to(server, 3):
                reader = await _opened(rf)
                await _subscribed(server)
                server.mute = True
                assert await reader.until(_EOF, IDLE_CUT * 3), (
                    "o Redis parou de responder e a tela seguiu 'Ao vivo' sem receber nada"
                )
                assert _open(rf).status_code == 503

    asyncio.run(scenario())


def test_queda_de_verdade_fecha_a_tela_e_a_volta_entrega(rf):
    async def scenario():
        async with _TinyRedis() as server:
            with _wired_to(server, 3):
                reader = await _opened(rf)
                await _subscribed(server)
                server.drop()
                assert await reader.until(_EOF, 2), "o Redis caiu e a tela seguiu 'Ao vivo'"
                back = _Reader(await _open_when_back(rf, timeout=5))
                assert await back.until("stream-open", 2)
                server.publish("ticket-depois-da-volta")
                assert await back.until("event: ticket-depois-da-volta", 2)

    asyncio.run(scenario())
