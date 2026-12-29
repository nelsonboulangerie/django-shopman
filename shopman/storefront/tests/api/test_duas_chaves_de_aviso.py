""""Novidades" e "Avisos do meu pedido" são duas chaves (dono, 29/12/2026).

Com uma chave só, quem não queria promoção deixava de saber que o pedido estava pronto.
Quem já tinha recusado continua sem as duas até mexer.
"""
from types import SimpleNamespace

import pytest
from shopman.guestman import ConsentService
from shopman.guestman.models import Customer

from shopman.shop.services import account, notification
from shopman.storefront.api import account as account_api

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

URL = "/api/v1/account/preferences/notifications/"


@pytest.fixture
def ana(settings):
    settings.DEBUG = False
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


def test_o_me_avise_segue_a_chave_de_novidades(ana, muda):
    muda("news", False)
    assert _sai(ana, "manychat") == ["manychat"]
    assert not notification.subscription_notification_allowed(customer_ref=ana.ref, phone=ana.phone)


@pytest.mark.parametrize("corpo", [{"channel": "whatsapp", "topic": "order"}, {"channel": "fax", "topic": "order", "enabled": True}])
def test_pedido_torto_nao_muda_nada(client, ana, muda, corpo):
    assert client.post(URL, corpo, "application/json").status_code == 400
    assert _sai(ana) == ["manychat", "sms"]
