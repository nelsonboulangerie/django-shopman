"""Host-side Watchman adapters for django-shopman health primitives.

The reusable ``shopman.watchman`` kernel must not import the product host. These
adapters therefore live beside the checks they expose and implement Watchman's
small public protocol without creating a dependency in the opposite direction.
"""

from __future__ import annotations

import json
import logging
import socket
import time
import urllib.error
import urllib.request

from shopman.watchman.contracts import CheckContext, CheckResult, Scope, Status

logger = logging.getLogger(__name__)


def _result(check_id: str, outcome: tuple[str, str | None], *, healthy: str, remediation: str) -> CheckResult:
    legacy_status, reason = outcome
    statuses = {
        "ok": Status.PASS,
        "fail": Status.FAIL,
        "skipped": Status.SKIPPED,
    }
    status = statuses.get(legacy_status, Status.UNKNOWN)
    summary = healthy if status is Status.PASS else f"{check_id} is {status.value}"
    return CheckResult(
        id=check_id,
        status=status,
        summary=summary,
        evidence={"reason": reason} if reason else {},
        remediation=remediation if status in {Status.FAIL, Status.UNKNOWN} else None,
    )


def alert_marker(check_id: str) -> str:
    return f"watchman:{check_id}:fim"  # o fecho: a busca é por substring, e o id "a" não casa "ab"


def open_alert_evidence(check_id: str) -> dict | None:
    """A evidência guardada no aviso aberto desta sonda; ``None`` sem aviso aberto (#5921).

    O aviso mora no banco e vive enquanto a causa viver: é a memória da falha que sobra quando o cache se limpa.
    """
    from shopman.shop.adapters import alert as alert_adapter

    marker = f"Dedupe: {alert_marker(check_id)}"
    pk = next((pk for pk, _ref, body in alert_adapter.open_rows("watchman_check_failed") if marker in body), None)
    if pk is None:
        return None
    for line in alert_adapter.get(pk).technical_detail.splitlines():
        if line.startswith("evidence: "):
            try:
                found = json.loads(line.removeprefix("evidence: "))
            except ValueError:
                logger.warning("watchman.open_alert_evidence_unreadable check=%s alert=%s", check_id, pk)
                return {}
            return found if isinstance(found, dict) else {}
    return {}


class PoolCheck:
    id = "pool"
    description = "The process pool is not stuck while PostgreSQL is reachable directly."
    scopes = frozenset({Scope.LIVENESS, Scope.DIAGNOSTIC})
    timeout_seconds = 4.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.shop import pool_liveness

        return _result(
            self.id,
            pool_liveness.check_pool(),
            healthy="process pool is available",
            remediation="Restart this process if the database remains reachable outside its pool.",
        )


class DatabaseCheck:
    id = "database"
    description = "This process can round-trip through its Django database connection."
    scopes = frozenset({Scope.READINESS, Scope.DIAGNOSTIC})
    timeout_seconds = 12.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.shop.views.health import _check_database

        return _result(
            self.id,
            _check_database(),
            healthy="database round-trip succeeded",
            remediation="Inspect PostgreSQL reachability and this process connection pool.",
        )


class CacheCheck:
    id = "cache"
    description = "Shared cache and session storage complete a write/read/delete round-trip."
    scopes = frozenset({Scope.READINESS, Scope.DIAGNOSTIC})
    timeout_seconds = 6.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.shop.views.health import _check_cache

        return _result(
            self.id,
            _check_cache(),
            healthy="cache round-trip succeeded",
            remediation="Inspect the shared Redis cache configured for this process.",
        )


class MigrationsCheck:
    id = "migrations"
    description = "The deployed Django migration graph is applied."
    scopes = frozenset({Scope.READINESS, Scope.DIAGNOSTIC})
    timeout_seconds = 12.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.shop.views.health import _check_migrations

        return _result(
            self.id,
            _check_migrations(),
            healthy="migration graph is current",
            remediation=(
                "Run the release migration step before routing traffic. db_ahead_of_code: the database "
                "applied migrations this code does not know (rollback); see docs/runbooks/rollback-de-deploy.md."
            ),
        )


class DatabaseAheadCheck:
    id = "db_ahead"
    description = "This code knows every migration applied to the database (no rollback over a newer schema)."
    scopes = frozenset({Scope.READINESS, Scope.DIAGNOSTIC})
    timeout_seconds = 12.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.shop.views.health import _check_db_ahead

        return _result(
            self.id,
            _check_db_ahead(),
            healthy="code serves this database schema",
            remediation="Rollback over a newer schema: see docs/runbooks/rollback-de-deploy.md.",
        )


class WebOperatorCheck:
    """O ``web-operator`` atende pela rede interna do app (#4554): pega a troca de instância e a readiness
    que tira a única instância do ar, sem a borda. 5xx e silêncio reprovam; DNS ou 4xx é UNKNOWN; sem URL, SKIPPED.

    Uma recusa só não diz se foi queda (25/12/2026: uma em 279 trocas de versão, e ninguém soube quanto durou). Sem
    resposta, a sonda insiste: voltou em até ``INSIST_SECONDS``, é WARN com os segundos medidos; não voltou, é FAIL. O
    5xx não espera: o servidor respondeu, e disse que não está pronto. O nome que some no meio não desmente a recusa.
    """

    id = "web_operator"
    description = "The web-operator component answers its platform readiness over the app's internal network."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 60.0
    REQUEST_TIMEOUT = 8.0
    INSIST_SECONDS = 45.0
    PAUSE_SECONDS = 3.0

    def run(self, context: CheckContext) -> CheckResult:
        started = time.monotonic()
        first = last = self._ask()
        if first.status is not Status.FAIL or "error" not in first.evidence:
            return first
        while time.monotonic() - started + self.PAUSE_SECONDS <= self.INSIST_SECONDS:
            time.sleep(self.PAUSE_SECONDS)
            again = self._ask()
            if again.status is Status.PASS:
                silent = max(1, round(time.monotonic() - started))
                return self._result(
                    Status.WARN, f"web-operator answered again after {silent} s", **first.evidence, silent_seconds=silent,
                    operator_where=f"Ficou pelo menos {silent} s sem responder e voltou sozinho.",
                )
            last = again if again.status is Status.FAIL else last
        return self._result(Status.FAIL, last.summary, **last.evidence, silent_seconds=round(time.monotonic() - started))

    def _ask(self) -> CheckResult:
        from django.conf import settings

        from shopman.shop.middleware import _canonical_allowed_host

        address = getattr(settings, "SHOPMAN_WEB_OPERATOR_PROBE_ADDRESS", "")
        if not address:
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="no internal web-operator probe configured")
        # HTTP puro de propósito: é o próprio app na rede privada, como a sonda da plataforma (não é terceiro).
        url = f"http://{address}/health/database/"
        request = urllib.request.Request(url, headers={"Host": _canonical_allowed_host()})
        try:
            with urllib.request.urlopen(request, timeout=self.REQUEST_TIMEOUT) as response:  # noqa: S310
                code = response.status
        except urllib.error.HTTPError as exc:
            code = exc.code
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, socket.gaierror):
                return self._result(Status.UNKNOWN, "the internal web-operator name does not resolve", error="dns")
            return self._result(Status.FAIL, "web-operator did not answer", error=type(reason).__name__)
        if code >= 500:
            return self._result(Status.FAIL, f"web-operator readiness answered {code}", http_status=code)
        if code >= 400:
            return self._result(Status.UNKNOWN, f"the probe was refused with {code}", http_status=code)
        return self._result(Status.PASS, "web-operator answers", http_status=code)

    def _result(self, status: Status, summary: str, **evidence) -> CheckResult:
        remediation = "Read the web-operator run and run_restarted logs before the next deploy (doctl apps logs)."
        return CheckResult(
            id=self.id,
            status=status,
            summary=summary,
            evidence=evidence,
            remediation=None if status is Status.PASS else remediation,
        )


class QueueCheck:
    id = "queue"
    description = "Required workers are alive and durable work is not stale."
    scopes = frozenset({Scope.READINESS, Scope.DIAGNOSTIC})
    timeout_seconds = 6.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.shop.views.health import _check_queue

        return _result(
            self.id,
            _check_queue(),
            healthy="workers and durable queue are current",
            remediation="Inspect worker heartbeats and the oldest queued directives.",
        )


class IfoodPollingCheck:
    id = "ifood_polling"
    description = "The iFood order poller answered within the last 2 minutes."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.shop.services import ifood_poll_health as health

        state = health.current()
        limit = int(health.STALE_AFTER.total_seconds())
        if state.state == health.DISABLED:
            return CheckResult(
                id=self.id,
                status=Status.SKIPPED,
                summary="iFood direct integration is not configured",
            )
        if state.state == health.UNKNOWN:
            return CheckResult(
                id=self.id,
                status=Status.UNKNOWN,
                summary="process-local cache cannot see the poller heartbeat",
            )
        if state.state == health.FRESH:
            return CheckResult(
                id=self.id,
                status=Status.PASS,
                summary="iFood poller is answering",
                evidence={"age_seconds": state.age_seconds, "limit_seconds": limit},
            )
        evidence = {"limit_seconds": limit}
        if state.state == health.STALE:
            evidence["age_seconds"] = state.age_seconds
            evidence["last_success"] = state.last_success.isoformat()
            summary = f"no successful iFood poll for {state.age_seconds}s"
        else:
            summary = "no successful iFood poll was ever recorded"
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary=summary,
            evidence=evidence,
            remediation=(
                "Inspect the ifood-poll-worker component (ifood_poll --watch) and iFood OAuth; "
                "iFood cancels orders not accepted within 8 minutes."
            ),
        )


class RecipeUnitsCheck:
    """Ficha que pede grama de um SKU contado em peça baixa 60 pães por croque vendido."""

    id = "recipe_units"
    description = "Every active recipe line uses the unit its SKU is stocked in."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.shop.services.sku_namespace import find_recipe_unit_mismatches

        lines = find_recipe_unit_mismatches()
        if not lines:
            return CheckResult(id=self.id, status=Status.PASS, summary="every recipe line matches its SKU unit")
        shown = "; ".join(lines[:5]) + (f"; e mais {len(lines) - 5}" if len(lines) > 5 else "")
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary=f"{len(lines)} recipe lines in a unit other than the SKU's",
            evidence={"operator_where": f"{shown}.", "lines": lines},
            remediation="Rewrite each line in the SKU's own unit in the recipe sheet.",
        )


class CourierWebhooksCheck:
    """A TaOn tem os dois avisos desta casa cadastrados: status e posição (F7b).

    Lê ``list_webhooks`` do serviço padrão da casa (``delivery_services.courier_backend``)
    e confere que há um cadastro de cada tipo apontando para o endpoint deste
    deployment. Sem o de posição, o Gestor só vê a posição pela batida do
    ``courier.sync`` (a cada minuto). Só leitura: cadastrar é
    ``manage.py machine_register_webhook``. A URL cadastrada leva o token do webhook,
    por isso a evidência diz os tipos e a contagem, nunca a URL.
    """

    id = "courier_webhooks"
    description = "The delivery service has this deployment's status and position webhooks registered."
    scopes = frozenset({Scope.DIAGNOSTIC})
    #: A listagem pode pedir o token e depois listar, cada chamada com até 15 s.
    timeout_seconds = 40.0

    KINDS = ("status", "posicao")

    def run(self, context: CheckContext) -> CheckResult:
        from django.urls import reverse

        from shopman.shop.services import delivery_services

        backend = delivery_services.courier_backend()
        list_webhooks = getattr(backend, "list_webhooks", None)
        configured = getattr(backend, "is_configured", None)
        if list_webhooks is None or configured is None or not configured():
            return CheckResult(
                id=self.id,
                status=Status.SKIPPED,
                summary="no delivery service with webhooks is configured",
            )
        try:
            items = list_webhooks()
        except Exception as exc:
            logger.warning("watchman.courier_webhooks listing_failed error=%s", type(exc).__name__)
            return CheckResult(
                id=self.id,
                status=Status.UNKNOWN,
                summary="the delivery service did not answer the webhook listing",
                evidence={"error": type(exc).__name__},
                remediation="Run manage.py machine_register_webhook <public base> --list and read the answer.",
            )
        path = reverse("webhooks:machine-webhook")
        ours = [item for item in items if path in str(item.get("url") or "")]
        kinds = sorted({str(item.get("tipo") or item.get("type") or "") for item in ours} - {""})
        missing = [kind for kind in self.KINDS if kind not in kinds]
        evidence = {"registered": len(items), "pointing_here": len(ours), "kinds": kinds}
        if missing:
            return CheckResult(
                id=self.id,
                status=Status.FAIL,
                summary=f"webhook not registered for: {', '.join(missing)}",
                evidence={**evidence, "missing": missing},
                remediation="Register it with manage.py machine_register_webhook <public base>.",
            )
        return CheckResult(
            id=self.id,
            status=Status.PASS,
            summary="status and position webhooks are registered",
            evidence=evidence,
        )


class MerchantListingsCheck:
    """Os aprovados em Free listings não caíram (DEV-2026-990): Merchant API, só leitura, conta do catálogo.

    Compara com o último total APROVADO lido, não com o publicado (item novo em revisão daria queda
    falsa). A referência só anda sem queda e nunca passa do total na conta (item retirado não é queda).
    Item que a loja ocultou (``FREE_LISTINGS`` em ``excludedDestinations``) não conta: a aprovação
    dele vai e volta no Google sem que nada tenha sido reprovado (#5508).
    """

    id = "merchant_listings"
    description = "Approved Free listings items in Merchant Center did not drop."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 60.0
    #: Só os itens à mostra; a chave antiga contava também os ocultos.
    REFERENCE_KEY = "watchman:merchant_listings:approved_shown"

    def run(self, context: CheckContext) -> CheckResult:
        from collections import Counter

        from django.core.cache import cache

        from shopman.shop.adapters import catalog_projection_google as google
        from shopman.shop.services.flow_watch import _config, _valid

        cfg = google._get_config()
        if not google._configured(cfg):
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="no Merchant Center account is configured")
        try:
            products = self._products(google, cfg)
            if not products:  # conta vazia não é catálogo aprovado, e zeraria a referência
                raise RuntimeError("the product listing came back empty")
        except Exception as exc:
            logger.warning("watchman.merchant_listings listing_failed error=%s", type(exc).__name__)
            return CheckResult(
                id=self.id, status=Status.UNKNOWN, summary="Merchant Center did not answer the product listing",
                evidence={"error": str(exc)[:300]}, remediation="Check the service account in People and access.",
            )
        shown = [
            product for product in products
            if "FREE_LISTINGS" not in ((product.get("productAttributes") or {}).get("excludedDestinations") or [])
        ]
        excluded, products = len(products) - len(shown), shown
        approved, reasons = 0, Counter()
        for product in products:
            status = product.get("productStatus") or {}
            if any(
                row.get("reportingContext") == "FREE_LISTINGS" and "BR" in (row.get("approvedCountries") or [])
                for row in status.get("destinationStatuses") or []
            ):
                approved += 1
                continue
            issues = status.get("itemLevelIssues") or []
            issues = [
                i for i in issues if i.get("reportingContext") in (None, "FREE_LISTINGS")
                and i.get("severity") != "NOT_IMPACTED" and "BR" in (i.get("applicableCountries") or ["BR"])
            ]
            reasons.update({str(i.get("description") or i.get("code") or "sem motivo") for i in issues})
        last = cache.get(self.REFERENCE_KEY)
        if last is None:  # cache limpo: com o aviso aberto, a referência é a que ele guardou, e não o total caído
            last = (open_alert_evidence(self.id) or {}).get("reference")
        reference = min(last, len(products)) if isinstance(last, int) else None
        pct = _config().get("merchant_drop_pct")
        pct = pct if _valid(pct, 100) and pct else 20
        top = [f"{reason} ({count})" for reason, count in reasons.most_common(3)]
        evidence = {
            "approved": approved, "products": len(products), "excluded": excluded, "reference": reference,
            "top_reasons": top,
        }
        if reference and (reference - approved) * 100 >= pct * reference:
            return CheckResult(
                id=self.id, status=Status.FAIL, evidence=evidence,
                summary=f"approved Free listings items dropped from {reference} to {approved}",
                remediation="Open Diagnostics in Merchant Center and fix the reasons in top_reasons.",
            )
        cache.set(self.REFERENCE_KEY, approved, None)  # sem prazo: a queda que dura não vira referência sozinha
        summary = f"{approved} of {len(products)} items approved in Free listings"
        return CheckResult(id=self.id, status=Status.PASS, summary=summary, evidence=evidence)

    @staticmethod
    def _products(google, cfg: dict) -> list[dict]:
        import requests

        token, products, page = google._access_token(cfg), [], ""
        while True:
            resp = requests.get(
                f"{google._base(cfg)}/products/v1/{google._account(cfg)}/products",
                params={"pageSize": 1000, **({"pageToken": page} if page else {})},
                headers={"Authorization": f"Bearer {token}"},
                timeout=google._timeout(cfg),
            )
            if resp.status_code >= 400:
                raise RuntimeError(google._google_error(resp))
            body = resp.json() if resp.content else {}
            products.extend(body.get("products") or [])
            page = str(body.get("nextPageToken") or "")
            if not page:
                return products


class SearchSoft404Check:
    """Página da loja em soft 404 no Google (#5302). A API só dá a inspeção por URL (2.000 por dia): cada rodada
    inspeciona ``BATCH`` URLs do sitemap, em rodízio, e reprova enquanto alguma tiver a última leitura em soft 404.
    Com o aviso aberto e o cache limpo, ninguém sabe mais qual página reprovava: só aprova depois de reler o sitemap
    inteiro (``reread``), que inclui a que reprovava (#5921).
    """

    id = "search_soft404"
    description = "No storefront page of the sitemap is a soft 404 in Google Search Console."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 60.0
    BATCH, STATE_KEY = 13, "watchman:search_soft404:state"
    SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
    INSPECT = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"

    def run(self, context: CheckContext) -> CheckResult:
        import re
        from urllib.parse import urlsplit

        import requests
        from django.core.cache import cache

        from shopman.shop.adapters import catalog_projection_google as google
        from shopman.shop.services.storefront_links import storefront_base_url

        cfg, base = google._get_config(), storefront_base_url()
        if not (google._service_account(cfg) and base):
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="no Google service account or storefront URL")
        site = "sc-domain:" + (urlsplit(base).hostname or "").removeprefix("www.")
        state = cache.get(self.STATE_KEY)
        try:
            sitemap = requests.get(f"{base}/sitemap.xml", timeout=google._timeout(cfg))
            sitemap.raise_for_status()
            urls = list(dict.fromkeys(re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sitemap.text)))
            if not urls:
                raise RuntimeError("the sitemap has no page")
            token = google._access_token(cfg, scope=self.SCOPE)
        except Exception as exc:
            logger.warning("watchman.search_soft404 sitemap_or_token_failed error=%s", type(exc).__name__)
            return self._unknown(exc, site)
        if not state:
            state = {"next": 0, "soft404": [], "reread": [] if open_alert_evidence(self.id) is None else urls}
        start, reread = state["next"] % len(urls), set(state.get("reread") or []) & set(urls)
        batch, soft = (urls[start:] + urls[:start])[: self.BATCH], set(state["soft404"]) & set(urls)
        done, unread, error, slowest = 0, 0, None, 0.0
        for url in batch:
            left = context.remaining_seconds()
            if left < max(2 * slowest, 1):  # a próxima não cabe no prazo do Watchman: fica para a outra rodada
                break
            try:
                resp = requests.post(
                    self.INSPECT, json={"inspectionUrl": url, "siteUrl": site},
                    headers={"Authorization": f"Bearer {token}"}, timeout=min(google._timeout(cfg), left),
                )
                if resp.status_code >= 400:
                    raise RuntimeError(google._google_error(resp))
                index = (resp.json().get("inspectionResult") or {}).get("indexStatusResult") or {}
            except Exception as exc:
                logger.warning("watchman.search_soft404 inspection_failed error=%s", type(exc).__name__)
                error = exc  # o que o lote já leu fica; a próxima rodada recomeça desta URL
                break
            done, slowest = done + 1, max(slowest, left - context.remaining_seconds())
            fetch, coverage = index.get("pageFetchState"), str(index.get("coverageState") or "").lower()
            if not (fetch or coverage):  # resposta sem leitura não diz que a página ficou limpa
                unread += 1
                continue
            (soft.add if fetch == "SOFT_404" or "soft 404" in coverage else soft.discard)(url)
            reread.discard(url)
        cache.set(self.STATE_KEY, {"next": start + done, "soft404": sorted(soft), "reread": sorted(reread)}, None)
        evidence = {"soft404": sorted(soft), "count": len(soft), "inspected": done, "sitemap": len(urls)}
        if soft:
            return CheckResult(
                id=self.id, status=Status.FAIL, evidence=evidence,
                summary=f"{len(soft)} storefront page(s) are soft 404 in Google",
                remediation="Fix each page in evidence.soft404 and request indexing in Search Console URL Inspection.",
            )
        if error is not None or unread or not done:
            return self._unknown(
                error or RuntimeError(f"{unread} of {done} inspection(s) came back without a reading"), site
            )
        if reread:
            return CheckResult(
                id=self.id, status=Status.UNKNOWN, evidence={**evidence, "to_reread": len(reread)},
                summary=f"the cache was cleared with the alert open: {len(reread)} page(s) still to read again",
                remediation="Nothing to do: the check reads the whole sitemap again before it closes the alert.",
            )
        return CheckResult(id=self.id, status=Status.PASS, summary="no sitemap page is soft 404", evidence=evidence)

    def _unknown(self, exc: Exception, site: str) -> CheckResult:
        return CheckResult(
            id=self.id, status=Status.UNKNOWN, summary="Search Console did not answer the URL inspection",
            evidence={"error": str(exc)[:300], "site": site},
            remediation="Check that the service account is a user of the Search Console property.",
        )


class NcmIngestCheck:
    """A tabela oficial chega toda semana e se lê; versão retida espera uma pessoa (DEV-2026-1605).

    Lê o registro que a rotina deixou (``fiscal_sources``) e o banco: a rede é da rotina. O prazo vale para fonte fora
    do ar e para rotina parada, porque conta da última leitura boa.
    """

    id = "ncm_ingest"
    description = "The official NCM table is read every week and no version waits for a person."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0
    TABLE = "ncm"
    LIMIT_DAYS = 15

    def run(self, context: CheckContext) -> CheckResult:
        from django.utils import timezone

        from shopman.shop.services import fiscal_sources

        if not fiscal_sources.enabled():
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="only a deploy reads the official source")
        last, good = fiscal_sources.last_check(self.TABLE) or {}, fiscal_sources.last_good(self.TABLE)
        age = (timezone.localdate() - good).days
        where = ""
        if last.get("outcome") == "unreadable":
            where = f"A fonte respondeu num formato que não sei ler: {last.get('reason')}. "
        if held := self._held(last):
            # A conta é a desta leitura; a da linha é a da primeira vez que a versão chegou.
            counts = last.get("changes") or {kind: len(codes) for kind, codes in held.changes.items()}
            where += (f"Versão de {held.read_on:%d/%m/%Y} retida por mudar demais: {counts['gone']} códigos retirados, "
                     f"{counts['added']} novos e {counts['changed']} mudados.")
        if not where and age > self.LIMIT_DAYS:
            where = f"Última leitura boa: {good:%d/%m/%Y}. Motivo: {last.get('reason') or 'a rotina não rodou'}."
        evidence = {"last_good": good.isoformat(), "age_days": age, "limit_days": self.LIMIT_DAYS, "last": last}
        if not where:
            return CheckResult(id=self.id, status=Status.PASS, summary=f"the {self.TABLE} table is up to date", evidence=evidence)
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary=f"the {self.TABLE} table did not come in by itself",
            evidence={**evidence, "operator_where": where.strip()},
            remediation="Read the fiscal_sources.checked log; review a held version in Admin, Fiscal, Tabelas oficiais.",
        )

    def _held(self, last: dict):
        """A versão que espera uma pessoa. O banco responde também quando a última leitura falhou ou o cache se limpou."""
        from shopman.fiscalman.models import FiscalTableVersion
        from shopman.fiscalman.table_versions import in_use_since

        if last.get("outcome") not in {None, "suspect", "unreadable"}:
            return None  # a última leitura já resolveu
        held = FiscalTableVersion.objects.defer("content").filter(table=self.TABLE, status="suspect").order_by("-pk").first()
        return held if held and held.read_on >= in_use_since(self.TABLE) else None


class CestCheckedCheck(NcmIngestCheck):
    """O mesmo com o CEST, que a rotina lê no CONFAZ pelo leitor em São Paulo (``tools/cest-reader``)."""

    id = "cest_checked"
    description = "The CEST table is compared with the CONFAZ page and no version waits for a person."
    TABLE = "cest"
    LIMIT_DAYS = 45


class FiscalCodesCheck:
    """Nenhum produto à venda tem NCM ou CEST que a tabela em vigor não reconhece (DEV-2026-1605).

    Olha o estado, e não o momento da troca: pega a tabela nova, a vigência que chegou no dia e o cadastro errado, e
    fecha quando alguém corrige. O produto nunca muda sozinho.
    """

    id = "fiscal_codes"
    description = "Every product on sale has fiscal codes the tables in force recognize."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0  # só lê o banco: 23 ms com 600 produtos (24/12/2026)
    SHOWN = 8

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.fiscalman.classification import from_metadata
        from shopman.offerman.models import Product

        found = {}
        on_sale = Product.objects.available_for_sale().order_by("sku")
        for sku, name, metadata in on_sale.values_list("sku", "name", "metadata"):
            if warnings := from_metadata(metadata).warnings():
                found[sku] = (name, warnings)
        if not found:
            return CheckResult(id=self.id, status=Status.PASS, summary="every product on sale has codes in force")
        listed = ", ".join(f"{name} ({sku})" for sku, (name, _) in list(found.items())[: self.SHOWN])
        more = f" e mais {len(found) - self.SHOWN}" if len(found) > self.SHOWN else ""
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary=f"{len(found)} products on sale have fiscal codes out of the tables in force",
            evidence={"products": {sku: warnings for sku, (_, warnings) in found.items()},
                      "operator_where": f"Produtos: {listed}{more}."},
            remediation="Fix the fiscal code of each product in the Catalog; the warning there says what is wrong.",
        )
