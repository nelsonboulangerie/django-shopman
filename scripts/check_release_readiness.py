#!/usr/bin/env python
"""Shopman release/pilot readiness contract.

This script is intentionally stricter than a healthcheck and less expensive
than the full CI suite. It answers one operational question:

    "Can this tree move toward a real pilot, and what is still external?"

Local failures exit non-zero. External blockers (gateway credentials, physical
QA evidence, pre-prod URL) are reported honestly and only fail with
``--strict-external``. Profiles make the target explicit:

- ``pilot`` preserves the historical local+external report.
- ``alpha`` means a publicable technical staging for invited testers. Mock PIX
  may be intentional, but only with an explicit test path and hard production
  guardrails.
- ``production`` means real-money go-live. Test affordances and mock gateways
  are blockers.

``--read-only`` is the mode for the live target database (cutover preflight):
every check that is answered by pure reads still runs, plus runtime reads
(database connectivity, applied migrations, cache read); any check that
writes (the local gateway smoke creates fixtures under rollback) is reported
as ``skipped`` with the reason. Zero writes are enforced mechanically, not by
convention: every connection gets an ``execute_wrapper`` that raises
``ReadOnlyViolation`` before any statement that is not a read reaches the
database, and on PostgreSQL each check also runs inside a transaction opened
with ``SET TRANSACTION READ ONLY`` and rolled back (transaction scope, safe
behind PgBouncer in transaction mode).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from collections.abc import Callable
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, field
from functools import partial
from io import StringIO
from pathlib import Path
from typing import Literal

try:
    import fcntl
except ImportError:  # pragma: no cover - POSIX is the supported deploy target
    fcntl = None

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

Status = Literal["passed", "failed", "blocked_external", "warning", "skipped"]
ReadinessProfile = Literal["pilot", "alpha", "production"]

_NON_PRODUCTION_ENVIRONMENTS = {"development", "dev", "local", "staging", "alpha", "test"}
_PRODUCTION_ENVIRONMENTS = {"production", "prod", "live"}


@dataclass(frozen=True)
class ReadinessCheck:
    id: str
    title: str
    status: Status
    message: str
    details: dict[str, object] = field(default_factory=dict)

    @property
    def failed(self) -> bool:
        return self.status == "failed"

    @property
    def external_blocked(self) -> bool:
        return self.status == "blocked_external"

    def as_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "message": self.message,
        }
        if self.details:
            data["details"] = self.details
        return data


@dataclass(frozen=True)
class ReadinessReport:
    checks: tuple[ReadinessCheck, ...]
    strict_external: bool
    profile: ReadinessProfile = "pilot"
    read_only: bool = False

    @property
    def local_failed(self) -> bool:
        return any(check.failed for check in self.checks)

    @property
    def external_blocked(self) -> bool:
        return any(check.external_blocked for check in self.checks)

    @property
    def blocking(self) -> bool:
        return self.local_failed or (self.strict_external and self.external_blocked)

    @property
    def status(self) -> str:
        if self.local_failed:
            return "failed"
        if self.external_blocked:
            return "blocked_external" if self.strict_external else "passed_with_external_blockers"
        return "passed"

    @property
    def counts(self) -> dict[str, int]:
        statuses = ("passed", "failed", "blocked_external", "warning", "skipped")
        return {status: sum(1 for check in self.checks if check.status == status) for status in statuses}

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "profile": self.profile,
            "read_only": self.read_only,
            "strict_external": self.strict_external,
            "counts": self.counts,
            "checks": [check.as_dict() for check in self.checks],
        }


def setup_django() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

    import django

    previous_disable_level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        django.setup()
    finally:
        logging.disable(previous_disable_level)


@contextmanager
def _process_lock():
    """Serialize readiness runs that mutate local smoke data.

    The gateway smoke fixtures run inside rollback transactions, but two local
    readiness processes sharing SQLite can still collide on write locks. The
    lock is process-scoped and automatically released by the OS on exit.
    """
    if fcntl is None:
        yield
        return

    lock_path = Path(os.environ.get("SHOPMAN_RELEASE_READINESS_LOCK", "/tmp/shopman-release-readiness.lock"))
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


class ReadOnlyViolation(RuntimeError):
    """A statement that is not a read tried to reach the database in ``--read-only``."""


# Controle de transação não grava nada: abre, marca ponto e desfaz.
_TRANSACTION_CONTROL = {"BEGIN", "SAVEPOINT", "RELEASE", "ROLLBACK"}
# PRAGMA do SQLite que só consultam (os que a introspecção do Django usa).
_READ_PRAGMAS = {
    "compile_options",
    "database_list",
    "foreign_key_check",
    "foreign_key_list",
    "index_info",
    "index_list",
    "index_xinfo",
    "table_info",
    "table_xinfo",
}
# Dentro de um comando que começa lendo, o que ainda grava ou trava linha:
# CTE com INSERT/UPDATE/DELETE, SELECT ... INTO, FOR UPDATE/SHARE e sequências.
_WRITE_WORDS = re.compile(r"\b(INSERT|UPDATE|DELETE|MERGE|INTO|SHARE|NEXTVAL|SETVAL)\b", re.IGNORECASE)
_QUOTED = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`[^`]*`")
_SET_READ_ONLY = re.compile(r"^SET\s+TRANSACTION\s+READ\s+ONLY\s*;?$", re.IGNORECASE)


def is_read_statement(sql: str) -> bool:
    """True only for statements that cannot write; any unknown shape counts as a write."""
    text = _QUOTED.sub(" ", str(sql or "")).strip()
    if not text:
        return False
    keyword = text.split(None, 1)[0].upper()
    if keyword in _TRANSACTION_CONTROL or _SET_READ_ONLY.match(text):
        return True
    if keyword == "PRAGMA":
        name = re.match(r"PRAGMA\s+(?:\w+\.)?(\w+)\s*(\(|;|$)", text, re.IGNORECASE)
        return bool(name and name.group(1).lower() in _READ_PRAGMAS)
    if keyword == "EXPLAIN":
        rest = text.split(None, 1)[1] if " " in text else ""
        return not re.match(r"\(?\s*ANALY[SZ]E\b", rest, re.IGNORECASE) and is_read_statement(rest)
    if keyword in {"SELECT", "WITH", "SHOW"}:
        return not _WRITE_WORDS.search(text)
    return False


def _reject_writes(execute, sql, params, many, context):
    if not is_read_statement(sql):
        raise ReadOnlyViolation(f"--read-only recusou comando que não é leitura: {str(sql)[:200]}")
    return execute(sql, params, many, context)


@contextmanager
def read_only_database():
    """Install the write guard on every configured database connection."""
    from django.db import connections

    with ExitStack() as stack:
        for connection in connections.all():
            stack.enter_context(connection.execute_wrapper(_reject_writes))
        yield


@contextmanager
def _read_only_transaction():
    """Defense in depth on PostgreSQL: the server itself refuses writes.

    ``SET TRANSACTION`` vale só para a transação aberta aqui, que termina em
    rollback; não gruda na conexão de servidor, então é seguro atrás do
    PgBouncer em modo transaction. Se a conexão já está num bloco atômico
    (testes), o comando não pode mais ser o primeiro da transação e o guard do
    ``execute_wrapper`` continua sendo a trava.
    """
    from django.db import connections, transaction

    with ExitStack() as stack:
        for connection in connections.all():
            if connection.vendor != "postgresql" or connection.in_atomic_block:
                continue
            stack.enter_context(transaction.atomic(using=connection.alias))
            stack.callback(transaction.set_rollback, True, using=connection.alias)
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
        yield


def build_report(
    *,
    profile: ReadinessProfile = "pilot",
    strict_external: bool = False,
    manual_qa_evidence: str = "",
    preprod_url: str = "",
    read_only: bool = False,
) -> ReadinessReport:
    setup_django()
    strict_external = bool(strict_external or profile == "production")

    steps: list[Callable[[], ReadinessCheck | tuple[ReadinessCheck, ...]]] = [
        _django_system_check,
        partial(_profile_checks, profile),
        *((_database_connectivity_check, _applied_migrations_check, _cache_read_check) if read_only else ()),
        _migration_check,
        partial(_storefront_contact_check, read_only=read_only),
        _omotenashi_seed_check,
        partial(_preparation_shelf_life_review_check, profile=profile),
        partial(_public_copy_review_check, profile=profile),
        partial(_product_image_host_check, profile=profile),
        _rules_load_check,
        _gateway_smoke_skipped_check if read_only else _gateway_smoke_check,
        partial(_gateway_sandbox_check, profile=profile),
        partial(_manual_qa_check, manual_qa_evidence, profile=profile),
        partial(_preprod_check, preprod_url),
    ]

    checks: list[ReadinessCheck] = []
    with _suppress_operational_logs(), read_only_database() if read_only else nullcontext():
        for step in steps:
            try:
                with _read_only_transaction() if read_only else nullcontext():
                    result = step()
            except Exception as exc:  # noqa: BLE001 - um passo que quebra é falha local, não traceback
                result = _crashed_step_check(step, exc)
            checks.extend(result if isinstance(result, tuple) else (result,))
    return ReadinessReport(
        checks=tuple(checks),
        strict_external=strict_external,
        profile=profile,
        read_only=read_only,
    )


def _crashed_step_check(step: Callable, exc: Exception) -> ReadinessCheck:
    """O passo quebrou: vira linha ``failed`` com o motivo, e os demais seguem.

    Medido em 10/10/2026: numa worktree nova o SQLite nasce vazio e o primeiro
    check que consulta tabela derrubava o relatório inteiro com traceback, sem
    dizer nada dos outros. Banco sem tabela é a causa mais comum, e ganha a dica.
    """
    name = getattr(getattr(step, "func", step), "__name__", "") or "step"
    details: dict[str, object] = {}
    if "no such table" in str(exc) or "does not exist" in str(exc):
        details["hint"] = "Banco local sem as tabelas: rode `make migrate seed` antes (ou aponte DATABASE_URL)."
    return ReadinessCheck(
        id=f"readiness.{name.lstrip('_')}",
        title="Readiness step crashed",
        status="failed",
        message=f"{type(exc).__name__}: {exc}",
        details=details,
    )


@contextmanager
def _suppress_operational_logs():
    """Keep readiness output operator-readable while preserving check details."""
    previous_disable_level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous_disable_level)


def _profile_checks(profile: ReadinessProfile) -> tuple[ReadinessCheck, ...]:
    if profile == "alpha":
        return (_alpha_profile_check(),)
    if profile == "production":
        return (_production_profile_check(),)
    return ()


def _alpha_profile_check() -> ReadinessCheck:
    from django.conf import settings

    environment = _environment_name()
    adapters = _payment_adapters()
    mock_methods = _mock_payment_methods(adapters)
    allow_mock = bool(getattr(settings, "SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS", False))
    expose_mock_capture = bool(getattr(settings, "SHOPMAN_EXPOSE_MOCK_CAPTURE", False))
    mock_pix_auto_confirm = bool(getattr(settings, "SHOPMAN_MOCK_PIX_AUTO_CONFIRM", False))
    warnings: list[str] = []
    failures: list[str] = []

    if settings.DEBUG:
        failures.append("DJANGO_DEBUG=false")
    if environment in _PRODUCTION_ENVIRONMENTS:
        failures.append("SHOPMAN_ENVIRONMENT=staging")
    elif environment not in _NON_PRODUCTION_ENVIRONMENTS:
        warnings.append(f"SHOPMAN_ENVIRONMENT_desconhecido:{environment or '<empty>'}")

    if mock_methods and not allow_mock:
        failures.append("SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS=true")
    if "pix" in mock_methods and not (mock_pix_auto_confirm or expose_mock_capture):
        failures.append("SHOPMAN_MOCK_PIX_AUTO_CONFIRM=true_or_SHOPMAN_EXPOSE_MOCK_CAPTURE=true")

    if expose_mock_capture:
        warnings.append("SHOPMAN_EXPOSE_MOCK_CAPTURE=true")
    if mock_pix_auto_confirm:
        warnings.append("SHOPMAN_MOCK_PIX_AUTO_CONFIRM=true")
    if bool(getattr(settings, "SHOPMAN_STAGING_AUTOPILOT", False)):
        warnings.append("SHOPMAN_STAGING_AUTOPILOT=true")

    details = {
        "environment": environment,
        "mock_payment_methods": mock_methods,
        "test_affordances": warnings,
    }
    if failures:
        return ReadinessCheck(
            id="alpha.profile",
            title="Alpha technical profile",
            status="failed",
            message="Alpha técnico não está configurado de forma publicável.",
            details={**details, "missing_or_invalid": failures},
        )
    if warnings:
        return ReadinessCheck(
            id="alpha.profile",
            title="Alpha technical profile",
            status="warning",
            message="Alpha técnico está explícito, com affordances de teste que devem sair no go-live.",
            details=details,
        )
    return ReadinessCheck(
        id="alpha.profile",
        title="Alpha technical profile",
        status="passed",
        message="Alpha técnico sem affordances de teste expostas.",
        details=details,
    )


def _production_profile_check() -> ReadinessCheck:
    from django.conf import settings

    environment = _environment_name()
    adapters = _payment_adapters()
    failures: list[str] = []

    if settings.DEBUG:
        failures.append("DJANGO_DEBUG=false")
    if environment not in _PRODUCTION_ENVIRONMENTS:
        failures.append("SHOPMAN_ENVIRONMENT=production")
    if bool(getattr(settings, "SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS", False)):
        failures.append("remove_SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS")
    if bool(getattr(settings, "SHOPMAN_EXPOSE_MOCK_CAPTURE", False)):
        failures.append("remove_SHOPMAN_EXPOSE_MOCK_CAPTURE")
    if bool(getattr(settings, "SHOPMAN_MOCK_PIX_AUTO_CONFIRM", False)):
        failures.append("remove_SHOPMAN_MOCK_PIX_AUTO_CONFIRM")
    if bool(getattr(settings, "SHOPMAN_STAGING_AUTOPILOT", False)):
        failures.append("remove_SHOPMAN_STAGING_AUTOPILOT")

    mock_methods = _mock_payment_methods(adapters)
    if mock_methods:
        failures.append("real_payment_adapters_for_" + "_".join(mock_methods))

    details = {"environment": environment, "mock_payment_methods": mock_methods}
    if failures:
        return ReadinessCheck(
            id="production.profile",
            title="Production flip profile",
            status="failed",
            message="Produção ainda contém switches de alpha/staging.",
            details={**details, "remove_or_change": failures},
        )
    return ReadinessCheck(
        id="production.profile",
        title="Production flip profile",
        status="passed",
        message="Nenhum switch explícito de teste/staging está ligado para produção.",
        details=details,
    )


def _environment_name() -> str:
    from django.conf import settings

    return str(getattr(settings, "SHOPMAN_ENVIRONMENT", "") or "").strip().lower()


def _payment_adapters() -> dict:
    from django.conf import settings

    return dict(getattr(settings, "SHOPMAN_PAYMENT_ADAPTERS", {}) or {})


def _mock_payment_methods(adapters: dict) -> list[str]:
    return [
        method
        for method in ("pix", "card")
        if "payment_mock" in str(adapters.get(method) or "")
    ]


def _django_system_check() -> ReadinessCheck:
    from django.core.management import call_command

    try:
        output = StringIO()
        call_command("check", deploy=True, stdout=output, stderr=output, verbosity=0)
    except Exception as exc:  # noqa: BLE001 - readiness must report every local blocker
        return ReadinessCheck(
            id="django.check",
            title="Django system checks",
            status="failed",
            message=f"{type(exc).__name__}: {exc}",
        )
    return ReadinessCheck(
        id="django.check",
        title="Django system checks",
        status="passed",
        message="Deploy system checks passed.",
    )


def _migration_check() -> ReadinessCheck:
    from django.core.management import call_command

    try:
        output = StringIO()
        call_command("makemigrations", check=True, dry_run=True, stdout=output, stderr=output, verbosity=0)
    except Exception as exc:  # noqa: BLE001 - uncommitted migrations block release
        return ReadinessCheck(
            id="django.migrations",
            title="Migrations committed",
            status="failed",
            message=f"{type(exc).__name__}: {exc}",
        )
    return ReadinessCheck(
        id="django.migrations",
        title="Migrations committed",
        status="passed",
        message="No model changes without migrations.",
    )


def _storefront_contact_check(*, read_only: bool = False) -> ReadinessCheck:
    from shopman.shop.models import Shop

    # ``Shop.load()`` aquece o cache (cache.set); em --read-only lê só o banco.
    shop = Shop.objects.order_by("pk").first() if read_only else (Shop.load() or Shop.objects.order_by("pk").first())
    if not shop:
        return ReadinessCheck(
            id="storefront.contact",
            title="Storefront public contact",
            status="blocked_external",
            message="Shop contact is not configured.",
            details={"expected": "Run python manage.py configure_shop_contact --phone 554333231997."},
        )

    whatsapp_url = (shop.whatsapp_url or "").strip()
    if not whatsapp_url:
        return ReadinessCheck(
            id="storefront.contact",
            title="Storefront public contact",
            status="blocked_external",
            message="Storefront WhatsApp URL is missing.",
            details={"expected": "Set Shop.phone or Shop.social_links via configure_shop_contact."},
        )

    return ReadinessCheck(
        id="storefront.contact",
        title="Storefront public contact",
        status="passed",
        message="Storefront WhatsApp contact is configured.",
        details={"whatsapp_url": whatsapp_url},
    )


def _rules_load_check() -> ReadinessCheck:
    """Toda RuleConfig HABILITADA precisa carregar.

    O contrato do load é estrito (chave órfã = regra não carrega — decisão do
    Pablo, 2026-08-13); este check é a metade barulhenta: regra de dinheiro ou
    guarda que não carrega fica VERMELHA aqui em vez de sumir num WARNING de
    log, como no incidente `da69c714`. Alcance honesto: só enxerga o banco em
    que roda — no CI o seed é fresco, então rename-sem-migração aparece onde o
    dado velho mora (staging/prod) e na coluna "carrega?" do Admin.
    """
    try:
        from shopman.shop.models import RuleConfig
        from shopman.shop.rules.engine import load_rule

        broken: list[dict] = []
        total = 0
        for rc in RuleConfig.objects.filter(enabled=True):
            total += 1
            try:
                load_rule(rc)
            except Exception as exc:  # noqa: BLE001 - o motivo vai no relatório
                broken.append({"ref": rc.ref, "error": f"{type(exc).__name__}: {exc}"})
    except Exception as exc:  # noqa: BLE001 - readiness must report every local blocker
        return ReadinessCheck(
            id="rules.load",
            title="RuleConfig load contract",
            status="failed",
            message=f"{type(exc).__name__}: {exc}",
        )

    if broken:
        return ReadinessCheck(
            id="rules.load",
            title="RuleConfig load contract",
            status="failed",
            message=f"{len(broken)} enabled rule(s) do not load.",
            details={"broken": broken, "total_enabled": total},
        )
    return ReadinessCheck(
        id="rules.load",
        title="RuleConfig load contract",
        status="passed",
        message=f"{total} enabled rule(s) load cleanly.",
        details={"total_enabled": total},
    )


def _omotenashi_seed_check() -> ReadinessCheck:
    from shopman.backstage.services.omotenashi_qa import build_omotenashi_qa_report

    try:
        report = build_omotenashi_qa_report()
    except Exception as exc:  # noqa: BLE001
        return ReadinessCheck(
            id="omotenashi.seed",
            title="Omotenashi QA seed matrix",
            status="failed",
            message=f"{type(exc).__name__}: {exc}",
        )

    details = report.as_dict().get("counts", {})
    if report.blocking:
        missing = [check.id for check in report.checks if check.status == "missing"]
        return ReadinessCheck(
            id="omotenashi.seed",
            title="Omotenashi QA seed matrix",
            status="failed",
            message="Seed does not cover every canonical Omotenashi scenario.",
            details={"counts": details, "missing": missing},
        )
    return ReadinessCheck(
        id="omotenashi.seed",
        title="Omotenashi QA seed matrix",
        status="passed",
        message=f"{report.ready_count}/{len(report.checks)} scenarios ready.",
        details={"counts": details},
    )


def _preparation_shelf_life_review_check(*, profile: ReadinessProfile) -> ReadinessCheck:
    """Example expiry periods may support alpha, but can never cross go-live."""
    from shopman.craftsman.models import Recipe

    pending: list[dict[str, object]] = []
    reviewed = 0
    for recipe in Recipe.objects.filter(is_active=True).only("ref", "name", "meta"):
        meta = dict(recipe.meta or {})
        if meta.get("output_unit") != "kg":
            continue
        days = meta.get("shelf_life_days")
        valid_review = bool(
            days not in (None, "")
            and str(meta.get("shelf_life_reviewed_days")) == str(days)
            and meta.get("shelf_life_reviewed_by")
            and meta.get("shelf_life_reviewed_at")
        )
        if valid_review:
            reviewed += 1
            continue
        pending.append(
            {
                "ref": recipe.ref,
                "name": recipe.name,
                "days": days,
                "source": meta.get("shelf_life_source") or "not_declared",
            }
        )

    if pending:
        return ReadinessCheck(
            id="production.preparation_shelf_life_review",
            title="Preparation shelf-life review",
            status="failed" if profile == "production" else "warning",
            message=(
                f"{len(pending)} validade(s) de preparo ainda exigem revisão no Admin antes do go-live."
            ),
            details={"pending": pending, "reviewed": reviewed},
        )
    return ReadinessCheck(
        id="production.preparation_shelf_life_review",
        title="Preparation shelf-life review",
        status="passed",
        message=f"{reviewed} validade(s) de preparo revisadas e assinadas.",
        details={"reviewed": reviewed},
    )


def _product_image_host_check(*, profile: ReadinessProfile, image_base: str | None = None) -> ReadinessCheck:
    """Toda foto de produto mora no host dedicado de imagens, nunca no host de um site.

    A foto quebrou duas vezes porque morava no host de um site que mudou de lugar
    (`menu.` em 01/09, `www.` em 17/09/2026). O host dedicado vem de
    SHOPMAN_PRODUCT_IMAGE_BASE; foto fora dele (host de site, placeholder externo)
    avisa no alpha e reprova no go-live.
    """
    from urllib.parse import urlparse

    from shopman.offerman.models import Product

    base = (image_base if image_base is not None else os.environ.get("SHOPMAN_PRODUCT_IMAGE_BASE", "")).strip()
    media_host = (urlparse(base).hostname or "").lower()
    if not media_host:
        return ReadinessCheck(
            id="catalog.product_image_host",
            title="Product image host",
            status="failed" if profile == "production" else "warning",
            message="SHOPMAN_PRODUCT_IMAGE_BASE não está configurada: não há host dedicado de fotos.",
        )

    outside: dict[str, list[str]] = {}
    for sku, image_url, metadata in Product.objects.values_list("sku", "image_url", "metadata"):
        gallery = (metadata or {}).get("gallery") if isinstance(metadata, dict) else None
        for url in [image_url, *(gallery if isinstance(gallery, list) else [])]:
            host = (urlparse(str(url or "")).hostname or "").lower()
            if host and host != media_host:
                outside.setdefault(host, [])
                if sku not in outside[host]:
                    outside[host].append(sku)

    if outside:
        return ReadinessCheck(
            id="catalog.product_image_host",
            title="Product image host",
            status="failed" if profile == "production" else "warning",
            message=(
                f"Fotos de produto fora do host dedicado {media_host}: "
                + ", ".join(f"{host} ({len(skus)})" for host, skus in sorted(outside.items()))
            ),
            details={"media_host": media_host, "outside": {host: sorted(skus)[:20] for host, skus in outside.items()}},
        )
    return ReadinessCheck(
        id="catalog.product_image_host",
        title="Product image host",
        status="passed",
        message=f"Todas as fotos de produto moram em {media_host}.",
        details={"media_host": media_host},
    )


def _public_copy_review_check(*, profile: ReadinessProfile, review=None) -> ReadinessCheck:
    """FAQ, copy de busca, horário e sitemap: aval do dono antes do go-live (17/09/2026)."""
    from config.public_copy_review import PUBLIC_COPY_REVIEW, pending_items

    items = PUBLIC_COPY_REVIEW if review is None else review
    pending = pending_items(items)
    if pending:
        return ReadinessCheck(
            id="production.public_copy_review",
            title="Public copy review",
            status="failed" if profile == "production" else "warning",
            message=(
                f"{len(pending)} item(ns) de copy pública, FAQ ou sitemap ainda sem o aval do dono "
                "(config/public_copy_review.py)."
            ),
            details={"pending": [{"id": item["id"], "title": item["title"]} for item in pending]},
        )
    return ReadinessCheck(
        id="production.public_copy_review",
        title="Public copy review",
        status="passed",
        message=f"{len(items)} item(ns) de copy pública aprovados e assinados.",
        details={"approved": [item["id"] for item in items]},
    )


def _database_connectivity_check() -> ReadinessCheck:
    """Cada banco configurado responde a um SELECT (só em --read-only, no alvo)."""
    from django.db import connections

    reached: list[str] = []
    try:
        for connection in connections.all():
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            reached.append(f"{connection.alias}:{connection.vendor}")
    except Exception as exc:  # noqa: BLE001 - readiness must report every local blocker
        return ReadinessCheck(
            id="database.connectivity",
            title="Database connectivity",
            status="failed",
            message=f"{type(exc).__name__}: {exc}",
            details={"reached": reached},
        )
    return ReadinessCheck(
        id="database.connectivity",
        title="Database connectivity",
        status="passed",
        message="Banco respondeu a SELECT 1.",
        details={"reached": reached},
    )


def _applied_migrations_check() -> ReadinessCheck:
    """Plano de migrations sem aplicar: lê ``django_migrations`` e compara com o código."""
    from django.db import connections
    from django.db.migrations.executor import MigrationExecutor

    pending: dict[str, list[str]] = {}
    try:
        for connection in connections.all():
            executor = MigrationExecutor(connection)
            plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
            if plan:
                pending[connection.alias] = [f"{migration.app_label}.{migration.name}" for migration, _ in plan]
    except Exception as exc:  # noqa: BLE001 - readiness must report every local blocker
        return ReadinessCheck(
            id="django.migrations_applied",
            title="Migrations applied",
            status="failed",
            message=f"{type(exc).__name__}: {exc}",
        )
    if pending:
        total = sum(len(names) for names in pending.values())
        return ReadinessCheck(
            id="django.migrations_applied",
            title="Migrations applied",
            status="failed",
            message=f"{total} migration(s) do código ainda não aplicada(s) no banco.",
            details={"pending": {alias: names[:50] for alias, names in pending.items()}},
        )
    return ReadinessCheck(
        id="django.migrations_applied",
        title="Migrations applied",
        status="passed",
        message="Todas as migrations do código estão aplicadas no banco.",
    )


def _cache_read_check() -> ReadinessCheck:
    """O cache responde a uma leitura (``get`` de chave inexistente, nada é gravado)."""
    from django.core.cache import caches

    reached: list[str] = []
    try:
        for alias in caches:
            caches[alias].get("shopman:release-readiness:read-only-probe")
            reached.append(alias)
    except Exception as exc:  # noqa: BLE001 - readiness must report every local blocker
        return ReadinessCheck(
            id="cache.read",
            title="Cache read",
            status="failed",
            message=f"{type(exc).__name__}: {exc}",
            details={"reached": reached},
        )
    return ReadinessCheck(
        id="cache.read",
        title="Cache read",
        status="passed",
        message="Cache respondeu a uma leitura.",
        details={"reached": reached},
    )


def _gateway_smoke_skipped_check() -> ReadinessCheck:
    return ReadinessCheck(
        id="gateways.local",
        title="Local gateway smoke",
        status="skipped",
        message=(
            "Pulado em --read-only: o smoke local cria canal, produto, pedido e webhooks "
            "(get_or_create e save) dentro de transação com rollback, e isso é escrita no banco alvo."
        ),
        details={"run_instead": "make smoke-gateways no CI ou num clone descartável do banco."},
    )


def _gateway_smoke_check() -> ReadinessCheck:
    from shopman.backstage.services.gateway_smoke import run_gateway_smoke

    try:
        report = run_gateway_smoke(
            include_local=True,
            include_sandbox_readiness=False,
            require_sandbox=False,
            rollback=True,
        )
    except Exception as exc:  # noqa: BLE001
        return ReadinessCheck(
            id="gateways.local",
            title="Local gateway smoke",
            status="failed",
            message=f"{type(exc).__name__}: {exc}",
        )

    failed = [check.as_dict() for check in report.checks if check.is_failure]
    if failed:
        return ReadinessCheck(
            id="gateways.local",
            title="Local gateway smoke",
            status="failed",
            message="At least one local gateway fixture failed.",
            details={"counts": report.counts, "failed": failed},
        )
    return ReadinessCheck(
        id="gateways.local",
        title="Local gateway smoke",
        status="passed",
        message="EFI, Stripe and iFood local contracts passed with rollback.",
        details={"counts": report.counts, "rolled_back": report.rolled_back},
    )


def _gateway_sandbox_check(*, profile: ReadinessProfile = "pilot") -> ReadinessCheck:
    from shopman.backstage.services.gateway_smoke import run_gateway_smoke

    try:
        report = run_gateway_smoke(
            include_local=False,
            include_sandbox_readiness=True,
            require_sandbox=False,
            rollback=True,
            readiness_mode="runtime" if profile == "production" else "staging",
        )
    except Exception as exc:  # noqa: BLE001
        return ReadinessCheck(
            id="gateways.sandbox",
            title="Gateway sandbox/staging readiness",
            status="failed",
            message=f"{type(exc).__name__}: {exc}",
        )

    blocked = []
    alpha_waived = []
    for check in report.checks:
        if check.is_blocked and _alpha_waives_gateway_blocker(profile, check):
            alpha_waived.append(check.as_dict())
        elif check.is_blocked:
            blocked.append(check.as_dict())
    failed = [check.as_dict() for check in report.checks if check.is_failure]
    if failed:
        return ReadinessCheck(
            id="gateways.sandbox",
            title="Gateway sandbox/staging readiness",
            status="failed",
            message="Sandbox readiness check failed unexpectedly.",
            details={"counts": report.counts, "failed": failed},
        )
    if blocked:
        return ReadinessCheck(
            id="gateways.sandbox",
            title="Gateway sandbox/staging readiness",
            status="blocked_external",
            message="Requires real sandbox/staging credentials before production traffic.",
            details={"counts": report.counts, "blocked": blocked, "alpha_waived": alpha_waived},
        )
    if alpha_waived:
        return ReadinessCheck(
            id="gateways.sandbox",
            title="Gateway sandbox/staging readiness",
            status="warning",
            message="Alpha técnico usa simulação/fallback explícitos para alguns provedores externos.",
            details={"counts": report.counts, "alpha_waived": alpha_waived},
        )
    return ReadinessCheck(
        id="gateways.sandbox",
        title="Gateway sandbox/staging readiness",
        status="passed",
        message="Sandbox/staging gateway configuration is ready to exercise.",
        details={"counts": report.counts},
    )


def _alpha_waives_gateway_blocker(profile: ReadinessProfile, check) -> bool:
    if profile != "alpha":
        return False

    from django.conf import settings

    adapters = _payment_adapters()
    allow_mock = bool(getattr(settings, "SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS", False))
    if check.provider == "efi":
        return allow_mock and "payment_mock" in str(adapters.get("pix") or "")
    if check.provider == "stripe":
        return allow_mock and "payment_mock" in str(adapters.get("card") or "")
    if check.provider == "manychat":
        sender = str((getattr(settings, "DOORMAN", {}) or {}).get("MESSAGE_SENDER_CLASS") or "")
        return sender.endswith(("LogSender", "ConsoleSender"))
    return False


def _manual_qa_check(evidence_path: str, *, profile: ReadinessProfile = "pilot") -> ReadinessCheck:
    evidence = (evidence_path or os.environ.get("SHOPMAN_MANUAL_QA_EVIDENCE", "")).strip()
    if evidence and Path(evidence).expanduser().exists():
        path = Path(evidence).expanduser()
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            content = path.read_text(encoding="utf-8", errors="ignore")
        if "manual_qa_status: passed" not in content:
            if profile == "alpha":
                return ReadinessCheck(
                    id="omotenashi.manual",
                    title="Physical/staging Omotenashi QA evidence",
                    status="warning",
                    message="Manual QA evidence exists but is still pending for the alpha tester window.",
                    details={"evidence": str(path), "expected": "Set manual_qa_status: passed before production."},
                )
            return ReadinessCheck(
                id="omotenashi.manual",
                title="Physical/staging Omotenashi QA evidence",
                status="blocked_external",
                message="Manual QA evidence exists but is not marked as passed.",
                details={"expected": "Add manual_qa_status: passed after completing the device/staging checklist."},
            )
        return ReadinessCheck(
            id="omotenashi.manual",
            title="Physical/staging Omotenashi QA evidence",
            status="passed",
            message="Manual QA evidence file exists.",
                details={"evidence": str(path)},
            )
    if profile == "alpha":
        return ReadinessCheck(
            id="omotenashi.manual",
            title="Physical/staging Omotenashi QA evidence",
            status="warning",
            message="Manual QA evidence is expected during the invited alpha tester window.",
            details={"expected": "Use docs/runbooks/manual-qa-evidence-template.md during the alpha wave."},
        )
    return ReadinessCheck(
        id="omotenashi.manual",
        title="Physical/staging Omotenashi QA evidence",
        status="blocked_external",
        message="Needs a human/device or staging evidence file before real release.",
        details={"expected": "Set SHOPMAN_MANUAL_QA_EVIDENCE=/path/to/report.md or pass --manual-qa-evidence."},
    )


def _preprod_check(preprod_url: str) -> ReadinessCheck:
    url = (preprod_url or os.environ.get("SHOPMAN_PREPROD_URL", "")).strip()
    if url:
        return ReadinessCheck(
            id="preprod.environment",
            title="Pre-prod environment",
            status="passed",
            message="Pre-prod URL is declared for release playbook execution.",
            details={"url": url},
        )
    return ReadinessCheck(
        id="preprod.environment",
        title="Pre-prod environment",
        status="blocked_external",
        message="Needs real pre-prod/staging URL, secrets and provider configuration.",
        details={"expected": "Set SHOPMAN_PREPROD_URL=https://staging.example.com for strict release checks."},
    )


def print_human(report: ReadinessReport) -> None:
    mode = ",read-only" if report.read_only else ""
    print(f"release-readiness[{report.profile}{mode}]: {report.status}")
    print(
        "counts: "
        f"passed={report.counts['passed']} failed={report.counts['failed']} "
        f"blocked_external={report.counts['blocked_external']} warning={report.counts['warning']} "
        f"skipped={report.counts['skipped']}"
    )
    for check in report.checks:
        marker = {
            "passed": "OK",
            "failed": "FAIL",
            "blocked_external": "BLOCKED",
            "warning": "WARN",
            "skipped": "SKIP",
        }[check.status]
        print(f"- [{marker}] {check.id}: {check.message}")
        if check.details:
            print(f"  details={json.dumps(check.details, ensure_ascii=False, sort_keys=True)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check Shopman release/pilot readiness.")
    parser.add_argument(
        "--profile",
        choices=("pilot", "alpha", "production"),
        default=os.environ.get("SHOPMAN_READINESS_PROFILE", "pilot"),
        help="Readiness contract to apply: pilot, alpha technical staging, or production go-live.",
    )
    parser.add_argument("--strict-external", action="store_true", help="Fail when external readiness is blocked.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    parser.add_argument("--manual-qa-evidence", default="", help="Path to a physical/staging QA evidence report.")
    parser.add_argument("--preprod-url", default="", help="Staging/pre-prod URL declared for release playbook.")
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="Zero writes: skip checks that write (local gateway smoke) and refuse any non-read SQL.",
    )
    parser.add_argument(
        "--target",
        action="store_true",
        help=(
            "Read the TARGET instead of this tree: live App Platform spec (doctl, read-only) "
            "plus /health/ and /ready/. Always the production contract, always strict."
        ),
    )
    parser.add_argument("--target-app", default=os.environ.get("SHOPMAN_TARGET_APP", ""), help="App name or UUID.")
    parser.add_argument("--target-spec", default="", help="Already-downloaded live spec (skips doctl).")
    parser.add_argument("--target-url", default=os.environ.get("SHOPMAN_TARGET_URL", ""), help="API base URL.")
    parser.add_argument("--doctl-context", default=os.environ.get("SHOPMAN_DOCTL_CONTEXT", ""), help="doctl context.")
    parser.add_argument(
        "--target-baseline",
        default="",
        help="Spec saved before the cutover edit: proves each production secret was replaced (ciphertext changed).",
    )
    parser.add_argument(
        "--target-canais",
        default="",
        help="Channels opening in this cutover, comma separated (default: pdv). Keys of the others are only listed.",
    )
    args = parser.parse_args(argv)
    if args.target:
        return _main_target(args)
    strict_external = bool(args.strict_external or args.profile == "production")

    # O lock só serializa os smokes que gravam; em --read-only não há o que serializar.
    with nullcontext() if args.read_only else _process_lock():
        report = build_report(
            profile=args.profile,
            strict_external=strict_external,
            manual_qa_evidence=args.manual_qa_evidence,
            preprod_url=args.preprod_url,
            read_only=args.read_only,
        )
    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, sort_keys=True, indent=2))
    else:
        print_human(report)
    return 1 if report.blocking else 0


def _main_target(args) -> int:
    """Modo alvo: nada de Django, banco ou settings locais; só o spec vivo e as sondas."""
    from scripts import release_readiness_target as target

    try:
        canais = target.delta.parse_canais(args.target_canais) if args.target_canais else target.delta.CANAIS_DA_ABERTURA
        if args.target_spec:
            spec, source = target.load_spec_file(args.target_spec), args.target_spec
        else:
            app = args.target_app or target.DEFAULT_APP_NAME
            spec = target.fetch_live_spec(app=app, context=args.doctl_context or None)
            source = f"doctl apps spec get {app}"
        baseline = target.load_spec_file(args.target_baseline) if args.target_baseline else None
    except Exception as exc:  # noqa: BLE001 - leitura do alvo falhou: o gate não pode passar
        report = ReadinessReport(
            checks=(
                ReadinessCheck(
                    id="target.spec",
                    title="Target spec read",
                    status="failed",
                    message=f"Não consegui ler o spec do alvo: {exc}",
                ),
            ),
            strict_external=True,
            profile="production",
            read_only=True,
        )
    else:
        report = target.build_target_report(
            spec,
            base_url=args.target_url or target.DEFAULT_TARGET_URL,
            source=source,
            baseline_spec=baseline,
            read_pool=lambda cluster, pool: target.read_db_pool(cluster, pool, context=args.doctl_context or None),
            doctl_context=args.doctl_context or None,
            canais=canais,
        )
    if args.json:
        print(json.dumps({**report.as_dict(), "target": True}, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        print("alvo: spec vivo + sondas públicas (nada local é medido)")
        print_human(report)
    return 1 if report.blocking else 0


if __name__ == "__main__":
    raise SystemExit(main())
