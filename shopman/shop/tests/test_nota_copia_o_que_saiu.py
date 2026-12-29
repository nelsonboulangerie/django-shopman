"""A nota na conversa copia o que o envio devolveu: nada decide de novo por onde o aviso saiu (29/12/2026)."""
from datetime import UTC, datetime, timedelta
from re import M, S, findall, search
from unittest.mock import patch

import pytest
from shopman.orderman.models import Order

from shopman.shop.adapters import notification_manychat
from shopman.shop.models import Conversation
from shopman.shop.services import notification
from shopman.shop.tests.test_manychat_template_contract import _DOC

pytestmark = pytest.mark.django_db

AGORA = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
CONTEXTO = {
    "order_ref": "WEB-261229-A47", "customer_name": " Ana ", "shop_name": "Nelson Boulangerie", "total_q": 1000,
    "status_note": "hoje, às 16h30", "refund_amount_display": "R$ 5,00", "tracking_url": "LINK", "payment_url": "LINK",
    "pix_suffix": " Código Pix: 000201", "checkout_url": "https://cobranca.test/abc", "payment_deadline": "hoje às 12h",
}
CARTAO = {"payment": {
    "method": "card", "expires_at": (AGORA + timedelta(seconds=1)).isoformat(), "repayment": {"pix_allowed": True},
}}
VARIANTES = {
    "order_dispatched_courier": ("order_dispatched", {"courier_tracking_url": "https://rota.test/abc"}),
    "order_accepted_preorder": ("order_accepted", {}),
    "payment_requested_card_repayment": ("payment_requested", CARTAO),
}
#: Todo modelo do documento que se submete à Meta e fala de um pedido.
MODELOS = {
    evento: secao for evento, secao in findall(r"^#{3,4} `\w+` — evento `(\w+)`(.*?)(?=^#{2,4} |\Z)", _DOC.read_text("utf-8"), S | M)
    if "`order_ref_short`" in secao
}
BASICOS = [evento for evento in MODELOS if evento not in VARIANTES]


def _corpo_na_meta(modelo: str, campos: dict) -> str:
    corpo = search(r"^- Corpo: `(.+?)`", MODELOS[modelo], M)[1]
    for numero, campo in findall(r"`{{(\d)}}`=`[^`]+` \(`(\w+)`", search(r"^- Vars: .+", MODELOS[modelo], M)[0]):
        corpo = corpo.replace("{{" + numero + "}}", campos[campo])
    return corpo


@pytest.mark.parametrize("demora", [0, 2], ids=["na hora", "resposta depois do vencimento"])
@pytest.mark.parametrize(
    ("evento", "extra", "ligados", "saiu"),
    [(evento, {}, [evento], evento) for evento in BASICOS]
    + [(evento, {}, [], None) for evento in BASICOS if evento != "payment_link_sent"]  # sem modelo, não conta como entregue
    + [(evento, extra, ligados, ligados[-1] if ligados else None) for variante, (evento, extra) in VARIANTES.items()
       for ligados in ([variante], [evento], [evento, variante], [])],
)
def test_a_nota_e_igual_ao_que_foi_para_o_canal(settings, monkeypatch, evento, extra, ligados, saiu, demora):
    settings.SHOPMAN_MANYCHAT = {"api_token": "teste", "flow_map": {nome: nome for nome in ligados}}
    settings.SHOPMAN_MACHINE = {"tracking_link_base": "https://rota.test/"}
    conversa = Conversation.objects.create(phone="+5543981234567")
    order = Order.objects.create(ref=CONTEXTO["order_ref"], status="new", total_q=1000, data={})
    chamadas, relogio = [], [AGORA]

    def provedor(_rota, dados, _config):
        chamadas.append(dados)
        relogio[0] += timedelta(seconds=demora if "field_name" not in dados else 0)
        return {"success": True}

    monkeypatch.setattr("shopman.shop.adapters._external.inert", lambda _chave: False)
    monkeypatch.setattr(notification_manychat, "_resolve_subscriber", lambda *_: 123)
    monkeypatch.setattr(notification_manychat, "_reserve_flow_subscriber", lambda *_: None)
    monkeypatch.setattr(notification_manychat, "_api_call", provedor)
    monkeypatch.setattr(notification, "_resolve_backend_chain", lambda _order: ["manychat"])
    monkeypatch.setattr(notification, "_filter_backend_chain", lambda _order, chain, **_: chain)
    monkeypatch.setattr(notification, "_resolve_recipient", lambda *_: "+5543981234567")
    monkeypatch.setattr(notification, "_build_context", lambda *_: {**CONTEXTO, **extra})
    with patch("django.utils.timezone.now", side_effect=lambda: relogio[0]):
        assert notification.deliver_order_notification(order, evento, {"order_ref": order.ref}) == (True, None)

    *campos, envio = chamadas
    assert envio.get("flow_ns") == saiu
    if saiu:
        lido = _corpo_na_meta(saiu, {campo["field_name"]: campo["field_value"] for campo in campos})
    else:
        lido = envio["data"]["content"]["messages"][0]["text"]
    nota = conversa.messages.get(kind="note")
    assert (nota.envelope["approved_template"], nota.text) == (bool(saiu), lido)
