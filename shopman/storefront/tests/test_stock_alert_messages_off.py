"""O "Me avise" de quem desligou as mensagens: a loja diz na hora que o aviso não chegaria (DEV-2026-1992).

A política de privacidade promete as duas metades: o aviso não sai, e a loja diz isso no pedido.
"""

from __future__ import annotations

import random
import sys

import pytest
from shopman.guestman.contrib.consent import ConsentService

from shopman.shop.privacy_inventory import ai_role_and_shares
from shopman.storefront.concierge import tools
from shopman.storefront.concierge.observation_privacy import redact_observation_text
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


def test_na_conversa_a_consulta_que_falha_tambem_pede_para_tentar_de_novo(ctx, monkeypatch):  # noqa: F811
    _lookup_down(monkeypatch)

    result = tools.notify_when_available(ctx, SKU)

    assert (result["ok"], result.get("message")) == (False, TRY_AGAIN)
    assert not StockAlertSubscription.objects.exists()


def test_telefone_que_nao_se_consegue_consultar_tambem_e_nao_sei(monkeypatch):
    monkeypatch.setattr("shopman.guestman.services.customer.get_by_phone", lambda _phone: 1 / 0)
    answer = getattr(stock_alerts, "messages_off", lambda **_: "sem resposta")
    assert answer(phone="+5543999997012") is None


def test_a_conversa_diz_o_mesmo_e_nao_oferece_o_aviso(ctx):  # noqa: F811
    ConsentService.revoke_consent(ctx.conversation.customer_ref, "whatsapp")

    result = tools.notify_when_available(ctx, SKU)

    assert result.get("message") == MESSAGES_OFF and result["ok"] is False
    assert not StockAlertSubscription.objects.exists()


OMITTED = "[número identificador omitido]"
SIGNS = [chr(code) for code in range(1, sys.maxunicode) if not 0xD800 <= code <= 0xDFFF and not chr(code).isalnum()]


def _valid_card(dice, size):
    body = [dice.randrange(10) for _ in range(size - 1)]
    doubled = [sum(divmod(digit * 2, 10)) if place % 2 == 0 else digit for place, digit in enumerate(reversed(body))]
    return "".join(map(str, [*body, -sum(doubled) % 10]))


def _written(dice, digits):
    """O número cortado em grupos sorteados, com um a três sinais sorteados do Unicode em cada corte."""
    text = digits[0]
    for digit in digits[1:]:
        text += "".join(dice.choices(SIGNS, k=dice.randint(1, 3))) + digit if dice.random() < 0.4 else digit
    return text


def _cards():
    dice = random.Random(1992)
    named = ["4111—1111—1111—1111", "3782/822463/10005", "4111 1111 1111 1111", "4111-1111-1111-1111", "4111111111111111"]
    return named + [_written(dice, _valid_card(dice, size)) for size in range(13, 20) for _ in range(400)]


def test_o_numero_do_cartao_sai_inteiro_com_qualquer_separador_e_agrupamento():
    kept = [card for card in _cards() if redact_observation_text(f"passa no {card} hoje").text != f"passa no {OMITTED} hoje"]
    assert kept == []
    _role, shares = ai_role_and_shares({"intents"})
    assert "endereço, número de cartão, alergia ou doença que você escrever não são enviados" in shares


def test_o_cartao_com_vizinhos_tambem_sai():
    dice = random.Random(6358)
    for size in range(13, 20):
        for _ in range(100):
            card = "—".join([(number := _valid_card(dice, size))[:4], number[4:10], number[10:]])
            said = redact_observation_text(f"são {dice.randint(1, 99)}, {card}, 12/29, {dice.randint(100, 999)}").text
            assert not any(part in said for part in card.split("—") if len(part) > 3), (card, said)


def test_data_hora_quantidade_e_forma_de_pagamento_seguem_legiveis():
    dice = random.Random(2912)
    for _ in range(1000):
        day, hour = f"{dice.randint(1, 28):02}/{dice.randint(1, 12):02}", f"{dice.randint(0, 23):02}:{dice.randint(0, 59):02}"
        qty, phone = dice.randint(1, 99), f"43 9{dice.randint(1000, 9999)}-{dice.randint(1000, 9999)}"
        said = f"{qty} Croissants, R$ 26,00, no Pix, {day}/2026, {hour}. {qty}, {day}, {hour}; meu número é {{}}, {qty} Baguetes"
        assert redact_observation_text(said.format(phone)).text == said.format("[telefone omitido]")
