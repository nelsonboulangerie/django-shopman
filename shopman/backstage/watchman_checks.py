"""Sondas do Watchman do backstage (o kernel ``shopman.watchman`` não importa o host)."""

from __future__ import annotations

from datetime import timedelta

from django.db.models import Max
from django.utils import timezone
from shopman.watchman.contracts import CheckContext, CheckResult, Scope, Status

#: O cron do GitHub não é relógio (DEV-2026-1356): a ponte pede 12 rodadas por dia e, medido de
#: 02 a 17/12/2026, recebeu de 1 a 3, com buraco de até 26,1 h. Acima disso a ponte parou, não atrasou.
BRIDGE_STALE_AFTER = timedelta(hours=30)
#: Com o relógio do alpha disparando a ponte (#5405), o prazo é duas cadências do disparo e esta folga: uma
#: rodada perdida e a seguinte atrasada. O prazo fixo de 3 h, menor que duas cadências de 2 h, fez de um 504
#: numa só rodada (19/12/2026, 17h21 UTC) um alerta de ponte parada (#5508).
BRIDGE_DISPATCHED_SLACK = timedelta(hours=1)
BRIDGE_WORKFLOW = "incident-bridge.yml"


def bridge_dispatched_stale_after() -> timedelta:
    """Duas cadências do disparo da ponte (``settings.GITHUB_ACTIONS_DISPATCH``) e a folga."""
    from django.conf import settings

    minutes = settings.GITHUB_ACTIONS_DISPATCH["workflows"][BRIDGE_WORKFLOW]  # só se chama com o disparo ligado
    return 2 * timedelta(minutes=minutes) + BRIDGE_DISPATCHED_SLACK


class IncidentBridgeCheck:
    """A ponte de incidentes (GitHub Actions) leu o resumo da loja há menos de 30 h, ou de duas cadências do
    disparo e 1 h (5 h, com o disparo de 2 h) quando o relógio do alpha a dispara (``workflow_dispatch``, #5405)
    e a credencial do disparo não foi recusada.

    Toda rodada passa por ``IncidentReaderCredential.verify``, que carimba ``last_seen_at``. Quem
    confere é o ``maintenance_worker`` (relógio de 5 min, com vigia próprio), nunca o GitHub.
    Sem credencial ativa, a ponte não está ligada e a sonda pula. Só credencial vencida reprova
    na hora: a ponte recusada parou do mesmo jeito.
    """

    id = "incident_bridge"
    description = "The GitHub incident bridge read the shop summary recently."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.backstage.models import IncidentReaderCredential
        from shopman.backstage.services.workflow_dispatch import dispatching

        now, active = timezone.now(), IncidentReaderCredential.objects.filter(is_active=True)
        if not active.exists():
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="the incident bridge is not connected")
        limit = bridge_dispatched_stale_after() if dispatching(BRIDGE_WORKFLOW) else BRIDGE_STALE_AFTER
        facts = active.filter(expires_at__gt=now).aggregate(seen=Max("last_seen_at"), issued=Max("created_at"))
        age = now - (facts["seen"] or facts["issued"] or now - limit)
        evidence = {
            "last_read": facts["seen"].isoformat() if facts["seen"] else None,
            "age_hours": round(age.total_seconds() / 3600, 1),
            "limit_hours": int(limit.total_seconds() // 3600),
        }
        if age < limit:
            return CheckResult(id=self.id, status=Status.PASS, summary="the incident bridge is reading", evidence=evidence)
        expired = facts["issued"] is None  # vencida, a ponte é recusada já na rodada seguinte
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary="the incident bridge credential expired" if expired
            else f"the incident bridge has not read the shop summary for {evidence['age_hours']} h",
            evidence=evidence,
            remediation="Issue a new credential (issue_incident_reader_credential) into INCIDENTS_TOKEN." if expired
            else "Run the Incident Bridge workflow by hand and read why the scheduled rounds stopped.",
        )


class WorkflowDispatchCheck:
    """O GitHub aceita a credencial com que o relógio do alpha dispara os workflows (#5405).

    Lê só o que o ``dispatch_github_workflows`` deixou no cache: sem credencial, pula; com a recusa viva
    (401, 403 ou 404), reprova até um disparo ser aceito, mesmo depois de trocar a credencial. Aprova só com
    a vez de algum workflow tomada, que é a marca do disparo aceito; sem ela, ninguém respondeu e a sonda pula.
    """

    id = "workflow_dispatch"
    description = "GitHub accepts the credential that dispatches the scheduled workflows."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0

    def run(self, context: CheckContext) -> CheckResult:
        from django.conf import settings

        from shopman.backstage.services.workflow_dispatch import accepted, refusal

        if not (getattr(settings, "GITHUB_ACTIONS_DISPATCH", {}) or {}).get("token"):
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="no workflow dispatch credential")
        refused = refusal()
        if refused is None and not accepted():
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="GitHub has not answered a dispatch yet")
        if refused is None:
            return CheckResult(id=self.id, status=Status.PASS, summary="GitHub accepted the last workflow dispatch")
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary=f"GitHub refused the workflow dispatch credential (HTTP {refused['status']})",
            evidence={"status": refused["status"], "workflow": refused["workflow"], "at": refused["at"].isoformat()},
            remediation="Issue a new fine-grained token (Actions: Read and write) into GITHUB_ACTIONS_DISPATCH_TOKEN.",
        )


#: Com o caixa aberto, o agente busca trabalho a cada 2 s: 10 min calado é parado, não lento.
RELAY_SILENT_AFTER = timedelta(minutes=10)


def shop_open_for(duration: timedelta, *, now) -> bool:
    """A loja está aberta há pelo menos ``duration``, pelo calendário vivo (grade, feriado, exceção, pausa)."""
    from datetime import datetime, time

    from shopman.shop.services.business_calendar import current_business_state

    state = current_business_state(now=now)
    if not state.is_open or not state.opens_at:
        return state.is_open  # sem grade, o calendário responde aberto
    opened = datetime.combine(state.resolved_at.date(), time.fromisoformat(state.opens_at), tzinfo=state.resolved_at.tzinfo)
    return now - opened >= duration


class PrintRelayCheck:
    """A reserva do agente do balcão (o relay) de cada terminal pareado está viva (DEV-2026-1497).

    Reprova a credencial que nunca se apresentou depois do prazo de rodar o comando (o pdv-main
    ficou assim de 11/09 a 21/12/2026 sem ninguém saber) e a que parou de se apresentar com o
    caixa daquele terminal aberto. Caixa fechado é balcão desligado, não falha, e também não é prova de
    que ele voltou: calado, a sonda diz SKIPPED. Sem pareamento, pula.

    Parou só se julga com a loja aberta há 10 min: em 22, 23 e 24/12/2026 o computador foi desligado no fim do
    dia com o caixa aberto, e cada noite virou um aviso crítico (#5657). O que cala perto do fechamento e segue
    mudo reprova 10 min depois da abertura seguinte. O caixa esquecido aberto tem aviso próprio (#5253).

    O pareamento em andamento (``pending``, os 15 min de rodar o comando) ainda não provou nada:
    sem outra falha, a sonda diz SKIPPED, que não abre nem fecha aviso. Contado como PASS, a
    credencial reemitida e não instalada fechava o aviso aberto e o reabria 15 min depois, com
    outro e-mail e outro episódio (22/12/2026 02:39 UTC, avisos 139888 e 139889, #5657).
    """

    id = "print_relay"
    description = "Every paired counter agent relay has presented itself."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.cashman.models import Shift

        from shopman.backstage.models import PrintAgentCredential
        from shopman.backstage.services.print_jobs import relay_presence

        now = timezone.now()
        active = PrintAgentCredential.objects.filter(is_active=True, terminal__is_active=True).select_related("terminal")
        if not active.exists():
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="no counter agent relay is paired")
        open_terminals = set(Shift.objects.filter(status=Shift.Status.OPEN).values_list("terminal_id", flat=True))
        judging = shop_open_for(RELAY_SILENT_AFTER, now=now)
        never, stopped, pairing, silent = [], [], [], []
        for credential in active:
            label = credential.terminal.label or credential.terminal.ref
            presence = relay_presence(credential, now=now)
            if presence == "pending":
                pairing.append(label)
            elif presence == "never":
                never.append(label)
            elif (
                presence == "stale"
                and judging
                and credential.terminal_id in open_terminals
                and credential.last_seen_at < now - RELAY_SILENT_AFTER
            ):
                stopped.append(label)
            elif presence == "stale":
                silent.append(label)
        where = (f"Nunca se apresentou: {', '.join(never)}." if never else "") + (
            f" Parou com o caixa aberto: {', '.join(stopped)}." if stopped else ""
        )
        # O gerente lê ONDE na frase do aviso (``check_watchman_alerts.message``), não no detalhe técnico.
        evidence = {"never_presented": never, "stopped_with_open_shift": stopped, "pairing": pairing,
                    "silent": silent, "operator_where": where.strip()}
        if not never and not stopped and (pairing or silent):
            return CheckResult(id=self.id, status=Status.SKIPPED, evidence=evidence,
                               summary=f"relay pairing in progress: {pairing or '-'}; silent: {silent or '-'}")
        if not never and not stopped:
            return CheckResult(id=self.id, status=Status.PASS, summary="every paired relay is presenting", evidence=evidence)
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary=f"relay never presented: {never or '-'}; stopped with the till open: {stopped or '-'}",
            evidence=evidence,
            remediation="Generate the full install command on the terminal agent page and run it on the counter PC.",
        )


#: O agente pergunta o build esperado a cada 10 min e troca no primeiro intervalo livre do balcão:
#: 2 h atrás do servidor, com ele se apresentando, é troca que não aconteceu, não troca que demora.
AGENT_OUTDATED_AFTER = timedelta(hours=2)


class CounterAgentBuildCheck:
    """O agente de cada balcão se mantém de pé: o que se apresenta (10 min) não está atrás do build esperado
    há mais de 2 h (``behind_since``, #5618), e nenhum relatou o início automático ``none`` (#5735), que
    deixa o balcão sem agente no próximo reinício.

    Aprova só quando a última palavra de todo balcão foi o build esperado. O que está atrás e calou, ou ainda
    está dentro das 2 h, não reprova nem aprova: SKIPPED. Contado como PASS, o computador desligado às 17h03
    de 24/12/2026 com o agente antigo fechou às 18h23 o aviso que ele mesmo abriu.
    """

    id = "counter_agent_build"
    description = "Every presenting counter agent runs the build the server expects."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0

    def run(self, context: CheckContext) -> CheckResult:
        from datetime import datetime

        from shopman.backstage.models import PrintAgentCredential
        from shopman.backstage.projections.pos_agent import agent_source_build

        expected = agent_source_build()
        if not expected:
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="the server has no counter agent file")
        now = timezone.now()
        active = PrintAgentCredential.objects.filter(is_active=True, terminal__is_active=True).select_related("terminal")
        late, places, no_autostart, unconfirmed = [], [], [], []
        for credential in active:
            state, label = credential.update_state or {}, credential.terminal.label or credential.terminal.ref
            autostart = state.get("autostart") or {}
            if autostart.get("mode") == "none":
                no_autostart.append(f"{label} ({autostart.get('reason') or 'sem motivo'})")
            since = state.get("behind_since")
            presenting = credential.last_seen_at is not None and credential.last_seen_at >= now - RELAY_SILENT_AFTER
            if credential.last_build == expected:
                continue
            if not presenting or not since or datetime.fromisoformat(since) > now - AGENT_OUTDATED_AFTER:
                unconfirmed.append(label)
                continue
            attempt = state.get("last_attempt") or {}
            if not state.get("self_update"):
                why = "este agente ainda não se atualiza sozinho"
            elif attempt.get("result") == "failed":
                why = f"a última troca falhou: {attempt.get('reason') or 'sem motivo'}"
            else:
                why = "o agente ainda não trocou"
            late.append({"terminal": label, "running": credential.last_build, "behind_since": since, "why": why})
            places.append(f"{label} (roda {credential.last_build}, o esperado é {expected}; {why})")
        where = (f"Desatualizado: {'; '.join(places)}." if places else "") + (
            f" Sem início automático, não volta sozinho ao reiniciar: {'; '.join(no_autostart)}. "
            "Abra o instalador de novo no PC do caixa." if no_autostart else ""
        )
        evidence = {"expected": expected, "late": late, "no_autostart": no_autostart, "unconfirmed": unconfirmed,
                    "operator_where": where.strip()}
        if not late and not no_autostart and unconfirmed:
            return CheckResult(id=self.id, status=Status.SKIPPED, evidence=evidence,
                               summary=f"not confirmed on the expected build: {unconfirmed}")
        if not late and not no_autostart:
            return CheckResult(id=self.id, status=Status.PASS, summary="every counter agent is current", evidence=evidence)
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary=f"behind {expected} for over 2 h: {[row['terminal'] for row in late] or '-'}; "
            f"no autostart: {no_autostart or '-'}",
            evidence=evidence,
            remediation="Read the reason; if the agent does not update itself or has no autostart, run the Windows installer again.",
        )


#: Folga depois da janela da volta do fantasma (10h30): o ciclo de 5 min e a volta, de minutos, cabem nela.
FANTASMA_SLACK = timedelta(hours=1)


def fantasma_due_day(now):
    """O último dia de volta (segunda a sábado) cuja janela, com a folga, já passou."""
    from datetime import datetime

    from shopman.backstage.services import fantasma_alpha

    local = timezone.localtime(now)
    day = local.date()
    while True:
        start = timezone.make_aware(datetime.combine(day, fantasma_alpha.WINDOW_FROM), local.tzinfo)
        if day.weekday() in fantasma_alpha.WINDOW_WEEKDAYS and start + FANTASMA_SLACK <= local:
            return day
        day -= timedelta(days=1)


class FantasmaAlphaCheck:
    """A volta do fantasma do dia de volta mais recente aconteceu e passou (#5647).

    A volta roda no ``maintenance_worker``; se ela não acontece (worker morto, erro antes de gravar) ou falha,
    o ``FantasmaAlphaRun`` do dia não tem volta ok. Fora do alpha, ou com o go-live armado, a volta não roda e a
    sonda pula.
    """

    id = "fantasma_alpha"
    description = "The daily ghost round in the alpha ran and passed."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.backstage.models import FantasmaAlphaRun
        from shopman.backstage.services import fantasma_alpha
        from shopman.shop.environment import environment_name
        from shopman.shop.migration_safety import go_live_active

        if environment_name() != fantasma_alpha.ENVIRONMENT or go_live_active()[0]:
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="the ghost round does not run here")
        day = fantasma_due_day(timezone.now())
        runs = FantasmaAlphaRun.objects.filter(day=day)
        evidence = {"day": day.isoformat(), "rounds": runs.count(), "ok_rounds": runs.filter(ok=True).count()}
        if evidence["ok_rounds"]:
            return CheckResult(id=self.id, status=Status.PASS, summary="the ghost round passed", evidence=evidence)
        # O porquê da última volta (o erro que ela gravou) vai ao detalhe técnico.
        if last_error := runs.order_by("-ran_at", "-pk").values_list("error", flat=True).first():
            evidence["last_error"] = last_error
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary=f"no passing ghost round on {day.isoformat()} ({evidence['rounds']} rounds)",
            evidence=evidence,
            remediation="Read the maintenance-worker log around 10h30 and run manage.py fantasma_alpha --resultado.",
        )


WORKER_COMPONENT = "maintenance-worker"
WORKER_RESTARTS_WINDOW = timedelta(hours=24)


class MaintenanceWorkerRestartsCheck:
    """O ``maintenance_worker`` não subiu de novo fora de deploy nas últimas 24 h (#5705).

    Entre 22 e 28/12/2026 ele caiu em cinco dias e voltou em menos de um minuto. O vigia de fora (``flow_watch``)
    só conhece o que segue parado, e nada no sistema contou as quedas. Aqui fala a ``ServerStart``, uma linha por
    partida. Uma queda é atenção (a plataforma pode ter trocado a máquina); duas no dia é defeito.
    """

    id = "maintenance_worker_restarts"
    description = "The maintenance worker did not restart outside a deploy in the last 24 hours."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.utils.formatting import format_local

        from shopman.backstage.models import ServerStart

        starts = ServerStart.objects.filter(component=WORKER_COMPONENT)
        if not starts.exists():
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="the worker start is not recorded here")
        restarts = list(
            starts.filter(out_of_deploy=True, started_at__gte=timezone.now() - WORKER_RESTARTS_WINDOW)
            .order_by("started_at").values_list("started_at", "host")
        )
        if not restarts:
            return CheckResult(id=self.id, status=Status.PASS, summary="no restart outside a deploy in 24 h")
        when = ", ".join(format_local(at, "%d/%m às {clock}") for at, _host in restarts)
        return CheckResult(
            id=self.id,
            status=Status.WARN if len(restarts) == 1 else Status.FAIL,
            summary=f"{len(restarts)} restarts outside a deploy in 24 h",
            evidence={"restarts": len(restarts), "hosts": sorted({host for _at, host in restarts}),
                      "operator_where": f"Subiu de novo sem atualização: {when}."},
            remediation="Read the maintenance-worker run log around each start and its memory graph.",
        )
