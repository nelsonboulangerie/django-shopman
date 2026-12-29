"""O que a casa oferece num pedido feito é o que esta conversa faz, e a recusa diz o motivo verdadeiro (DEV-2026-2060)."""
from __future__ import annotations

import json
import re

import pytest
from shopman.payman import PaymentService

from shopman.shop.models import Channel
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401
    CHANNEL,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401
from shopman.storefront.tests.test_turno_roteiro import CI, _order, _summary, chat  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
ASK = {"cancelar": ("ask_cancel", {}), "acrescentar um item": ("change_order", {"what": "add_item", "item": CI, "quantity": 1}),
       "tirar um item": ("change_order", {"what": "remove_item", "item": CI, "quantity": 1})}


def _paid(order):
    ref = order.data["payment"]["intent_ref"]
    PaymentService.authorize(ref, gateway_id="teste")
    PaymentService.capture(ref)


def _offered(chat) -> str:  # noqa: F811
    """O que a tela diz à IA que dá para fazer no pedido."""
    found = re.findall(r"Neste pedido, por aqui, só dá para: ([^;]*);", json.dumps(chat.asked[-1]["messages"], ensure_ascii=False))
    assert found, "a tela não diz o que se pode fazer no pedido"
    return found[-1]


@pytest.mark.parametrize("proven", [False, True], ids=["whatsapp", "prova completa"])
@pytest.mark.parametrize("paid", [False, True], ids=["Pix esperando", "Pix pago"])
@pytest.mark.parametrize("gesture", sorted(ASK))
def test_so_se_oferece_o_que_a_casa_faz(chat, proven, paid, gesture):  # noqa: F811
    order = _order(chat)
    if paid:
        _paid(order)
    chat("e o meu pedido?", say("Está registrado."), proven=proven)
    offered = gesture in _offered(chat)
    name, args = ASK[gesture]
    told = "\n".join(chat("faz isso pra mim", do((name, {"order": order.ref, **args})), say(""), say(""), proven=proven))
    asked = "Responda sim ou não." in told or "Posso mudar?" in told
    assert offered == asked, (offered, told)


@pytest.mark.parametrize("proven", [False, True], ids=["whatsapp", "prova completa"])
def test_a_consulta_do_pedido_nao_oferece_cancelar_onde_a_casa_nao_cancela(chat, proven):  # noqa: F811
    order = _order(chat)
    told = "\n".join(chat("manda o pix de novo", do(("pay_order", {"order": order.ref})), say(""), say(""), proven=proven))
    asked = "\n".join(chat("cancela", do(("ask_cancel", {"order": order.ref})), say(""), say(""), proven=proven))
    assert ("cancelar" in told) == ("Responda sim ou não." in asked), (told, asked)


def test_o_desconto_que_esta_conversa_nao_da_nao_poe_a_culpa_na_sacola(chat):  # noqa: F811
    channel = Channel.objects.get(ref=CHANNEL)
    channel.config = {**channel.config, "pricing": {"concierge_discount_max_percent": 10}}
    channel.save()
    _summary(chat)
    told = "\n".join(chat("tem um desconto?", do(("discount", {})), say(""), say("")))
    assert "Nesta sacola não cabe desconto" not in told, told
