"""Saúde da fila de directives — a observabilidade mínima exigida pela ADR-003.

Sem dead-letter queue, uma directive `failed` silencia; sob carga, backlog
`queued` cresce invisível; um worker morto ninguém percebe. Este check roda no
ciclo do maintenance_worker e vira OperatorAlert (debounce 15min) quando:

  * failed spike   — N+ directives falharam na janela recente;
  * backlog        — N+ directives `queued` vencidas há mais de X min
                     (nem o dispatch por signal nem o worker processaram);
  * worker parado  — heartbeat do process_directives sem ciclo há X min
                     (só alerta com batimento CONHECIDO envelhecido; ausência
                     de chave é "desconhecido" — em dev/CI o cache locmem é
                     por processo e o batimento de outro processo é invisível).

Os dois alertas que falam DA fila (backlog e worker parado) saem por e-mail
SÍNCRONO, aqui mesmo (``critical_alerts.deliver_now``): o aviso de que o worker
parou não pode depender do worker para sair. O debounce é o mesmo do alerta e
do e-mail; o e-mail que falhou de forma transitória é retentado no ciclo
seguinte (``critical_alerts.deliver_pending``). O failed spike e os demais
alertas seguem o caminho de sempre (Directive pela fila).

Thresholds via settings (defaults na ADR): SHOPMAN_DIRECTIVE_FAILED_ALERT_THRESHOLD,
SHOPMAN_DIRECTIVE_FAILED_WINDOW_MINUTES, SHOPMAN_DIRECTIVE_BACKLOG_ALERT_THRESHOLD,
SHOPMAN_DIRECTIVE_BACKLOG_AGE_MINUTES, SHOPMAN_WORKER_HEARTBEAT_STALE_MINUTES.

Uso:
    python manage.py check_directive_health
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

logger = logging.getLogger(__name__)

def _resolve(alert_type: str, marker: str, why: str) -> None:
    """A verificação que acusa também encerra: a condição passou, o aviso fecha com o motivo."""
    from shopman.shop.adapters import alert as alert_adapter

    try:
        alert_adapter.resolve_matching(alert_type, message_contains=marker, actor=f"sistema: {why}")
    except Exception:
        logger.exception("directive_health.resolve_failed", extra={"alert_type": alert_type})


def _tasks(count: int) -> str:
    """Contagem na língua do operador: tarefa de fundo, nunca "directive(s)"."""
    return "1 tarefa de fundo" if count == 1 else f"{count} tarefas de fundo"


#: Alertas cujo e-mail não pode esperar a fila de directives.
QUEUE_HEALTH_ALERT_TYPES = ("directive_backlog", "directive_worker_stale")


class Command(BaseCommand):
    help = "Checa saúde da fila de directives (failed, backlog, heartbeat) e alerta o operador."

    def handle(self, *args, **options):
        from shopman.orderman.models import Directive

        from shopman.shop.services.observability import operational_event

        now = timezone.now()

        failed_threshold = int(getattr(settings, "SHOPMAN_DIRECTIVE_FAILED_ALERT_THRESHOLD", 5))
        failed_window = int(getattr(settings, "SHOPMAN_DIRECTIVE_FAILED_WINDOW_MINUTES", 60))
        backlog_threshold = int(getattr(settings, "SHOPMAN_DIRECTIVE_BACKLOG_ALERT_THRESHOLD", 5))
        backlog_age = int(getattr(settings, "SHOPMAN_DIRECTIVE_BACKLOG_AGE_MINUTES", 10))
        heartbeat_stale = int(getattr(settings, "SHOPMAN_WORKER_HEARTBEAT_STALE_MINUTES", 15))

        failed_recent = Directive.objects.filter(
            status="failed",
            updated_at__gte=now - timedelta(minutes=max(1, failed_window)),
        ).count()

        backlog_overdue = Directive.objects.filter(
            status="queued",
            available_at__lt=now - timedelta(minutes=max(1, backlog_age)),
        ).count()

        operational_event(
            "directive_health.checked",
            failed_recent=failed_recent,
            backlog_overdue=backlog_overdue,
        )

        self._check_failed_spikes(now, failed_threshold, failed_window)

        if backlog_overdue >= max(1, backlog_threshold):
            self._alert_backlog(backlog_overdue, backlog_age)
        elif backlog_overdue == 0:
            _resolve("directive_backlog", "Dedupe: directive_backlog", "a fila de tarefas de fundo esvaziou")

        self._check_worker_heartbeat(now, heartbeat_stale)

        from shopman.shop.services import critical_alerts

        try:
            critical_alerts.deliver_pending(QUEUE_HEALTH_ALERT_TYPES)
        except Exception:
            logger.exception("directive_health.deliver_pending_failed")

        self.stdout.write(
            f"directive_health: failed_recent={failed_recent} backlog_overdue={backlog_overdue}"
        )

    #: O tipo do aviso de pico; cada pico é um aviso, com a chave dele.
    FAILED_SPIKE = "directive_failed_spike"

    def _check_failed_spikes(self, now, threshold: int, window_minutes: int) -> None:
        """Um aviso por pico de tarefas que falharam de vez.

        O pico conta só a falha que nenhum aviso cobre. Um aviso cobre a falha de uma
        tarefa que ele nomeia enquanto está aberto, e a que aconteceu antes de ele ser
        fechado (fechar, por gente ou pelo fato, trata o que ele nomeava). A tarefa
        que falha de novo depois de o aviso dela fechar é falha nova. Por isso um pico
        novo avisa mesmo com o anterior aberto, e o mesmo pico não avisa duas vezes.
        """
        from shopman.orderman.models import Directive

        from shopman.shop.adapters import alert as alert_adapter

        window = timedelta(minutes=max(1, window_minutes))
        self._resolve_failed_spikes(window)
        since = now - window
        spikes = [
            (created_at, resolved_at, self._spike_tasks(detail))
            for _pk, created_at, resolved_at, detail in alert_adapter.rows_with_detail(
                self.FAILED_SPIKE, resolved_since=since
            )
        ]

        def covered(task_pk, failed_at) -> bool:
            return any(
                (resolved_at is None or resolved_at >= failed_at)
                # Aviso de antes da lista (chave fixa): cobre o que falhou até ele nascer.
                and (task_pk in tasks if tasks else failed_at <= created_at)
                for created_at, resolved_at, tasks in spikes
            )

        failures = [
            (pk, failed_at)
            for pk, failed_at in Directive.objects.filter(status="failed", updated_at__gt=since)
            .order_by("updated_at", "pk")
            .values_list("pk", "updated_at")
            if not covered(pk, failed_at)
        ]
        if failures and len(failures) >= max(1, threshold):
            self._alert_failed_spike(len(failures), window_minutes, failures)

    @staticmethod
    def _spike_tasks(detail: str) -> set[int]:
        """As tarefas que o aviso de pico nomeia no ``technical_detail`` ("#12 #13")."""
        return {int(found) for found in re.findall(r"#(\d+)", detail or "")}

    def _alert_failed_spike(self, count: int, window_minutes: int, failures) -> None:
        from shopman.shop.services.observability import create_operator_alert

        create_operator_alert(
            type="directive_failed_spike",
            severity="error",
            message=(
                f"{_tasks(count)} falharam de vez nos últimos {window_minutes} min e não "
                "vão ser tentadas de novo sozinhas. Avisos ao cliente, nota fiscal ou "
                "estoque podem ter ficado para trás. Avise a TI para conferir e reprocessar."
            ),
            # A chave é do pico (o instante da primeira falha dele, largura fixa): um
            # aviso aberto de outro pico não cala este.
            dedupe_key=f"{self.FAILED_SPIKE}:{failures[0][1]:%Y-%m-%dT%H:%M:%S.%f}",
            # As tarefas DO pico, pelo número: o aviso fecha quando nenhuma delas segue
            # falhada, mesmo a que foi reprocessada e falhou de novo depois dele.
            technical_detail="Tarefas do pico: " + " ".join(f"#{pk}" for pk, _ in failures),
        )

    def _resolve_failed_spikes(self, window: timedelta) -> None:
        """Fecha cada pico cujas tarefas deixaram de estar falhadas.

        O pico diz que tarefas "não vão ser tentadas de novo sozinhas": a janela
        passar não resolve nada. O fato é a falha DELE ter sido reprocessada: as
        tarefas que o aviso nomeia (``technical_detail``) já não estão falhadas.
        Falha de outro pico, antes ou depois, não prende este.
        """
        from shopman.orderman.models import Directive

        from shopman.shop.adapters import alert as alert_adapter

        for pk, created_at, _resolved_at, detail in alert_adapter.rows_with_detail(self.FAILED_SPIKE):
            failed = Directive.objects.filter(status="failed")
            tasks = self._spike_tasks(detail)
            if tasks:
                failed = failed.filter(pk__in=tasks)
            else:
                # Aviso de antes da lista (chave fixa): as tarefas dele são as que
                # falharam na janela antes dele, depois do pico anterior.
                since = created_at - window
                previous = alert_adapter.latest_created_at(self.FAILED_SPIKE, before=created_at)
                if previous is not None and previous > since:
                    since = previous
                failed = failed.filter(updated_at__gt=since, updated_at__lte=created_at)
            if failed.exists():
                continue
            try:
                alert_adapter.resolve_pk(pk, actor="sistema: as tarefas que falharam foram reprocessadas")
            except Exception:
                logger.exception("directive_health.resolve_failed", extra={"alert_type": self.FAILED_SPIKE})

    def _alert_backlog(self, count: int, age_minutes: int) -> None:
        from shopman.shop.services.observability import create_operator_alert

        alert = create_operator_alert(
            type="directive_backlog",
            severity="error",
            message=(
                f"{_tasks(count)} esperam há mais de {age_minutes} min para rodar. O "
                "processo que executa essas tarefas pode estar parado ou sobrecarregado, "
                "e avisos ao cliente, nota fiscal e estoque atrasam com ele. Avise a TI."
            ),
            dedupe_key="directive_backlog",
        )
        self._page_now(alert)

    def _check_worker_heartbeat(self, now, stale_minutes: int) -> None:
        from shopman.orderman import worker_heartbeat

        from shopman.shop.services.observability import create_operator_alert

        last = worker_heartbeat.last_beat(worker_heartbeat.PROCESS_DIRECTIVES_WORKER)
        if last is None:
            logger.info(
                "directive_health: heartbeat do process_directives desconhecido "
                "(worker nunca visto por este cache) — sem alerta."
            )
            return

        age = now - last
        if age < timedelta(minutes=max(1, stale_minutes)):
            _resolve(
                "directive_worker_stale",
                "Dedupe: directive_worker_stale:process_directives",
                "o processo de tarefas de fundo voltou a terminar rodadas",
            )
            return

        alert = create_operator_alert(
            type="directive_worker_stale",
            severity="critical",
            message=(
                "O processo que executa as tarefas de fundo não termina uma rodada há "
                f"{int(age.total_seconds() // 60)} min. Avisos ao cliente, nota fiscal e "
                "estoque esperam por ele. Avise a TI."
            ),
            dedupe_key="directive_worker_stale:process_directives",
        )
        self._page_now(alert)

    def _page_now(self, alert) -> None:
        """E-mail do alerta da fila, enviado aqui e não pela fila."""
        if alert is None:  # debounced: o e-mail da janela já saiu (ou está saindo)
            return
        from shopman.shop.services import critical_alerts

        try:
            critical_alerts.deliver_now(alert)
        except Exception:
            # O alerta já está na tela; o e-mail que não saiu grita no log.
            logger.exception("directive_health.page_now_failed: %s", alert.type)
