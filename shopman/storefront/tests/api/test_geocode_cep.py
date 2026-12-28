"""POST /api/v1/geocode/cep/: o endereço de um CEP, pelo servidor (DEV-2026-1804).

"Esse CEP não existe" e "a consulta não respondeu" são respostas diferentes: só a segunda vira aviso.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from django.core.cache import cache

from shopman.backstage.models import OperatorAlert

pytestmark = pytest.mark.django_db

URL = "/api/v1/geocode/cep/"
RUA_PARA = {"cep": "86010-450", "logradouro": "Rua Pará", "bairro": "Centro", "localidade": "Londrina", "uf": "pr"}


class _Reply:
    def __init__(self, body: object):
        self._raw = body if isinstance(body, bytes) else json.dumps(body).encode()

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture(autouse=True)
def _clean(settings):
    settings.RATELIMIT_ENABLE = False
    cache.clear()
    yield
    cache.clear()


def _viacep(*replies):
    """O ViaCEP do teste: cada item é um corpo, ou a exceção que a rede levanta."""
    effects = [r if isinstance(r, Exception) else _Reply(r) for r in replies]
    return patch("urllib.request.urlopen", side_effect=effects)


def _ask(client, cep="86010-450"):
    return client.post(URL, {"cep": cep}, content_type="application/json")


def _found(client, cep="86010-450") -> dict:
    response = _ask(client, cep)
    assert response.status_code == 200
    return response.json()


def test_o_cep_devolve_rua_bairro_cidade_e_uf_e_so_o_cep_sai_da_casa(client):
    with _viacep(RUA_PARA) as sent:
        found = _found(client)
        assert _found(client, "86010450") == found  # sem máscara, é o mesmo: vem do cache
    assert found == {
        "route": "Rua Pará", "neighborhood": "Centro", "city": "Londrina", "state_code": "PR",
        "postal_code": "86010-450", "formatted_address": "Rua Pará, Centro, Londrina/PR",
    }
    assert sent.call_count == 1
    request = sent.call_args.args[0]
    assert request.full_url == "https://viacep.com.br/ws/86010450/json/"
    assert request.data is None and dict(request.header_items()) == {"Accept": "application/json"}
    assert 0 < sent.call_args.kwargs["timeout"] <= 5


def test_cep_geral_de_cidade_vem_sem_rua(client):
    with _viacep({"cep": "86630-000", "logradouro": "", "bairro": "", "localidade": "Cidade", "uf": "PR"}):
        body = _found(client, "86630000")
    assert (body["route"], body["neighborhood"], body["city"]) == ("", "", "Cidade")
    assert body["formatted_address"] == "Cidade/PR"


@pytest.mark.parametrize("erro", ["true", True])
def test_cep_que_nao_existe_e_404_nomeado_sem_aviso_e_fica_no_cache(client, erro):
    with _viacep({"erro": erro}) as sent:
        first, second = _ask(client), _ask(client)
    assert [r.status_code for r in (first, second)] == [404, 404]
    assert sent.call_count == 1
    assert second.json()["error"] == {"code": "cep_not_found"}
    assert not OperatorAlert.objects.filter(type="integration_failed").exists()


@pytest.mark.parametrize(
    "falha", [TimeoutError("timed out"), b"<html>bloqueado</html>", ["lista"], {"logradouro": "Rua X"}],
    ids=["rede", "html", "lista", "sem-cidade"],
)
def test_consulta_que_nao_respondeu_e_502_com_aviso_e_a_volta_fecha_o_aviso(client, falha):
    with _viacep(falha, RUA_PARA):
        failed = _ask(client)
        assert failed.status_code == 502
        assert "error" not in failed.json()
        alert = OperatorAlert.objects.get(type="integration_failed")
        assert "Busca de CEP" in alert.message and "86010" not in alert.message
        # A falha não ficou no cache: a segunda consulta pergunta de novo, e o aviso se fecha.
        assert _ask(client).status_code == 200
    alert.refresh_from_db()
    assert alert.resolved_at is not None


@pytest.mark.parametrize("cep", ["", "8601045", "860104500", "rua para", None])
def test_o_que_nao_e_cep_nao_sai_da_casa(client, cep):
    with _viacep() as sent:
        assert _ask(client, cep).status_code == 400
    assert not sent.called


def test_a_consulta_tem_limite_de_uso_por_pessoa(client, settings):
    settings.RATELIMIT_ENABLE = True
    with _viacep(RUA_PARA):
        codes = [_ask(client).status_code for _ in range(31)]
    assert codes == [200] * 30 + [429]


def test_a_politica_de_privacidade_diz_que_o_viacep_recebe_o_cep(settings):
    from shopman.shop.privacy_inventory import active_processors

    settings.SHOPMAN_ENVIRONMENT = "production"
    shares = {processor.key: processor.shares for processor in active_processors()}
    assert "CEP" in shares.get("viacep", "")
