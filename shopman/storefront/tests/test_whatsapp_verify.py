"""Start leve do login por WhatsApp (ACCESS-LINK-UNIFICATION).

O ``/start/`` só guarda o contexto do site (sacola anônima + destino) sob um código
``NB-XxXx`` de uso único e devolve o deep link ``wa.me`` já preenchido. A identidade é
o número que envia a mensagem; ela libera a aba de origem pelo ``claim``, e o access
link do ManyChat segue como reserva (ver ``AccessLinkCreateView``).
As views legado do reverse-OTP (confirm/status/SSE) foram removidas em F4.
"""
from __future__ import annotations

import json
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import Client, override_settings
from shopman.doorman.services.link_state import pop_state
from shopman.guestman.models import Customer

from shopman.shop.models import Shop
from shopman.storefront.tests.api.test_storefront_surface import _seed_surface

pytestmark = pytest.mark.django_db

WA_SETTINGS = {"number": "554333231997", "ttl_seconds": 600}
ACCESS_SETTINGS = {
    "ACCESS_LINK_API_KEY": "test-access-key",
    "ACCESS_LINK_ENTRY_URL": "https://loja.test",
    "IDENTITY_RESOLVER_CLASS": "shopman.guestman.adapters.auth.IdentityResolver",
}


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


def _post_json(client: Client, url: str, data: dict, **extra):
    return client.post(url, data=json.dumps(data), content_type="application/json", **extra)


def _customer() -> Customer:
    return Customer.objects.create(
        ref="CUST-WA",
        first_name="Ana",
        last_name="WhatsApp",
        phone="5543999990001",
    )


def _add_to_cart(client: Client) -> tuple[str, str]:
    product = _seed_surface(stock_qty=Decimal("10"))
    resp = client.put(
        f"/api/v1/cart/skus/{product.sku}/",
        data=json.dumps({"qty": 1}),
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    cart_key = str(client.session.get("cart_session_key") or "")
    assert cart_key
    return product.sku, cart_key


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS)
def test_start_returns_code_and_deep_link(client: Client):
    resp = _post_json(client, "/api/v1/auth/whatsapp/start/", {})
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"].startswith("NB-")
    # Frase humana, com a palavra-chave do flow ("quero entrar no site") e o código.
    assert body["message"].startswith("Olá! Quero entrar no site da ")
    assert body["message"].endswith(f"(ref. {body['code']})")
    assert body["wa_number"] == "554333231997"
    assert body["has_context"] is False
    assert body["has_cart_context"] is False
    assert "wa.me/554333231997" in body["deep_link"]
    assert "Quero%20entrar%20no%20site" in body["deep_link"]
    # A mensagem inteira vai pré-preenchida; a frase roteia o flow e NB carrega contexto.
    assert body["code"] in body["deep_link"]


@override_settings(SHOPMAN_WA_VERIFY={"number": ""})
def test_start_without_store_whatsapp_fails_with_sms_recovery(client: Client):
    Shop.objects.all().update(phone="")

    resp = _post_json(client, "/api/v1/auth/whatsapp/start/", {})

    assert resp.status_code == 503
    assert resp.json() == {
        "detail": "O WhatsApp da loja está indisponível agora. Entre por SMS ou peça ajuda.",
        "error_code": "whatsapp_unavailable",
        "recovery": {"primary": "sms", "help_url": "/faq"},
    }


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS)
def test_start_stores_cart_and_next_under_code(client: Client):
    # Sacola anônima real + destino → viajam no estado do código (uso único).
    _sku, cart_key = _add_to_cart(client)
    resp = _post_json(client, "/api/v1/auth/whatsapp/start/", {"next": "/checkout"})
    body = resp.json()
    assert body["has_context"] is True
    assert body["has_cart_context"] is True
    state = pop_state(body["code"])
    # Sem agente de usuário conta como celular. A aba de origem fica no estado também no
    # celular (DEV-2026-112): o botão "Voltar à loja" da resposta é que a libera.
    assert len(state.pop("origin")) == 64
    assert state == {"cart_session_key": cart_key, "next": "/checkout", "site_return": "phone", "return_via": "phone"}
    assert body["return_mode"] == "same_device"
    assert body["return_button"] == "Voltar à loja"


WINDOWS_CHROME = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS)
def test_start_on_a_computer_keeps_the_origin_and_names_the_browser():
    # No computador, a sessão que apertou o botão fica no estado (impressão digital, nunca a
    # chave): é ela que o botão "Liberar o Chrome" da resposta solta.
    client = Client(HTTP_USER_AGENT=WINDOWS_CHROME)
    body = _post_json(client, "/api/v1/auth/whatsapp/start/", {}).json()
    state = pop_state(body["code"])
    assert len(state.pop("origin")) == 64
    assert state == {"origin_label": "Chrome / Windows"}
    assert body["return_mode"] == "other_device"
    assert body["return_button"] == "Liberar o Chrome"
    # No computador o WhatsApp abre pelo wa.me (WhatsApp Web ou o app do computador).
    assert body["app_link"] == ""


IPHONE_SAFARI = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/27.2 Mobile/15E148 Safari/604.1"
)


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS)
def test_start_on_a_phone_opens_the_app_without_leaving_the_tab():
    # DEV-2026-120: o wa.me abria noutra aba do Safari (no app instalado, numa folha por
    # cima da loja), e era ELA que aparecia na volta do WhatsApp; a aba de /entrar, que
    # entra sozinha, ficava escondida atrás. No celular o botão abre o app direto.
    client = Client(HTTP_USER_AGENT=IPHONE_SAFARI)
    body = _post_json(client, "/api/v1/auth/whatsapp/start/", {}).json()
    assert body["return_mode"] == "same_device"
    assert body["app_link"].startswith("whatsapp://send?phone=554333231997&text=")
    assert "Quero%20entrar%20no%20site" in body["app_link"]
    assert body["code"] in body["app_link"]
    # O wa.me continua: é o plano B de quem não tem o app.
    assert "wa.me/554333231997" in body["deep_link"]


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS)
def test_start_without_context_still_issues_code(client: Client):
    resp = _post_json(client, "/api/v1/auth/whatsapp/start/", {})
    body = resp.json()
    assert body["code"].startswith("NB-")
    assert body["has_context"] is False
    assert body["has_cart_context"] is False
    # Sem sacola/destino: ficam só a aba de origem e o modo de volta.
    assert set(pop_state(body["code"])) == {"origin", "return_via", "site_return"}


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS)
def test_start_does_not_send_empty_checkout_context(client: Client):
    resp = _post_json(client, "/api/v1/auth/whatsapp/start/", {"next": "/finalizar"})
    body = resp.json()
    assert body["has_context"] is False
    assert set(pop_state(body["code"])) == {"origin", "return_via", "site_return"}


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS)
def test_start_ignores_open_redirect_next(client: Client):
    resp = _post_json(
        client, "/api/v1/auth/whatsapp/start/", {"next": "https://evil.example/phish"}
    )
    code = resp.json()["code"]
    # _safe_next descarta destino externo/protocol-relative (guard de open-redirect).
    assert "next" not in (pop_state(code) or {})


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS, DOORMAN=ACCESS_SETTINGS)
def test_full_whatsapp_handoff_preserves_cart_in_new_browser(client: Client):
    customer = _customer()
    sku, cart_key = _add_to_cart(client)

    start = _post_json(client, "/api/v1/auth/whatsapp/start/", {"next": "/finalizar"}).json()
    assert start["has_cart_context"] is True

    create = _post_json(
        Client(),
        "/api/auth/access/create/",
        {
            "customer_id": str(customer.uuid),
            "access_code": start["message"],
            "next": "/menu",
        },
        HTTP_X_API_KEY=ACCESS_SETTINGS["ACCESS_LINK_API_KEY"],
    )
    assert create.status_code == 200, create.content
    link = create.json()
    assert link["has_context"] is True
    assert link["has_cart_context"] is True
    assert link["access_flow"] == "cart_handoff"

    in_app_browser = Client()
    exchange = _post_json(in_app_browser, "/api/v1/auth/access/", {"token": link["token"]})
    assert exchange.status_code == 200, exchange.content
    assert exchange.json()["redirect"] == "/finalizar"
    assert in_app_browser.session.get("cart_session_key") == cart_key

    cart = in_app_browser.get("/api/v1/storefront/cart/").json()["cart"]
    assert cart["items_count"] == 1
    assert cart["items"][0]["sku"] == sku


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS)
def test_a_frase_humana_ainda_carrega_o_codigo(client: Client):
    """A frase nova não pode esconder o NB- do backend: o create o extrai do texto."""
    from shopman.doorman.services.link_state import contains_code, extract_code

    body = _post_json(client, "/api/v1/auth/whatsapp/start/", {}).json()
    assert contains_code(body["message"])
    assert extract_code(body["message"]) == body["code"]
    assert "quero entrar no site" in body["message"].lower()  # a palavra-chave do flow


# ── DEV-2026-092: quem tocou em Finalizar volta a Finalizar ─────────────────────
#
# A fala do dono: a cliente tocou em Finalizar, entrou pelo WhatsApp e precisou tocar em
# Finalizar de novo. A referência NB-… é de uso único: vencida, ou sem o texto, ela
# deixa o link da resposta só com o "/menu" do ManyChat. O botão abre a loja numa aba nova do MESMO navegador, e ali o destino que o
# navegador guardou ao começar a entrar vale.


def _create_without_site_context(customer: Customer, message: str) -> dict:
    from shopman.doorman.services.link_state import extract_code, pop_state

    # A referência venceu (ou o cache a perdeu) antes de a resposta chegar: o link sai
    # só com o "/menu" do ManyChat. A mesma mensagem processada duas vezes não serve
    # mais para chegar aqui, porque a segunda vez é absorvida (#3621).
    pop_state(extract_code(message))
    payload = {"customer_id": str(customer.uuid), "access_code": message, "next": "/menu"}
    key = ACCESS_SETTINGS["ACCESS_LINK_API_KEY"]
    response = _post_json(Client(), "/api/auth/access/create/", payload, HTTP_X_API_KEY=key)
    assert response.status_code == 200, response.content
    link = response.json()
    assert link["handoff_expired"] is True
    assert link["has_cart_context"] is False
    return link


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS, DOORMAN=ACCESS_SETTINGS)
def test_link_sem_o_contexto_do_site_volta_a_finalizar_no_navegador_que_comecou(client: Client):
    customer = _customer()
    sku, _cart_key = _add_to_cart(client)
    start = _post_json(client, "/api/v1/auth/whatsapp/start/", {"next": "/finalizar"}).json()
    link = _create_without_site_context(customer, start["message"])

    # O botão abre a loja numa aba nova do mesmo navegador: o mesmo cookie.
    exchange = _post_json(client, "/api/v1/auth/access/", {"token": link["token"]})

    assert exchange.status_code == 200, exchange.content
    body = exchange.json()
    assert body["redirect"] == "/finalizar"
    # A sacola está aqui; dizer que ela não veio seria mentir.
    assert "handoff_expired" not in body
    assert "notice" not in body
    cart = client.get("/api/v1/storefront/cart/").json()["cart"]
    assert cart["items_count"] == 1
    assert cart["items"][0]["sku"] == sku


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS, DOORMAN=ACCESS_SETTINGS)
def test_navegador_que_nao_comecou_a_entrar_segue_o_link(client: Client):
    customer = _customer()
    _add_to_cart(client)
    start = _post_json(client, "/api/v1/auth/whatsapp/start/", {"next": "/finalizar"}).json()
    link = _create_without_site_context(customer, start["message"])

    other_browser = Client()
    body = _post_json(other_browser, "/api/v1/auth/access/", {"token": link["token"]}).json()

    # Sem tentativa guardada neste navegador, vale o destino do link, e o aviso de
    # sacola que ficou para trás continua dizendo a verdade.
    assert body["redirect"] == "/menu"
    assert body["handoff_expired"] is True


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS, DOORMAN=ACCESS_SETTINGS)
def test_destino_que_veio_com_a_referencia_ganha_do_guardado(client: Client):
    customer = _customer()
    _add_to_cart(client)
    start = _post_json(client, "/api/v1/auth/whatsapp/start/", {"next": "/finalizar"}).json()
    # Depois, o mesmo navegador recomeça a entrar por outro caminho (sem destino).
    session = client.session
    session["shopman:login-destination"] = {"path": "/conta", "until": 9_999_999_999}
    session.save()
    create = _post_json(
        Client(),
        "/api/auth/access/create/",
        {"customer_id": str(customer.uuid), "access_code": start["message"], "next": "/menu"},
        HTTP_X_API_KEY=ACCESS_SETTINGS["ACCESS_LINK_API_KEY"],
    )
    link = create.json()
    assert link["has_cart_context"] is True

    body = _post_json(client, "/api/v1/auth/access/", {"token": link["token"]}).json()

    assert body["redirect"] == "/finalizar"


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS, DOORMAN=ACCESS_SETTINGS)
def test_link_que_nao_e_resposta_do_whatsapp_nao_usa_o_destino_guardado(client: Client):
    customer = _customer()
    _add_to_cart(client)
    _post_json(client, "/api/v1/auth/whatsapp/start/", {"next": "/finalizar"})
    # Link de campanha (nós empurramos): o destino é o do link.
    create = _post_json(
        Client(),
        "/api/auth/access/create/",
        {"customer_id": str(customer.uuid), "source": "internal", "next": "/menu"},
        HTTP_X_API_KEY=ACCESS_SETTINGS["ACCESS_LINK_API_KEY"],
    )
    assert create.status_code == 200, create.content

    body = _post_json(client, "/api/v1/auth/access/", {"token": create.json()["token"]}).json()

    assert body["redirect"] == "/menu"


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS)
@pytest.mark.parametrize(
    "next_path",
    ["/finalizar", "https://evil.example/finalizar", "//evil.example", "/entrar?next=/finalizar", "/a?t=x", ""],
)
def test_start_so_guarda_destino_interno_com_sentido(client: Client, next_path: str):
    # Sem sacola, Finalizar não é destino; fora da loja e a própria entrada, nunca.
    _post_json(client, "/api/v1/auth/whatsapp/start/", {"next": next_path})

    assert "shopman:login-destination" not in client.session


@override_settings(SHOPMAN_WA_VERIFY=WA_SETTINGS)
def test_start_guarda_o_destino_e_o_ultimo_gesto_vale(client: Client):
    _post_json(client, "/api/v1/auth/whatsapp/start/", {"next": "/produto/PAO"})
    assert client.session["shopman:login-destination"]["path"] == "/produto/PAO"

    _post_json(client, "/api/v1/auth/whatsapp/start/", {"next": ""})
    assert "shopman:login-destination" not in client.session


def test_destino_guardado_vence_com_o_prazo_da_referencia(rf):
    from django.contrib.sessions.backends.db import SessionStore

    from shopman.shop.services import access as access_service

    request = rf.get("/")
    request.session = SessionStore()
    access_service.remember_login_destination(request, "/finalizar")
    assert access_service.pop_login_destination(request) == "/finalizar"
    # Uso único.
    assert access_service.pop_login_destination(request) == ""

    request.session[access_service.LOGIN_DESTINATION_SESSION_KEY] = {"path": "/finalizar", "until": 1}
    assert access_service.pop_login_destination(request) == ""
