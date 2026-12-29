"""O "Me avise" de quem desligou as mensagens: a loja diz na hora que o aviso não chegaria (DEV-2026-1992).

A política de privacidade promete as duas metades: o aviso não sai, e a loja diz isso no pedido.
"""

from __future__ import annotations

import pytest
from shopman.guestman.contrib.consent import ConsentService

from shopman.storefront.concierge import tools
from shopman.storefront.models import StockAlertSubscription
from shopman.storefront.services import stock_alerts
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 — fixtures
    SKU,
    conversation,
    ctx,
    customer,
    surface,
)
from shopman.storefront.tests.test_stock_alerts import _authenticate, _publish

pytestmark = pytest.mark.django_db

MESSAGES_OFF = (
    "Suas mensagens estão desligadas, e este aviso não chegaria. Ligue o WhatsApp em Preferências para receber."
)
TRY_AGAIN = "Não foi possível anotar este aviso agora. Tente de novo em instantes."


def _ask(client, sku, body):
    return client.post(f"/api/v1/availability/{sku}/notify/", body)


@pytest.mark.parametrize("asked_before_login", [False, True])
def test_quem_desligou_as_mensagens_fica_sabendo_na_hora_e_nada_e_anotado(client, asked_before_login):
    product = _publish(sku="SKU-MSG-OFF")
    body = {"adult_declared": True}
    if asked_before_login:
        prepared = client.post(f"/api/v1/availability/{product.sku}/notify/intent/", body).json()
        body = {"intent_ref": prepared["intent_ref"]}
    person = _authenticate(client, ref="CUS-MSG-OFF")
    ConsentService.revoke_consent(person.ref, "whatsapp")

    response = _ask(client, product.sku, body)

    assert (response.status_code, response.json()) == (400, {"detail": MESSAGES_OFF, "field": "whatsapp"})
    assert not StockAlertSubscription.objects.exists()


def test_quem_nunca_escolheu_novidades_continua_podendo_pedir(client):
    product = _publish(sku="SKU-MSG-NUNCA")
    _authenticate(client, ref="CUS-MSG-NUNCA")

    assert _ask(client, product.sku, {"adult_declared": True}).status_code == 200
    assert StockAlertSubscription.objects.count() == 1


def _lookup_down(monkeypatch):
    monkeypatch.setattr(ConsentService, "get_consents", lambda *_args, **_kwargs: 1 / 0)


def test_consulta_que_falha_nao_diz_que_a_pessoa_desligou(client, monkeypatch):
    product = _publish(sku="SKU-MSG-NAO-SEI")
    person = _authenticate(client, ref="CUS-MSG-NAO-SEI")
    ConsentService.grant_consent(person.ref, "whatsapp")
    _lookup_down(monkeypatch)

    response = _ask(client, product.sku, {"adult_declared": True})

    assert (response.status_code, response.json()) == (503, {"detail": TRY_AGAIN})
    assert not StockAlertSubscription.objects.exists()


def test_telefone_que_nao_se_consegue_consultar_tambem_e_nao_sei(monkeypatch):
    monkeypatch.setattr("shopman.guestman.services.customer.get_by_phone", lambda _phone: 1 / 0)
    answer = getattr(stock_alerts, "messages_off", lambda **_: "sem resposta")
    assert answer(phone="+5543999997012") is None


@pytest.mark.parametrize("said", [MESSAGES_OFF, TRY_AGAIN])
def test_a_conversa_diz_o_mesmo_e_nao_oferece_o_aviso(ctx, monkeypatch, said):  # noqa: F811
    if said == TRY_AGAIN:
        _lookup_down(monkeypatch)
    else:
        ConsentService.revoke_consent(ctx.conversation.customer_ref, "whatsapp")

    result = tools.notify_when_available(ctx, SKU)

    assert (result["ok"], result.get("message")) == (False, said)
    assert not StockAlertSubscription.objects.exists()
