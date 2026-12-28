"""O tempo real sobrevive a uma queda do Redis (#5516).

Com ``EVENTSTREAM_REDIS``, o ``send_event`` só publica no Redis e cada processo entrega aos
seus streams o que lê de volta. O ouvinte do ``django_eventstream`` 5.3.4 morria na primeira
queda e não voltava: o stream seguia aberto só com keep-alive, a tela dizia "ao vivo", o poll
de queda não ligava e o KDS não via o ticket novo do PDV até reiniciar o processo.

Aqui o caminho é o de produção (a view ``shopman.shop.eventstream.events``, o ``stream`` da
biblioteca, o ``send_event`` dela), com um Redis de mentira que cai e volta quando o teste
manda. O que se prova é o que a tela vive:

- a queda fecha o stream aberto (o ``EventSource`` reconecta e a tela cai no poll);
- com o Redis fora, stream novo é recusado (503) e a tela segue no poll;
- o Redis de volta, o processo volta a entregar sozinho, sem reiniciar;
- a queda longa vira aviso de sistema, e a volta o fecha.
"""

from __future__ import annotations

import asyncio
from unittest import mock

import pytest
from asgiref.sync import sync_to_async
from django.test import override_settings
from django_eventstream import send_event
from redis.exceptions import ConnectionError as RedisConnectionError

from shopman.shop import eventstream

CHANNEL = "pickup-board"  # público e efêmero: o stream não toca no banco
_EOF = object()


class _FakeRedisServer:
    """Um Redis com um canal de pub/sub, que o teste derruba e religa."""

    def __init__(self):
        self.up = True
        self.queues: list[asyncio.Queue] = []

    def publish(self, channel, payload):  # o cliente síncrono do ``send_event``
        if not self.up:
            raise RedisConnectionError("Connection refused")
        for queue in self.queues:
            queue.put_nowait(payload)
        return len(self.queues)

    def ping(self):  # o PING curto da view antes de existir o ouvinte
        if not self.up:
            raise RedisConnectionError("Connection refused")
        return True

    def close(self):
        pass

    def crash(self):
        self.up = False
        for queue in self.queues:
            queue.put_nowait(RedisConnectionError)
        self.queues = []


class _FakePubSub:
    def __init__(self, server):
        self.server = server
        self.queue: asyncio.Queue | None = None

    async def subscribe(self, *channels):
        if not self.server.up:
            raise RedisConnectionError("Connection refused")
        self.queue = asyncio.Queue()
        self.server.queues.append(self.queue)

    async def get_message(self, timeout=None):
        try:
            item = await asyncio.wait_for(self.queue.get(), timeout)
        except TimeoutError:
            return None
        if item is RedisConnectionError:
            raise RedisConnectionError("Connection closed by server.")
        return {"type": "message", "channel": b"events_channel", "data": item}

    async def aclose(self):
        pass


def _fake_redis_class(server):
    class FakeRedis:
        def __init__(self, **kwargs):
            pass

        def pubsub(self):
            return _FakePubSub(server)

        async def aclose(self):
            pass

    return FakeRedis


@pytest.fixture
def redis_world():
    """Liga o caminho do Redis da biblioteca num servidor de mentira, só neste teste."""
    import django_eventstream.eventstream as es_module
    import django_eventstream.views as es_views

    server = _FakeRedisServer()
    with (
        override_settings(EVENTSTREAM_REDIS={"host": "redis.invalid", "port": 6379}),
        mock.patch("redis.asyncio.Redis", _fake_redis_class(server)),
        mock.patch("redis.Redis", lambda **kwargs: server),
        mock.patch.object(eventstream, "release_db_connections", lambda: None),
    ):
        manager = es_views.ListenerManager()  # nasce com o ouvinte do Redis, como em produção
        with (
            mock.patch.object(es_views, "listener_manager", manager),
            mock.patch.object(es_module, "redis_client", server),
        ):
            yield server


def _open(rf):
    request = rf.get("/api/v1/backstage/kds/pickup/events/")
    return eventstream.events(request, channels=[CHANNEL])


class _Reader:
    """Lê o stream numa task própria, para o teste esperar com prazo sem cancelar a leitura."""

    def __init__(self, response):
        self.chunks: asyncio.Queue = asyncio.Queue()
        self.task = asyncio.ensure_future(self._pump(response.streaming_content))

    async def _pump(self, content):
        try:
            async for chunk in content:
                await self.chunks.put(chunk.decode() if isinstance(chunk, bytes) else chunk)
        finally:
            await self.chunks.put(_EOF)

    async def until(self, needle: str, timeout: float) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while (left := deadline - loop.time()) > 0:
            try:
                chunk = await asyncio.wait_for(self.chunks.get(), left)
            except TimeoutError:
                return False
            if chunk is _EOF:
                return needle is _EOF
            if needle is not _EOF and needle in chunk:
                return True
        return False


async def _open_when_back(rf, timeout: float):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        response = _open(rf)
        if response.status_code == 200:
            return response
        await asyncio.sleep(0.1)
    return None


def test_redis_que_cai_e_volta_nao_deixa_a_tela_surda(redis_world, rf):
    server = redis_world

    async def scenario():
        before = _Reader(_open(rf))
        assert await before.until("stream-open", 2)
        send_event(CHANNEL, "antes-da-queda", {})
        assert await before.until("event: antes-da-queda", 2), "com o Redis de pé, o evento chega"

        server.crash()
        assert await before.until(_EOF, 3), (
            "o Redis caiu e o stream seguiu aberto só com keep-alive: a tela diz 'ao vivo' sem receber nada"
        )
        down = _open(rf)
        assert down.status_code == 503, (
            "com o Redis fora, um stream novo é aceito e fica surdo: a tela não cai no poll"
        )

        server.up = True
        after = await _open_when_back(rf, timeout=8)
        assert after is not None, "o Redis voltou e o processo não voltou a aceitar o tempo real sozinho"
        reader = _Reader(after)
        assert await reader.until("stream-open", 2)
        send_event(CHANNEL, "ticket-novo-do-pdv", {})
        assert await reader.until("event: ticket-novo-do-pdv", 3), (
            "o Redis voltou e o evento novo não chegou: o KDS segue sem ver o ticket até reiniciar o processo"
        )

    asyncio.run(scenario())


def test_processo_que_sobe_com_o_redis_fora_recusa_o_primeiro_stream(redis_world, rf):
    server = redis_world
    server.up = False
    assert _open(rf).status_code == 503, "o primeiro stream com o Redis fora é aceito como ao vivo e fica surdo"
    server.up = True

    async def scenario():
        reader = _Reader(_open(rf))
        assert await reader.until("stream-open", 2)
        send_event(CHANNEL, "primeiro-ticket", {})
        assert await reader.until("event: primeiro-ticket", 3), "o Redis respondeu e o stream não recebeu"

    asyncio.run(scenario())


def _fanout_alerts() -> list[tuple[str, bool]]:
    """(mensagem, resolvido?) de cada ``integration_failed`` do Redis, lidos do banco."""
    from django.db import connection

    from shopman.backstage.models import OperatorAlert

    try:
        if connection.vendor == "sqlite":
            # Cache compartilhado: sem isto, ler enquanto a outra thread grava dá "table is
            # locked" na hora, e a leitura também podia derrubar a gravação do aviso.
            with connection.cursor() as cursor:
                cursor.execute("PRAGMA read_uncommitted = true")
        return [
            (message, resolved_at is not None)
            for message, resolved_at in OperatorAlert.objects.filter(
                type="integration_failed", message__contains="Dedupe: redis:"
            ).values_list("message", "resolved_at")
        ]
    finally:
        connection.close()  # a thread do executor não leva conexão aberta para o fim do teste


async def _until_alerts(predicate, timeout: float) -> list[tuple[str, bool]]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    read = sync_to_async(_fanout_alerts, thread_sensitive=False)
    while not predicate(alerts := await read()) and loop.time() < deadline:
        await asyncio.sleep(0.05)
    return alerts


@pytest.mark.django_db(transaction=True)
def test_ler_os_avisos_enquanto_outra_thread_grava_nao_trava():
    """A leitura em laço cruza com a gravação do aviso: no SQLite em memória, "table is locked"."""
    import threading

    from django.db import connection, transaction

    from shopman.backstage.models import OperatorAlert

    outcome: list = []

    def read():
        try:
            outcome.append(_fanout_alerts())
        except Exception as error:  # noqa: BLE001 (a thread devolve o erro ao teste)
            outcome.append(error)

    if connection.vendor != "sqlite":
        pytest.skip("a trava de tabela é do SQLite em memória; no Postgres o leitor não espera")
    with transaction.atomic():
        OperatorAlert.objects.create(type="integration_failed", message="Dedupe: redis: prova")
        reader = threading.Thread(target=read)
        reader.start()
        reader.join(10)
    assert isinstance(outcome[0], list), outcome[0]


# O aviso nasce numa thread do executor (``sync_to_async``), fora da transação do teste: só um
# banco com commit de verdade deixa o teste ler o que ela gravou.
@pytest.mark.django_db(transaction=True)
def test_queda_do_redis_vira_aviso_de_sistema_e_a_volta_o_fecha(redis_world, rf):
    server = redis_world

    # A espera de 30 s até o aviso, encurtada.
    with mock.patch.object(eventstream, "_ALERT_AFTER_SECONDS", 0):

        async def scenario():
            reader = _Reader(_open(rf))
            assert await reader.until("stream-open", 2)
            server.crash()
            await reader.until(_EOF, 3)
            opened = await _until_alerts(lambda alerts: bool(alerts), timeout=5)
            assert opened and not any(resolved for _, resolved in opened), (
                "o tempo real caiu e ninguém que cuida do sistema ficou sabendo"
            )
            server.up = True
            assert await _open_when_back(rf, timeout=8) is not None
            closed = await _until_alerts(lambda alerts: alerts and all(r for _, r in alerts), timeout=3)
            assert closed and all(resolved for _, resolved in closed), (
                "o Redis voltou e o aviso de sistema ficou aberto"
            )
            return opened

        opened = asyncio.run(scenario())

    assert len(opened) == 1, "uma queda abre um aviso só"
