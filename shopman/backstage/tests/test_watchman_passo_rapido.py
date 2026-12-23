"""Aceite da DEV-2026-1566: as sondas do Watchman que só leem o banco não esperam o ciclo (#5737).

Em 22/12/2026 a reserva do agente do balcão calou às 17h45, com o caixa aberto das 8h41 às 19h34, e só virou aviso
às 18h40. A regra (10 min calada) prometia o aviso até 18h00. A sonda rodava no passo 48 do ciclo, atrás das sondas
de rede, num comando de 120 s em que a soma dos prazos das sondas chegava a 187 s.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import pytest
from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone

from shopman.backstage.models import OperatorAlert
from shopman.backstage.tests.test_reserva_do_agente_nunca_calada import _balcao, _pareado

pytestmark = pytest.mark.django_db

COMANDO = "check_watchman_alerts"


def _entradas():
    """Cada entrada do worker (ciclo e passos rápidos) que roda as sondas do Watchman, com as sondas dela."""
    from shopman.backstage.management.commands import check_watchman_alerts as alerts
    from shopman.shop.management.commands import maintenance_worker as worker

    escolher = getattr(alerts, "checks_for", lambda group: list(alerts.build_registry().for_profile(alerts.PROFILE)))
    for lista in (worker.MAINTENANCE_COMMANDS, worker.FAST_COMMANDS):
        for entrada in lista:
            nome, kwargs = entrada if isinstance(entrada, tuple) else (entrada, {})
            if nome == COMANDO:
                yield lista is worker.FAST_COMMANDS, kwargs, escolher(kwargs.get("group"))


def test_a_soma_dos_prazos_das_sondas_de_cada_entrada_cabe_no_prazo_do_comando():
    from shopman.backstage.management.commands import check_watchman_alerts as alerts
    from shopman.shop.management.commands import maintenance_worker as worker

    prazo = worker.COMMAND_TIMEOUTS.get(COMANDO, worker.COMMAND_TIMEOUT_SECONDS)
    vistas = set()
    for _rapido, kwargs, sondas in _entradas():
        soma = sum(float(sonda.timeout_seconds) for sonda in sondas)
        assert soma <= prazo, (
            f"{COMANDO} {kwargs or ''}: as sondas somam {soma:.0f} s e o comando é interrompido em {prazo} s; "
            "as que vêm depois do prazo não rodam no ciclo, caladas"
        )
        vistas |= {sonda.id for sonda in sondas}
    perfil = {sonda.id for sonda in alerts.build_registry().for_profile(alerts.PROFILE)}
    assert vistas == perfil, f"sonda do perfil alerting que nenhuma entrada do worker roda: {perfil - vistas}"


def test_a_reserva_calada_vira_aviso_no_passo_rapido_sem_rodar_as_sondas_de_rede():
    from shopman.shop import watchman_checks
    from shopman.shop.management.commands import maintenance_worker as worker

    cache.clear()
    _pareado(_balcao())  # pareada e nunca se apresentou: a sonda reprova
    rede = []
    lentas = (
        watchman_checks.CourierWebhooksCheck, watchman_checks.MerchantListingsCheck,
        watchman_checks.WebOperatorCheck, watchman_checks.SearchSoft404Check,
    )
    with mock.patch.multiple(
        "shopman.backstage.management.commands.check_watchman_alerts", deliver_now=mock.DEFAULT, enqueue=mock.DEFAULT
    ):
        patches = [mock.patch.object(c, "run", lambda self, ctx, c=c: rede.append(c.id) or None) for c in lentas]
        for p in patches:
            p.start()
        try:
            comando = worker.Command()
            comando._alive = lambda *args, **kwargs: None
            comando._run_commands(worker.FAST_COMMANDS)
        finally:
            for p in patches:
                p.stop()

    assert OperatorAlert.objects.filter(type="pos_relay_silent", resolved_at__isnull=True).count() == 1, (
        "a reserva calada esperou o ciclo inteiro para virar aviso"
    )
    assert rede == [], f"o passo rápido de 30 s perguntou à rede: {rede}"


def test_a_sonda_de_cinco_minutos_nao_roda_antes_dos_cinco_no_passo_rapido():
    """#5771: a folga do ciclo não adianta a sonda rápida; o atraso do passo é tolerado, o adiantamento não."""
    from shopman.backstage.management.commands import check_watchman_alerts as alerts

    config = settings.WATCHMAN["ALERTING"]
    sondas = [sonda for sonda in alerts.checks_for("fast") if int(config[sonda.id].get("every_minutes", 0)) == 5]
    assert sondas, "contrato: há sonda rápida declarada a cada 5 min"
    sonda = sondas[0]
    cache.clear()
    corridas = []

    def _roda(perfil, registry=None):
        corridas.append(registry.checks[0].id)
        return SimpleNamespace(results=[SimpleNamespace(id=registry.checks[0].id, status=SimpleNamespace(value="skipped"))])

    inicio = timezone.now()
    with mock.patch.object(alerts, "run_profile", _roda):
        for segundos in range(0, 301, 30):  # os passos de 30 s, do começo ao quinto minuto
            with mock.patch.object(alerts.timezone, "now", return_value=inicio + timedelta(seconds=segundos)):
                call_command("check_watchman_alerts", group="fast")
            if segundos == 270:
                antes = corridas.count(sonda.id)
    assert antes == 1, f"a sonda de 5 min rodou {antes} vezes em 4m30: a folga a adiantou"
    assert corridas.count(sonda.id) == 2, "a sonda de 5 min não voltou aos 5 min"
