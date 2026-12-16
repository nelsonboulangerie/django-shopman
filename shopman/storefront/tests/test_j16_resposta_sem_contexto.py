# ruff: noqa: F401, F811
"""A J16 pede a resposta sem o contexto do site do jeito que a casa a dá (#3294).

Desde #3621 a mesma mensagem repetida não gera segundo link (``already_answered``); a resposta
sem contexto nasce quando o texto da mensagem não chega ao External Request. A sequência da
J16 roda no endpoint de verdade (``AccessLinkCreateView``), com o texto que a jornada manda.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from shopman.doorman.services.link_state import store_state

from shopman.storefront.tests.test_concierge_engine import PHONE, SUBJECT, customer
from shopman.storefront.tests.test_concierge_login_pelo_whatsapp import REAL, delivered

pytestmark = pytest.mark.django_db

J16 = Path(__file__).resolve().parents[3] / "surfaces/storefront-nuxt/tests/journeys/j16-finalizar-depois-de-entrar.spec.ts"


def _texto_que_nao_chegou() -> str:
    achado = re.search(r"^const TEXT_THAT_DID_NOT_ARRIVE = '([^']+)'$", J16.read_text(encoding="utf-8"), re.M)
    assert achado, "a J16 diz o que chega ao External Request no lugar do texto da mensagem"
    return achado.group(1)


def _manychat(customer, text, settings):
    from django.test import RequestFactory
    from shopman.doorman.views.access_link import AccessLinkCreateView

    settings.DOORMAN = {**getattr(settings, "DOORMAN", {}), "ACCESS_LINK_API_KEY": "chave-de-teste"}
    request = RequestFactory().post(
        "/auth/access-link/create/",
        json.dumps({"customer_id": str(customer.uuid), "access_code": text, "subscriber_id": SUBJECT,
                    "whatsapp_id": PHONE}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer chave-de-teste",
    )
    response = AccessLinkCreateView.as_view()(request)
    assert response.status_code == 200, response.content
    return json.loads(response.content)


def test_a_sequencia_da_j16_da_a_resposta_sem_o_contexto_do_site(customer, delivered, settings, monkeypatch):
    texto = _texto_que_nao_chegou()
    # O ManyChat da pilha não guarda a última mensagem: a pergunta a ele volta vazia.
    monkeypatch.setattr("shopman.guestman.adapters.auth.ManychatIdentityBridge.last_input_text", lambda self, sid: "")
    code = store_state({"site_return": "phone", "next": "/finalizar"})

    primeira = _manychat(customer, REAL.format(code=code), settings)
    assert primeira["access_url"]

    repetida = _manychat(customer, REAL.format(code=code), settings)
    assert repetida.get("already_answered") is True
    assert "access_url" not in repetida

    sem_texto = _manychat(customer, texto, settings)
    assert sem_texto["handoff_expired"] is True
    assert sem_texto["access_url"]
