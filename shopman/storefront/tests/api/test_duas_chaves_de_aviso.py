""""Novidades" e "Avisos do meu pedido" são duas chaves (dono, 29/12/2026).

Com uma chave só, quem não queria promoção deixava de saber que o pedido estava pronto.
Quem já tinha recusado continua sem as duas até mexer.
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone
from shopman.guestman import ConsentService
from shopman.guestman.models import Customer
from shopman.offerman.models import Product

from shopman.shop.models import Channel
from shopman.shop.protocols import NotificationResult
from shopman.shop.services import account, notification
from shopman.storefront.api import account as account_api
from shopman.storefront.models import StockAlertDelivery, StockAlertSubscription
from shopman.storefront.services import stock_alerts
from shopman.storefront.stock_alert_delivery import StockAlertDeliveryHandler

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

URL = "/api/v1/account/preferences/notifications/"


@pytest.fixture
def ana(settings):
    settings.DEBUG = False
    settings.RATELIMIT_ENABLE = False
    return Customer.objects.create(ref="CLI-ANA", first_name="Ana", phone="5543999990055", email="ana@example.org")


@pytest.fixture
def muda(client, ana, monkeypatch):
    """A Ana mexe numa chave na tela. Devolve os canais como a tela passa a mostrar."""
    monkeypatch.setattr(account_api, "get_authenticated_customer", lambda request: ana)

    def _muda(topic, enabled, channel="whatsapp"):
        response = client.post(URL, {"channel": channel, "enabled": enabled, "topic": topic}, "application/json")
        assert response.status_code == 200, response.content
        return {pref["key"]: pref for pref in response.json()["notification_preferences"]}

    return _muda


def _sai(ana, *backends) -> list[str]:
    """Os canais por onde o aviso do pedido da Ana sai."""
    order = SimpleNamespace(ref="WEB-1", data={"customer_ref": ana.ref})
    return notification._filter_backend_chain(
        order, list(backends or ("manychat", "sms")), payload={"customer_ref": ana.ref}, requires_active=True,
    )


def test_desligar_novidades_nao_cala_o_aviso_do_pedido(ana, muda):
    muda("news", True)
    chaves = muda("news", False)
    assert _sai(ana) == ["manychat", "sms"], "o aviso do pedido parou junto com as novidades"
    assert (chaves["whatsapp"]["enabled"], chaves["whatsapp"]["order_notifications_enabled"]) == (False, True)
    assert "push" not in chaves, "a loja não envia pelo navegador"


def test_desligar_o_aviso_do_pedido_nao_mexe_em_novidades(ana, muda):
    muda("news", True)
    chaves = muda("order", False)
    assert (chaves["whatsapp"]["enabled"], chaves["whatsapp"]["order_notifications_enabled"]) == (True, False)
    assert _sai(ana) == ["sms"]
    muda("order", True)
    assert _sai(ana) == ["manychat", "sms"]


def test_quem_ja_tinha_recusado_continua_sem_as_duas_ate_mexer(ana, muda):
    ConsentService.revoke_consent(ana.ref, "whatsapp")
    assert _sai(ana) == ["sms"]

    chaves = muda("news", True)
    assert (chaves["whatsapp"]["enabled"], chaves["whatsapp"]["order_notifications_enabled"]) == (True, False)
    assert _sai(ana) == ["sms"], "ligar novidades religou o aviso do pedido que ela tinha recusado"


def test_a_pergunta_de_novidades_tambem_nao_religa_o_aviso_do_pedido(ana):
    ConsentService.revoke_consent(ana.ref, "whatsapp")
    account.answer_marketing_prompt(ana.ref, whatsapp=True, disclosure_text="Novidades", disclosure_version="t")
    assert ConsentService.has_consent(ana.ref, "whatsapp")
    assert _sai(ana) == ["sms"]


NOVIDADES = {"ligada": [("news", True)], "desligada": [("news", False)], "nunca mexeu": []}
WHATSAPP_OFF = [("news", False), ("order", False)]


@pytest.fixture
def me_avise(client, ana, monkeypatch):
    """A Ana toca em "Me avise" na loja. Devolve a resposta que a tela recebe."""
    Channel.objects.get_or_create(ref="web", defaults={"name": "Loja"})
    Product.objects.create(sku="PAO", name="Pão", base_price_q=900, is_published=True, is_sellable=True)
    monkeypatch.setattr("shopman.storefront.identity.get_authenticated_customer", lambda request: ana)
    return lambda: client.post("/api/v1/availability/PAO/notify/", {"adult_declared": True})


def _volta_o_produto() -> int:
    """O produto volta ao estoque. Devolve quantas mensagens saíram."""
    pronto = MagicMock(can_add_to_cart=True, available_qty=3)
    aceito = NotificationResult(success=True, message_id="m1")
    with (
        patch("shopman.storefront.services.sku_state.resolve", return_value=pronto),
        patch("shopman.shop.notifications.notify", return_value=aceito) as envio,
    ):
        stock_alerts.notify_back_in_stock("PAO")
        for delivery in StockAlertDelivery.objects.all():
            StockAlertDeliveryHandler().handle(message=MagicMock(payload={"delivery_id": delivery.pk}), ctx={})
    return envio.call_count


@pytest.mark.parametrize("novidades", NOVIDADES)
@pytest.mark.parametrize(("depois", "mensagens"), [("ativo", 1), ("pausado", 0), ("cancelado", 0), ("menor", 0)])
def test_o_me_avise_chega_porque_a_pessoa_pediu(ana, muda, me_avise, novidades, depois, mensagens):
    for topic, enabled in NOVIDADES[novidades]:
        muda(topic, enabled)
    resposta = me_avise()
    assert (resposta.status_code, resposta.json().get("active")) == (200, True)
    assert stock_alerts.subscribed_skus(customer=ana) == {"PAO"}
    ref = resposta.json()["subscription_ref"]
    if depois == "pausado":
        assert stock_alerts.set_paused(ref, paused=True, sku="PAO", customer=ana)
    elif depois == "cancelado":
        assert stock_alerts.revoke(ref, sku="PAO", customer=ana)
    elif depois == "menor":
        Customer.objects.filter(pk=ana.pk).update(birthday=timezone.localdate() - timedelta(days=16 * 365))
    assert _volta_o_produto() == mensagens


@pytest.mark.parametrize("novidades", NOVIDADES)
def test_menor_de_idade_nao_ativa_o_me_avise(ana, muda, me_avise, novidades):
    for topic, enabled in NOVIDADES[novidades]:
        muda(topic, enabled)
    ana.birthday = timezone.localdate() - timedelta(days=16 * 365)
    resposta = me_avise()
    assert (resposta.status_code, resposta.json().get("field")) == (400, "birthday")


def test_whatsapp_desligado_nas_duas_chaves_diz_na_hora_e_nao_anota(ana, muda, me_avise):
    for topic, enabled in WHATSAPP_OFF:
        muda(topic, enabled)
    resposta = me_avise()
    assert (resposta.status_code, resposta.json().get("field")) == (400, "whatsapp"), "a tela disse Anotado"
    assert "Preferências" in resposta.json()["detail"]
    assert not StockAlertSubscription.objects.exists()

    muda("order", True)
    assert me_avise().status_code == 200
    assert _volta_o_produto() == 1


def test_quem_desliga_o_whatsapp_depois_nao_ve_anotado_nem_recebe(client, ana, muda, me_avise):
    link = {"X-Stock-Alert-Capability": me_avise().json()["management_url"].partition("#")[2]}
    assert client.get("/api/v1/stock-alert/manage/", headers=link).json().get("messages_off") is False
    for topic, enabled in WHATSAPP_OFF:
        muda(topic, enabled)
    assert client.get("/api/v1/stock-alert/manage/", headers=link).json().get("messages_off") is True
    assert stock_alerts.subscribed_skus(customer=ana) == set()
    assert _volta_o_produto() == 0


def test_consulta_fora_do_ar_nao_diz_que_a_pessoa_desligou(client, muda, me_avise, monkeypatch):
    link = {"X-Stock-Alert-Capability": me_avise().json()["management_url"].partition("#")[2]}
    monkeypatch.setattr(ConsentService, "get_consents", lambda *_: 1 / 0)
    assert client.get("/api/v1/stock-alert/manage/", headers=link).json().get("messages_off") is False
    assert me_avise().status_code == 503
    assert _volta_o_produto() == 0, "sem saber, não envia"


@pytest.mark.parametrize("corpo", [{"channel": "whatsapp", "topic": "order"}, {"channel": "fax", "topic": "order", "enabled": True}])
def test_pedido_torto_nao_muda_nada(client, ana, muda, corpo):
    assert client.post(URL, corpo, "application/json").status_code == 400
    assert _sai(ana) == ["manychat", "sms"]
