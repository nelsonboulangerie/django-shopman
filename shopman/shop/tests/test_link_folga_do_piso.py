"""O prazo mínimo do link chega ao Stripe acima do piso dele (F2, DEV-2026-1279).

O Stripe recusa ``expires_at`` a menos de 30 min, conferido no relógio DELE quando a
chamada chega. O prazo nasce aqui; entre um instante e o outro cabem o voo da chamada
(retentativas incluídas, ``STRIPE_FLIGHT_SECONDS``) e a deriva entre os relógios. Com
o piso exato de 30 min, o link do caso raro (corte já passado, venda às 17h50 para
retirar às 18h) chegava com 29 min e pouco e o ``Session.create`` caía no balcão.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings
from django.utils import timezone

from shopman.shop.adapters import payment_stripe

pytestmark = pytest.mark.django_db

#: O piso do Stripe, no relógio dele.
PISO_DO_STRIPE = timedelta(minutes=30)
#: Deriva tolerada entre o nosso relógio e o do Stripe.
DERIVA = timedelta(seconds=30)

STRIPE_SETTINGS = {"secret_key": "sk_test_fake", "webhook_secret": "whsec_test_fake", "capture_method": "automatic"}


def _stripe_double():
    stripe = MagicMock()
    session = MagicMock(id="cs_test_piso", url="https://checkout.stripe.com/c/pay/cs_test_piso", payment_intent=None)
    stripe.checkout.Session.create.return_value = session
    return stripe


def _chegada_no_pior_caso(partida):
    return partida + timedelta(seconds=payment_stripe.STRIPE_FLIGHT_SECONDS) + DERIVA


@pytest.mark.parametrize(
    ("method", "config"),
    [
        ("link", {"link_timeout_minutes": 120, "link_expires_by": "corte_passado"}),
        ("link", {"link_timeout_minutes": 5}),
        ("card", {"card_timeout_minutes": 10}),
    ],
)
@override_settings(SHOPMAN_STRIPE=STRIPE_SETTINGS)
def test_o_prazo_minimo_chega_ao_stripe_acima_do_piso(method, config):
    partida = timezone.now()
    if config.get("link_expires_by") == "corte_passado":
        config = {**config, "link_expires_by": (partida - timedelta(minutes=5)).isoformat()}
    stripe = _stripe_double()

    with patch.object(payment_stripe, "_get_stripe", return_value=stripe):
        payment_stripe.create_intent(
            order_ref=f"PISO-{method}-{len(config)}",
            amount_q=2000,
            method=method,
            metadata={"method": method},
            **config,
        )

    enviado = stripe.checkout.Session.create.call_args.kwargs["expires_at"]
    chegada = _chegada_no_pior_caso(partida)
    assert enviado - int(chegada.timestamp()) >= PISO_DO_STRIPE.total_seconds()
