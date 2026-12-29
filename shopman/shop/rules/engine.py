"""
Rules engine — loads, caches, and registers active RuleConfigs.

## Governance model — two layers, intentionally separate

**Handlers** (static, boot-time):
    Registered once in `setup.register_all()` at `AppConfig.ready()`. These are
    the directive processors (NotificationSendHandler, ConfirmationTimeoutHandler,
    etc.) that wire the lifecycle together. They never change at runtime.

**Rules** (dynamic, DB-driven):
    `RuleConfig` rows in the database configure validators and pricing modifiers.
    Operators can toggle rules, set params, and restrict to channels — all without
    a deploy. `register_active_rules()` loads them at boot and the cache is
    invalidated on every `RuleConfig` save/delete.

The split is intentional: handlers express *how the system works*; rules express
*how the business behaves*. Changing a rule is an operational action; changing a
handler is a code change.
"""

from __future__ import annotations

import importlib
import logging
import threading

from django.core.cache import cache
from django.db import OperationalError, ProgrammingError

logger = logging.getLogger(__name__)

CACHE_KEY = "shopman_rules"
CACHE_TIMEOUT = 60 * 60  # 1 hour (invalidated on save)
_boot_lock = threading.Lock()
_bootstrapped = False


def get_active_rules(channel=None, stage=None):
    """Return active RuleConfigs, optionally filtered by channel and stage.

    Uses Django cache, invalidated by post_save signal on RuleConfig. Cache
    fora: as regras vêm do banco (``shop.cache.read_through``).
    """
    from shopman.shop.cache import read_through
    from shopman.shop.models import RuleConfig

    rules = read_through(
        CACHE_KEY,
        lambda: list(RuleConfig.objects.filter(enabled=True).prefetch_related("channels").order_by("priority")),
        CACHE_TIMEOUT,
    )

    if channel is not None:
        rules = [
            r for r in rules
            if not r.channels.exists() or r.channels.filter(pk=channel.pk).exists()
        ]

    if stage is not None:
        filtered = []
        for r in rules:
            rule_cls = _import_rule_class(r.rule_path)
            if rule_cls is not None and getattr(rule_cls, "rule_type", None) == stage:
                filtered.append(r)
        rules = filtered

    return rules


def get_rule_params(ref: str) -> dict:
    """Return params dict for the active RuleConfig with `ref`.

    Uses the same 1-hour in-process cache as ``get_active_rules()``.
    Returns ``{}`` if the rule is not found or DB is unavailable.
    """
    try:
        for rc in get_active_rules():
            if rc.ref == ref:
                return rc.params or {}
    except Exception:  # silêncio-deliberado: leitura de params falha fechada ({}), como diz a docstring
        logger.debug("rules.engine: could not load params for rule=%s", ref, exc_info=True)
    return {}


def get_channel_rule_params(ref: str, channel_ref: str | None) -> dict | None:
    """Return params for an *enabled* RuleConfig ``ref`` applicable to ``channel_ref``.

    This is the rule-driven execution gate for pricing modifiers: a modifier
    calls it with its own ``ref`` and the channel being priced. The return
    distinguishes three cases:

    - ``dict`` — the rule is enabled and applies here; use these params.
    - ``None`` — no enabled rule for this channel; the modifier must **skip**.

    A rule with no ``channels`` applies everywhere — unless its class declares
    ``channels_required`` (a Hora da Xepa): then no channel means nowhere.
    Otherwise it applies only to the listed channels (matched by ``Channel.ref``).
    The channels are prefetched by ``get_active_rules()`` so this adds no
    per-call query. Returns ``None`` on any DB error (fail-closed: no rule, no
    discount).
    """
    try:
        for rc in get_active_rules():
            if rc.ref != ref:
                continue
            channels = list(rc.channels.all())
            if not channels:
                rule_cls = _import_rule_class(rc.rule_path)
                if getattr(rule_cls, "channels_required", False):
                    return None
                return rc.params or {}
            if channel_ref and any(c.ref == channel_ref for c in channels):
                return rc.params or {}
            return None
    except Exception:  # silêncio-deliberado: falha fechada (sem regra, sem desconto), como diz a docstring
        logger.debug("rules.engine: channel rule lookup failed for rule=%s", ref, exc_info=True)
    return None


def load_rule(rule_config):
    """Import and instantiate a rule class from rule_config.rule_path.

    Passes rule_config.params as kwargs to the constructor. Chave que a classe
    não conhece é FATAL, com erro nomeado: a regra roda exatamente como
    configurada ou não roda — o sistema nunca inventa uma configuração de
    fallback (decisão do Pablo, reafirmada em 2026-08-13; o conserto de rename
    é migração de dados, ver 0010).

    O que o incidente `da69c714` ensinou não foi "afrouxar o load": foi que a
    morte era MUDA. O barulho mora em quem alcança o dado: o check
    ``rules.load`` do release-readiness (CI/staging) e a coluna "carrega?" no
    Admin de RuleConfig.

    Defense-in-depth: re-checks the whitelist even if the row bypassed clean()
    (e.g. raw SQL insert or fixture load). The primary gate is RuleConfig.clean().
    """
    import inspect

    from django.conf import settings

    allowed_prefixes = getattr(
        settings,
        "SHOPMAN_RULES_ALLOWED_MODULE_PREFIXES",
        ["shopman.shop.rules.", "shopman.shop.modifiers."],
    )
    if not any(rule_config.rule_path.startswith(p) for p in allowed_prefixes):
        raise ValueError(
            f"rule_path '{rule_config.rule_path}' is not in the allowed modules whitelist "
            f"(SHOPMAN_RULES_ALLOWED_MODULE_PREFIXES). Refusing to import."
        )

    cls = _import_rule_class(rule_config.rule_path)
    if cls is None:
        raise ImportError(f"Cannot import rule: {rule_config.rule_path}")

    params = dict(rule_config.params or {})
    signature = inspect.signature(cls.__init__)
    accepts_kwargs = any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in signature.parameters.values()
    )
    if params and not accepts_kwargs:
        known = set(signature.parameters) - {"self"}
        unknown = sorted(set(params) - known)
        if unknown:
            # ValueError, não TypeError cru: o _safe_load loga esta mensagem
            # concisa (sem traceback) e o readiness/Admin a exibem por extenso.
            raise ValueError(
                f"parâmetro(s) desconhecido(s) {unknown} em params: a regra NÃO "
                f"carrega. Provável rename de parâmetro sem migrar "
                f"RuleConfig.params (rename exige migração de dados; ver 0010)."
            )
    return cls(**params)


def register_active_rules():
    """Register active validator rules in the orderman registry.

    Called at boot (apps.py ready), AFTER channels.setup.register_all().

    For R5, only registers VALIDATORS (BusinessHours, MinimumOrder) that are
    not registered anywhere else. Pricing modifiers continue to be registered
    via channels.setup — R8 will migrate everything.
    """
    from shopman.orderman import registry

    from shopman.shop.models import RuleConfig

    active = RuleConfig.objects.filter(enabled=True).order_by("priority")

    registered_validator_codes = {v.code for v in registry.get_validators()}

    for rc in active:
        rule = _safe_load(rc)
        if rule is None:
            continue

        if getattr(rule, "rule_type", None) != "validator":
            continue

        if rule.code in registered_validator_codes:
            continue

        try:
            registry.register_validator(rule)
            registered_validator_codes.add(rule.code)
            logger.info("rules.engine: Registered validator %s", rule.code)
        except TypeError:
            logger.warning("rules.engine: %s does not satisfy Validator protocol", rc.rule_path)


def bootstrap_active_rules() -> None:
    """Register DB-driven validators once, after the DB connection is ready."""
    global _bootstrapped

    if _bootstrapped:
        return

    acquired = _boot_lock.acquire(blocking=False)
    if not acquired:
        logger.debug("rules.engine: bootstrap already in progress; skipping reentrant call.")
        return

    try:
        if _bootstrapped:
            return
        try:
            register_active_rules()
            _bootstrapped = True
        except (OperationalError, ProgrammingError):  # silêncio-deliberado: tabela ainda não migrada, o bootstrap tenta de novo
            logger.debug("rules.engine: rules table not ready yet; bootstrap deferred.")
        except Exception:  # silêncio-deliberado: bootstrap adiado, a próxima chamada tenta de novo
            logger.debug("rules.engine: deferred bootstrap failed; will retry later.", exc_info=True)
    finally:
        _boot_lock.release()


def invalidate_rules_cache(sender, **kwargs):
    """Signal handler — invalidate rules cache on RuleConfig save/delete."""
    cache.delete(CACHE_KEY)


def forget_rules_cache() -> None:
    """Esquece as regras em cache. **Toda migração de dados que mexe em
    ``RuleConfig`` precisa chamar isto no fim.**

    O cache é invalidado por ``post_save``/``post_delete`` do model — e migração
    de dados não passa por lá: ela usa o model histórico e escreve por
    ``.update()``/``bulk_create``, que não disparam signal nenhum. O resultado é
    silencioso e leva uma hora para passar: o banco tem a regra nova, o Redis
    responde a antiga, e a regra "não funciona" sem nada no log.

    Aconteceu em 04/09/2026 com a ``0031``, que ligou ``suggestion.substitute``
    por ``.update()``: no alpha, doce continuou aceitando substituto salgado
    porque ``get_rule_params`` lia um cache de antes da migração.
    """
    cache.delete(CACHE_KEY)


def _import_rule_class(dotted_path):
    """Import a rule class from a dotted path. Returns None on failure."""
    try:
        module_path, class_name = dotted_path.rsplit(".", 1)
        module = importlib.import_module(module_path)
        return getattr(module, class_name)
    except (ImportError, AttributeError, ValueError):
        logger.warning("rules.engine: Could not import %s", dotted_path)
        return None


def _safe_load(rule_config):
    """Load a rule, returning None on failure."""
    try:
        return load_rule(rule_config)
    except (ImportError, ValueError) as exc:
        # rule_path aponta para uma regra removida ou fora da whitelist — condição
        # de configuração esperada (ex.: RuleConfig órfão), não um crash. Aviso
        # conciso, sem traceback; tracebacks ficam só para erros inesperados.
        logger.warning("rules.engine: skipping rule %s — %s", rule_config.ref, exc)
        return None
    except Exception:
        logger.warning("rules.engine: Failed to load rule %s", rule_config.ref, exc_info=True)
        return None
