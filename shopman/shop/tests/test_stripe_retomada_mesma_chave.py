"""Retomada pela mesma chave devolve a mesma sessão, ou queima a geração (F1, DEV-2026-1280).

Contra o Stripe falso do harness, pelo SDK oficial: a mesma ``Idempotency-Key`` com
parâmetros diferentes é recusada, como no Stripe. A 1ª chamada chega ao Stripe e a
linha do Payman não grava a sessão (o processo caiu); a retomada vem minutos depois.
"""

from __future__ import annotations

import threading
from datetime import timedelta
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import stripe
from django.utils import timezone
from shopman.payman.models import PaymentIntent as PaymanIntent

from shopman.shop.adapters import payment_stripe
from shopman.shop.services import payment as payment_service
from shopman.shop.tests.e2e.fake_stripe import FakeStripe, _handler

pytestmark = pytest.mark.django_db


@pytest.fixture
def fake(monkeypatch):
    fake = FakeStripe(public_base="http://127.0.0.1", webhook_url="http://127.0.0.1:9/none", webhook_secret="whsec_x")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(fake))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(stripe, "api_base", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setattr(payment_stripe, "_get_config", lambda: {"secret_key": "sk_test_retomada_local"})
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()


def _cobra(order_ref: str, **config):
    key = f"order-payment:{order_ref}:link:2500:g0"
    return payment_stripe.create_intent(
        order_ref=order_ref, amount_q=2500, method="link",
        metadata={"method": "link", "idempotency_key": key}, idempotency_key=key, **config,
    )


def _retoma_depois(minutos: int, order_ref: str, **config):
    with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(minutes=minutos)):
        try:
            return _cobra(order_ref, **config), None
        except Exception as exc:  # noqa: BLE001 — o que o Stripe (ou o adapter) recusou vira asserção
            return None, exc


def _perde_a_sessao(intent_ref: str) -> None:
    PaymanIntent.objects.filter(ref=intent_ref).update(gateway_id="", gateway_data={"method": "link"})


def test_retomada_reusa_o_prazo_gravado_e_o_stripe_devolve_a_mesma_sessao(fake):
    primeira = _cobra("LINK-RETOMA", link_timeout_minutes=120)
    _perde_a_sessao(primeira.intent_ref)

    retomada, erro = _retoma_depois(5, "LINK-RETOMA", link_timeout_minutes=120)

    assert retomada is not None, f"a retomada caiu: {erro}"
    assert retomada.gateway_id == primeira.gateway_id
    assert retomada.expires_at == primeira.expires_at
    assert len(fake.sessions) == 1


def test_retomada_sem_prazo_bastante_queima_a_geracao(fake):
    corte = (timezone.now() + timedelta(minutes=40)).isoformat()
    primeira = _cobra("LINK-QUEIMA", link_timeout_minutes=120, link_expires_by=corte)
    _perde_a_sessao(primeira.intent_ref)

    retomada, erro = _retoma_depois(15, "LINK-QUEIMA", link_timeout_minutes=120, link_expires_by=corte)

    assert retomada is None
    assert isinstance(erro, getattr(payment_stripe, "StripeResumeExpired", ())), erro
    assert PaymanIntent.objects.get(ref=primeira.intent_ref).status == "cancelled"
    assert payment_service._burned_intent_generations(SimpleNamespace(ref="LINK-QUEIMA"), method="link") == 1
    assert len(fake.sessions) == 1
