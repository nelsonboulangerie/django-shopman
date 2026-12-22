"""O servidor guia a atualização do agente do balcão, e o atraso não fica calado (#5618, DEV-2026-1539).

O pdv-main rodou o build de 26/09 enquanto o servidor entregava outro, e só uma visita ao balcão
o trocava. Aqui se prova o lado do servidor: o build esperado e o arquivo saem por rota autenticada
pela credencial do relay; o relato da troca que o agente manda no ``claim`` fica guardado com o
build esperado e desde quando o balcão está atrás; e o Watchman reprova o balcão atrás além do prazo,
dizendo o motivo.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.cashman.models import Terminal

from shopman.backstage.models import PrintAgentCredential
from shopman.backstage.projections.pos_agent import AGENT_SOURCE, agent_source_build

pytestmark = pytest.mark.django_db

RELEASE = "/api/v1/backstage/print-agent/release/"
SOURCE = "/api/v1/backstage/print-agent/release/source/"
CLAIM = "/api/v1/backstage/print-agent/jobs/claim/"


def _pareado() -> tuple[PrintAgentCredential, str]:
    terminal = Terminal.objects.create(ref="pdv-main", label="PDV principal")
    return PrintAgentCredential.issue(terminal=terminal, label="relay")


def _bearer(token: str) -> dict:
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


def test_o_build_esperado_e_o_arquivo_saem_so_pela_credencial_do_relay(client):
    _credential, token = _pareado()
    release = client.get(RELEASE, **_bearer(token))
    assert release.status_code == 200, "o servidor não diz ao balcão o build que espera"
    fonte = AGENT_SOURCE.read_bytes()
    sha256 = hashlib.sha256(fonte).hexdigest()
    assert release.json() == {"build": sha256[:8], "sha256": sha256, "size": len(fonte)}
    assert "no-store" in release["Cache-Control"]

    arquivo = client.get(SOURCE, **_bearer(token))
    assert arquivo.status_code == 200
    assert b"".join(arquivo.streaming_content) == fonte  # o mesmo arquivo do download do Admin

    assert client.get(RELEASE).status_code == 401
    assert client.get(SOURCE, **_bearer("outra.credencial")).status_code == 401


def _claim(client, token: str, **telemetry):
    return client.post(CLAIM, {"build": "97388d53", **telemetry}, content_type="application/json", **_bearer(token))


def test_o_claim_guarda_o_esperado_desde_quando_esta_atras_e_a_ultima_tentativa(client):
    credential, token = _pareado()
    falhou = {"from_build": "97388d53", "to_build": agent_source_build(), "result": "failed",
              "reason": "o build novo saiu ao subir (código 1)", "at": "2026-12-22T15:00:00Z"}
    update = {"running": "97388d53", "expected": agent_source_build(), "checked_at": "2026-12-22T15:00:00Z",
              "last_attempt": falhou}
    assert _claim(client, token, update=update).status_code == 204, "o servidor recusa o relato da troca"
    credential.refresh_from_db()
    estado = getattr(credential, "update_state", None) or {}
    assert estado.get("expected") == agent_source_build(), "o servidor não guarda o build esperado"
    assert estado["behind_since"], "o servidor não sabe desde quando o balcão está desatualizado"
    assert estado["self_update"] is True
    assert estado["last_attempt"] == falhou

    primeira = estado["behind_since"]
    assert _claim(client, token).status_code == 204  # agente antigo: sem relato, campo ausente
    credential.refresh_from_db()
    assert credential.update_state["behind_since"] == primeira  # o prazo conta da primeira vez
    assert credential.update_state["self_update"] is False
    assert credential.update_state["last_attempt"] == falhou

    assert _claim(client, token, build=agent_source_build()).status_code == 204
    credential.refresh_from_db()
    assert credential.update_state["behind_since"] is None


def test_relato_com_campo_desconhecido_e_recusado(client):
    _credential, token = _pareado()
    assert _claim(client, token, update={"running": "x", "senha": "y"}).status_code == 400


def _sonda():
    from shopman.watchman.registry import build_registry

    checks = {check.id: check for check in build_registry().checks}
    assert "counter_agent_build" in checks, "nenhuma sonda do Watchman olha o balcão desatualizado"
    return checks["counter_agent_build"].run(None)


def test_watchman_reprova_o_balcao_atras_do_build_alem_do_prazo_e_diz_o_motivo(settings):
    assert "counter_agent_build" in settings.WATCHMAN["PROFILES"]["alerting"], "o atraso não vira aviso"
    credential, _token = _pareado()
    agora = timezone.now()
    tentativa = {"from_build": "97388d53", "to_build": agent_source_build(), "result": "failed",
                 "reason": "o build novo não respondeu no /health em 30 s", "at": "2026-12-22T15:00:00Z"}
    PrintAgentCredential.objects.filter(pk=credential.pk).update(
        last_seen_at=agora,
        last_build="97388d53",
        update_state={"expected": agent_source_build(), "behind_since": (agora - timedelta(hours=1)).isoformat(),
                      "self_update": True, "last_attempt": tentativa},
    )
    assert _sonda().status.value == "pass"  # dentro do prazo: a troca ainda pode acontecer

    PrintAgentCredential.objects.filter(pk=credential.pk).update(
        update_state={"expected": agent_source_build(), "behind_since": (agora - timedelta(hours=3)).isoformat(),
                      "self_update": True, "last_attempt": tentativa},
    )
    resultado = _sonda()
    assert resultado.status.value == "fail"
    assert "PDV principal (roda 97388d53" in resultado.evidence["operator_where"]
    assert "não respondeu no /health em 30 s" in resultado.evidence["operator_where"]

    PrintAgentCredential.objects.filter(pk=credential.pk).update(last_seen_at=agora - timedelta(hours=1))
    assert _sonda().status.value == "pass"  # balcão calado é da sonda da reserva, não desta
