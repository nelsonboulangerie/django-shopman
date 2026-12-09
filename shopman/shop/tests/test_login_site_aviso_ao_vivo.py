"""A espera da entrada pelo WhatsApp ouve o aviso por SSE (#3810).

A aba que apertou "Abrir o WhatsApp" pergunta o ``claim`` com poll e na volta ao primeiro
plano. Com a aba na tela (o computador, enquanto o celular manda a mensagem), o poll
deixava a pessoa esperando até 15 s. Agora a casa avisa, no canal da sessão de origem,
quando a liberação muda (a mensagem chegou, o botão "Liberar" foi tocado), e a aba
pergunta na hora. O aviso não leva nada; só a aba de origem o ouve.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.test import Client, RequestFactory, TestCase

CREATE = "/api/auth/access/create/"
START = "/api/v1/auth/whatsapp/start/"
RELEASE = "/api/v1/auth/whatsapp/release/"
KEY = "aviso-ao-vivo"

IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)
WINDOWS_CHROME = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


@pytest.fixture(autouse=True)
def _api_key(settings):
    base = dict(getattr(settings, "DOORMAN", {}) or {})
    base["ACCESS_LINK_API_KEY"] = KEY
    settings.DOORMAN = base
    settings.SHOPMAN_WA_VERIFY = {"number": "554333231997"}


@pytest.fixture(autouse=True)
def _cache_limpo():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def notify():
    with patch("shopman.shop.notifications.notify") as mocked:
        mocked.return_value = SimpleNamespace(success=True, error=None)
        yield mocked


@pytest.fixture
def pushes():
    with patch("django_eventstream.send_event") as mocked:
        yield mocked


@pytest.fixture
def joyce():
    from shopman.guestman.contrib.identifiers.models import CustomerIdentifier, IdentifierType
    from shopman.guestman.models import Customer
    from shopman.guestman.services import customer as customer_service

    c = customer_service.create(
        ref=Customer.generate_ref(), first_name="Joyce",
        phone="5543999990009", source_system="doorman",
    )
    CustomerIdentifier.objects.create(
        customer=c, identifier_type=IdentifierType.MANYCHAT,
        identifier_value="mc-joyce", is_primary=True,
    )
    return c


def _aperta_o_botao(browser: Client) -> str:
    response = browser.post(START, data=json.dumps({"next": "/menu"}), content_type="application/json")
    assert response.status_code == 200, response.content
    return response.json()["code"]


def _canal(browser: Client) -> str:
    from shopman.doorman.services.link_state import origin_fingerprint

    return f"login-{origin_fingerprint(browser.cookies[settings.SESSION_COOKIE_NAME].value)}"


def _mensagem_chega(code: str) -> None:
    with TestCase.captureOnCommitCallbacks(execute=True):
        response = Client().post(
            CREATE,
            data=json.dumps({
                "subscriber": {"id": "mc-joyce", "whatsapp_id": "5543999990009", "first_name": "Joyce"},
                "access_code": f"#menu {code}",
            }),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {KEY}",
        )
    assert response.status_code == 200, response.content


def _avisos(pushes) -> list[tuple]:
    return [call.args for call in pushes.call_args_list if str(call.args[0]).startswith("login-")]


@pytest.mark.django_db
class TestOAvisoChegaNaAbaDeOrigem:
    def test_no_computador_a_mensagem_e_o_toque_avisam_a_aba(self, joyce, notify, pushes):
        browser = Client(HTTP_USER_AGENT=WINDOWS_CHROME)
        code = _aperta_o_botao(browser)
        assert _avisos(pushes) == []

        _mensagem_chega(code)
        assert _avisos(pushes) == [(_canal(browser), "login-wait", {})]

        ref = notify.call_args.kwargs["context"]["release_url"].split("#", 1)[1]
        with TestCase.captureOnCommitCallbacks(execute=True):
            tapped = Client(HTTP_USER_AGENT=IPHONE).post(
                RELEASE, data=json.dumps({"ref": ref}), content_type="application/json",
            )
        assert tapped.status_code == 200, tapped.content
        assert _avisos(pushes) == [(_canal(browser), "login-wait", {})] * 2

    def test_no_celular_a_mensagem_avisa_a_aba(self, joyce, notify, pushes):
        browser = Client(HTTP_USER_AGENT=IPHONE)
        code = _aperta_o_botao(browser)

        _mensagem_chega(code)

        assert _avisos(pushes) == [(_canal(browser), "login-wait", {})]

    def test_o_aviso_que_falha_nao_derruba_a_entrada(self, joyce, notify, pushes):
        pushes.side_effect = RuntimeError("redis fora")
        browser = Client(HTTP_USER_AGENT=IPHONE)
        code = _aperta_o_botao(browser)

        _mensagem_chega(code)

        assert browser.post("/api/v1/auth/whatsapp/claim/").json()["status"] == "done"


@pytest.mark.django_db
class TestSoAAbaDeOrigemOuve:
    def _request(self, session_key: str | None):
        request = RequestFactory().get("/api/v1/auth/whatsapp/events/")
        request.session = SimpleNamespace(session_key=session_key)
        request.user = AnonymousUser()
        return request

    def test_a_view_escolhe_o_canal_pela_sessao_e_marca_o_leitor(self):
        from shopman.doorman.services.link_state import origin_fingerprint

        from shopman.storefront.api.whatsapp_verify import whatsapp_login_events_view

        request = self._request("sessao-da-aba")
        with patch("shopman.shop.eventstream.events") as events:
            whatsapp_login_events_view(request)

        origin = origin_fingerprint("sessao-da-aba")
        assert events.call_args.kwargs == {"channels": [f"login-{origin}"]}
        assert request.user._shopman_login_origin == origin

    def test_sem_sessao_e_404(self):
        from django.http import Http404

        from shopman.storefront.api.whatsapp_verify import whatsapp_login_events_view

        with patch("shopman.shop.eventstream.events") as events, pytest.raises(Http404):
            whatsapp_login_events_view(self._request(None))
        events.assert_not_called()

    def test_o_canal_so_abre_para_a_propria_impressao_digital(self):
        from shopman.shop.eventstream import ShopmanChannelManager

        manager = ShopmanChannelManager()
        dona = AnonymousUser()
        dona._shopman_login_origin = "abc123"

        assert manager.can_read_channel(dona, "login-abc123")
        assert not manager.can_read_channel(dona, "login-outra")
        assert not manager.can_read_channel(AnonymousUser(), "login-abc123")
        assert not manager.can_read_channel(dona, "login-")
        assert not manager.is_channel_reliable("login-abc123")
