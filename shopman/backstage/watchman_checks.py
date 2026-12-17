"""Sondas do Watchman do backstage (o kernel ``shopman.watchman`` não importa o host)."""

from __future__ import annotations

from datetime import timedelta

from django.db.models import Max
from django.utils import timezone
from shopman.watchman.contracts import CheckContext, CheckResult, Scope, Status

#: O cron do GitHub não é relógio (DEV-2026-1356): a ponte pede 12 rodadas por dia e, medido de
#: 02 a 17/12/2026, recebeu de 1 a 3, com buraco de até 26,1 h. Acima disso a ponte parou, não atrasou.
BRIDGE_STALE_AFTER = timedelta(hours=30)


class IncidentBridgeCheck:
    """A ponte de incidentes (GitHub Actions) leu o resumo da loja há menos de 30 h.

    Toda rodada passa por ``IncidentReaderCredential.verify``, que carimba ``last_seen_at``. Quem
    confere é o ``maintenance_worker`` (relógio de 5 min, com vigia próprio), nunca o GitHub.
    Sem credencial ativa, a ponte não está ligada e a sonda pula. Credencial vencida conta: a
    ponte recusada parou do mesmo jeito.
    """

    id = "incident_bridge"
    description = "The GitHub incident bridge read the shop summary recently."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.backstage.models import IncidentReaderCredential

        facts = IncidentReaderCredential.objects.filter(is_active=True).aggregate(
            seen=Max("last_seen_at"), issued=Max("created_at")
        )
        if facts["issued"] is None:
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="the incident bridge is not connected")
        since = facts["seen"] or facts["issued"]
        age = timezone.now() - since
        evidence = {
            "last_read": facts["seen"].isoformat() if facts["seen"] else None,
            "age_hours": round(age.total_seconds() / 3600, 1),
            "limit_hours": int(BRIDGE_STALE_AFTER.total_seconds() // 3600),
        }
        if age < BRIDGE_STALE_AFTER:
            return CheckResult(id=self.id, status=Status.PASS, summary="the incident bridge is reading", evidence=evidence)
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary=f"the incident bridge has not read the shop summary for {evidence['age_hours']} h",
            evidence=evidence,
            remediation="Run the Incident Bridge workflow by hand and read why the scheduled rounds stopped.",
        )
