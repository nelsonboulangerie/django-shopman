"""A reserva do agente do balcão (o relay) nunca fica parada em silêncio (DEV-2026-1497).

O pdv-main teve a credencial pareada em 11/09/2026 e nunca se apresentou: o Admin dizia
"Aguardando o agente" para sempre, o tablet ouvia "não responde há pouco" e ninguém foi avisado.
Aqui se prova que o Watchman vê, que o gerente recebe a frase com o gesto, que a página do Admin
diz o que aconteceu e põe o comando completo no passo de instalar, e que a faixa "Copie agora"
aparece uma vez só.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from shopman.cashman.models import Shift, Terminal

from shopman.backstage.models import OperatorAlert, PrintAgentCredential

pytestmark = pytest.mark.django_db

AGENT = {"adapter": "agent", "agent_url": "http://127.0.0.1:47811", "token": "token-do-balcao-com-tamanho"}
PRINTER = {
    "enabled": True, "adapter": "driver", "model": "epson-tm-t20", "role": "preparation", "roll_width_mm": 80,
    "label_width_mm": 60, "label_height_mm": 40, "label_print_width_mm": 52, "label_cut_mode": "none",
}


def _balcao(ref="pdv-main", label="PDV principal") -> Terminal:
    return Terminal.objects.create(ref=ref, label=label, metadata={"hardware": {"cash_drawer": AGENT, "printer": PRINTER}})


def _pareado(terminal, *, ha=timedelta(days=100), visto_ha=None) -> PrintAgentCredential:
    credential, _secret = PrintAgentCredential.issue(terminal=terminal, label="relay")
    quando = timezone.now() - ha
    visto = timezone.now() - visto_ha if visto_ha is not None else None
    PrintAgentCredential.objects.filter(pk=credential.pk).update(rotated_at=quando, created_at=quando, last_seen_at=visto)
    credential.refresh_from_db()
    return credential


def _sonda():
    from shopman.watchman.registry import build_registry

    checks = {check.id: check for check in build_registry().checks}
    assert "print_relay" in checks, "nenhuma sonda do Watchman olha a reserva do agente: ela para calada"
    return checks["print_relay"].run(None)


def test_reserva_que_nunca_se_apresentou_reprova_a_sonda_com_o_nome_do_terminal():
    _pareado(_balcao())
    resultado = _sonda()
    assert resultado.status.value == "fail"
    assert resultado.evidence["never_presented"] == ["PDV principal"]
    assert resultado.evidence["operator_where"] == "Nunca se apresentou: PDV principal."


def test_recem_pareada_viva_ou_parada_com_caixa_fechado_nao_reprova():
    _pareado(_balcao("pdv-b", "B"), visto_ha=timedelta(seconds=5))
    _pareado(_balcao("pdv-c", "C"), visto_ha=timedelta(hours=12))  # caixa fechado: balcão desligado
    assert _sonda().status.value == "skipped"  # não reprova, e também não prova que C voltou (DEV-2026-1661)
    # O dono ainda está rodando o comando: a rodada não julga (não abre nem fecha aviso, DEV-2026-1583).
    _pareado(_balcao("pdv-a", "A"), ha=timedelta(minutes=2))
    assert _sonda().status.value == "skipped"


def test_reserva_que_parou_com_o_caixa_aberto_reprova():
    terminal = _balcao()
    _pareado(terminal, visto_ha=timedelta(minutes=30))
    user = get_user_model().objects.create_user(username="caixa")
    Shift.objects.create(terminal=terminal, opened_by=user)
    resultado = _sonda()
    assert resultado.status.value == "fail"
    assert resultado.evidence["stopped_with_open_shift"] == ["PDV principal"]


def _so_a_sonda(settings):
    alerting = settings.WATCHMAN["ALERTING"].get("print_relay")
    assert alerting, "a reserva parada não vira aviso: falta o texto do perfil alerting"
    alerting = {**alerting, "every_minutes": 0}  # cada chamada aqui é uma rodada de 5 min (#5737)
    settings.WATCHMAN = {"CHECKS": ["shopman.backstage.watchman_checks.PrintRelayCheck"],
                         "PROFILES": {"alerting": ["print_relay"]}, "ALERTING": {"print_relay": alerting}}
    cache.clear()


def test_o_gerente_recebe_o_aviso_com_onde_e_o_gesto(settings):
    assert "print_relay" in settings.WATCHMAN["PROFILES"]["alerting"], "a sonda da reserva não está no alerting"
    _so_a_sonda(settings)
    _pareado(_balcao())
    call_command("check_watchman_alerts", stdout=StringIO())
    [aviso] = OperatorAlert.objects.filter(type="pos_relay_silent", resolved_at__isnull=True)
    assert aviso.audience == "operations"  # o gerente vê; não é aviso só da TI
    assert "Nunca se apresentou: PDV principal." in aviso.message
    assert "Baixar instalador" in aviso.message


def test_tablet_ouve_que_a_reserva_nunca_foi_ligada_e_nao_que_parou_ha_pouco():
    from shopman.backstage.services.drawer_pulse import relay_capability

    terminal = _balcao()
    _pareado(terminal)
    reason = relay_capability(terminal)["reason"]
    assert "há pouco" not in reason
    assert "Baixar instalador" in reason


@pytest.fixture
def gerente(client, settings):
    from shopman.shop.models import Shop

    settings.SHOPMAN_OPERATOR_API_HOST = "api.exemplo.test"  # sem ele a página não pareia

    Shop.objects.create(name="Loja")
    user = get_user_model().objects.create_user(username="dono", is_staff=True, is_superuser=True)
    client.force_login(user)
    return user


def test_pagina_diz_que_nunca_se_apresentou_e_o_passo_de_instalar_e_o_comando_completo(client, gerente):
    _pareado(_balcao())
    url = reverse("admin_console_pos_counter_agent", args=["pdv-main"]) + "?so=windows"
    html = client.get(url).content.decode()
    assert "Nunca se apresentou" in html
    assert "Este balcão foi instalado sem a reserva" in html
    # O comando sem a reserva foi o que deixou o pdv-main 3 meses sem ela: aqui ele não aparece.
    assert "--install --token" not in html


def test_faixa_do_comando_gerado_aparece_uma_vez_so(client, gerente):
    credential = _pareado(_balcao())
    url = reverse("admin_console_pos_counter_agent", args=["pdv-main"]) + "?so=windows"
    response = client.post(
        url,
        {"action": "issue_relay", "expected_credential_version": f"{credential.ref}:{credential.rotated_at.isoformat()}"},
    )
    html = response.content.decode()
    assert "--pair " in html
    assert html.count("Comando completo gerado.") == 1


def test_aviso_aberto_troca_o_terminal_quando_outro_e_que_parou(settings):
    _so_a_sonda(settings)
    a = _pareado(_balcao("pdv-a", "A"))
    b = _pareado(_balcao("pdv-b", "B"), visto_ha=timedelta(seconds=5))
    call_command("check_watchman_alerts", stdout=StringIO())
    call_command("check_watchman_alerts", stdout=StringIO())
    aviso = OperatorAlert.objects.get(type="pos_relay_silent", resolved_at__isnull=True)
    assert aviso.severity == "critical" and "Nunca se apresentou: A." in aviso.message

    PrintAgentCredential.objects.filter(pk=a.pk).update(last_seen_at=timezone.now())
    PrintAgentCredential.objects.filter(pk=b.pk).update(last_seen_at=None)
    call_command("check_watchman_alerts", stdout=StringIO())
    aviso.refresh_from_db()
    assert "Nunca se apresentou: B." in aviso.message
    assert "Nunca se apresentou: A." not in aviso.message


def test_aviso_aberto_tira_o_terminal_que_voltou_e_mantem_o_que_segue_parado(settings):
    _so_a_sonda(settings)
    a = _pareado(_balcao("pdv-a", "A"))
    b = _balcao("pdv-b", "B")
    _pareado(b, visto_ha=timedelta(minutes=30))
    Shift.objects.create(terminal=b, opened_by=get_user_model().objects.create_user(username="caixa"))
    call_command("check_watchman_alerts", stdout=StringIO())
    call_command("check_watchman_alerts", stdout=StringIO())
    aviso = OperatorAlert.objects.get(type="pos_relay_silent", resolved_at__isnull=True)
    assert "Nunca se apresentou: A." in aviso.message and "Parou com o caixa aberto: B." in aviso.message

    PrintAgentCredential.objects.filter(pk=a.pk).update(last_seen_at=timezone.now())
    call_command("check_watchman_alerts", stdout=StringIO())
    aviso.refresh_from_db()
    assert "Parou com o caixa aberto: B." in aviso.message
    assert "Nunca se apresentou: A." not in aviso.message
