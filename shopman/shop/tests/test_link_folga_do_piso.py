"""O prazo mínimo do link chega ao Stripe acima do piso dele, depois do pior voo (F2, DEV-2026-1279)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings
from django.utils import timezone

from shopman.shop.adapters import payment_stripe

pytestmark = pytest.mark.django_db
PISO_DO_STRIPE = 30 * 60  # segundos, no relógio do Stripe
DERIVA = 30  # segundos de deriva tolerada entre o nosso relógio e o dele


@pytest.mark.parametrize(
    ("method", "config"),
    [
        ("link", {"link_timeout_minutes": 120, "link_expires_by": "corte_passado"}),
        ("link", {"link_timeout_minutes": 5}),
        ("card", {"card_timeout_minutes": 10}),
    ],
)
@override_settings(SHOPMAN_STRIPE={"secret_key": "sk_test_fake", "capture_method": "automatic"})
def test_o_prazo_minimo_chega_ao_stripe_acima_do_piso(method, config):
    partida = timezone.now()
    if config.get("link_expires_by"):
        config = {**config, "link_expires_by": (partida - timedelta(minutes=5)).isoformat()}
    stripe = MagicMock()
    stripe.checkout.Session.create.return_value = MagicMock(id="cs_test_piso", url="https://checkout.stripe.com/x")

    with patch.object(payment_stripe, "_get_stripe", return_value=stripe):
        payment_stripe.create_intent(order_ref=f"PISO-{method}-{len(config)}", amount_q=2000, method=method, **config)

    enviado = stripe.checkout.Session.create.call_args.kwargs["expires_at"]
    chegada = partida.timestamp() + payment_stripe.STRIPE_FLIGHT_SECONDS + DERIVA
    assert enviado - chegada >= PISO_DO_STRIPE
