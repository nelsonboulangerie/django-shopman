"""PDV primeiro, loja só com Pix se o Stripe atrasar: o cartão online desliga por um valor escrito.

``SHOPMAN_CARD_ADAPTER=disabled`` (o link do balcão segue junto). Desligado, a loja, o
acompanhamento, a conversa, o PDV e o Gestor não oferecem a forma, e nenhum pedido fica sem
saída; a cobrança antiga do Stripe continua no Stripe. Vazio, ausente ou chave de teste em
produção seguem reprovando o deploy: esquecimento não é decisão.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from shopman.orderman.models import Order
from shopman.payman import PaymentIntent as PaymanIntent
from shopman.payman import PaymentService

from shopman.shop import checks
from shopman.shop.config import ChannelConfig
from shopman.shop.services import payment as payment_service
from shopman.shop.services.conversation import build_order_conversation
from shopman.storefront.presentation.order_tracking import build_order_tracking

pytestmark = pytest.mark.django_db

STRIPE = "shopman.shop.adapters.payment_stripe"
MOCK = "shopman.shop.adapters.payment_mock"
TEST_KEYS = {"secret_key": "sk_test_1", "publishable_key": "pk_test_1", "webhook_secret": "whsec_1"}


def _adapters(settings, card, link=None):
    settings.SHOPMAN_PAYMENT_ADAPTERS = {
        "pix": MOCK, "card": card, "link": card if link is None else link, "cash": None, "external": None,
    }


@pytest.fixture
def card_off(settings, channel):
    channel.config = {**(channel.config or {}), "payment": {"method": ["pix", "card"], "timing": "at_commit"}}
    channel.save(update_fields=["config"])
    _adapters(settings, "disabled")


def _accepted():
    return ChannelConfig.for_channel("web").payment.available_methods


def _card_order(order, *, intent=True, **payment):
    """O pedido de cartão: com o link do Stripe aberto, ou com a cobrança que não nasceu."""
    data = {"method": "card", **payment}
    if intent:
        card = PaymentService.create_intent(
            order_ref=order.ref, amount_q=order.total_q, method="card", gateway="stripe",
        )
        data |= {"intent_ref": card.ref, "checkout_url": "https://checkout.example/cs_1"}
    Order.objects.filter(pk=order.pk).update(data={**(order.data or {}), "payment": data})
    order.refresh_from_db()
    return order


def _payment_errors(settings):
    settings.DEBUG = False
    settings.SHOPMAN_ENVIRONMENT = "production"
    settings.SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS = True
    found = checks.check_payment_adapters(None) + checks.check_production_provider_environments(None)
    return {(m.id, "stripe" in f"{m.msg}{m.hint}".lower() or "link" in m.msg.lower() or "'card'" in m.msg
             or "CARD" in m.msg) for m in found if m.id in {"SHOPMAN_E003", "SHOPMAN_E009", "SHOPMAN_E022"}}


def test_deploy_passa_com_o_desligado_escrito_e_reprova_o_esquecimento(settings):
    settings.SHOPMAN_STRIPE = TEST_KEYS
    _adapters(settings, "disabled")
    assert not {error for error in _payment_errors(settings) if error[1]}

    _adapters(settings, STRIPE)  # chave de teste em produção
    assert ("SHOPMAN_E022", True) in _payment_errors(settings)

    settings.SHOPMAN_STRIPE = {}  # sem chave
    assert ("SHOPMAN_E009", True) in _payment_errors(settings)

    for value in ("", "disable", "off"):  # vazio e erro de digitação não desligam
        _adapters(settings, value)
        assert ("SHOPMAN_E003", True) in _payment_errors(settings), value

    _adapters(settings, "disabled", link=STRIPE)  # só o cartão desligado: o link ainda usa o Stripe
    assert ("SHOPMAN_E009", True) in _payment_errors(settings)


def test_pix_nao_se_desliga(settings):
    _adapters(settings, "disabled")
    settings.SHOPMAN_PAYMENT_ADAPTERS["pix"] = "disabled"
    settings.DEBUG = False
    assert [m.id for m in checks.check_payment_adapters(None)] == ["SHOPMAN_E003"]


def test_canal_que_so_aceita_o_desligado_reprova(card_off, channel):
    channel.config = {**channel.config, "payment": {"method": ["card"], "timing": "at_commit"}}
    channel.save(update_fields=["config"])
    assert "SHOPMAN_E030" in [m.id for m in checks.check_channel_configuration(None)]


def test_loja_conversa_e_pdv_oferecem_so_as_outras_formas(card_off, settings):
    from shopman.backstage.projections.pos import _payment_methods as pos_payment_methods
    from shopman.shop.policies.order_payment import conversation_payment_methods, payment_refusal
    from shopman.storefront.presentation.checkout import _payment_methods
    from shopman.storefront.presentation.public_information import _payment_faq

    assert [method.ref for method in _payment_methods("web")] == ["pix"]
    assert conversation_payment_methods("web") == ["pix"]
    assert _payment_faq("web").answer == "Você paga com Pix."
    # O balcão perde o link; Pix e maquininha não mudam.
    counter = {method.ref for method in pos_payment_methods()}
    assert "link" not in counter and {"cash", "pix", "credit", "debit"} <= counter
    # Quem guardou a forma antes do desligamento é avisado no fechamento, não depois.
    for method in ("card", "link"):
        assert payment_refusal({"payment": {"method": method}})[0] == "payment_method_unavailable"
    for payment in ({"method": "credit"}, {"method": "card", "collection": "on_delivery"}):
        assert payment_refusal({"payment": payment}) is None


def test_gestor_diz_desligado_sem_pendencia_e_ninguem_recebe_alerta(card_off):
    from shopman.backstage.projections.channel_health import build_channel_health
    from shopman.backstage.services.integration_readiness import build_provider_readiness

    health = next(item for item in build_channel_health().channels if item.ref == "web")
    card = next(item for item in health.items if item.key == "card")
    assert (card.state, card.label) == ("ok", "Cartão online desligado: a loja não oferece")
    status = {item.provider: item.status for item in build_provider_readiness()}
    assert (status["stripe_card"], status["payment_link"]) == ("disabled", "disabled")

    with patch(
        "shopman.backstage.management.commands.check_integration_drift.Command._alert"
    ) as alert:
        from django.core.management import call_command

        call_command("check_integration_drift")
    assert not {"stripe_card", "payment_link"} & {call.args[0].provider for call in alert.call_args_list}


# ── Nenhum pedido fica sem saída ─────────────────────────────────────────────


@pytest.mark.parametrize("payment", [
    {},                                                       # link do Stripe aberto
    {"last_decline": {"code": "declined", "at": "2026-12-25T10:00:00+00:00"}},
    {"intent": False, "error": "Método de pagamento indisponível."},  # a cobrança não nasceu
])
def test_pagina_do_pedido_oferece_o_pix_e_ele_nasce(card_off, client, order_with_payment, payment):
    order = _card_order(order_with_payment, **payment)

    promise = build_order_tracking(order).promise
    assert [action.ref for action in promise.actions] == ["pay_with_pix"]
    assert promise.checkout_url is None
    assert "Pague com Pix" in promise.message and "outro cartão" not in promise.message

    from shopman.shop.adapters.payment_types import PaymentResult

    with patch(f"{STRIPE}.check_gateway_status", return_value="pending"), patch(
        f"{STRIPE}.cancel", return_value=PaymentResult(success=True)
    ):
        response = client.post(promise.actions[0].href, data=json.dumps({}), content_type="application/json")
    assert response.status_code == 200, response.content
    order.refresh_from_db()
    assert order.data["payment"]["method"] == "pix" and order.data["payment"]["copy_paste"]
    assert not PaymanIntent.objects.filter(order_ref=order.ref, method="card", status="pending").exists()


def test_conversa_paga_de_novo_em_pix(card_off, order_with_payment):
    from shopman.storefront.concierge import tools

    order = _card_order(order_with_payment)
    # A conversa conta o pedido entre os que esperam pagamento, como a página.
    assert build_order_conversation(order, channel_ref="web").source_projection == "payment"
    entry = {"order_ref": order.ref, "needs_payment": True, "tracking_url": "https://loja.example/p",
             "actions": [{"ref": "pay_with_pix", "enabled": True}]}
    paid = {**entry, "actions": [{"ref": "copy_pix", "enabled": True, "value": "000201"}]}
    with patch.object(tools, "_assert_authority"), patch.object(tools, "_payment_entry", side_effect=[({}, entry), ({}, paid)]), patch(
        "shopman.storefront.services.orders.switch_declined_card_to_pix", return_value=True
    ) as switch:
        result = tools.repay_order.__wrapped__(None, order.ref)
    assert switch.called and result["code"] == "switched_to_pix" and result["payable"]


def test_cobranca_recusada_depois_do_aceite_renasce_em_pix_com_prazo(card_off, order_with_payment):
    assert _accepted() == ["pix"]
    order = _card_order(order_with_payment)
    Order.objects.filter(pk=order.pk).update(status="accepted", data={**order.data, "payment": {
        **order.data["payment"],
        "capture_failure": {"code": "declined", "at": "2026-12-25T10:00:00+00:00",
                            "intent_ref": order.data["payment"]["intent_ref"]},
    }})
    order.refresh_from_db()
    with patch(f"{STRIPE}.cancel"), patch.object(payment_service, "capture_failure", return_value={
        "intent_ref": order.data["payment"]["intent_ref"],
    }):
        assert payment_service.request_new_payment_after_capture_failure(order)
    order.refresh_from_db()
    payment = order.data["payment"]
    assert payment["method"] == "pix" and payment["copy_paste"] and payment["repayment"]["deadline_at"]


# ── A cobrança que já existe ─────────────────────────────────────────────────


@pytest.mark.parametrize("method", ["card", "link"])
def test_cobranca_antiga_do_stripe_segue_no_stripe(card_off, order_with_payment, method):
    from shopman.shop.adapters import get_adapter

    assert _accepted() == ["pix"]
    old = PaymentService.create_intent(order_ref=order_with_payment.ref, amount_q=2500, method=method, gateway="stripe")
    assert get_adapter("payment", method=method) is None
    route = payment_service._adapter_for_persisted_intent(old.ref, method=method)
    assert route is not None and route.__name__ == STRIPE
    for verb in ("check_gateway_status", "capture", "cancel", "refund"):
        assert callable(getattr(route, verb))


def test_devolucao_de_pagamento_antigo_vai_ao_stripe(card_off, order_with_payment):
    from shopman.shop.adapters.payment_types import PaymentResult

    assert _accepted() == ["pix"]
    order = _card_order(order_with_payment)
    ref = order.data["payment"]["intent_ref"]
    PaymentService.authorize(ref, gateway_id="pi_1")
    PaymentService.capture(ref)
    with patch(f"{STRIPE}.refund", return_value=PaymentResult(success=True)) as refund:
        payment_service.refund_intent_at_gateway(ref, amount_q=2500, idempotency_key="k1", actor="teste")
    assert refund.called and refund.call_args.args[0] == ref


def test_ligado_nada_muda(settings, channel, order_with_payment):
    channel.config = {**(channel.config or {}), "payment": {"method": ["pix", "card"], "timing": "at_commit"}}
    channel.save(update_fields=["config"])
    _adapters(settings, STRIPE)
    assert _accepted() == ["pix", "card"]
    promise = build_order_tracking(_card_order(order_with_payment)).promise
    assert [action.ref for action in promise.actions] == ["pay_card"]
