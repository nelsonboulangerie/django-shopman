"""A sonda do fantasma no alpha (DEV-2026-280, passo I8 fase 2 do esquema).

Uma vez por dia, dentro do alpha, a sonda faz o gesto do operador e provoca duas
paradas de mentira para ver se o Watchman percebe:

- ``operador_venda_balcao``: abre o caixa, vende no PDV com dinheiro e retirada,
  confirma e leva o pedido até pronto pelo Gestor;
- ``watchman_webhook_calado``: um webhook de mentira (``fantasma-alpha``) calado há 30
  dias abre o ``webhook_failed``, e o 2xx o fecha;
- ``watchman_worker_parado``: com o relógio adiantado, o vigia do
  ``maintenance_worker`` abre o ``directive_worker_stale``.

Tudo numa transação que termina desfeita: nada fica, e nada sai. O tempo real só
publica no commit (que não há), e as portas que saem do processo (o e-mail crítico
síncrono, HTTP e o e-mail do Django) são trocadas por gravadores durante a volta.

Portões, nesta ordem: só com ``SHOPMAN_ENVIRONMENT=staging``; nunca com o go-live
armado; sem ``force``, uma vez por dia, de segunda a sábado, a partir das 10h30.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import ExitStack
from datetime import date, datetime, time, timedelta
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from shopman.shop.environment import environment_name

logger = logging.getLogger("shopman.fantasma_alpha")

ENVIRONMENT = "staging"
CHANNEL = "pdv"
USERNAME = "fantasma-alpha"
PROVIDER = "fantasma-alpha"
ACTOR = "system:fantasma-alpha"
WINDOW_FROM = time(10, 30)
WINDOW_WEEKDAYS = frozenset(range(6))  # segunda (0) a sábado (5)
#: A reserva da volta em andamento (impede duas voltas juntas). Curta de propósito: a volta de um
#: dia que morreu sem gravar (deploy no meio, filho morto) reabre sozinha no ciclo seguinte à reserva.
#: Quem diz "já rodou hoje" é a linha durável ``FantasmaAlphaRun``, nunca a reserva.
CADENCE_TTL_SECONDS = 20 * 60
#: O erro da linha que a volta grava ANTES de começar: se o processo morrer no meio (sinal, falta de
#: memória, deploy), o dia fica com o fato, e não com o silêncio. A volta que termina troca a linha.
INTERROMPIDA = "a volta não terminou: o processo morreu antes de gravar o resultado"
#: Quantas voltas interrompidas o dia aceita. A primeira morte pode ser o worker trocado por um deploy
#: (12 deploys em 22/12/2026), acaso que não depende da volta: a segunda recupera o dia. A segunda morte
#: já não é acaso: a volta custa sempre o mesmo (59 a 66 MB a mais no filho em 12 voltas medidas, L207)
#: e a morte por memória pode levar o worker junto (o reinício das 10h40 de 22/12, #5705). Sem teto, a
#: reserva de 20 min refazia o fork o dia inteiro.
VOLTAS_POR_DIA = 2
#: Há quanto tempo o webhook de mentira está calado.
SILENCE = timedelta(days=30)
#: Quanto o relógio anda para o maintenance_worker parecer parado: muito além de
#: qualquer limite do vigia (o padrão é 60 min; 0 desliga, e aí a conferência falha).
WORKER_STOPPED_FOR = timedelta(days=1)

#: As portas que saem do processo, pelo nome pontuado que vai a ``external_calls``.
PORTS = (
    "shopman.shop.services.critical_alerts.deliver_now",
    "requests.sessions.Session.request",
    "urllib.request.urlopen",
    "django.core.mail.EmailMessage.send",
)


class ConferenciaFalhou(Exception):
    """A conferência chegou ao fim e o que ela exige não aconteceu."""


def cadence_key(day) -> str:
    return f"fantasma-alpha:{day.isoformat()}"


def _registro(run) -> dict:
    registro = {
        "day": run.day.isoformat(),
        "ran_at": timezone.localtime(run.ran_at).isoformat(),
        "ok": run.ok,
        "checks": list(run.checks or []),
        "external_calls": list(run.external_calls or []),
    }
    if run.error:
        registro["error"] = run.error
    return registro


def resultado(day=None) -> dict | list | None:
    """O último resultado durável, ou as voltas do dia local informado (``date`` ou ``AAAA-MM-DD``)."""
    from shopman.backstage.models import FantasmaAlphaRun

    if day is None:
        run = FantasmaAlphaRun.objects.order_by("-ran_at", "-pk").first()
        return _registro(run) if run is not None else None
    if isinstance(day, str):
        day = date.fromisoformat(day)
    elif isinstance(day, datetime):
        day = timezone.localdate(day) if timezone.is_aware(day) else day.date()
    elif not isinstance(day, date):
        raise TypeError("fantasma_alpha.resultado(day=...) pede date ou AAAA-MM-DD")
    voltas = [_registro(run) for run in FantasmaAlphaRun.objects.filter(day=day)]
    return voltas or None


def _comeca(now) -> int | None:
    """A linha da volta, gravada antes dela como interrompida; ``_record`` a troca pelo resultado."""
    from shopman.backstage.models import FantasmaAlphaRun

    try:
        return FantasmaAlphaRun.objects.create(day=timezone.localdate(now), ran_at=now, ok=False, error=INTERROMPIDA).pk
    except Exception:
        logger.warning("fantasma_alpha: não consegui gravar o começo da volta", exc_info=True)
        return None


def interrompida(*, sinal: int, now=None) -> None:
    """O pai viu o filho morrer pelo ``sinal``: a linha do dia ganha o nome dele (sem linha, o pai a grava)."""
    import signal as signals

    from shopman.backstage.models import FantasmaAlphaRun

    now = now or timezone.now()
    try:
        nome = signals.Signals(sinal).name
    except ValueError:
        nome = str(sinal)
    error = f"{INTERROMPIDA} (morto pelo sinal {nome})"
    voltas = FantasmaAlphaRun.objects.filter(day=timezone.localdate(now))
    if voltas.filter(error=INTERROMPIDA).update(error=error):
        return
    if not voltas.exclude(error__startswith=INTERROMPIDA).exists():
        FantasmaAlphaRun.objects.create(day=timezone.localdate(now), ran_at=now, ok=False, error=error)


def _record(now, result: dict, *, error: str = "", pk: int | None = None) -> dict:
    """Grava a volta (com ``pk``, troca a linha do ``_comeca``), fora da transação desfeita; falha do banco não derruba a volta."""
    from shopman.backstage.models import FantasmaAlphaRun

    local = timezone.localtime(now)
    checks = list(result.get("checks") or ())
    record = {
        "day": local.date().isoformat(),
        "ran_at": local.isoformat(),
        "ok": not error and bool(checks) and all(check["ok"] for check in checks),
        "checks": checks,
        "external_calls": list(result.get("external_calls") or ()),
    }
    if error:
        record["error"] = error
    fields = {
        "day": local.date(), "ran_at": now, "ok": record["ok"], "checks": checks,
        "external_calls": record["external_calls"], "error": error,
    }
    try:
        if pk is None or not FantasmaAlphaRun.objects.filter(pk=pk).update(**fields):
            FantasmaAlphaRun.objects.create(**fields)
    except Exception:
        logger.warning("fantasma_alpha: não consegui guardar o resultado da volta", exc_info=True)
    return record


def run(*, now=None, force: bool = False, rollback: bool = True) -> dict:
    """Uma volta da sonda. Devolve ``ran``, ``skipped``, ``checks`` e ``external_calls``."""
    if not rollback and not getattr(settings, "FANTASMA_ALPHA_ALLOW_COMMIT", False):
        raise ValueError("fantasma_alpha: rollback=False só existe para teste.")
    now = now or timezone.now()
    skipped = _gate(now, force=force)
    if skipped:
        return {"ran": False, "skipped": skipped, "checks": [], "external_calls": []}

    pk = _comeca(now)
    calls: list[str] = []
    checks: list[dict] = []
    created: dict = {}
    try:
        with ExitStack() as stack:
            for port in PORTS:
                stack.enter_context(mock.patch(port, _recorder(port, calls)))
            with transaction.atomic():
                for name, conferencia in (
                    ("operador_venda_balcao", _operador_venda_balcao),
                    ("watchman_webhook_calado", _watchman_webhook_calado),
                    ("watchman_worker_parado", _watchman_worker_parado),
                ):
                    checks.append(_conferir(name, conferencia, now, created))
                if rollback:
                    transaction.set_rollback(True)
        if rollback:
            sobras = _sobras(created)
            if sobras:
                checks.append({"name": "transacao_desfeita", "ok": False, "detail": "sobrou: " + ", ".join(sobras)})
    except Exception as exc:
        _record(now, {"checks": checks, "external_calls": calls}, error=f"{type(exc).__name__}: {exc}", pk=pk)
        raise
    result = {"ran": True, "skipped": "", "checks": checks, "external_calls": calls}
    _record(now, result, pk=pk)
    return result


def _gate(now, *, force: bool) -> str:
    """O portão da volta: :func:`skip_reason` e, sem motivo para pular, a reserva de 20 min."""
    if skipped := skip_reason(now, force=force):
        return skipped
    if not force and not cache.add(cadence_key(timezone.localdate(now)), 1, CADENCE_TTL_SECONDS):
        return "cadence"
    return ""


def skip_reason(now, *, force: bool) -> str:
    """Por que a volta não roda agora (vazio: roda), sem reservar: a regra única do pai (antes do fork) e do filho.

    A reserva já tomada entra aqui, só lida: quem a toma é o ``_gate`` do filho.
    """
    from shopman.shop.migration_safety import go_live_active

    if environment_name() != ENVIRONMENT:
        return "environment"
    if go_live_active()[0]:
        return "go_live"
    if force:
        return ""
    local = timezone.localtime(now)
    if local.weekday() not in WINDOW_WEEKDAYS or local.time() < WINDOW_FROM:
        return "cadence"
    if cache.get(cadence_key(local.date())) is not None:
        # A reserva de outra volta segue viva: o filho só bateria nela e sairia. Um fork desses
        # levou o worker junto às 13:47:09Z de 23/12, sem volta nenhuma (#5705).
        return "cadence"
    from shopman.backstage.models import FantasmaAlphaRun

    voltas = FantasmaAlphaRun.objects.filter(day=local.date())
    if voltas.exclude(error__startswith=INTERROMPIDA).exists():
        return "cadence"  # a volta do dia terminou, passou ou falhou
    if voltas.count() >= VOLTAS_POR_DIA:
        return "cadence"  # o dia já perdeu as voltas que aceita; a sonda do Watchman reprova
    return ""


def _recorder(port: str, calls: list[str]) -> Callable:
    def record(*args, **kwargs):
        calls.append(port)
        return None

    return record


def _conferir(name: str, conferencia: Callable, now, created: dict) -> dict:
    try:
        with transaction.atomic():
            detail = conferencia(now, created)
    except Exception as exc:
        # silêncio-deliberado: a falha vira a linha WARNING do comando (ok False com o erro);
        # aqui fica só o rastro, para quem depura.
        logger.debug("fantasma_alpha: conferência %s levantou", name, exc_info=True)
        return {"name": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}"}
    return {"name": name, "ok": True, "detail": detail}


# ── O operador ──────────────────────────────────────────────────────────


def _operador_venda_balcao(now, created: dict) -> dict:
    from django.contrib.auth import get_user_model
    from shopman.orderman.models import Order

    from shopman.backstage.services import orders as gestor
    from shopman.backstage.services import pos as pos_backstage
    from shopman.shop.services import pos

    operator, novo = get_user_model().objects.get_or_create(username=USERNAME, defaults={"is_staff": True})
    operator.set_unusable_password()
    operator.save(update_fields=["password"])
    if novo:
        created["user"] = operator.pk
    shift = pos_backstage.open_cash_shift(operator=operator)
    payload = {
        "items": [_item()],
        "customer_name": "Fantasma do alpha",
        "fulfillment_type": "pickup",
        "payment_method": "cash",
        "payment_collection": "terminal",
        "receipt_channels": [],
        "client_request_id": f"fantasma-alpha-{timezone.localtime(now):%Y%m%d%H%M%S}",
        "cash_shift_id": shift.pk,
    }
    review = pos.review_sale(channel_ref=CHANNEL, payload=dict(payload), operator_username=operator.username)
    payload["expected_total_q"] = review.total_q
    result = pos.close_sale(
        channel_ref=CHANNEL, payload=payload, actor=f"pos:{operator.username}", operator_username=operator.username,
    )
    created["order"] = result.order_ref
    order = Order.objects.get(ref=result.order_ref)
    if order.status == Order.Status.NEW:
        gestor.confirm_order(order, actor=ACTOR)
        order.refresh_from_db()
    for _ in range(4):
        if order.status in (Order.Status.READY, Order.Status.COMPLETED):
            break
        gestor.advance_order(order, actor=ACTOR, operator=operator)
        order.refresh_from_db()
    if order.status != Order.Status.READY:
        raise ConferenciaFalhou(f"o pedido {order.ref} parou em {order.status}, não em ready")
    return {"order_ref": order.ref, "final_status": str(order.status)}


def _item() -> dict:
    """Um item vendável do catálogo; o preço que vale é o do motor, na revisão da venda."""
    from shopman.offerman.models import Product

    from shopman.shop.handlers.pricing import OffermanPricingBackend
    from shopman.shop.models import Channel

    # O mesmo recorte do catálogo (ativo, publicado, vendável) e o mesmo preço que a
    # revisão do balcão confere, para a sonda só vender o que o operador venderia.
    channel = Channel.objects.get(ref=CHANNEL)
    backend = OffermanPricingBackend()
    queryset = Product.objects.available_for_sale().exclude(unit="kg").order_by("sku")
    start = 0
    while candidates := list(queryset[start:start + 50]):  # o preço sai em lote, 50 por leitura
        prices = backend.get_prices([p.sku for p in candidates], channel, qty=1)
        for product in candidates:
            if int(prices.get(product.sku) or 0) > 0:
                return {"sku": product.sku, "name": product.name, "qty": 1, "unit_price_q": int(prices[product.sku])}
        start += 50
    raise ConferenciaFalhou("nenhum produto à venda com preço no canal pdv")


# ── O Watchman ──────────────────────────────────────────────────────────


def _watchman_webhook_calado(now, created: dict) -> dict:
    from shopman.backstage.models import OperatorAlert
    from shopman.shop.models import WatchedFlow
    from shopman.shop.services import flow_watch, observability

    flow, novo = WatchedFlow.objects.update_or_create(
        ref=f"webhook:{PROVIDER}", defaults={"last_seen_at": now - SILENCE},
    )
    if novo:
        created["flow"] = flow.ref
    abertos = OperatorAlert.objects.filter(type=flow_watch.WEBHOOK_ALERT, resolved_at__isnull=True)
    antes = set(abertos.values_list("pk", flat=True))
    flow_watch.check_webhooks(now=now)
    alert = abertos.filter(message__contains=f"Dedupe: {PROVIDER}:sem_entregas").first()
    if alert is None:
        raise ConferenciaFalhou("o webhook calado não abriu o webhook_failed")
    if alert.pk not in antes:
        created.setdefault("alerts", []).append(alert.pk)
    flow_watch.webhook_back(PROVIDER)
    observability.record_webhook_success(PROVIDER)
    alert.refresh_from_db()
    if alert.resolved_at is None:
        raise ConferenciaFalhou("o 2xx não fechou o webhook_failed")
    return {"alert_pk": alert.pk, "opened": True, "closed": True}


def _watchman_worker_parado(now, created: dict) -> dict:
    from shopman.orderman import worker_heartbeat

    from shopman.backstage.models import OperatorAlert
    from shopman.shop.services import flow_watch

    beat = worker_heartbeat.last_beat(flow_watch.WORKER)
    if beat is None:
        raise ConferenciaFalhou("sem batimento do maintenance_worker")
    abertos = OperatorAlert.objects.filter(
        type=flow_watch.WORKER_ALERT, message__contains=flow_watch.WORKER_MARKER, resolved_at__isnull=True,
    )
    # Um aviso real já aberto vale (o vigia só notifica, não abre outro), mas não é
    # da volta: só o que nasceu aqui entra na conferência das sobras.
    antes = set(abertos.values_list("pk", flat=True))
    flow_watch.check_maintenance_worker(now=max(now, beat) + WORKER_STOPPED_FOR)
    alert = abertos.first()
    if alert is None:
        raise ConferenciaFalhou("o worker parado não abriu o directive_worker_stale")
    if alert.pk not in antes:
        created.setdefault("alerts", []).append(alert.pk)
    return {"alert_pk": alert.pk, "opened": True, "simulated": True}


# ── O desfazer ──────────────────────────────────────────────────────────


def _sobras(created: dict) -> list[str]:
    """As linhas que a volta criou e que deviam ter sumido com o desfazer."""
    from django.contrib.auth import get_user_model
    from shopman.orderman.models import Order

    from shopman.backstage.models import OperatorAlert
    from shopman.shop.models import WatchedFlow

    sobras = []
    if created.get("order") and Order.objects.filter(ref=created["order"]).exists():
        sobras.append(f"pedido {created['order']}")
    if created.get("user") and get_user_model().objects.filter(pk=created["user"], username=USERNAME).exists():
        sobras.append(f"usuário {USERNAME}")
    if created.get("flow") and WatchedFlow.objects.filter(ref=created["flow"]).exists():
        sobras.append(f"fluxo {created['flow']}")
    pks = created.get("alerts") or []
    sobras += [f"aviso {pk}" for pk in OperatorAlert.objects.filter(pk__in=pks).values_list("pk", flat=True)]
    return sobras
