"""O alerta da Via Cozinha que não saiu chega em perto de 1 minuto (DEV-2026-1249).

Antes, ``sweep_kitchen_print_jobs`` só rodava no ciclo do ``maintenance_worker``
(a cada 300 s) e só alertava o papel parado há 2 min: o posto sem tela ficava de
2 a ~7 min sem o lanche antes de alguém saber. O que esta suíte prende:

- a varredura da impressão roda a cada 30 s também entre os ciclos;
- o resto da manutenção não roda mais vezes por isso;
- o papel parado há mais de 1 min vira alerta; o de 30 s, não (o agente pode só
  estar imprimindo o papel anterior).
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.utils import timezone
from shopman.cashman.models import Terminal
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert, PrintAgentCredential, PrintJob
from shopman.backstage.services import kitchen_ticket_print

WORKER = "shopman.shop.management.commands.maintenance_worker"


def _run_worker_for(seconds: float) -> list[tuple[str, float]]:
    """O worker em loop num relógio de mentira, por ``seconds``; devolve (tarefa, hora)."""
    clock = {"t": 0.0}
    calls: list[tuple[str, float]] = []

    def _call(name, *args, **kwargs):
        calls.append((name, clock["t"]))

    def _sleep(nap):
        clock["t"] += nap
        if clock["t"] >= seconds:
            raise KeyboardInterrupt  # BaseException: atravessa o isolamento do ciclo

    with (
        patch(f"{WORKER}.call_command", side_effect=_call),
        patch(f"{WORKER}.time.monotonic", side_effect=lambda: clock["t"]),
        patch(f"{WORKER}.time.sleep", side_effect=_sleep),
        patch(f"{WORKER}.close_old_connections"),
        patch("shopman.orderman.worker_heartbeat.beat"),
        pytest.raises(KeyboardInterrupt),
    ):
        call_command("maintenance_worker", stdout=StringIO())
    return calls


def _hours(calls, name) -> list[float]:
    return [at for command, at in calls if command == name]


def test_a_varredura_da_via_cozinha_roda_a_cada_30_segundos_entre_os_ciclos():
    runs = _hours(_run_worker_for(900), "sweep_kitchen_print_jobs")

    gaps = [later - earlier for earlier, later in zip(runs, runs[1:], strict=False)]
    assert runs[0] == 0.0
    assert gaps, runs
    assert max(gaps) <= 30.0, runs


def test_a_danfe_da_entrega_tambem_nao_espera_o_ciclo():
    runs = _hours(_run_worker_for(900), "sweep_danfe_print_jobs")

    gaps = [later - earlier for earlier, later in zip(runs, runs[1:], strict=False)]
    assert gaps and max(gaps) <= 30.0, runs


def test_o_resto_da_manutencao_segue_a_cada_5_minutos():
    calls = _run_worker_for(900)

    assert _hours(calls, "release_expired_holds") == [0.0, 300.0, 600.0]
    assert _hours(calls, "recalculate_customer_insights") == [0.0, 300.0, 600.0]


# ── O prazo de busca: 1 minuto ────────────────────────────────────────


@pytest.fixture
def papel_na_fila(db, django_capture_on_commit_callbacks):
    terminal = Terminal.objects.create(ref="lanches-printer", label="Impressora Lanches")
    PrintAgentCredential.issue(terminal=terminal)
    posto = KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep", print_terminal=terminal)
    Order.objects.create(
        ref="WEB-20261215-0002", channel_ref="web", session_key="sess-um-minuto", status=Order.Status.PREPARING
    )
    with django_capture_on_commit_callbacks(execute=True):
        KDSTicket.objects.create(
            session_key="sess-um-minuto",
            kds_instance=posto,
            items=[{"sku": "MISTO", "name": "Misto quente", "qty": 1, "notes": "", "line_id": "L1"}],
            status="pending",
        )
    return PrintJob.objects.get(kind=PrintJob.Kind.KITCHEN_TICKET)


def _alertas():
    return OperatorAlert.objects.filter(type=kitchen_ticket_print.ALERT_TYPE, resolved_at__isnull=True)


def test_papel_parado_ha_mais_de_um_minuto_vira_alerta(papel_na_fila):
    PrintJob.objects.filter(pk=papel_na_fila.pk).update(created_at=timezone.now() - timedelta(seconds=61))

    call_command("sweep_kitchen_print_jobs")

    assert _alertas().count() == 1


def test_papel_de_30_segundos_ainda_nao_e_alerta(papel_na_fila):
    PrintJob.objects.filter(pk=papel_na_fila.pk).update(created_at=timezone.now() - timedelta(seconds=30))

    call_command("sweep_kitchen_print_jobs")

    assert _alertas().count() == 0
