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


OMITTED = "[número identificador omitido]"
SIGNS = [chr(code) for code in range(1, sys.maxunicode) if not 0xD800 <= code <= 0xDFFF and not chr(code).isalnum()]
#: Início e tamanhos de cada bandeira que circula aqui.
BRANDS = {
    "visa": ("4", 13, 16, 19), "mastercard": ("51", 16), "mastercard 2": ("2221", 16), "mastercard 2 fim": ("2720", 16),
    "amex": ("37", 15), "diners": ("36", 14), "hipercard": ("606282", 16), "hipercard antigo": ("384100", 19),
    "elo 4": ("438935", 16), "elo 5": ("506699", 16), "elo 6": ("650031", 16), "elo 63": ("636368", 16),
    "vale 60": ("603389", 16), "vale 50": ("506750", 16), "jcb": ("3528", 16), "discover": ("6011", 16),
}


def _card(dice, prefix, size):
    body = prefix + "".join(str(dice.randrange(10)) for _ in range(size - 1 - len(prefix)))
    total = sum(sum(divmod(int(digit) * 2, 10)) if place % 2 == 0 else int(digit) for place, digit in enumerate(body[::-1]))
    return body + str(-total % 10)


def _written(dice, digits, signs):
    text = digits[:dice.randint(4, 6)]
    for digit in digits[len(text):]:
        text += "".join(dice.choices(signs, k=dice.randint(1, 3))) + digit if dice.random() < 0.4 else digit
    return text


def _digits(text):
    return "".join(char for char in text if char.isdecimal())


@pytest.mark.parametrize("card", [
    "4111—1111—1111—1111", "3782/822463/10005", "4111—1111—1111—11 11", "4111 1111 1111 1111", "4111111111111111",
    "4 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1", "41 11 11 11 11 11 11 11",
])
@pytest.mark.parametrize("after", ["", "/12"])
def test_o_numero_do_cartao_nao_vai_a_ia_e_a_pagina_diz_isso(card, after):
    assert _digits(redact_observation_text(f"passa no {card}{after}").text) == _digits(after)
    _role, shares = ai_role_and_shares({"intents"})
    assert "endereço, número de cartão, alergia ou doença que você escrever não são enviados" in shares


@pytest.mark.parametrize("brand", BRANDS)
def test_cartao_de_cada_bandeira_sai_com_qualquer_separador_e_qualquer_vizinho(brand):
    prefix, *sizes = BRANDS[brand]
    dice, shown = random.Random(brand), []
    for turn in range(200):
        before = dice.choice(["", "2 ", "29/12/2026, ", "12/2029-", "9:30 ", "R$ 26,00, ", "43 99999-7011, "])
        after = dice.choice(["", " 12/29", ", 12/29, 123", "—123", " 29/12/2026", "/12", " R$ 26,00", ", 2 croissants"])
        card = _written(dice, _card(dice, prefix, dice.choice(sizes)), SIGNS if turn % 2 else " /-.,:—|")
        left = redact_observation_text(f"anota {before}{card}{after} ok").text
        head, omitted, tail = left.partition(OMITTED)
        if not (omitted and _digits(before).startswith(_digits(head)) and _digits(after).endswith(_digits(tail))):
            shown.append((before, card, after, left))
    assert shown == []


def test_data_hora_quantidade_e_telefone_nao_viram_cartao():
    said = "retiro 29/12/2026, 9:30, 10 croissants"
    assert redact_observation_text(said).text == said
    dice = random.Random(2912)
    for _ in range(1000):
        day, hour = f"{dice.randint(1, 28):02}/{dice.randint(1, 12):02}", f"{dice.randint(0, 23)}:{dice.randint(0, 59):02}"
        phone = f"{dice.randint(11, 99)} {dice.choice(['999', '988', '33', '32'])}{dice.randint(10, 99)}-{dice.randint(1000, 9999)}"
        parts = [f"{day}/{dice.randint(2020, 2039)}", hour, str(dice.randint(1, 999)), day, phone]
        said = f"retiro {', '.join(dice.sample(parts, 5))}, certo"
        assert redact_observation_text(said).text == said.replace(phone, "[telefone omitido]")
