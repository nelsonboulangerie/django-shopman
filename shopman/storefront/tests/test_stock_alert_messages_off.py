"""O "Me avise" de quem desligou as mensagens: a loja diz na hora que o aviso não chegaria (DEV-2026-1992).

A política de privacidade promete as duas metades: o aviso não sai, e a loja diz isso no pedido.
"""

from __future__ import annotations

import pytest
from shopman.guestman.contrib.consent import ConsentService

from shopman.shop.privacy_inventory import ai_role_and_shares
from shopman.storefront.concierge import tools
from shopman.storefront.concierge.observation_privacy import redact_observation_text
from shopman.storefront.models import StockAlertSubscription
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


def _ask(client, sku, body):
    return client.post(f"/api/v1/availability/{sku}/notify/", body)


def test_quem_desligou_as_mensagens_fica_sabendo_na_hora_e_nada_e_anotado(client):
    product = _publish(sku="SKU-MSG-OFF")
    person = _authenticate(client, ref="CUS-MSG-OFF")
    ConsentService.revoke_consent(person.ref, "whatsapp")

    response = _ask(client, product.sku, {"adult_declared": True})

    assert response.status_code == 400
    assert response.json() == {"detail": MESSAGES_OFF, "field": "whatsapp"}
    assert not StockAlertSubscription.objects.exists()


def test_quem_pediu_antes_de_entrar_tambem_fica_sabendo(client):
    product = _publish(sku="SKU-MSG-OFF-INTENT")
    prepared = client.post(f"/api/v1/availability/{product.sku}/notify/intent/", {"adult_declared": True}).json()
    person = _authenticate(client, ref="CUS-MSG-OFF-INTENT")
    ConsentService.revoke_consent(person.ref, "whatsapp")

    response = _ask(client, product.sku, {"intent_ref": prepared["intent_ref"]})

    assert (response.status_code, response.json().get("detail")) == (400, MESSAGES_OFF)
    assert not StockAlertSubscription.objects.exists()


def test_quem_nunca_escolheu_novidades_continua_podendo_pedir(client):
    product = _publish(sku="SKU-MSG-NUNCA")
    _authenticate(client, ref="CUS-MSG-NUNCA")

    assert _ask(client, product.sku, {"adult_declared": True}).status_code == 200
    assert StockAlertSubscription.objects.count() == 1


def test_a_conversa_diz_o_mesmo_e_nao_oferece_o_aviso(ctx):  # noqa: F811
    ConsentService.revoke_consent(ctx.conversation.customer_ref, "whatsapp")

    result = tools.notify_when_available(ctx, SKU)

    assert result.get("message") == MESSAGES_OFF and result["ok"] is False
    assert not StockAlertSubscription.objects.exists()


@pytest.mark.parametrize("card", [
    "4111 1111 1111 1111", "4111-1111-1111-1111", "4111.1111.1111.1111", "4111111111111111",
    "4111/1111/1111/1111", "4111_1111_1111_1111", "4111\u20131111\u20131111\u20131111",
])
def test_o_numero_do_cartao_nao_vai_a_ia_e_a_pagina_diz_isso(card):
    assert "1111" not in redact_observation_text(f"passa no {card}").text
    _role, shares = ai_role_and_shares({"intents"})
    assert "endereço, número de cartão, alergia ou doença que você escrever não são enviados" in shares


def test_a_forma_de_pagamento_e_a_data_seguem_legiveis():
    said = "2 Croissants, R$ 26,00, pago no Pix, retiro 29/12/2026 às 14:30"
    assert redact_observation_text(said).text == said
