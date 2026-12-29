"""A sonda ``cep_lookup`` do Watchman: este servidor alcança o ViaCEP? (DEV-2026-NNNN)"""

from __future__ import annotations

import io
import json
import urllib.error
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.cache import cache
from django.core.management import CommandError, call_command

from shopman.backstage.models import OperatorAlert

pytestmark = pytest.mark.django_db

SE = {"cep": "01001-000", "logradouro": "Praça da Sé", "bairro": "Sé", "localidade": "São Paulo", "uf": "SP"}


class _Reply(io.BytesIO):
    def __init__(self, body):
        super().__init__(json.dumps(body).encode())


def _check(reply) -> tuple[dict, list[str]]:
    """O comando que se roda no servidor: o resultado da sonda e os endereços perguntados."""
    assert settings.WATCHMAN["PROFILES"].get("cep") == ["cep_lookup"]
    out, asked = io.StringIO(), []

    def urlopen(request, timeout):
        asked.append(request.full_url)
        if isinstance(reply, Exception):
            raise reply
        return _Reply(reply)

    with patch("urllib.request.urlopen", urlopen):
        try:
            call_command("watchman", "check", "--profile", "cep", "--format", "json", stdout=out)
        except CommandError:
            pass  # perfil que não passa sai com erro; o relatório já foi escrito
    return json.loads(out.getvalue())["checks"][0], asked


def test_passa_quando_o_viacep_responde_a_este_servidor():
    cache.clear()
    for _ in range(2):  # sem cache: cada conferência pergunta de novo
        result, asked = _check(SE)
        assert result["status"] == "pass"
        assert asked == ["https://viacep.com.br/ws/01001000/json/"]


@pytest.mark.parametrize(("reply", "said"), [
    (urllib.error.URLError("sem rota"), "did not answer"), ({"erro": "true"}, "denied a known postal code"),
])
def test_reprova_quando_nao_alcanca_ou_a_resposta_nao_presta(reply, said):
    result, _asked = _check(reply)
    assert result["status"] == "fail" and said in result["summary"] and result["remediation"]


def test_a_falha_abre_o_aviso_do_uso_real_e_a_volta_o_fecha():
    _check(urllib.error.URLError("sem rota"))
    alert = OperatorAlert.objects.get(type="integration_failed")
    assert not alert.acknowledged
    _check(SE)
    alert.refresh_from_db()
    assert alert.resolved_at is not None


def test_nao_entra_em_nenhuma_ronda():
    profiles = settings.WATCHMAN["PROFILES"]
    assert [name for name, checks in profiles.items() if "cep_lookup" in checks] == ["cep"]
