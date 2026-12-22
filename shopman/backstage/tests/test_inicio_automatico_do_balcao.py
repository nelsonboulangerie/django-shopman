"""O servidor sabe qual início automático ficou de pé no balcão, e `none` vira aviso (#5735, DEV-2026-1552).

Em 22/12 o PC do caixa reiniciou às 17h45 e o agente não voltou sozinho; ninguém sabia se o Windows tinha
a tarefa agendada, o atalho da pasta Inicializar ou nenhum dos dois. O agente relata o modo no `claim`, o
servidor o guarda, e a sonda que já olha o agente (`counter_agent_build`) avisa o `none` com o gesto.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.cashman.models import Terminal

from shopman.backstage.models import PrintAgentCredential
from shopman.backstage.projections.pos_agent import agent_source_build

pytestmark = pytest.mark.django_db


def _claim(client, **autostart):
    terminal = Terminal.objects.create(ref="pdv-main", label="PDV principal")
    credential, token = PrintAgentCredential.issue(terminal=terminal, label="relay")
    resposta = client.post("/api/v1/backstage/print-agent/jobs/claim/", {"build": agent_source_build(), "autostart": autostart},
                           content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}")
    credential.refresh_from_db()
    return resposta, credential


def _sonda():
    from shopman.watchman.registry import build_registry

    return next(check for check in build_registry().checks if check.id == "counter_agent_build").run(None)


@pytest.mark.parametrize("modo,motivo", [("task", ""), ("startup", "o agendador recusou a tarefa (Acesso negado.)")])
def test_tarefa_ou_pasta_inicializar_ficam_guardadas_e_nao_avisam(client, modo, motivo):
    resposta, credential = _claim(client, mode=modo, reason=motivo, checked_at="2026-12-22T21:00:00Z")

    assert resposta.status_code == 204, resposta.content
    assert (credential.update_state or {}).get("autostart", {}).get("mode") == modo, "o servidor não guarda o início automático"
    assert _sonda().status.value == "pass"


def test_sem_inicio_automatico_o_watchman_avisa_com_o_gesto(client, settings):
    motivo = "o agendador recusou a tarefa (Acesso negado.) e a pasta Inicializar também (PermissionError)"
    _resposta, credential = _claim(client, mode="none", reason=motivo, checked_at="2026-12-22T21:00:00Z")
    assert (credential.update_state or {}).get("autostart", {}).get("mode") == "none", "o servidor não guarda o início automático"

    PrintAgentCredential.objects.filter(pk=credential.pk).update(last_seen_at=timezone.now() - timedelta(hours=3))
    resultado = _sonda()  # o aviso vale mesmo com o balcão calado: é ele que explica o silêncio depois do reinício

    assert resultado.status.value == "fail", "o balcão sem início automático não vira aviso"
    onde = resultado.evidence["operator_where"]
    assert "Sem início automático" in onde and "PDV principal" in onde and "PermissionError" in onde
    assert "Abra o instalador de novo no PC do caixa." in onde
    assert "\u2014" not in onde and "\u2013" not in onde


def test_modo_desconhecido_e_recusado(client):
    resposta, _credential = _claim(client, mode="servico")
    assert resposta.status_code == 400
