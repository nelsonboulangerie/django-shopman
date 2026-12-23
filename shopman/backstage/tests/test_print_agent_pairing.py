"""O balcão troca o código de uma vez pela credencial do relay (DEV-2026-1508).

O código nasce no Admin, vai dentro do comando e vale 10 minutos, uma vez, só
para o terminal em que nasceu. Cada recusa tem a sua causa, que o instalador
traduz para a pessoa no balcão. Quem gerou, quando foi usado e de qual IP ficam
guardados no próprio código.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from shopman.cashman.models import Terminal

from shopman.backstage.models import PrintAgentCredential, PrintAgentPairing
from shopman.backstage.services.print_agent_pairing import create_pairing

pytestmark = pytest.mark.django_db

URL = "api-backstage-print-agent-pair"


@pytest.fixture(autouse=True)
def _limite_zerado():
    cache.clear()
    yield
    cache.clear()


def _terminal(ref="pdv-main", label="PDV principal") -> Terminal:
    return Terminal.objects.create(ref=ref, label=label)


def _gerente():
    return get_user_model().objects.create_user(username="gerente", password="x", is_staff=True)


def _trocar(client, code, station="pdv-main", addr="203.0.113.7"):
    return client.post(
        reverse(URL),
        {"code": code, "station": station},
        content_type="application/json",
        REMOTE_ADDR=addr,
    )


def test_codigo_valido_vira_credencial_que_autentica_e_o_fato_fica(client):
    terminal = _terminal()
    gerente = _gerente()
    pairing, code = create_pairing(terminal, user=gerente)

    response = _trocar(client, code)

    assert response.status_code == 200, response.content
    assert "no-store" in response["Cache-Control"]
    bearer = response.json()["relay_token"]
    credential = PrintAgentCredential.authenticate(bearer)
    assert credential is not None and credential.terminal == terminal
    pairing.refresh_from_db()
    assert pairing.created_by == gerente
    assert pairing.used_at is not None
    assert pairing.used_from_addr == "203.0.113.7"
    assert code not in pairing.code_digest


def test_o_mesmo_codigo_nao_vale_duas_vezes(client):
    _, code = create_pairing(_terminal(), user=None)
    assert _trocar(client, code).status_code == 200

    again = _trocar(client, code)

    assert again.status_code == 409
    assert again.json()["error"]["code"] == "pairing_used"
    assert PrintAgentCredential.objects.count() == 1


def test_codigo_vencido_diz_que_venceu_e_nao_emite(client):
    pairing, code = create_pairing(_terminal(), user=None)
    PrintAgentPairing.objects.filter(pk=pairing.pk).update(expires_at=timezone.now() - timedelta(seconds=1))

    response = _trocar(client, code)

    assert response.status_code == 410
    assert response.json()["error"]["code"] == "pairing_expired"
    assert "10 minutos" in response.json()["detail"]
    assert "Baixe outro instalador" in response.json()["error"]["recovery"]
    assert PrintAgentCredential.objects.count() == 0


def test_codigo_de_outro_terminal_nao_vale_aqui(client):
    _terminal("pdv-b", "B")
    _, code = create_pairing(_terminal(), user=None)

    response = _trocar(client, code, station="pdv-b")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "pairing_unknown"
    assert PrintAgentCredential.objects.count() == 0


def test_codigo_substituido_por_um_mais_novo_nao_vale(client):
    terminal = _terminal()
    _, old_code = create_pairing(terminal, user=None)
    create_pairing(terminal, user=None)

    response = _trocar(client, old_code)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "pairing_replaced"


def test_codigo_inventado_e_recusado_sem_dizer_de_quem_e(client):
    _terminal()

    response = _trocar(client, "codigo-que-ninguem-gerou")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "pairing_unknown"


def test_trocar_rotaciona_o_mesmo_par_e_limpa_a_presenca_anterior(client):
    terminal = _terminal()
    credential, old_bearer = PrintAgentCredential.issue(terminal=terminal, label="antigo")
    credential.last_seen_at = timezone.now()
    credential.last_build = "build-antigo"
    credential.save(update_fields=("last_seen_at", "last_build"))
    _, code = create_pairing(terminal, user=None)

    bearer = _trocar(client, code).json()["relay_token"]

    credential.refresh_from_db()
    assert PrintAgentCredential.authenticate(old_bearer) is None
    assert PrintAgentCredential.authenticate(bearer) == credential
    assert PrintAgentCredential.objects.filter(terminal=terminal).count() == 1
    assert credential.last_seen_at is None and credential.last_build == ""


def test_limite_por_ip_segura_tentativa_em_serie(client):
    _terminal()

    answers = [_trocar(client, f"chute-{n:02d}-xxxxxxxxxxxx").status_code for n in range(11)]

    assert answers[:10] == [404] * 10
    assert answers[10] == 429
    limited = _trocar(client, "chute-mais-um-xxxxxxxxxx").json()
    assert limited["error"]["code"] == "pairing_rate_limited" and limited["error"]["recovery"]
    # Outro IP não paga pelo vizinho.
    assert _trocar(client, "chute-de-outro-ip-xxxxx", addr="198.51.100.9").status_code == 404


def test_endpoint_recusa_campo_a_mais_mesmo_com_sessao(client):
    _, code = create_pairing(_terminal(), user=None)
    client.force_login(_gerente())

    response = client.post(
        reverse(URL),
        {"code": code, "station": "pdv-main", "relay_token": "x"},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert PrintAgentCredential.objects.count() == 0
