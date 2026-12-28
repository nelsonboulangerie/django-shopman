"""A venda inteira pela entrada real do ManyChat, que não manda identificador da mensagem (ADR-050): cada fala entra pelo webhook."""
import json
from copy import deepcopy

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.payman.models import PaymentIntent

from shopman.shop.models import ConversationBinding
from shopman.shop.models import ConversationMessage as Message
from shopman.storefront.tests import test_turno_ligacao as wired
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    CHANNEL,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_webhook import CONFIG, CONNECTION_KEY, KEY
from shopman.storefront.tests.test_turno_ligacao import _ready, do, say, talk  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
SUBSCRIBER = "4685528796186498"


def _post(text):
    body = {"subscriber_id": SUBSCRIBER, "text": text, "first_name": "Ana", "last_name": "",
            "provider_timestamp": timezone.localtime().strftime("%Y-%m-%d %H:%M:%S.%f")}
    sent = Client().post(reverse("concierge:connection-events", args=[CONNECTION_KEY]), data=json.dumps(body),
                         content_type="application/json", HTTP_X_API_KEY=KEY)
    assert sent.status_code == 200, sent.content
    return Message.objects.filter(kind="inbound").latest("pk")


@pytest.fixture
def manychat(talk, settings, monkeypatch):  # noqa: F811
    cache.clear()  # o limite de requisições do webhook conta entre testes
    config = deepcopy(CONFIG)
    config["channel_ref"] = CHANNEL
    config["connections"][CONNECTION_KEY]["options"]["allowed_subjects"] = [SUBSCRIBER]
    settings.SHOPMAN_CONCIERGE = config
    ConversationBinding.objects.filter(conversation=talk.conversation).update(
        provider="manychat", account="mc-account", transport_channel="whatsapp", subject=SUBSCRIBER, connection_key=CONNECTION_KEY)
    monkeypatch.setattr(wired, "_create_inbound", lambda _talk, text, *a, **k: _post(text))
    return talk


def test_a_venda_inteira_pelo_corpo_real_do_manychat(manychat):
    [summary] = manychat("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    assert summary.endswith("Posso registrar?")
    receipt, code = manychat("sim", do(("place_order", {})))
    order = Order.objects.get()
    assert order.ref in receipt and code == order.data["payment"]["copy_paste"]
    envelopes = [m.envelope for m in Message.objects.filter(kind="inbound")]
    assert {e["event_identity_assurance"] for e in envelopes} == {"unavailable"} and not any(e["event_id"] for e in envelopes)


def test_o_sim_reenviado_e_um_pedido_e_uma_cobranca(manychat):
    manychat("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    _post("sim")
    manychat("sim", do(("place_order", {})))
    manychat("sim", do(("place_order", {})), say("Seu pedido já está registrado."), say("Certo."))
    assert Order.objects.count() == 1 and PaymentIntent.objects.count() == 1


def test_quem_nao_esta_na_lista_segue_sem_resposta(manychat, settings):
    config = deepcopy(settings.SHOPMAN_CONCIERGE)
    config["connections"][CONNECTION_KEY]["options"]["allowed_subjects"] = ["outra-pessoa"]
    settings.SHOPMAN_CONCIERGE = config
    before = Message.objects.count()
    body = {"subscriber_id": SUBSCRIBER, "text": "oi", "first_name": "Ana", "last_name": ""}
    Client().post(reverse("concierge:connection-events", args=[CONNECTION_KEY]), data=json.dumps(body),
                  content_type="application/json", HTTP_X_API_KEY=KEY)
    assert not Message.objects.filter(kind="reply").exists() and manychat.asked == [] and Message.objects.count() <= before + 1
