"""Login pelo WhatsApp que começa no SITE: a aba de origem entra.

Escada sem fricção do Doorman (decisão do dono, 23/10):

- No COMPUTADOR, a mensagem chega no celular e deixa a liberação esperando pela aba que
  apertou o botão (e só por ela: a liberação mora sob a impressão digital da sessão de
  origem, não sob o código). O botão da resposta nomeia o que libera ("Liberar o
  Chrome"), e só o toque nele deixa a aba entrar.
- No CELULAR (DEV-2026-112, dono 30/11), a mensagem que chega do WhatsApp dele é a prova:
  a aba que apertou "Abrir o WhatsApp" entra quando a pessoa volta a ela, sem toque. A
  resposta não tem botão de volta (DEV-2026-123, 01/12): no iPhone ele abria o navegador
  embutido do WhatsApp por cima, sem o cookie do Safari nem do app instalado.
- O "Não foi você?" da mensagem desfaz tudo: a defesa contra quem pede a alguém que
  envie a mensagem com o código dele.
- A aba na tela ouve o aviso por SSE (#3810): quando a liberação muda (a mensagem chegou,
  o "Liberar" foi tocado), a casa avisa no canal da sessão de origem, e a aba pergunta o
  ``claim`` na hora, em vez de esperar o próximo poll. O aviso não leva nada.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.test import Client, TestCase

CREATE = "/api/auth/access/create/"
START = "/api/v1/auth/whatsapp/start/"
CLAIM = "/api/v1/auth/whatsapp/claim/"
REVOKE = "/api/v1/auth/whatsapp/revoke/"
RELEASE = "/api/v1/auth/whatsapp/release/"
SESSION = "/api/v1/auth/session/"
KEY = "aba-de-origem"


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


IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)


WINDOWS_CHROME = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def _navegador() -> Client:
    """O computador onde o login começou."""
    return Client(HTTP_USER_AGENT=WINDOWS_CHROME)


def _celular() -> Client:
    return Client(HTTP_USER_AGENT=IPHONE)


def _toca_liberar(notify) -> int:
    """O toque em "Liberar o Chrome", no celular de quem recebeu a mensagem."""
    ref = notify.call_args.kwargs["context"]["release_url"].split("#", 1)[1]
    return _celular().post(RELEASE, data=json.dumps({"ref": ref}), content_type="application/json").status_code


def _aperta_o_botao(browser: Client) -> dict:
    response = browser.post(START, data=json.dumps({"next": "/menu"}), content_type="application/json")
    assert response.status_code == 200, response.content
    return response.json()


def _mensagem_chega(code: str, text: str | None = None) -> dict:
    # O link sai pelo WhatsApp depois do COMMIT (ADR-025); o teste roda numa transação.
    with TestCase.captureOnCommitCallbacks(execute=True):
        response = _posta_mensagem(code, text)
    assert response.status_code == 200, response.content
    return response.json()


def _posta_mensagem(code: str, text: str | None):
    return Client().post(
        CREATE,
        data=json.dumps({
            "subscriber": {"id": "mc-joyce", "whatsapp_id": "5543999990009", "first_name": "Joyce"},
            "access_code": text if text is not None else f"#menu {code}",
        }),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {KEY}",
    )


def _logado(browser: Client) -> bool:
    return bool(browser.get(SESSION).json().get("is_authenticated"))


@pytest.mark.django_db
class TestAAbaDeOrigemEntraSozinha:
    def test_antes_da_mensagem_a_aba_espera(self, joyce, notify):
        browser = _navegador()
        _aperta_o_botao(browser)

        assert browser.post(CLAIM).json() == {"status": "pending"}
        assert not _logado(browser)

    def test_a_mensagem_libera_a_aba_que_apertou_o_botao(self, joyce, notify):
        browser = _navegador()
        started = _aperta_o_botao(browser)

        created = _mensagem_chega(started["code"])
        assert created["released"] is True
        # A mensagem sozinha não solta a aba: falta o toque no botão que a nomeia. E a
        # aba sabe que a mensagem chegou: não é mais "pending" (#3271).
        assert browser.post(CLAIM).json() == {"status": "awaiting_release"}
        assert not _logado(browser)

        assert _toca_liberar(notify) == 200
        claimed = browser.post(CLAIM).json()
        assert claimed["status"] == "done"
        assert claimed["is_authenticated"] is True
        assert claimed["redirect"] == "/menu"
        assert _logado(browser)

    def test_mensagem_recebida_sem_o_toque_nao_e_mensagem_que_nao_chegou(self, joyce, notify):
        """#3271: a tela dizia "sua mensagem ainda não chegou" quando ela já tinha chegado
        e faltava só o toque em "Liberar o Chrome". O claim distingue os dois estados, e
        perguntar de novo não consome a liberação que espera o toque."""
        browser = _navegador()
        started = _aperta_o_botao(browser)

        assert browser.post(CLAIM).json() == {"status": "pending"}
        _mensagem_chega(started["code"])
        assert browser.post(CLAIM).json() == {"status": "awaiting_release"}
        assert browser.post(CLAIM).json() == {"status": "awaiting_release"}
        assert not _logado(browser)

        assert _toca_liberar(notify) == 200
        assert browser.post(CLAIM).json()["status"] == "done"
        assert _logado(browser)

    def test_a_liberacao_vale_uma_vez(self, joyce, notify):
        browser = _navegador()
        started = _aperta_o_botao(browser)
        _mensagem_chega(started["code"])
        _toca_liberar(notify)

        first = browser.post(CLAIM).json()
        assert first["status"] == "done"
        # Segunda pergunta: a liberação já foi usada; a aba só confirma que está dentro.
        second = browser.post(CLAIM).json()
        assert second["status"] == "done"
        assert "device_trusted" not in second

    def test_outro_navegador_nao_encontra_a_liberacao(self, joyce, notify):
        """O código não é credencial: quem não gerou, não entra — nem sabendo o código."""
        origem = _navegador()
        started = _aperta_o_botao(origem)
        _mensagem_chega(started["code"])
        _toca_liberar(notify)

        intruso = _navegador()
        intruso.post(START, data="{}", content_type="application/json")
        assert intruso.post(CLAIM).json() == {"status": "pending"}
        assert not _logado(intruso)
        # E a origem continua podendo entrar.
        assert origem.post(CLAIM).json()["status"] == "done"

    def test_entrar_pela_aba_lembra_o_dispositivo(self, joyce, notify):
        from shopman.doorman.models import TrustedDevice

        browser = _navegador()
        started = _aperta_o_botao(browser)
        _mensagem_chega(started["code"])
        _toca_liberar(notify)
        claimed = browser.post(CLAIM).json()

        assert claimed.get("device_trusted") is True
        assert TrustedDevice.objects.filter(subject_id=joyce.uuid, is_active=True).count() == 1

    def test_mensagem_organica_nao_libera_ninguem(self, joyce, notify):
        """`#menu` digitado direto no WhatsApp: não há aba de origem, nada muda."""
        created = _mensagem_chega("", text="#menu")
        assert created["released"] is False
        assert notify.call_args.kwargs["event"] == "access_link"


@pytest.mark.django_db
class TestAMensagemMandaVoltar:
    def test_no_computador_o_botao_nomeia_o_que_libera_e_oferece_o_nao_fui_eu(self, joyce, notify):
        browser = _navegador()
        started = _aperta_o_botao(browser)
        assert started["return_mode"] == "other_device"
        assert started["return_button"] == "Liberar o Chrome"
        _mensagem_chega(started["code"])

        kw = notify.call_args.kwargs
        assert kw["event"] == "access_link_site"
        assert kw["context"]["release_caption"] == "Liberar o Chrome"
        assert kw["context"]["release_target"] == "o Chrome no Windows"
        assert "/liberar-acesso#" in kw["context"]["release_url"]
        assert "/encerrar-acesso#" in kw["context"]["revoke_url"]
        # Referências diferentes: quem tem o link de liberar não ganha o de derrubar.
        assert kw["context"]["release_url"].split("#")[1] != kw["context"]["revoke_url"].split("#")[1]

    def test_o_texto_nao_deixa_placeholder_sobrando(self):
        from shopman.shop.notification_copy import CUSTOMER_COPY

        body = CUSTOMER_COPY["access_link_site"]["body"].format(
            customer_name_greeting=", Joyce",
            cart_note="Sua sacola está guardada. ",
            release_target="o Chrome no Windows",
        )
        assert "{" not in body
        assert body.startswith("Pronto, Joyce! Toque abaixo para entrar na loja com o Chrome no Windows.")
        assert "https://" not in body

    def test_liberar_duas_vezes_nao_estraga_e_referencia_inventada_nao_libera(self, joyce, notify):
        browser = _navegador()
        started = _aperta_o_botao(browser)
        _mensagem_chega(started["code"])

        assert _toca_liberar(notify) == 200
        assert _toca_liberar(notify) == 200
        inventada = _celular().post(RELEASE, data=json.dumps({"ref": "inventada"}), content_type="application/json")
        assert inventada.status_code == 404
        assert browser.post(CLAIM).json()["status"] == "done"


IPHONE_APP_INSTALADO = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Mobile/15E148"
)
@pytest.mark.django_db
class TestNoCelularAMensagemBasta:
    """DEV-2026-112. Jornada do dono no iPhone: toca em Entrar, a aba vai para o fundo,
    envia a mensagem e volta à aba. Ela entra, sem depender do navegador do WhatsApp.

    DEV-2026-123 (dono, 01/12): a resposta não tem botão de volta. No iPhone qualquer link
    dela abre o navegador embutido do WhatsApp por cima, e nenhum botão ou script fecha o
    WhatsApp; o caminho liso é o gesto de voltar ao Safari ou ao app."""

    def test_a_aba_do_safari_entra_quando_a_mensagem_chega(self, joyce, notify):
        aba = _celular()
        started = _aperta_o_botao(aba)
        assert started["return_mode"] == "same_device"
        assert aba.post(CLAIM).json() == {"status": "pending"}

        created = _mensagem_chega(started["code"])
        assert created["released"] is True
        kw = notify.call_args.kwargs
        assert kw["event"] == "access_link_site_phone"
        assert "release_url" not in kw["context"]

        # A aba volta ao primeiro plano e pergunta: entra, com o destino de quando começou.
        claimed = aba.post(CLAIM).json()
        assert claimed["status"] == "done"
        assert claimed["redirect"] == "/menu"
        assert _logado(aba)

    def test_a_resposta_confirma_primeiro_e_a_saida_vem_depois_com_o_unico_botao(self, joyce, notify):
        """Versão B do dono (01/12): a confirmação sozinha, e "Não fui eu" logo abaixo."""
        from shopman.shop.adapters.notification_manychat import _message_buttons, _message_contents

        aba = _celular()
        started = _aperta_o_botao(aba)
        _mensagem_chega(started["code"])
        kw = notify.call_args.kwargs
        buttons = _message_buttons(kw["event"], kw["context"])

        # Nenhum botão abre a loja: nem o link de entrada (credencial), nem um de volta.
        assert [button["caption"] for button in buttons] == ["Não fui eu"]
        assert "/encerrar-acesso#" in buttons[0]["url"]
        contents = _message_contents(kw["event"], "Confirmação", buttons)
        assert contents == [
            {"type": "text", "text": "Confirmação"},
            {"type": "text", "text": "Se não foi você que pediu, encerre este acesso.", "buttons": buttons},
        ]

    @pytest.mark.parametrize(
        ("user_agent", "installed", "line"),
        [
            (IPHONE, False, "Pode voltar ao Safari: toque em ◀ Safari, no alto da tela. A loja já está aberta com a sua conta."),
            (
                "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
                "(KHTML, like Gecko) CriOS/131.0.6778.73 Mobile/15E148 Safari/604.1",
                False,
                "Pode voltar ao Chrome: toque em ◀ Chrome, no alto da tela. A loja já está aberta com a sua conta.",
            ),
            (IPHONE_APP_INSTALADO, True, "Pode voltar ao app da loja. Ela já está aberta com a sua conta."),
            (
                "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
                False,
                "Pode voltar ao Chrome. A loja já está aberta com a sua conta.",
            ),
            ("", False, "Pode voltar à loja. Ela já está aberta com a sua conta."),
        ],
    )
    def test_a_resposta_diz_como_voltar_para_o_lugar_de_onde_ela_veio(self, joyce, notify, user_agent, installed, line):
        from shopman.shop.notification_copy import CUSTOMER_COPY

        aba = Client(HTTP_USER_AGENT=user_agent) if user_agent else Client()
        response = aba.post(
            START, data=json.dumps({"next": "/menu", "installed": installed}), content_type="application/json",
        )
        _mensagem_chega(response.json()["code"])
        context = notify.call_args.kwargs["context"]
        assert context["return_line"] == line
        body = CUSTOMER_COPY["access_link_site_phone"]["body"].format(
            customer_name_greeting=", Joyce", cart_note="", return_line=context["return_line"],
        )
        assert body == f"✅ *Pronto, Joyce! Você já entrou na loja.*\n{line}"
        assert "—" not in body and "–" not in body

    def test_o_app_instalado_entra_quando_a_mensagem_chega(self, joyce, notify):
        app = Client(HTTP_USER_AGENT=IPHONE_APP_INSTALADO)
        response = app.post(
            START, data=json.dumps({"next": "/menu", "installed": True}), content_type="application/json",
        )
        _mensagem_chega(response.json()["code"])
        assert app.post(CLAIM).json()["status"] == "done"
        assert _logado(app)

    def test_outro_navegador_nao_encontra_a_liberacao(self, joyce, notify):
        """O código não é credencial: a liberação mora sob a sessão de origem."""
        origem = _celular()
        started = _aperta_o_botao(origem)
        _mensagem_chega(started["code"])

        intruso = _celular()
        intruso.post(START, data="{}", content_type="application/json")
        assert intruso.post(CLAIM).json() == {"status": "pending"}
        assert origem.post(CLAIM).json()["status"] == "done"

    def test_nao_foi_voce_derruba_a_entrada_do_celular(self, joyce, notify):
        aba = _celular()
        started = _aperta_o_botao(aba)
        _mensagem_chega(started["code"])
        assert aba.post(CLAIM).json()["status"] == "done"

        ref = notify.call_args.kwargs["context"]["revoke_url"].split("#", 1)[1]
        assert Client().post(REVOKE, data=json.dumps({"ref": ref}), content_type="application/json").status_code == 200
        assert not _logado(aba)

    def test_agente_desconhecido_conta_como_celular(self, joyce, notify):
        started = _aperta_o_botao(Client())
        assert started["return_mode"] == "same_device"


@pytest.mark.django_db
class TestNaoFuiEu:
    def _ref(self, notify) -> str:
        return notify.call_args.kwargs["context"]["revoke_url"].split("#", 1)[1]

    def test_antes_de_a_aba_voltar_cancela_a_entrada(self, joyce, notify):
        browser = _navegador()
        started = _aperta_o_botao(browser)
        _mensagem_chega(started["code"])

        dono = Client()
        assert dono.post(REVOKE, data=json.dumps({"ref": self._ref(notify)}), content_type="application/json").status_code == 200

        # Depois do "Não foi você?", nem o botão de liberar solta mais nada.
        assert _toca_liberar(notify) == 404
        assert browser.post(CLAIM).json() == {"status": "pending"}
        assert not _logado(browser)

    def test_depois_de_a_aba_entrar_derruba_sessao_e_dispositivo(self, joyce, notify):
        from shopman.doorman.models import TrustedDevice

        browser = _navegador()
        started = _aperta_o_botao(browser)
        _mensagem_chega(started["code"])
        _toca_liberar(notify)
        assert browser.post(CLAIM).json()["status"] == "done"
        assert _logado(browser)

        dono = Client()
        response = dono.post(REVOKE, data=json.dumps({"ref": self._ref(notify)}), content_type="application/json")
        assert response.status_code == 200

        assert not _logado(browser)
        assert TrustedDevice.objects.filter(subject_id=joyce.uuid, is_active=True).count() == 0

    def test_derruba_tudo_o_que_a_janela_abriu_e_poupa_a_passkey_antiga(self, joyce, notify):
        """Quem entrou no lugar dela pode, antes do toque, abrir outra sessão, confiar outro
        navegador e cadastrar uma passkey. Cada um desses sobrevive sozinho se o "Não foi
        você?" derrubar só a sessão e o dispositivo da liberação."""
        from datetime import timedelta

        from django.utils import timezone
        from shopman.doorman.models import CustomerUser, Passkey, TrustedDevice

        antiga = Passkey.objects.create(
            customer_id=joyce.uuid, credential_id="cred-antiga", public_key="pk",
        )
        Passkey.objects.filter(pk=antiga.pk).update(created_at=timezone.now() - timedelta(days=30))

        browser = _navegador()
        started = _aperta_o_botao(browser)
        _mensagem_chega(started["code"])
        _toca_liberar(notify)
        assert browser.post(CLAIM).json()["status"] == "done"

        # O que o intruso abriu na janela, por fora da liberação.
        outra_aba = _navegador()
        outra_aba.force_login(CustomerUser.objects.get(customer_id=joyce.uuid).user)
        assert _logado(outra_aba)
        TrustedDevice.create_for("customer", str(joyce.uuid), user_agent=IPHONE)
        Passkey.objects.create(customer_id=joyce.uuid, credential_id="cred-intruso", public_key="pk")

        dono = Client()
        response = dono.post(REVOKE, data=json.dumps({"ref": self._ref(notify)}), content_type="application/json")
        assert response.status_code == 200

        assert not _logado(browser)
        assert not _logado(outra_aba)
        assert TrustedDevice.objects.filter(subject_id=str(joyce.uuid), is_active=True).count() == 0
        assert list(
            Passkey.objects.filter(customer_id=joyce.uuid).values_list("credential_id", flat=True)
        ) == ["cred-antiga"]

    def test_referencia_desconhecida_ou_repetida(self, joyce, notify):
        browser = _navegador()
        started = _aperta_o_botao(browser)
        _mensagem_chega(started["code"])
        ref = self._ref(notify)

        dono = Client()
        body = json.dumps({"ref": ref})
        assert dono.post(REVOKE, data=body, content_type="application/json").status_code == 200
        assert dono.post(REVOKE, data=body, content_type="application/json").status_code == 404
        assert dono.post(REVOKE, data=json.dumps({"ref": "inventada"}), content_type="application/json").status_code == 404


def test_o_codigo_vale_dez_minutos():
    from shopman.doorman.conf import DoormanSettings

    assert DoormanSettings().LINK_STATE_TTL_SECONDS == 600



# ── O aviso ao vivo da espera (#3810) ────────────────────────────────


@pytest.fixture
def pushes():
    with patch("django_eventstream.send_event") as mocked:
        yield mocked


def _canal(browser: Client) -> str:
    from django.conf import settings
    from shopman.doorman.services.link_state import origin_fingerprint

    return f"login-{origin_fingerprint(browser.cookies[settings.SESSION_COOKIE_NAME].value)}"


def _avisos(pushes) -> list[tuple]:
    return [call.args for call in pushes.call_args_list if str(call.args[0]).startswith("login-")]


@pytest.mark.django_db
class TestOAvisoChegaNaAbaDeOrigem:
    def test_no_computador_a_mensagem_e_o_toque_avisam_a_aba(self, joyce, notify, pushes):
        browser = _navegador()
        code = _aperta_o_botao(browser)["code"]
        assert _avisos(pushes) == []

        _mensagem_chega(code)
        assert _avisos(pushes) == [(_canal(browser), "login-wait", {})]

        with TestCase.captureOnCommitCallbacks(execute=True):
            assert _toca_liberar(notify) == 200
        assert _avisos(pushes) == [(_canal(browser), "login-wait", {})] * 2

    def test_no_celular_a_mensagem_avisa_a_aba(self, joyce, notify, pushes):
        browser = _celular()
        code = _aperta_o_botao(browser)["code"]

        _mensagem_chega(code)

        assert _avisos(pushes) == [(_canal(browser), "login-wait", {})]

    def test_o_aviso_que_falha_nao_derruba_a_entrada(self, joyce, notify, pushes):
        pushes.side_effect = RuntimeError("redis fora")
        browser = _celular()
        code = _aperta_o_botao(browser)["code"]

        _mensagem_chega(code)

        assert pushes.called
        assert browser.post(CLAIM).json()["status"] == "done"

    def test_a_leitura_que_falha_no_aviso_nao_impede_a_mensagem(self, joyce, notify, pushes):
        browser = _navegador()
        code = _aperta_o_botao(browser)["code"]

        with patch(
            "shopman.doorman.services.link_state.get_revocation",
            side_effect=[RuntimeError("cache fora")],
        ):
            _mensagem_chega(code)

        assert notify.called
        assert _avisos(pushes) == []


class TestSoAAbaDeOrigemOuve:
    """O caminho real do ``django_eventstream``: a espera é anônima e chega como ``user=None``."""

    def _request(self, session_key: str | None, query: str = ""):
        from django.contrib.auth.models import AnonymousUser
        from django.test import RequestFactory

        request = RequestFactory().get(f"/api/v1/auth/whatsapp/events/{query}")
        request.session = SimpleNamespace(session_key=session_key)
        request.user = AnonymousUser()
        return request

    def test_a_view_escolhe_o_canal_pela_sessao_e_o_anonimo_le(self):
        from django_eventstream.eventrequest import EventRequest
        from shopman.doorman.services.link_state import origin_fingerprint

        from shopman.shop.eventstream import ShopmanChannelManager
        from shopman.storefront.api.whatsapp_verify import whatsapp_login_events_view

        request = self._request("sessao-da-aba")
        with patch("shopman.shop.eventstream.events") as events:
            whatsapp_login_events_view(request)
        kwargs = events.call_args.kwargs
        channel = f"login-{origin_fingerprint('sessao-da-aba')}"
        assert kwargs == {"channels": [channel]}

        with patch("django_eventstream.eventrequest.get_channelmanager", ShopmanChannelManager):
            event_request = EventRequest(request, view_kwargs=kwargs)
        assert event_request.user is None
        assert event_request.channels == {channel}
        manager = ShopmanChannelManager()
        assert manager.can_read_channel(event_request.user, channel)
        assert not manager.can_read_channel(None, "login-")
        assert not manager.is_channel_reliable(channel)

    def test_sem_sessao_e_404(self):
        from django.http import Http404

        from shopman.storefront.api.whatsapp_verify import whatsapp_login_events_view

        with patch("shopman.shop.eventstream.events") as events, pytest.raises(Http404):
            whatsapp_login_events_view(self._request(None))
        events.assert_not_called()

    def test_o_cliente_nao_nomeia_canal_de_entrada(self):
        from shopman.shop.eventstream import ShopmanChannelManager

        request = self._request("qualquer", "?channel=login-alheio&channel=stock-x")
        channels = ShopmanChannelManager().get_channels_for_request(request, {})

        assert channels == {"stock-x"}
