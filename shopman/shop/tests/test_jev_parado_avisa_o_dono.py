"""O Jev parado (sem saldo, chave recusada, fora do ar) vira aviso ao dono (#4146).

O aviso ``ai_no_balance`` (#5134) nasceu para as conexões no formato Anthropic, que
levantam exceção com ``status_code``. O Jev não chegava lá por dois caminhos:

- ``ai.jev_post`` devolve a resposta HTTP sem levantar: um 402, 401 ou 503 era
  acertado como sucesso (``AiInvocation`` OK) e ainda fechava o aviso da conexão;
- o juiz de incidentes levanta o ``requests.HTTPError`` do ``raise_for_status``, que
  guarda o código em ``error.response.status_code``, e o freio só lia ``error.status_code``.

A mesma via do sem saldo atende agora as três causas: um aviso por conexão e causa,
com a conexão, a função e o gesto que resolve, que fecha quando ela volta a responder.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx
import pytest
import requests
from django.test import override_settings
from django.urls import reverse

from shopman.backstage.incidents import judge
from shopman.backstage.incidents.remedies import BY_KEY
from shopman.backstage.models import OperatorAlert
from shopman.shop import ai, ai_governor
from shopman.shop.models import AiInvocation, AiOutcome, AIProtocol, Shop
from shopman.shop.tests.ai_support import configure_ai

pytestmark = pytest.mark.django_db

TYPES = ("ai_no_balance", "ai_key_refused", "ai_provider_down")


@pytest.fixture
def jev():
    Shop.load() or Shop.objects.create(name="Loja")
    # Um ref diferente de "jev": o aviso tem de dizer a conexão de verdade.
    configure_ai("jev-test-key", protocol=AIProtocol.JEV, model="jev-latest", ref="typesafe")
    return ai.jev_endpoint(customer_text=False)


def _response(status: int, payload: dict | None = None):
    response = mock.Mock(status_code=status)
    response.json.return_value = payload if payload is not None else {}
    return response


def _post(endpoint, *, status: int = 200, raises: Exception | None = None):
    url, key, model = endpoint
    session = mock.Mock()
    if raises is not None:
        session.post.side_effect = raises
    else:
        session.post.return_value = _response(status, {"usage": {"input_tokens": 10}} if status < 400 else {})
    return ai.jev_post(session, url, key, {"q": 1}, timeout=5, model=model)


def _open(alert_type: str):
    return list(OperatorAlert.objects.filter(type=alert_type, resolved_at__isnull=True))


def test_jev_sem_saldo_abre_o_aviso_da_conexao_e_nao_conta_como_sucesso(jev):
    for _ in range(3):
        assert _post(jev, status=402).status_code == 402, "quem chama segue lendo a resposta"

    row = AiInvocation.objects.filter(purpose="decision").first()
    assert row is not None and row.outcome == AiOutcome.ERROR, "o 402 não é chamada que passou"
    assert row.connection_ref == "typesafe"
    alerts = _open("ai_no_balance")
    assert len(alerts) == 1, "um aviso por conexão, e não um por recusa"
    assert "'typesafe'" in alerts[0].message and "sem saldo" in alerts[0].message
    assert alerts[0].audience == "finance"


@pytest.mark.parametrize("status", [401, 403])
def test_jev_com_chave_recusada_abre_aviso_que_manda_conferir_a_chave(jev, status):
    _post(jev, status=status)
    _post(jev, status=status)

    alerts = _open("ai_key_refused")
    assert len(alerts) == 1
    message = alerts[0].message
    assert "'typesafe'" in message and "chave" in message
    assert ai.PURPOSES["decision"] in message, "o aviso diz qual função foi recusada"
    assert "Conexões de IA" in message, "o aviso diz onde trocar a chave"
    assert alerts[0].severity == "error" and alerts[0].audience == "finance"
    assert "—" not in message and "–" not in message
    assert not _open("ai_no_balance")


@pytest.mark.parametrize(
    "falha",
    [
        {"status": 503},
        {"raises": requests.ConnectionError("conexão recusada")},
        {"raises": requests.Timeout("tempo esgotado")},
    ],
    ids=["http-503", "sem-conexao", "sem-resposta"],
)
def test_jev_fora_do_ar_abre_aviso_que_fecha_sozinho(jev, falha):
    if "raises" in falha:
        with pytest.raises(type(falha["raises"])):
            _post(jev, **falha)
    else:
        _post(jev, **falha)

    alerts = _open("ai_provider_down")
    assert len(alerts) == 1
    message = alerts[0].message
    assert "'typesafe'" in message and "fora do ar" in message
    assert "fecha sozinho" in message and "Inteligência artificial" in message
    assert "—" not in message and "–" not in message


def test_resposta_boa_do_jev_fecha_os_avisos_da_conexao(jev):
    _post(jev, status=402)
    _post(jev, status=401)
    _post(jev, status=502)
    assert all(_open(t) for t in TYPES)

    _post(jev, status=200)

    assert not any(_open(t) for t in TYPES)
    assert OperatorAlert.objects.filter(type__in=TYPES, resolved_at__isnull=False).count() == 3


@pytest.mark.parametrize("status", [400, 404, 422, 429])
def test_outra_resposta_de_erro_fica_como_falha_sem_abrir_nem_fechar_aviso(jev, status):
    _post(jev, status=402)
    _post(jev, status=status)

    assert AiInvocation.objects.filter(purpose="decision", outcome=AiOutcome.ERROR).count() == 2
    assert not _open("ai_key_refused") and not _open("ai_provider_down")
    assert len(_open("ai_no_balance")) == 1, f"um {status} não é o Jev voltando a responder"


def test_juiz_de_incidentes_com_jev_sem_saldo_abre_o_aviso(jev):
    resolved = ai.resolve("incident")
    remedy = next(r for r in BY_KEY.values() if r.judge_criteria)
    refused = requests.Response()
    refused.status_code = 402
    refused.url = resolved.base_url or ai.JEV_DEFAULT_URL

    with mock.patch("requests.post", return_value=refused), pytest.raises(requests.HTTPError):
        judge._ask_jev(resolved, purpose="incident", alert_type="x", remedy=remedy, evidence="y")

    alerts = _open("ai_no_balance")
    assert len(alerts) == 1 and "'typesafe'" in alerts[0].message


def test_conexao_llm_com_chave_recusada_tambem_avisa_mas_timeout_e_5xx_nao():
    Shop.load() or Shop.objects.create(name="Loja")
    configure_ai(ref="claude")
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    errors = [
        anthropic.AuthenticationError("401", response=httpx.Response(401, request=request), body=None),
        anthropic.APITimeoutError(request=request),
        anthropic.InternalServerError("503", response=httpx.Response(503, request=request), body=None),
    ]
    messages = SimpleNamespace(create=mock.Mock(side_effect=errors))
    with mock.patch("anthropic.Anthropic", return_value=SimpleNamespace(messages=messages)):
        client, model = ai.anthropic_client("copy")
        for expected in (anthropic.AuthenticationError, anthropic.APITimeoutError, anthropic.InternalServerError):
            with pytest.raises(expected):
                client.messages.create(model=model, max_tokens=5, messages=[])

    assert len(_open("ai_key_refused")) == 1
    # Timeout e 5xx de LLM chegam depois do retry do SDK, no prazo de quem chama: não é queda do provedor.
    assert not _open("ai_provider_down")


def test_is_no_balance_le_o_codigo_do_http_error():
    error = requests.HTTPError("402", response=_response(402))
    assert ai_governor.is_no_balance(error)


@pytest.mark.parametrize("alert_type", TYPES)
def test_aviso_do_provedor_leva_as_conexoes_de_ia(alert_type):
    from shopman.backstage.projections.alerts import alert_context_href, alert_home

    alert = OperatorAlert(type=alert_type, severity="error", message="A conexão de IA 'x' parou.")
    with override_settings(SHOPMAN_ADMIN_HOST="admin.test"):
        href, label = alert_context_href(alert, surface="")
    assert href.endswith(reverse("admin:shop_aiconnection_changelist"))
    assert label == "Abrir conexões de IA"
    assert alert.get_type_display() != alert_type, "o tipo tem rótulo"
    assert alert_home(alert_type) == ("admin", reverse("admin:shop_aiconnection_changelist"), label)
