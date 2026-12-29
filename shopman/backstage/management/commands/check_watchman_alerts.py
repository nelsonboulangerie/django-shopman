"""Check do Watchman que reprova vira aviso ao operador (DEV-2026-1290, #3960).

Irmão de ``check_integration_drift``: roda o perfil ``alerting`` e mantém UM ``watchman_check_failed``
por check. FAIL abre ``error``, o 2º seguido sobe a ``critical`` (e-mail por check); 3 PASS seguidos
fecham; WARN segura ou abre ``warning``; UNKNOWN vale WARN depois de ``flow_watch.watchman_unknown_hours``;
SKIPPED não mexe. Contas e cadência no cache: perdê-lo recomeça a conta, e o marcador acha o aviso aberto.
A régua muda por check em ``WATCHMAN["ALERTING"]``: ``fails_to_page``, ``passes_to_close`` e ``page_now``.

``--group``: ``fast`` roda só as sondas marcadas ``fast`` (as que só leem o banco ou o cache), e o worker as roda nos
passos rápidos de 30 s; ``network`` roda as outras, as que perguntam à rede, no ciclo. Sem a opção, todas.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand
from django.utils import timezone
from shopman.utils.formatting import format_local
from shopman.watchman.registry import Registry, build_registry
from shopman.watchman.runner import run_profile

from shopman.shop.adapters import alert as alert_adapter
from shopman.shop.services.critical_alerts import deliver_now, enqueue
from shopman.shop.services.observability import create_operator_alert
from shopman.shop.watchman_checks import alert_marker as marker

logger = logging.getLogger(__name__)

PROFILE = "alerting"
FAILS_TO_PAGE, PASSES_TO_CLOSE, UNKNOWN_HOURS = 2, 3, 6
_TTL, _RANK = 7 * 24 * 3600, {"warning": 0, "error": 1, "critical": 2}
_HEADS = {"fail": "{label}: com falha desde {when}.", "warn": "{label}: em atenção desde {when}.",
          "unknown": "{label}: não deu para conferir desde {when}."}


def alert_type(check_id: str) -> str:
    """O tipo decide quem vê: o iFood parado e a reserva do agente são do balcão; o resto, da TI."""
    # A reserva do agente do balcão é do gerente (o PC do balcão está com ele), não da TI.
    kind = "ifood_poll_stale" if check_id == "ifood_polling" else "watchman_check_failed"
    kind = "pos_relay_silent" if check_id == "print_relay" else kind
    return kind


def unknown_hours() -> int:
    from shopman.shop.services.flow_watch import _config, _valid

    value = _config().get("watchman_unknown_hours")
    return value if _valid(value, 8760) and value else UNKNOWN_HOURS


def message(check_id: str, copy: dict, *, kind: str, since, where: str = "") -> str:
    """O que parou, onde (quando o check diz, em ``evidence.operator_where``), desde quando, o efeito e o que fazer (O1)."""
    head = _HEADS[kind].format(label=copy.get("label") or check_id, when=format_local(since, "%d/%m às {clock}"))
    step = f"O que fazer: {copy.get('action') or 'ler o detalhe técnico deste aviso no Admin.'}"
    return " ".join(part for part in (head, where, copy.get("impact", ""), step) if part)


GROUPS = ("fast", "network")


def checks_for(group: str | None) -> list:
    """As sondas do perfil que o ``group`` roda (``None``: todas), na ordem do perfil."""
    config = getattr(settings, "WATCHMAN", {}).get("ALERTING", {})
    checks = build_registry().for_profile(PROFILE)
    if group is None:
        return list(checks)
    return [check for check in checks if bool(config.get(check.id, {}).get("fast")) == (group == "fast")]


class Command(BaseCommand):
    help = "Check do Watchman que reprova (perfil alerting) vira aviso ao operador."

    def add_arguments(self, parser):
        parser.add_argument("--group", choices=GROUPS, help="Só as sondas rápidas (fast) ou só as de rede (network).")

    def handle(self, *args, **options):
        config = getattr(settings, "WATCHMAN", {}).get("ALERTING", {})
        now = timezone.now()
        due = []
        for check in checks_for(options.get("group")):
            every = timedelta(minutes=int(config.get(check.id, {}).get("every_minutes", 0)))
            last = cache.get(f"watchman_alerts:{check.id}:ran_at")
            if last is None or now >= last + every:
                # Marca ANTES de rodar: o check que pendura não volta a cada ciclo. A marca é a hora devida e
                # não a do passo: o atraso do passo (o ciclo de 5 min num check de hora em hora) não
                # empurra a próxima volta, e o passo nunca a adianta.
                devida = None if last is None else last + every
                marca = devida if devida is not None and now - devida < every else now
                cache.set(f"watchman_alerts:{check.id}:ran_at", marca, _TTL)
                due.append(check)
        # Crítico primeiro, e cada resultado vira aviso assim que sai: o check lento (o soft 404
        # leva até 60 s) nunca segura o aviso do iFood.
        due.sort(key=lambda check: not config.get(check.id, {}).get("page_now"))
        after = timedelta(hours=unknown_hours())
        for check in due:
            result = run_profile(PROFILE, registry=Registry(checks=(check,), profiles={PROFILE: [check.id]})).results[0]
            self.stdout.write(f"watchman_alerts: {result.id}={result.status.value}")
            try:
                self._apply(result, config.get(result.id, {}), now=now, unknown_after=after)
            except Exception:
                logger.exception("watchman_alerts.apply_failed check=%s", result.id)

    def _apply(self, result, copy: dict, *, now, unknown_after) -> None:
        key, status = f"watchman_alerts:{result.id}", result.status.value
        state = cache.get(key) or {"fails": 0, "passes": 0}
        if status == "skipped":
            return
        if status == "pass":
            state = {"fails": 0, "passes": state["passes"] + 1}
        else:
            state.update(since=state.get("since") or now, passes=0)
            if status == "unknown":
                # UNKNOWN não confirma nem desmente: a conta de FAIL fica como estava.
                state["unknown_since"] = state.get("unknown_since") or now
            else:
                state.update(unknown_since=None, fails=state["fails"] + 1 if status == "fail" else 0)
        cache.set(key, state, _TTL)

        kind, to_close = alert_type(result.id), int(copy.get("passes_to_close", PASSES_TO_CLOSE))
        if status == "pass":
            if state["passes"] >= to_close:
                vezes = f" {to_close} vezes seguidas" if to_close > 1 else ""
                actor = f"sistema: conferência {result.id} passou{vezes}"
                alert_adapter.resolve_matching(kind, message_contains=f"Dedupe: {marker(result.id)}", actor=actor)
            return
        if status == "unknown" and now - state["unknown_since"] < unknown_after:
            return
        to_page = int(copy.get("fails_to_page", FAILS_TO_PAGE))
        severity = "warning" if status != "fail" else "critical" if state["fails"] >= to_page else "error"
        since = state["unknown_since"] if status == "unknown" else state["since"]
        text = message(result.id, copy, kind=status, since=since, where=str(result.evidence.get("operator_where") or ""))
        self._raise(result, text, severity=severity, kind=kind, page_now=bool(copy.get("page_now")))

    def _raise(self, result, text: str, *, severity: str, kind: str, page_now: bool) -> None:
        tag = marker(result.id)
        # A linha ``evidence:`` é a memória da falha para a sonda que perde o cache (``open_alert_evidence``).
        evidence = json.dumps(dict(result.evidence), ensure_ascii=False, sort_keys=True)
        detail = (f"{result.status.value}: {result.summary}\nevidence: {evidence}\n"
                  f"remediation: {result.remediation or '-'}")
        rows = alert_adapter.open_rows(kind)
        open_pk = next((pk for pk, _ref, body in rows if f"Dedupe: {tag}" in body), None)
        if open_pk is None:
            alert = create_operator_alert(
                type=kind, severity=severity, message=text, dedupe_key=tag, paging_key=tag, technical_detail=detail,
                check_id=result.id,
            )
            if page_now and severity == "critical":
                deliver_now(alert)  # o e-mail sai neste ciclo, sem esperar a fila de directives
            return
        current = alert_adapter.get(open_pk)
        if _RANK[severity] <= _RANK.get(current.severity, 0):
            # O ONDE mudou (outro terminal parou): a frase de antes mandaria o gerente ao terminal errado.
            body = f"{text}\n\nDedupe: {tag}"
            if result.evidence.get("operator_where") and current.message != body:
                alert_adapter.revise(open_pk, message=body, reopen=True)
            return
        # Sobe de grau com o texto de agora; o Visto fica (é o mesmo aviso).
        alert_adapter.revise(open_pk, message=f"{text}\n\nDedupe: {tag}", severity=severity, technical_detail=detail)
        if severity == "critical":
            enqueue(alert_adapter.get(open_pk), paging_key=tag)
            if page_now:
                deliver_now(alert_adapter.get(open_pk))
