"""O voo de uma chamada ao Stripe cabe numa constante escrita (F6, DEV-2026-1278), medido no cliente instalado."""

from __future__ import annotations

import stripe

from shopman.shop.adapters import payment_stripe
from shopman.shop.services.pos_sale_recovery import PIX_FLIGHT_SECONDS


def _pior_caso_do_cliente_instalado(monkeypatch) -> float:
    monkeypatch.setattr(payment_stripe, "_get_config", lambda: {"secret_key": "sk_test_voo"})
    monkeypatch.setattr(stripe, "default_http_client", None)
    monkeypatch.setattr(stripe, "max_network_retries", 2)
    client = payment_stripe._get_stripe()
    http = client.default_http_client
    assert http is not None, "o adapter não instala cliente HTTP: vale o default do SDK (80 s por leitura)"
    connect, read = http._timeout if isinstance(http._timeout, tuple) else (http._timeout,) * 2
    retries = client.max_network_retries
    return (retries + 1) * (connect + read) + retries * stripe.HTTPClient.MAX_DELAY


def test_o_pior_caso_e_o_da_constante_e_cabe_na_janela_de_voo_da_recuperacao(monkeypatch):
    pior_caso = _pior_caso_do_cliente_instalado(monkeypatch)
    assert pior_caso == getattr(payment_stripe, "STRIPE_FLIGHT_SECONDS", None)
    assert pior_caso <= PIX_FLIGHT_SECONDS
