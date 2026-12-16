"""Public liveness and readiness probes with deliberately small disclosures.

``/health/live/`` proves only that the Django process can serve a request. It
must remain healthy when a dependency is unavailable, otherwise an orchestrator
can turn a database incident into a restart loop.

``/health/database/`` is the platform READINESS probe of the Django services:
one ``SELECT 1`` through the process connection pool, plus "this code serves
this database" (``_check_db_ahead``). It answers "can THIS process serve a
request that touches the database?", so the edge stops routing to an instance
whose pool is stuck while a healthy sibling keeps serving, and an old image
rolled back over a newer schema never goes live. It deliberately leaves out
cache, pending migrations and the queue: a stale worker or a pending migration
is not a reason to take the Admin off the air (the cost that #780 removed from
the platform probe).

``/health/ready/`` checks the local dependency chain used by the operator BFF:
database, shared cache/session storage, migrations and the durable queue. The
migration plan is computed until it is first found clean and then trusted for
the rest of the process (see ``_check_migrations``). It
never calls a provider. Public responses contain only ``ok``, ``fail`` or
``skipped``; diagnostic reasons remain in protected logs.

The old ``/health/`` and ``/ready/`` routes remain compatibility aliases while
deployment probes move to the explicit paths.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.migrations.executor import MigrationExecutor
from django.http import JsonResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from shopman.watchman.contracts import Status
from shopman.watchman.runner import Report, run_profile

from shopman.shop import migration_safety

logger = logging.getLogger(__name__)

_LOCMEM_BACKEND = "django.core.cache.backends.locmem.LocMemCache"
_PROBE_RATE_LIMIT = 600
_PROBE_RATE_WINDOW_SECONDS = 60
_PROBE_RATE_MAX_CLIENTS = 2048
_QUEUE_STALE_SECONDS = 30
_WORKER_PROBE_STARTED_AT = timezone.now()


@dataclass(slots=True)
class _RateBucket:
    opened_at: float
    count: int


class ProbeRateLimiter:
    """Bounded process-local limiter that never depends on Redis to stay alive."""

    def __init__(
        self,
        *,
        limit: int = _PROBE_RATE_LIMIT,
        window_seconds: int = _PROBE_RATE_WINDOW_SECONDS,
        max_clients: int = _PROBE_RATE_MAX_CLIENTS,
        clock=time.monotonic,
    ) -> None:
        self.limit = max(1, int(limit))
        self.window_seconds = max(1, int(window_seconds))
        self.max_clients = max(1, int(max_clients))
        self.clock = clock
        self._buckets: OrderedDict[str, _RateBucket] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, client_key: str) -> bool:
        now = self.clock()
        with self._lock:
            bucket = self._buckets.get(client_key)
            if bucket is None or now - bucket.opened_at >= self.window_seconds:
                if bucket is None and len(self._buckets) >= self.max_clients:
                    self._buckets.popitem(last=False)
                self._buckets[client_key] = _RateBucket(opened_at=now, count=1)
                return True
            bucket.count += 1
            self._buckets.move_to_end(client_key)
            return bucket.count <= self.limit


_probe_rate_limiter = ProbeRateLimiter()


def _check_database() -> tuple[str, str | None]:
    try:
        conn = connections[DEFAULT_DB_ALIAS]
        conn.ensure_connection()
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception as exc:  # noqa: BLE001  # silêncio-deliberado: a falha volta no readiness, com a classe do erro
        logger.debug("readiness database check failed", exc_info=True)
        return "fail", exc.__class__.__name__
    return "ok", None


def _check_cache() -> tuple[str, str | None]:
    backend = settings.CACHES.get("default", {}).get("BACKEND", "")
    if backend == _LOCMEM_BACKEND:
        return "skipped", None
    key = f"health:{uuid.uuid4().hex}"
    try:
        cache.set(key, "1", timeout=5)
        value = cache.get(key)
        cache.delete(key)
    except Exception as exc:  # noqa: BLE001  # silêncio-deliberado: a falha volta no readiness, com a classe do erro
        logger.debug("readiness cache check failed", exc_info=True)
        return "fail", exc.__class__.__name__
    if value != "1":
        return "fail", "roundtrip_mismatch"
    return "ok", None


# O plano de migrations só muda com código novo, e código novo é processo novo: o
# `release` roda `migrate` antes de o container subir. O banco à frente do código
# (rollback que pulou o `release`, como o botão de rollback da plataforma) também
# reprova, com a régua do `migration_safety`, e só se cala com SHOPMAN_DB_AHEAD_ACK. Montar o grafo a cada
# chamada do `/ready/` custava uma leitura de `django_migrations` e a carga de todos
# os módulos de migração a cada 10 s. Por isso o "ok" vale pelo resto da vida do
# processo. Pendência e erro NÃO ficam guardados: são medidos de novo na próxima
# chamada, para o processo voltar a ficar pronto quando o schema alcançar o código.
_migrations_verified = False

# A sonda da plataforma (``/health/database/``) só reprova por "o código não serve neste
# banco" (#4554): o banco à frente, na régua do ``migration_safety``, sem confirmação. O
# "ok" vale pela vida do processo, como acima: a instância já pronta segue no ar quando o
# ``release`` do deploy seguinte migra o banco antes da troca. Erro ao ler o grafo não
# reprova (o ``SELECT 1`` responde pelo banco) e não fica guardado.
_db_ahead_verified = False


def _check_db_ahead() -> tuple[str, str | None]:
    global _db_ahead_verified
    if _db_ahead_verified:
        return "ok", None
    try:
        ahead = migration_safety.collect_ahead(connections[DEFAULT_DB_ALIAS])
    except Exception:  # noqa: BLE001  # silêncio-deliberado: a sonda da plataforma não cai por erro de leitura
        logger.warning("platform readiness: grafo de migrações ilegível", exc_info=True)
        return "skipped", None
    if ahead and not migration_safety.ahead_ack_declared():
        logger.warning(
            "platform readiness: banco à frente do código (%s); ver docs/runbooks/rollback-de-deploy.md; "
            "confirme em %s para seguir.",
            ", ".join(ahead),
            migration_safety.DB_AHEAD_ACK_ENV,
        )
        return "fail", "db_ahead_of_code"
    _db_ahead_verified = True
    return "ok", None


def _check_migrations() -> tuple[str, str | None]:
    global _migrations_verified
    if _migrations_verified:
        return "ok", None
    try:
        connection = connections[DEFAULT_DB_ALIAS]
        executor = MigrationExecutor(connection)
        targets = executor.loader.graph.leaf_nodes()
        pending = len(executor.migration_plan(targets))
        ahead = [] if pending else migration_safety.collect_ahead(connection, loader=executor.loader)
    except Exception as exc:  # noqa: BLE001  # silêncio-deliberado: a falha volta no readiness, com a classe do erro
        logger.debug("readiness migration check failed", exc_info=True)
        return "fail", exc.__class__.__name__
    if pending:
        return "fail", "pending_migrations"
    if ahead and not migration_safety.ahead_ack_declared():
        logger.warning(
            "readiness: banco à frente do código (%s). Rollback sem a decisão do release: "
            "ver docs/runbooks/rollback-de-deploy.md; confirme em %s para seguir.",
            ", ".join(ahead),
            migration_safety.DB_AHEAD_ACK_ENV,
        )
        return "fail", "db_ahead_of_code"
    _migrations_verified = True
    return "ok", None



def _check_required_workers(now) -> tuple[str, str | None]:
    from shopman.orderman import worker_heartbeat

    # Local in-memory cache cannot observe a separate worker process. Shared
    # runtimes require both loops, independently of the current queue length.
    shared_cache = settings.CACHES.get("default", {}).get("BACKEND", "") != _LOCMEM_BACKEND
    required = getattr(settings, "SHOPMAN_REQUIRED_WORKERS", None)
    if required is None:
        required = (worker_heartbeat.PROCESS_DIRECTIVES_WORKER, "maintenance_worker") if shared_cache else ()
    grace = max(0, int(getattr(settings, "SHOPMAN_WORKER_STARTUP_GRACE_SECONDS", 180)))
    stale = timedelta(minutes=max(1, int(getattr(settings, "SHOPMAN_WORKER_HEARTBEAT_STALE_MINUTES", 15))))
    for name in required:
        last = worker_heartbeat.last_beat(name)
        if last is None:
            if now - _WORKER_PROBE_STARTED_AT < timedelta(seconds=grace):
                continue
            return "fail", "worker_missing"
        if now - last > stale:
            return "fail", "worker_stale"
    return "ok", None


def _check_queue() -> tuple[str, str | None]:
    """Check durable queue freshness without invoking an outbound adapter."""

    from shopman.orderman import worker_heartbeat
    from shopman.orderman.models import Directive

    from shopman.shop.models import MarketingOutbox

    now = timezone.now()
    cutoff = now - timedelta(seconds=_QUEUE_STALE_SECONDS)
    try:
        workers = _check_required_workers(now)
        if workers[0] == "fail":
            return workers
        directive_stale = Directive.objects.filter(
            status="queued",
            available_at__lte=cutoff,
        ).exists()
        outbox_stale = MarketingOutbox.objects.filter(
            state=MarketingOutbox.State.PENDING,
            available_at__lte=cutoff,
        ).exists()
        if not directive_stale and not outbox_stale:
            return "ok", None
        last_beat = worker_heartbeat.last_beat(
            worker_heartbeat.PROCESS_DIRECTIVES_WORKER
        )
    except Exception as exc:  # noqa: BLE001  # silêncio-deliberado: a falha volta no readiness, com a classe do erro
        logger.debug("readiness queue check failed", exc_info=True)
        return "fail", exc.__class__.__name__

    stale_minutes = int(
        getattr(settings, "SHOPMAN_WORKER_HEARTBEAT_STALE_MINUTES", 15)
    )
    if last_beat is None:
        return "fail", "worker_unknown_with_backlog"
    if now - last_beat > timedelta(minutes=max(1, stale_minutes)):
        return "fail", "worker_stale"
    return "fail", "queue_lag"


def _client_key(request) -> str:
    # REMOTE_ADDR is controlled by the server/proxy boundary. Never trust an
    # arbitrary X-Forwarded-For value for rate-limit identity.
    return str(request.META.get("REMOTE_ADDR") or "unknown")[:128]


def _probe_headers(response: JsonResponse) -> JsonResponse:
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _rate_limited_response() -> JsonResponse:
    response = JsonResponse(
        {"status": "error", "checks": {"rate_limit": "fail"}},
        status=429,
    )
    response["Retry-After"] = str(_PROBE_RATE_WINDOW_SECONDS)
    return _probe_headers(response)


def _build_response(
    checks: dict[str, tuple[str, str | None]],
    *,
    critical: set[str],
) -> JsonResponse:
    failed_critical = [
        name
        for name, (status, _) in checks.items()
        if status == "fail" and name in critical
    ]
    payload = {
        "status": "error" if failed_critical else "ok",
        "checks": {name: status for name, (status, _) in checks.items()},
    }
    if failed_critical:
        logger.warning("Readiness check failed: %s", ", ".join(failed_critical))
    return _probe_headers(
        JsonResponse(payload, status=503 if failed_critical else 200)
    )


def _run_profile_response(
    profile: str,
    request,
    *,
    failure_only: frozenset[str] = frozenset(),
) -> JsonResponse:
    """Preserve the deployed probe contract while Watchman owns execution.

    Public probes predate Watchman and expose ``ok|fail|skipped``. Keep that
    intentionally small vocabulary and never disclose evidence. An observer
    error becomes ``skipped`` rather than an exception from the observed app.
    """

    try:
        report: Report = run_profile(profile, metadata={"request": request})
    except Exception:  # noqa: BLE001 - invalid observer config never breaks the observed app
        logger.exception("watchman_profile_error profile=%s", profile)
        return _build_response({"watchman": ("skipped", None)}, critical=set())

    public_status = {
        Status.PASS: "ok",
        Status.WARN: "ok",
        Status.FAIL: "fail",
        Status.UNKNOWN: "skipped",
        Status.SKIPPED: "skipped",
    }
    checks = {
        result.id: (public_status[result.status], None)
        for result in report.results
        if not (result.id in failure_only and result.status is not Status.FAIL)
    }
    return _build_response(checks, critical={result.id for result in report.results})


class _RateLimitedProbeView(View):
    def dispatch(self, request, *args, **kwargs):
        if not _probe_rate_limiter.allow(_client_key(request)):
            return _rate_limited_response()
        return super().dispatch(request, *args, **kwargs)


@method_decorator(csrf_exempt, name="dispatch")
class HealthCheckView(_RateLimitedProbeView):
    """Liveness: this Django process serves requests, and is not stuck on its pool.

    Never fails because the database is down (see ``shopman/shop/pool_liveness.py``):
    only a pool that hands out nothing for a sustained window while the database
    answers a direct connection turns this into 503, so the platform restarts it.
    """

    def get(self, request):
        return _run_profile_response("liveness", request, failure_only=frozenset({"pool"}))


@method_decorator(csrf_exempt, name="dispatch")
class ReadyCheckView(_RateLimitedProbeView):
    """Readiness: local BFF dependencies, never provider reachability."""

    def get(self, request):
        return _run_profile_response("readiness", request)


@method_decorator(csrf_exempt, name="dispatch")
class DatabaseReadyView(_RateLimitedProbeView):
    """Platform readiness: this process reaches the database, and this code serves its schema (``db_ahead``)."""

    def get(self, request):
        return _run_profile_response("platform_readiness", request)
