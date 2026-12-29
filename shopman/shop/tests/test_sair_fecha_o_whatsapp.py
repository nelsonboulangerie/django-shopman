"""Quem responde SAIR fecha o WhatsApp; quem só desliga Novidades na tela, não (#6426, 29/12/2026).

As duas recusas ficavam gravadas iguais, e a loja aceitava um aviso que o ManyChat não entrega.
"""
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from shopman.guestman import ConsentService
from shopman.guestman.contrib.manychat.service import ManychatService
from shopman.guestman.models import Customer

import shopman.shop
from shopman.shop.policies import order_notices
from shopman.shop.services import account, notification

pytestmark = pytest.mark.django_db


@pytest.fixture
def ana():
    return Customer.objects.create(ref="CLI-ANA", first_name="Ana", phone="5543999990055", email="ana@example.org")


GESTOS = {
    "SAIR": lambda ana: ManychatService.sync_consent(ana, {"optin_whatsapp": False}),
    "volta no WhatsApp": lambda ana: ManychatService.sync_consent(ana, {"optin_whatsapp": True}),
    "liga novidades": lambda ana: account.set_notification_consent(ana.ref, "whatsapp", enabled=True),
    "desliga novidades": lambda ana: account.set_notification_consent(ana.ref, "whatsapp", enabled=False),
    "liga pedido": lambda ana: order_notices.set_order_notices(ana.ref, "whatsapp", enabled=True),
    "desliga pedido": lambda ana: order_notices.set_order_notices(ana.ref, "whatsapp", enabled=False),
    # Como a tela gravava antes: sem dizer a origem. Não se distingue do SAIR.
    "recusa antiga": lambda ana: ConsentService.revoke_consent(ana.ref, "whatsapp"),
}

CHEGA, CALA = True, False


@pytest.mark.parametrize(
    ("gestos", "whatsapp"),
    [
        ([], CHEGA),
        (["desliga novidades"], CHEGA),
        (["liga pedido", "desliga novidades"], CHEGA),
        (["SAIR"], CALA),
        (["liga pedido", "SAIR"], CALA),
        (["desliga novidades", "SAIR"], CALA),
        # Tocar de novo em "desligar" não apaga que a pessoa respondeu SAIR.
        (["liga pedido", "SAIR", "desliga novidades"], CALA),
        # Vale o último gesto dela.
        (["SAIR", "liga pedido"], CHEGA),
        (["SAIR", "liga pedido", "SAIR"], CALA),
        (["liga pedido", "SAIR", "volta no WhatsApp"], CHEGA),
        (["liga pedido", "recusa antiga"], CALA),
        (["liga pedido", "recusa antiga", "liga pedido"], CHEGA),
        (["liga novidades", "desliga pedido"], CALA),
    ],
    ids=lambda valor: " > ".join(valor) or "nada" if isinstance(valor, list) else "",
)
def test_o_aviso_do_pedido_segue_o_ultimo_gesto(ana, gestos, whatsapp):
    for gesto in gestos:
        GESTOS[gesto](ana)

    pedido = SimpleNamespace(ref="WEB-1", data={"customer_ref": ana.ref})
    saida = notification._filter_backend_chain(
        pedido, ["manychat", "sms"], payload={"customer_ref": ana.ref}, requires_active=True,
    )
    assert saida == (["manychat", "sms"] if whatsapp else ["sms"])


@pytest.mark.parametrize(
    ("gestos", "aceita"),
    [
        (["liga pedido", "SAIR"], False),
        (["liga pedido", "desliga novidades"], True),
        (["SAIR", "liga pedido"], True),
        (["desliga novidades", "desliga pedido"], False),
    ],
    ids=lambda valor: " > ".join(valor) if isinstance(valor, list) else "",
)
def test_o_me_avise_diz_na_hora_a_quem_respondeu_sair(ana, gestos, aceita):
    for gesto in gestos:
        GESTOS[gesto](ana)
    assert notification.subscription_notification_allowed(customer_ref=ana.ref, phone=ana.phone) is aceita


def test_a_tela_grava_de_onde_veio_a_recusa(ana):
    GESTOS["desliga novidades"](ana)
    origens = {consent.channel: consent.source for consent in ConsentService.get_consents(ana.ref)}
    assert set(origens) == set(account.NOTIFICATION_CONSENT_CHANNELS)
    assert set(origens.values()) == {"storefront_settings"}


def test_o_email_nao_fecha_pelo_que_o_manychat_diz(ana):
    """O ManyChat não entrega o nosso email: a recusa dele ali não cala quem escolheu receber."""
    order_notices.set_order_notices(ana.ref, "email", enabled=True)
    ManychatService.sync_consent(ana, {"optin_email": False})
    assert order_notices.blocked_order_notice_channels(ana.ref, ("email",)) == frozenset()


def test_toda_recusa_gravada_pela_loja_diz_a_origem():
    """Sem origem, a recusa contaria como SAIR."""
    raiz = Path(shopman.shop.__file__).parents[1]
    mudas = [
        f"{arquivo.relative_to(raiz)}: {chamada}"
        for arquivo in raiz.rglob("*.py")
        if "tests" not in arquivo.parts
        for chamada in re.findall(r"\.revoke_consent\([^)]*\)", arquivo.read_text())
        if "source=" not in chamada
    ]
    assert mudas == []
