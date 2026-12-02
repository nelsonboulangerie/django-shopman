"""A situação do pedido pelo motor ("saiu?", "falta pagar?", "cadê meu pedido?"), sem regredir (DEV-2026-137).

Pré-requisito do corte O7: o caminho de hoje (``order_status``) responde pelo telefone transportado; o motor agora
também, no MESMO degrau, escrito no perfil só para o pedido (``inform.personal.order``), e com as MESMAS linhas.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from conversational_commerce.catalog import evaluate_move
from conversational_commerce.catalog.preconditions import PERSONAL_INFORM_RULE, personal_rule_id
from conversational_commerce.catalog.situation import Situation
from conversational_commerce.contracts import Known
from conversational_commerce.profile import IneligibilityCode
from django.utils import timezone
from shopman.utils.formatting import format_local

from shopman.shop.models import Channel, Shop
from shopman.storefront.concierge import profile, tools
from shopman.storefront.concierge.ports import ACT_MAP
from shopman.storefront.concierge.turn_framework import NICE_TEMPLATE_COPY, orders_text

CHANNEL = "whatsapp"
NOW = "2026-12-02T12:00:00.000000Z"
CREATED = "2026-11-17T12:10:00.000000Z"


@pytest.fixture
def shop():
    Shop.objects.create(name="Nelson Boulangerie", brand_name="Nelson Boulangerie", short_name="Nelson")
    return Channel.objects.create(ref=CHANNEL, name="WhatsApp", config={})


def _profile():
    config = {"channel_ref": CHANNEL, "operation_mode": "assist", "read_only": True,
              "connections": {"primary": {"channel": CHANNEL, "provider": "manychat", "options": {
                  "stable_event_identity_verified": False, "identity_link_enabled": False,
                  "observation": {"retention_days": "7"}}}}}
    return profile.build_profile(config=config, occurred_at=NOW)


def _situation(identity, kind):
    fact = Known(value={"orders": []}, source="orderman", observed_at=NOW)
    return Situation(now=NOW, channel=CHANNEL, identity=identity, event_assurance="provider_claimed",
                     reading_count=1, request_kind="query", missing_required_field=False,
                     facts_needed={"orders": fact}, fact_is_personal=True, personal_fact_kind=kind)


def test_the_old_order_status_intent_reaches_the_motor_as_ask_order():
    assert ACT_MAP["order_status"] == "ask_order"
    assert NICE_TEMPLATE_COPY["inform.orders"] == "CONCIERGE_ENGINE_ORDERS"


@pytest.mark.django_db
def test_the_order_rule_is_the_old_level_and_only_for_the_order(shop):
    built = _profile()
    assert built.actions[personal_rule_id("order")].min_identity[CHANNEL] == "transported"
    assert built.actions[PERSONAL_INFORM_RULE].min_identity[CHANNEL] == "weak_verified"


@pytest.mark.django_db
@pytest.mark.parametrize(("identity", "kind", "eligible"), [
    ("transported", "order", True),  # o telefone que o canal transporta: o degrau de hoje
    ("anonymous", "order", False),  # sem telefone, nada de pedido
    ("transported", None, False),  # outro fato pessoal (endereço) segue no degrau verificado
])
def test_the_gate_on_the_real_profile(shop, identity, kind, eligible):
    evaluation = evaluate_move("inform", _situation(identity, kind), _profile())
    assert evaluation.eligible is eligible
    if not eligible:
        assert IneligibilityCode.IDENTITY_INSUFFICIENT in evaluation.blocked_by


def test_the_rows_are_the_same_as_the_order_status_of_today():
    """As mesmas palavras da consulta de hoje (``tools.render_result``), do mesmo pedido."""
    created = datetime.fromisoformat(CREATED.replace("Z", "+00:00"))
    with timezone.override("America/Sao_Paulo"):
        old = tools.render_result("order_status", {"ok": True, "orders": [{
            "order_ref": "ORD-1", "created_at": format_local(created, "%d/%m {clock}"), "title": "Saiu para entrega",
            "message": "Diego leva seu pedido", "total": "R$ 24,00", "actions": [],
            "tracking_url": "https://loja.test/pedido/ORD-1"}]})
        new = orders_text({"orders": [{
            "ref": "ORD-1", "status": "dispatched", "created_at": CREATED, "title": "Saiu para entrega",
            "message": "Diego leva seu pedido", "total": {"price_minor": 2400, "currency": "BRL"},
            "order_url": "https://loja.test/pedido/ORD-1"}], "asked": None})
    assert new == old
    assert new.startswith("Pedido ORD-1, de 17/11")


def test_no_order_and_an_order_not_found_say_the_phrases_of_today():
    assert orders_text({"orders": [], "asked": None}) == tools.render_result("order_status", {"ok": True, "orders": []})
    assert orders_text({"orders": [], "asked": "ORD-9"}) == "Não achei o pedido ORD-9 para este cliente."


@pytest.mark.django_db
def test_the_house_template_says_the_rows_and_nothing_else():
    """O molde da casa é só o espaço: a resposta do motor é a consulta de hoje, linha por linha."""
    from shopman.storefront.concierge.turn_framework import nice_formatters, nice_templates

    template = nice_templates()["inform.orders"]
    value = {"orders": [], "asked": None}
    assert template.text.replace("{orders}", nice_formatters()["orders"](value)) == \
        "Não encontrei pedidos para este acesso."


@pytest.mark.django_db
def test_the_open_cart_answer_is_the_same_as_today():
    """#3876: "o que pedi?" com sacola aberta, a MESMA resposta do caminho de hoje (STATUS com sacola)."""
    from shopman.storefront.concierge.service import copy_message
    from shopman.storefront.concierge.turn_framework import nice_formatters, nice_templates

    today = "\n".join((copy_message("CONCIERGE_CART_NOW"), tools.render_result("view_cart", {
        "ok": True, "lines": [{"qty": 2, "name": "Croissant", "line_total": "R$ 24,00"}], "total": "R$ 24,00"}),
        copy_message("CONCIERGE_CART_NEXT")))
    formatters = nice_formatters()
    text = nice_templates()["inform.cart_now"].text
    lines = [{"ref": "CROISSANT", "quantity": "2", "name": "Croissant",
              "line_total": {"price_minor": 2400, "currency": "BRL"}}]
    motor = text.replace("{items}", formatters["items"](lines)).replace(
        "{total}", formatters["total"]({"price_minor": 2400, "currency": "BRL"}))
    assert motor == today


@pytest.mark.django_db
@pytest.mark.parametrize("sent", [None, "2026-11-17T12:12:00.000000Z"])
def test_the_pix_and_the_actions_are_the_same_as_today(settings, sent):
    """#3877: o aviso do código (ou "já te mandei… mando de novo"), a página de pagar e o "Posso cancelar", nas
    linhas da consulta de hoje; o código sai à parte, na mensagem seguinte (``inform.copy_text``)."""
    settings.SHOPMAN_STOREFRONT_BASE_URL = "https://loja.test"
    created = datetime.fromisoformat(CREATED.replace("Z", "+00:00"))
    code = "00020126PIX"
    actions = [{"ref": "pay_card", "kind": "link", "label": "Pagar com cartão", "href": "/pedido/ORD-1/pagar",
                "method": "GET"},
               {"ref": "cancel_order", "kind": "mutation", "label": "Cancelar", "href": "/api/x", "method": "POST"}]
    with timezone.override("America/Sao_Paulo"):
        when = format_local(datetime.fromisoformat(sent.replace("Z", "+00:00")), "em %d/%m, às {clock}") if sent else ""
        old = tools.render_result("order_status", {"ok": True, "orders": [{
            "order_ref": "ORD-1", "created_at": format_local(created, "%d/%m {clock}"), "title": "Falta pagar",
            "message": "Pague para confirmar", "total": "R$ 24,00", "pix_sent_at": when,
            "actions": [{"ref": "copy_pix", "kind": "copy", "label": "Copiar código Pix", "value": code,
                         "enabled": True}, *({**a, "enabled": True} for a in actions)],
            "tracking_url": "https://loja.test/pedido/ORD-1"}]})
        new = orders_text({"orders": [{
            "ref": "ORD-1", "status": "new", "created_at": CREATED, "title": "Falta pagar",
            "message": "Pague para confirmar", "total": {"price_minor": 2400, "currency": "BRL"},
            "order_url": "https://loja.test/pedido/ORD-1", "pix_code": code, "pix_sent_at": sent,
            "actions": actions}], "asked": None})
    assert new == old
    assert ("Mando o código Pix copia e cola na próxima mensagem." in new) is (sent is None)
