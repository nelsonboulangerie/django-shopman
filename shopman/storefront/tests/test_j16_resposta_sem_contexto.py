"""A J16 pede a resposta sem o contexto do site do jeito que a casa a dá (#3294).

A resposta sem contexto nasce quando o texto da mensagem não chega ao External Request. A
J16 mandava antes a mensagem com a referência: a aba que esperava entrava com ela, a
entrada renovava a sessão e o destino guardado ia junto; a resposta sem texto abria no
cardápio (rodada 49759894286). A J16 manda só o pedido sem o texto, e aqui ele roda no
endpoint de verdade, com o texto que a jornada manda, até a troca no navegador que começou.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.test import Client, override_settings

from shopman.storefront.tests.test_whatsapp_verify import (
    ACCESS_SETTINGS,
    WA_SETTINGS,
    _add_to_cart,
    _customer,
    _post_json,
)

pytestmark = pytest.mark.django_db

J16 = Path(__file__).resolve().parents[3] / "surfaces/storefront-nuxt/tests/journeys/j16-finalizar-depois-de-entrar.spec.ts"


def _jornada_do_celular() -> str:
    source = J16.read_text(encoding="utf-8")
    start = source.index("J16: a resposta sem o contexto do site ainda abre em Finalizar")
    return source[start:source.index("\n  test(", start)]


def test_a_j16_manda_ao_manychat_so_o_pedido_sem_o_texto():
    pedidos = re.findall(r"manychatReceives\(request, contact, (\w+)\)", _jornada_do_celular())
    assert pedidos == ["TEXT_THAT_DID_NOT_ARRIVE"]


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS, DOORMAN=ACCESS_SETTINGS)
def test_o_pedido_sem_o_texto_da_j16_abre_em_finalizar_no_navegador_que_comecou(client: Client):
    texto = re.search(r"^const TEXT_THAT_DID_NOT_ARRIVE = '([^']+)'$", J16.read_text(encoding="utf-8"), re.M)
    assert texto, "a J16 diz o que chega ao External Request no lugar do texto da mensagem"
    sku, _ = _add_to_cart(client)
    _post_json(client, "/api/v1/auth/whatsapp/start/", {"next": "/finalizar"})
    payload = {"customer_id": str(_customer().uuid), "access_code": texto.group(1), "next": "/menu"}
    link = _post_json(Client(), "/api/auth/access/create/", payload,
                      HTTP_X_API_KEY=ACCESS_SETTINGS["ACCESS_LINK_API_KEY"]).json()
    assert link["handoff_expired"] is True

    body = _post_json(client, "/api/v1/auth/access/", {"token": link["token"]}).json()

    assert body["redirect"] == "/finalizar"
    assert client.get("/api/v1/storefront/cart/").json()["cart"]["items"][0]["sku"] == sku
