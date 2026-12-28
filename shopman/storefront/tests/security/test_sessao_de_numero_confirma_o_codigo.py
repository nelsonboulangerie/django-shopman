"""Quem só provou o número confirma o código antes do que é da conta.

A sessão que sabe só o número (D3a) pede, vê os pedidos recentes e paga. Aqui a mesma
régua dos endereços salvos vale no acompanhamento do pedido e no "Não é você?": endereço
completo, cancelar e desligar o número esperam o código. Confirmado, tudo volta inteiro.
"""
from __future__ import annotations

import json

import pytest
from django.core.cache import cache
from shopman.guestman.models import Customer
from shopman.orderman.models import Order

from shopman.shop.services import auth as auth_service
from shopman.shop.services.customer_orders import ORDER_ACCESS_SESSION_KEY
from shopman.storefront.identity import IDENTITY_NUMBER, IDENTITY_SESSION_KEY
from shopman.storefront.tests.identity_fakes import proven

from .conftest import login_as_customer

pytestmark = pytest.mark.django_db

TELEFONE = "+5543999990955"
ENDERECO = "Rua das Flores 123, apto 42 - Centro - Londrina"


@pytest.fixture(autouse=True)
def _sem_portarias_de_ritmo(settings):
    settings.RATELIMIT_ENABLE = False
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def lia(db) -> Customer:
    return proven(Customer.objects.create(ref="CUS-NUMERO", first_name="Lia", phone=TELEFONE))


def _pedido(channel, lia, *, status="new", ref="WEB-261228-N01") -> Order:
    return Order.objects.create(
        ref=ref,
        channel_ref=channel.ref,
        status=status,
        total_q=4200,
        handle_type="phone",
        handle_ref=TELEFONE,
        data={
            "customer_ref": lia.ref,
            "customer": {"ref": lia.ref, "uuid": str(lia.uuid), "name": "Lia", "phone": TELEFONE},
            "fulfillment_type": "delivery",
            "delivery_address": ENDERECO,
            "delivery_address_structured": {
                "route": "Rua das Flores", "street_number": "123", "complement": "apto 42",
                "neighborhood": "Centro", "city": "Londrina",
            },
            "payment": {"method": "pix", "status": "pending", "amount_q": 4200, "copy_paste": "00020126PIX"},
        },
    )


def _entra_so_com_o_numero(client, lia, **session_values) -> None:
    login_as_customer(client, lia)
    session = client.session
    session[IDENTITY_SESSION_KEY] = IDENTITY_NUMBER
    for key, value in session_values.items():
        session[key] = value
    session.save()


def _post(client, path, body=None):
    return client.post(
        path, data=json.dumps(body or {}), content_type="application/json", HTTP_X_IDEMPOTENCY_KEY="k-numero",
    )


def _codigo_certo(monkeypatch):
    class _Ok:
        success = True

    monkeypatch.setattr(auth_service, "verify_for_login", lambda **kwargs: _Ok())


def test_o_pedido_sai_com_o_endereco_abreviado_e_sem_cancelar(client, channel, lia):
    pedido = _pedido(channel, lia)
    _entra_so_com_o_numero(client, lia)

    resposta = client.get(f"/api/v1/tracking/{pedido.ref}/")

    assert resposta.status_code == 200, resposta.content
    dados = resposta.json()
    assert dados["delivery_address"] == "Rua das Flores, Centro"
    assert "apto 42" not in resposta.content.decode()
    refs = {a["ref"] for a in dados["actions"]} | {a["ref"] for a in dados["promise"]["actions"]}
    assert "cancel_order" not in refs
    assert dados["login_invite"]["step_up"] is True
    assert "cancelar" in dados["login_invite"]["message"]


def test_cancelar_pede_o_codigo_e_o_pedido_fica(client, channel, lia):
    pedido = _pedido(channel, lia)
    _entra_so_com_o_numero(client, lia)

    resposta = _post(client, f"/api/v1/orders/{pedido.ref}/cancel/")

    assert resposta.status_code == 403, resposta.content
    assert resposta.json()["code"] == "step_up_required"
    pedido.refresh_from_db()
    assert pedido.status == "new"


def test_confirmado_o_codigo_o_pedido_volta_inteiro_e_cancela(client, channel, lia, monkeypatch):
    pedido = _pedido(channel, lia)
    _entra_so_com_o_numero(client, lia)
    assert client.get(f"/api/v1/tracking/{pedido.ref}/").json()["access_mode"] == "number"
    _codigo_certo(monkeypatch)

    confirmado = _post(client, "/api/v1/account/step-up/", {"code": "123456", "purpose": "order"})

    assert confirmado.status_code == 200, confirmado.content
    dados = client.get(f"/api/v1/tracking/{pedido.ref}/").json()
    assert dados["access_mode"] == "full"
    assert dados["delivery_address"] == ENDERECO
    assert _post(client, f"/api/v1/orders/{pedido.ref}/cancel/").status_code == 200


def test_o_pedido_feito_neste_navegador_segue_inteiro(client, channel, lia):
    pedido = _pedido(channel, lia)
    outro = _pedido(channel, lia, ref="WEB-261228-N02")
    _entra_so_com_o_numero(client, lia, **{ORDER_ACCESS_SESSION_KEY: [pedido.ref]})

    assert client.get(f"/api/v1/tracking/{pedido.ref}/").json()["delivery_address"] == ENDERECO
    assert client.get(f"/api/v1/tracking/{outro.ref}/").json()["delivery_address"] == "Rua das Flores, Centro"


def test_avaliar_segue_livre_so_com_o_numero(client, channel, lia):
    """Comprar e responder à loja não pedem código: só o que é da conta pede."""
    pedido = _pedido(channel, lia, status="completed")
    _entra_so_com_o_numero(client, lia)

    resposta = _post(client, f"/api/v1/orders/{pedido.ref}/rate/", {"rating": 5})

    assert resposta.status_code == 200, resposta.content


def test_nao_e_voce_pede_o_codigo_e_o_numero_fica(client, lia):
    _entra_so_com_o_numero(client, lia)

    resposta = _post(client, "/api/v1/account/not-me/", {"confirm": True})

    assert resposta.status_code == 403, resposta.content
    assert resposta.json()["code"] == "step_up_required"
    lia.refresh_from_db()
    assert lia.phone == TELEFONE


def test_nao_e_voce_confirmado_o_codigo_desliga_o_numero(client, lia, monkeypatch):
    _entra_so_com_o_numero(client, lia)
    assert _post(client, "/api/v1/account/not-me/", {"confirm": True}).status_code == 403
    _codigo_certo(monkeypatch)
    assert _post(client, "/api/v1/account/step-up/", {"code": "123456", "purpose": "not_me"}).status_code == 200

    resposta = _post(client, "/api/v1/account/not-me/", {"confirm": True})

    assert resposta.status_code == 200, resposta.content
    assert resposta.json()["released"] is True
    lia.refresh_from_db()
    assert lia.phone == ""


def test_entrar_de_novo_com_o_codigo_fortalece_a_mesma_sessao(client, lia, monkeypatch):
    """O login da mesma pessoa mantém a sessão; a marca de "só o número" não pode ficar nela."""
    from types import SimpleNamespace

    _entra_so_com_o_numero(client, lia)
    monkeypatch.setattr(
        auth_service, "verify_for_login",
        lambda **kwargs: SimpleNamespace(success=True, customer=SimpleNamespace(subject_id=lia.uuid)),
    )

    resposta = _post(client, "/api/v1/auth/verify-code/", {"phone": TELEFONE, "code": "123456"})

    assert resposta.status_code == 200, resposta.content
    assert client.session.get(IDENTITY_SESSION_KEY) != IDENTITY_NUMBER
