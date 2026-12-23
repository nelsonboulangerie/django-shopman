"""Reserva reemitida que não se apresenta não fecha o aviso aberto (DEV-2026-1583, #5657).

Medido no alpha em 22/12/2026: a reserva do pdv-main nunca se apresentou (aviso 139888, aberto às
01:20 UTC). Às 02:39 a credencial foi emitida de novo e o agente não se apresentou. Nos 15 min do
pareamento a sonda deu PASS, três PASS fecharam o aviso (02:50) e, vencido o prazo, ela abriu outro
(139889, 02:59): um defeito só virou dois episódios e dois e-mails críticos. Hoje a credencial se
reemite quando o instalador troca o código de pareamento; o prazo é o mesmo. Aqui se prova pela
entrada real (o código gerado e trocado pelo serviço do pareamento, e o comando do relógio) que o
pareamento não fecha nem abre aviso, que a presença de verdade fecha, e que o caixa aberto com o
agente mudo segue abrindo.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.cashman.models import Shift, Terminal

from shopman.backstage.models import OperatorAlert, PrintAgentCredential

pytestmark = pytest.mark.django_db

AGENT = {"adapter": "agent", "agent_url": "http://127.0.0.1:47811", "token": "token-do-balcao-com-tamanho"}


def _balcao(ref="pdv-main", label="PDV principal") -> Terminal:
    return Terminal.objects.create(ref=ref, label=label, metadata={"hardware": {"cash_drawer": AGENT}})


def _pareado(terminal, *, visto_ha=None) -> PrintAgentCredential:
    credential, _secret = PrintAgentCredential.issue(terminal=terminal, label="relay")
    quando = timezone.now() - timedelta(days=100)  # pareada em setembro, como o pdv-main
    visto = timezone.now() - visto_ha if visto_ha is not None else None
    PrintAgentCredential.objects.filter(pk=credential.pk).update(rotated_at=quando, created_at=quando, last_seen_at=visto)
    credential.refresh_from_db()
    return credential


@pytest.fixture(autouse=True)
def so_a_sonda(settings):
    alerting = {**settings.WATCHMAN["ALERTING"]["print_relay"], "every_minutes": 0}  # cada chamada é uma rodada
    settings.WATCHMAN = {"CHECKS": ["shopman.backstage.watchman_checks.PrintRelayCheck"],
                         "PROFILES": {"alerting": ["print_relay"]}, "ALERTING": {"print_relay": alerting}}
    cache.clear()


def _rodadas(n: int) -> None:
    for _ in range(n):
        call_command("check_watchman_alerts", stdout=StringIO())


def _instalador_troca_o_codigo(credential) -> None:
    from shopman.backstage.services.print_agent_pairing import create_pairing, redeem_pairing

    _pairing, code = create_pairing(credential.terminal, user=None)  # "Baixar instalador" no Admin
    redeem_pairing(code=code, station_ref=credential.terminal.ref, remote_addr=None)  # o instalador rodou
    credential.refresh_from_db()
    assert credential.last_seen_at is None and credential.rotated_at > timezone.now() - timedelta(minutes=1)


def _avisos():
    return list(OperatorAlert.objects.filter(type="pos_relay_silent").order_by("pk"))


def test_reserva_reemitida_que_nao_se_apresenta_segue_um_aviso_so():
    credential = _pareado(_balcao())
    _rodadas(2)
    [aviso] = _avisos()
    assert aviso.resolved_at is None and aviso.severity == "critical"

    _instalador_troca_o_codigo(credential)
    _rodadas(3)  # os 15 min do pareamento: três rodadas de 5 min
    aviso.refresh_from_db()
    assert aviso.resolved_at is None, "o pareamento em andamento fechou o aviso sem a reserva se apresentar"

    PrintAgentCredential.objects.filter(pk=credential.pk).update(rotated_at=timezone.now() - timedelta(minutes=16))
    _rodadas(1)  # o prazo venceu e a reserva não se apresentou
    assert _avisos() == [aviso], "o mesmo defeito virou outro aviso (outro e-mail, outro episódio)"
    aviso.refresh_from_db()
    assert aviso.resolved_at is None and "Nunca se apresentou: PDV principal." in aviso.message


def test_reserva_reemitida_que_se_apresenta_fecha_o_aviso():
    credential = _pareado(_balcao())
    _rodadas(2)
    _instalador_troca_o_codigo(credential)
    _rodadas(1)
    from shopman.backstage.services.print_jobs import claim_next_job

    claim_next_job(credential=credential, telemetry={"build": "novo"})  # o agente buscou trabalho: se apresentou
    _rodadas(3)
    [aviso] = _avisos()
    assert aviso.resolved_at is not None


def test_pareamento_de_um_balcao_nao_cala_o_outro_parado_com_o_caixa_aberto():
    _pareado(_balcao("pdv-a", "A"))
    PrintAgentCredential.objects.filter(terminal__ref="pdv-a").update(rotated_at=timezone.now())  # A pareando agora
    parado = _balcao("pdv-b", "B")
    _pareado(parado, visto_ha=timedelta(minutes=30))
    Shift.objects.create(terminal=parado, opened_by=get_user_model().objects.create_user(username="caixa"))
    _rodadas(1)
    [aviso] = _avisos()
    assert aviso.resolved_at is None
    assert "Parou com o caixa aberto: B." in aviso.message
    assert "Nunca se apresentou" not in aviso.message  # A está pareando: ainda não é falha


def test_pareamento_sem_aviso_aberto_nao_abre_aviso():
    terminal = _balcao()
    _pareado(terminal)
    PrintAgentCredential.objects.filter(terminal=terminal).update(rotated_at=timezone.now())
    _rodadas(3)
    assert _avisos() == []
