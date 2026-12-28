"""django-eventstream para o Shopman: a view de stream e as permissões de canal.

Toda rota SSE passa por :func:`events`, nunca pela view crua do
``django_eventstream``. A diferença é a conexão de banco: a view crua lê o banco
(permissão do canal, histórico do ``DjangoModelStorage``) e deixa a conexão aberta
pela vida inteira do stream, porque o Django só a devolve no fim do request. Com
um ``EventSource`` de KDS ou PDV aberto o dia todo, cada tela prendia uma conexão
que não fazia nada. :func:`events` devolve a conexão depois de cada leitura.

Duas higienes de processo moram aqui também (incidente de 14/10/2026):

- **vida máxima** (``SHOPMAN_SSE_MAX_LIFETIME_SECONDS``): o stream termina sozinho e
  o ``EventSource`` reconecta. Stream de cliente que sumiu sem fechar o TCP (aba de
  dispositivo que dormiu, rede que caiu) deixa de durar até o TCP desistir;
- **teto por sessão** (``SHOPMAN_SSE_MAX_STREAMS_PER_SESSION``): o mesmo navegador
  não abre streams sem fim; o excedente recebe 429 e a tela segue no poll de
  fallback. Recusar o novo, e não derrubar o mais velho, é de propósito: derrubar
  faria o velho reconectar e derrubar outro, em roda.

E o ouvinte do Redis do processo (#5516) é daqui, não da biblioteca: ver
:class:`_RedisFanout`.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import threading
import time
from collections import Counter

from asgiref.sync import sync_to_async
from django.conf import settings
from django.db import connections
from django.http import JsonResponse
from django_eventstream.channelmanager import DefaultChannelManager
from django_eventstream.event import Event
from django_eventstream.views import events as _eventstream_events
from django_eventstream.views import get_listener_manager

logger = logging.getLogger(__name__)


def release_db_connections() -> None:
    """Devolve as conexões de banco abertas neste contexto (ao pool, ou fecha).

    Conexão dentro de ``atomic`` fica onde está: fechar ali marcaria a transação
    para rollback. Nenhum caminho de SSE abre transação, então na prática isso só
    protege o ``TestCase``, que embrulha tudo num ``atomic``.
    """
    for conn in connections.all(initialized_only=True):
        if conn.connection is not None and not conn.in_atomic_block:
            conn.close()


#: Streams abertos agora, por chave de sessão. Escrito pelo loop (início e fim de
#: cada stream) e lido pela view (thread do request), daí o lock.
_open_streams: Counter[str] = Counter()
_open_lock = threading.Lock()


def open_streams(key: str) -> int:
    with _open_lock:
        return _open_streams[key]


def _stream_opened(key: str | None) -> None:
    if key:
        with _open_lock:
            _open_streams[key] += 1


def _stream_closed(key: str | None) -> None:
    if key:
        with _open_lock:
            _open_streams[key] -= 1
            if _open_streams[key] <= 0:
                del _open_streams[key]


async def _release_between_reads(content, *, max_lifetime: float = 0, session_key: str | None = None):
    """Repassa o stream devolvendo a conexão antes de cada espera.

    A primeira devolução cobre o que a view e os middlewares abriram (sessão,
    permissão do canal). As seguintes vêm depois de cada pedaço, e todo pedaço
    sai logo depois de uma leitura do histórico ou de um keep-alive, ou seja,
    imediatamente antes de o stream voltar a esperar evento.

    Com ``max_lifetime`` o stream termina quando o prazo vence, mesmo esperando
    evento: o ``EventSource`` reconecta e a contagem da sessão cai na hora.
    """
    release = sync_to_async(release_db_connections)
    _stream_opened(session_key)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max_lifetime if max_lifetime > 0 else None
    # Antes da primeira leitura: é ela que registraria o ouvinte da biblioteca.
    outage = _fanout.watch()
    source = aiter(content)
    pending: asyncio.Future | None = None
    try:
        await release()
        while True:
            pending = asyncio.ensure_future(anext(source))
            timeout = None if deadline is None else max(0.0, deadline - loop.time())
            waiting = {pending} if outage is None else {pending, outage}
            done, _ = await asyncio.wait(waiting, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if pending not in done and outage is not None and outage in done:
                logger.info("sse_stream_closed reason=redis_fanout_down")
                return
            if pending not in done:
                logger.info("sse_stream_closed reason=max_lifetime seconds=%d", int(max_lifetime))
                return
            try:
                chunk = pending.result()
            except StopAsyncIteration:  # silêncio-deliberado: o fluxo acabou
                return
            finally:
                if pending.done():
                    pending = None
            await release()
            yield chunk
    finally:
        # O cliente saiu (o Django cancela o envio) ou o prazo venceu: a leitura em
        # curso é cancelada DENTRO do stream do django_eventstream, para o ``finally``
        # dele rodar e tirar o listener. Sem isso, o listener ficava para trás.
        if pending is not None and not pending.done():
            pending.cancel()
            with contextlib.suppress(BaseException):
                await asyncio.shield(_settle(pending))
        with contextlib.suppress(Exception):
            await source.aclose()
        _stream_closed(session_key)


async def _settle(future) -> None:
    with contextlib.suppress(BaseException):
        await future


#: O canal do Redis por onde o ``send_event`` da biblioteca publica (``eventstream.py:72``).
_REDIS_CHANNEL = "events_channel"
#: Esperas entre tentativas de voltar a assinar o Redis: 0,5 s, 1 s, 2 s... até 5 s.
_RETRY_BASE_SECONDS = 0.5
_RETRY_CAP_SECONDS = 5.0
#: Assinatura muda por este tempo: vai uma PING. O Redis gerenciado derruba a conexão parada
#: aos 300 s, e em hora calma ninguém publica: o tempo real caía a cada 5 minutos.
_PING_AFTER_SECONDS = 60.0
#: PING sem resposta neste prazo é queda: a conexão morreu sem avisar.
_PONG_WITHIN_SECONDS = 10.0
#: Redis fora por este tempo: a queda vira aviso de sistema. Antes disso a tela já está no
#: poll, e uma queda curta (failover) volta sozinha sem acordar ninguém.
_ALERT_AFTER_SECONDS = 30.0
_ALERT_PROVIDER = "redis"
_ALERT_OPERATION = "avisos ao vivo das telas"
_ALERT_DETAIL = (
    "o Redis não responde. PDV, Gestor, KDS e loja seguem vendendo, mais devagar, e as telas se atualizam a "
    "cada poucos segundos em vez de na hora. Mensagens e tarefas com hora marcada (encomenda para a Cozinha, "
    "prazo de aceite) esperam ele voltar: confira as encomendas de agora no Gestor. "
    "Confira o Redis (Valkey) da nuvem."
)

#: Espera por resposta ao publicar um evento. O padrão do redis-py (5 s, dez repetições) segurava o
#: request que publica: medido em 28/12/2026, 3,8 s por evento com o Redis recusando e 58 s com ele
#: pendurado, e uma venda publica vários.
_PUBLISH_TIMEOUT_SECONDS = 1.0
#: Pendurado uma vez, os eventos seguintes nem tentam por este tempo. O evento perdido não deixa a
#: tela velha para sempre: sem Redis os streams fecham, e a reabertura refaz o fetch canônico.
_PUBLISH_PAUSE_SECONDS = 3.0


class _RedisFanout:
    """O ouvinte do Redis deste processo, que volta sozinho depois de uma queda (#5516).

    Com ``EVENTSTREAM_REDIS``, o ``send_event`` só publica no Redis, e cada processo entrega
    aos seus streams o que lê de volta do canal. O ouvinte do ``django_eventstream`` 5.3.4
    (``views.py:48-88``) é uma task criada uma vez por processo, sem retomada: o Redis fora
    por uns 3 s e ela morre, e ``redis_listener_started`` nunca volta a ``False``. Os streams
    seguiam abertos só com keep-alive, a tela dizia "ao vivo" e o poll de queda não ligava
    (medido em 18/12/2026 com um Redis local derrubado e religado).

    Aqui o processo assume esse ouvinte (marca ``redis_listener_started`` antes de a
    biblioteca criar o dela) e o mantém de pé num laço com espera crescente. Sem Redis,
    nada muda: a entrega é local. Enquanto o Redis está fora:

    - os streams abertos fecham (``outage``): o ``EventSource`` reconecta, e a tela sai do
      "ao vivo" e cai no poll;
    - stream novo recebe 503 (``is_down``): a tela segue no poll, com backoff, até voltar;
    - fora por ``_ALERT_AFTER_SECONDS``, vira aviso de sistema, que se fecha sozinho quando
      o Redis responde de novo.

    O cliente desta assinatura não tenta de novo por dentro (``retries=0``): uma queda curta
    curada em silêncio pelo ``redis-py`` perderia os eventos do meio sem ninguém saber. Aqui
    toda queda fecha os streams, e cada tela refaz o fetch canônico ao reabrir (ADR-016).

    Em silêncio, a assinatura manda uma PING (:meth:`_read`): não é derrubada por estar
    parada, e a conexão que morre calada também é percebida.
    """

    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        self.task: asyncio.Task | None = None
        #: Resolvida quando o ouvinte cai; trocada por uma nova quando ele volta.
        self.outage: asyncio.Future | None = None
        #: ``loop.time()`` da queda em curso; ``None`` com o ouvinte de pé ou subindo.
        self.down_since: float | None = None
        self.alerted = False
        self.attempt = 0

    def is_down(self) -> bool:
        """O Redis está fora para este processo? Lido pela view, antes de aceitar o stream."""
        if self.loop is not None and not self.loop.is_closed():
            return self.down_since is not None
        # Ninguém assina ainda (processo recém-subido; loop fechado no fim de um teste): o
        # primeiro stream não pode ser aceito e fechado em seguida, então se pergunta ao Redis.
        return get_listener_manager().redis_listener is not None and not _redis_answers()

    def watch(self) -> asyncio.Future | None:
        """Garante o ouvinte neste loop e devolve o aviso de queda (``None`` sem Redis)."""
        manager = get_listener_manager()
        if manager.redis_listener is None:
            return None
        loop = asyncio.get_running_loop()
        with manager.lock:
            manager.redis_listener_started = True  # o ouvinte sem retomada da biblioteca não nasce
            if self.loop is not loop or self.task is None or self.task.done():
                self.loop, self.outage = loop, loop.create_future()
                self.down_since, self.alerted, self.attempt = None, False, 0
                self.task = loop.create_task(self._run(manager))
            return self.outage

    async def _run(self, manager) -> None:
        while True:
            try:
                await self._listen(manager)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("sse_fanout_attempt_failed error=%s", type(exc).__name__)
                self._went_down(exc)
            await asyncio.sleep(min(_RETRY_CAP_SECONDS, _RETRY_BASE_SECONDS * 2**self.attempt))
            self.attempt += 1
            await self._alert_if_long()

    async def _listen(self, manager) -> None:
        from redis.asyncio import Redis
        from redis.asyncio.retry import Retry
        from redis.backoff import NoBackoff

        client = Redis(**settings.EVENTSTREAM_REDIS, retry=Retry(NoBackoff(), 0))
        pubsub = client.pubsub()
        try:
            await pubsub.subscribe(_REDIS_CHANNEL)
            await self._came_up()
            await self._read(manager, pubsub)
        finally:
            with contextlib.suppress(Exception):
                await pubsub.aclose()
            with contextlib.suppress(Exception):
                await client.aclose()

    async def _read(self, manager, pubsub) -> None:
        """Entrega o que chega, até a conexão cair ou uma PING ficar sem resposta.

        O ``health_check_interval`` do ``redis-py`` não serve aqui: na assinatura assíncrona
        ele só age antes de uma leitura e não acusa a PING que ninguém respondeu.
        """
        from redis.exceptions import ConnectionError as RedisConnectionError

        waiting_pong = False
        while True:
            message = await pubsub.get_message(timeout=_PONG_WITHIN_SECONDS if waiting_pong else _PING_AFTER_SECONDS)
            if message is not None:  # evento, PONG ou confirmação: a conexão está viva
                waiting_pong = False
                if message.get("type") == "message":
                    self._deliver(manager, message["data"])
            elif waiting_pong:
                raise RedisConnectionError("o Redis não respondeu à PING da assinatura")
            else:
                await pubsub.ping()
                waiting_pong = True

    @staticmethod
    def _deliver(manager, raw) -> None:
        """O mesmo que o ouvinte da biblioteca faz com cada mensagem (``views.py:51-63``)."""
        try:
            data = json.loads(raw)
            event = Event(data["channel"], data["event_type"], data["data"], id=data["pub_id"])
        except (ValueError, KeyError, TypeError):
            logger.exception("sse_fanout_bad_message")
            return
        manager.add_to_queues(event.channel, event)

    def _went_down(self, exc: BaseException) -> None:
        if self.down_since is None:
            self.down_since = self.loop.time()
            logger.error("sse_fanout_down error=%s: streams fechados, telas no poll", type(exc).__name__)
            if self.outage is not None and not self.outage.done():
                self.outage.set_result(None)

    async def _came_up(self) -> None:
        down_since, alerted = self.down_since, self.alerted
        self.down_since, self.alerted, self.attempt = None, False, 0
        if self.outage is None or self.outage.done():
            self.outage = self.loop.create_future()
        if down_since is None:
            logger.info("sse_fanout_up")
            return
        logger.warning("sse_fanout_back down_seconds=%d", int(self.loop.time() - down_since))
        if alerted:
            await sync_to_async(_resolve_fanout_alert, thread_sensitive=False)()

    async def _alert_if_long(self) -> None:
        if self.down_since is None or self.alerted:
            return
        if self.loop.time() - self.down_since >= _ALERT_AFTER_SECONDS:
            self.alerted = True
            await sync_to_async(_open_fanout_alert, thread_sensitive=False)()


def _open_fanout_alert() -> None:
    from shopman.shop.services.observability import record_integration_failure

    try:
        record_integration_failure(provider=_ALERT_PROVIDER, operation=_ALERT_OPERATION, detail=_ALERT_DETAIL)
    finally:
        release_db_connections()


def _resolve_fanout_alert() -> None:
    from shopman.shop.services.observability import record_integration_success

    try:
        record_integration_success(_ALERT_PROVIDER)
    finally:
        release_db_connections()


def _redis_answers() -> bool:
    """Um PING curto, sem tentar de novo. Só roda antes de o ouvinte do processo existir."""
    from redis import Redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry

    client = Redis(
        **settings.EVENTSTREAM_REDIS, socket_connect_timeout=1, socket_timeout=1, retry=Retry(NoBackoff(), 0)
    )
    try:
        return bool(client.ping())
    except Exception:
        logger.warning("sse_fanout_probe_failed: Redis fora antes do primeiro stream", exc_info=True)
        return False
    finally:
        with contextlib.suppress(Exception):
            client.close()


_fanout = _RedisFanout()


class _Publisher:
    """O lado de publicar do ``send_event``: espera pouco, para o gesto de quem vende não esperar.

    Repete uma vez, porque o Redis gerenciado fecha a conexão parada e a primeira publicação depois
    disso cairia. A falha sobe como sempre: quem emite já a trata e segue.
    """

    def __init__(self, options: dict) -> None:
        from redis import Redis
        from redis.backoff import NoBackoff
        from redis.retry import Retry

        self._client = Redis(
            **options, retry=Retry(NoBackoff(), 1),
            socket_connect_timeout=_PUBLISH_TIMEOUT_SECONDS, socket_timeout=_PUBLISH_TIMEOUT_SECONDS,
        )
        self._paused_until = 0.0

    def publish(self, channel: str, message: str) -> int:
        from redis.exceptions import TimeoutError as RedisTimeoutError

        if time.monotonic() < self._paused_until:
            return 0
        try:
            return self._client.publish(channel, message)
        except RedisTimeoutError:
            self._paused_until = time.monotonic() + _PUBLISH_PAUSE_SECONDS
            logger.warning("sse_publish_paused seconds=%d: o Redis não respondeu a tempo", _PUBLISH_PAUSE_SECONDS)
            raise


def connect_publisher() -> None:
    """Troca o cliente com que a biblioteca publica (``eventstream.py:26-35``) pelo :class:`_Publisher`."""
    from django_eventstream import eventstream as library

    if library.redis_client is not None:
        library.redis_client = _Publisher(settings.EVENTSTREAM_REDIS)


def _fanout_down_response() -> JsonResponse:
    response = JsonResponse({"detail": "O tempo real está fora agora. A tela segue se atualizando sozinha."}, status=503)
    response["Retry-After"] = "5"
    response["Cache-Control"] = "no-store"
    return response


def _session_bucket(request) -> str | None:
    """A chave da contagem: o cookie de sessão resumido (o valor cru não fica em memória)."""
    raw = request.COOKIES.get(settings.SESSION_COOKIE_NAME)
    return hashlib.sha256(raw.encode()).hexdigest()[:16] if raw else None


def _too_many_streams_response(key: str) -> JsonResponse:
    logger.warning("sse_stream_refused reason=per_session_cap open=%d", open_streams(key))
    response = JsonResponse({"detail": "Muitas atualizações abertas neste navegador."}, status=429)
    response["Retry-After"] = "60"
    response["Cache-Control"] = "no-store"
    return response


def events(request, **kwargs):
    """A view de stream do ``django_eventstream``, sem prender conexão de banco."""
    session_key = _session_bucket(request)
    cap = int(getattr(settings, "SHOPMAN_SSE_MAX_STREAMS_PER_SESSION", 0) or 0)
    if session_key and cap > 0 and open_streams(session_key) >= cap:
        return _too_many_streams_response(session_key)
    if _fanout.is_down():
        # Stream aceito agora não receberia nada: a tela fica no poll até o Redis voltar.
        return _fanout_down_response()
    response = _eventstream_events(request, **kwargs)
    if getattr(response, "streaming", False) and getattr(response, "is_async", False):
        response.streaming_content = _release_between_reads(
            response.streaming_content,
            max_lifetime=float(getattr(settings, "SHOPMAN_SSE_MAX_LIFETIME_SECONDS", 0) or 0),
            session_key=session_key,
        )
    return response


class ShopmanChannelManager(DefaultChannelManager):
    """Restrict sensitive SSE channels while keeping public stock updates."""

    def is_channel_reliable(self, channel):
        channel = str(channel or "")
        if (
            channel.startswith("stock-")
            or channel.startswith("shelf-")
            or channel.startswith("fomo-")
            or channel.startswith("login-")
            or channel == "pickup-board"
        ):
            # Efêmeros: sem histórico/resume — a verdade é refeita no fetch canônico.
            return False
        return super().is_channel_reliable(channel)

    def can_read_channel(self, user, channel):
        channel = str(channel or "")
        if channel.startswith("order-"):
            return self._can_read_order_channel(user, channel.removeprefix("order-"))
        if channel.startswith("user-"):
            return self._can_read_user_channel(user, channel.removeprefix("user-"))
        if channel.startswith("backstage-"):
            return self._can_read_backstage_channel(user, channel.removeprefix("backstage-"))
        if channel.startswith("login-"):
            # A espera da entrada pelo WhatsApp (#3810) é anônima: o django_eventstream
            # entrega ``user=None`` aqui, então a régua não pode ser o usuário. Ela é o
            # nome: o canal ``login-<impressão digital da sessão>`` só nasce da view da
            # espera, que o calcula da sessão DESTE request (``get_channels_for_request``
            # tira o de entrada do que o cliente pede pela query).
            return len(channel) > len("login-")
        return super().can_read_channel(user, channel)

    def get_channels_for_request(self, request, view_kwargs):
        channels = super().get_channels_for_request(request, view_kwargs)
        if not any(key in view_kwargs for key in ("format-channels", "channels", "channel")):
            # Canal pedido pelo cliente (``?channel=``): o de entrada nunca vem daqui.
            channels = {channel for channel in channels if not str(channel).startswith("login-")}
        return channels

    @staticmethod
    def _can_read_backstage_channel(user, suffix: str) -> bool:
        """Canal de operador: exige a MESMA permissão da tela que ele alimenta.

        Antes bastava ``is_staff``. Isso fazia do SSE a porta larga ao lado da
        porta estreita: o cozinheiro (só ``backstage.operate_kds``) assinava
        ``/events/alerts/`` e recebia todo pedido de troco do balcão com valor,
        cédulas, terminal e quem pediu — dado que o endpoint equivalente nunca
        lhe entregaria. E o cookie do operador é cross-subdomínio, então a
        sessão da cozinha já alcança o host do gestor.

        Pior que o vazamento era a forma: como o teste era só prefixo + staff,
        TODO canal ``backstage-*`` novo nascia legível para todo staff, em
        silêncio, sem ninguém decidir nada. Por isso ``kind`` desconhecido é
        NEGADO: um canal novo não estreia aberto, estreia inacessível até
        alguém escrever aqui de quem ele é.

        O ``kind`` é o primeiro segmento (``backstage-<kind>-<scope>``); o
        escopo pode ter hífen (``backstage-kds-bancada-2``), o kind não.
        """
        if not (user and getattr(user, "is_authenticated", False)):
            return False
        if not (getattr(user, "is_staff", False) or getattr(user, "is_superuser", False)):
            return False

        kind = suffix.split("-", 1)[0]
        codes = _BACKSTAGE_CHANNEL_RULES.get(kind)
        if codes is None:
            logger.warning("eventstream_backstage_channel_unmapped kind=%s", kind)
            return False
        try:
            # ``has_perm`` já devolve True para superusuário — mesma avaliação do
            # ``HasBackstagePermission`` da API, para o canal e o endpoint não
            # divergirem no caso do dono.
            return any(user.has_perm(code) for code in codes)
        except Exception:
            logger.warning("eventstream_backstage_permission_failed kind=%s", kind, exc_info=True)
            return False

    @staticmethod
    def _can_read_user_channel(user, user_id: str) -> bool:
        """Canal pessoal: só o próprio dono. Nem staff lê a caixa alheia."""
        if not user_id.isdigit() or not getattr(user, "is_authenticated", False):
            return False
        return str(getattr(user, "pk", "")) == user_id

    @staticmethod
    def _can_read_order_channel(user, order_ref: str) -> bool:
        if not order_ref:
            return False
        try:
            from shopman.orderman.models import Order

            from shopman.shop.services import customer_orders

            order = Order.objects.filter(ref=order_ref).first()
            if order is None:
                return False
            if order_ref in set(getattr(user, "_shopman_order_sse_refs", ()) or ()):
                return True
            return customer_orders.user_can_access_order(user, order)
        except Exception:
            logger.warning("eventstream_order_permission_failed order=%s", order_ref, exc_info=True)
            return False


#: ``backstage-<kind>`` → quem pode ler. Cada entrada é a permissão da TELA que
#: mostra aquele mesmo conteúdo; quando mais de uma tela legítima o mostra, vale
#: qualquer uma delas (o canal é o push de um fetch canônico, e quem já pode
#: fazer o fetch não descobre nada de novo pelo push).
#:
#:   orders     → fila do Gestor (``shop.manage_orders``) **e** a cozinha
#:                (``backstage.operate_kds``), as duas réguas de
#:                ``ORDER_BOARD_PERMISSIONS``. O painel de retirada NÃO usa este
#:                canal: tem o seu, público e de corpo vazio (``pickup-board``).
#:   kds        → views de KDS (``backstage.operate_kds``).
#:   production → qualquer grant nominal que torne ``can_access_board``
#:                verdadeiro no resolvedor da superfície de produção.
#:   cash       → o PDV (``cashman.operate_pos``, a mesma régua do ``POSView``).
#:                Pedido de troco, devolução pendente e turno aberto/fechado —
#:                o push que faz outra estação refazer o fetch da Projection sem
#:                F5. O corpo é ``kind``+``ref`` (sinal mínimo, ADR-016): valor e
#:                cédulas ficam onde sempre estiveram, no fetch canônico gateado.
#:   alerts     → ``can_view_operator_alerts`` na sua metade estática: o canal
#:                voltou a carregar SÓ o ``OperatorAlert`` (id/tipo/severidade)
#:                depois que o pedido de troco ganhou o canal ``cash``, então o
#:                gate volta a ser o da lista de alertas. A metade dinâmica do
#:                predicado (``resolve_production_access``, acesso por coluna)
#:                não cabe num mapa de códigos — quem só entra por ela segue no
#:                poll do endpoint, que já a avalia.
#:
#: São os MESMOS códigos que os gates das views resolvem — não uma segunda
#: régua. Ficam aqui como código, e não como import de
#: ``shopman.backstage.permissions``, porque ``shop`` não importa superfície fora
#: de ``adapters/`` (test_architecture / test_import_boundaries), e um seam de
#: adapter para ler cinco strings seria cerimônia sem consumidor.
_BACKSTAGE_CHANNEL_RULES = {
    "catalog": ("shop.manage_catalog",),
    "orders": ("shop.manage_orders", "backstage.operate_kds"),
    "kds": ("backstage.operate_kds",),
    "production": (
        "shop.manage_production",
        "backstage.operate_production",
        "shop.view_production_suggested",
        "shop.edit_production_suggested",
        "shop.view_production_planned",
        "shop.edit_production_planned",
        "shop.view_production_started",
        "shop.edit_production_started",
        "shop.view_production_finished",
        "shop.edit_production_finished",
        "shop.view_production_unsold",
        "shop.edit_production_unsold",
    ),
    "cash": ("cashman.operate_pos",),
    # O balcão precisa saber que a COZINHA mexeu numa comanda dele (o badge "Na
    # cozinha" vira "Pronto", "Cancelado"). Assinar o canal `kds` resolveria o
    # push e abriria demais: ali trafega o board inteiro da cozinha, e quem opera
    # o caixa não tem `operate_kds`. Então existe um canal próprio, com a
    # permissão do PDV, carregando SINAL MÍNIMO — a chave da comanda e mais nada.
    # Quem recebe refaz o fetch canônico da Projection do terminal, que já é
    # filtrada pelo gate do balcão (ADR-016).
    "tabs": ("cashman.operate_pos",),
    "alerts": (
        "shop.manage_orders",
        "shop.manage_production",
        "cashman.operate_pos",
        "backstage.operate_kds",
        "backstage.operate_production",
    ),
}
