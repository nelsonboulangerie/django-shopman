"""O voo de uma chamada ao Stripe cabe numa constante escrita (F6, DEV-2026-1278).

Sem tempo nem retentativa explícitos, valia o default do SDK: 80 s por leitura e duas
retentativas, perto de 245 s no pior caso, mais do que a janela de voo (180 s) com que
a recuperação da venda do balcão conta antes de dar a geração por perdida. O pior caso
aqui é medido no cliente que o adapter de fato instala, não lido da constante.
"""

from __future__ import annotations

import stripe

from shopman.shop.adapters import payment_stripe
from shopman.shop.services.pos_sale_recovery import PIX_FLIGHT_SECONDS


def _cliente_do_adapter(monkeypatch):
    monkeypatch.setattr(payment_stripe, "_get_config", lambda: {"secret_key": "sk_test_voo"})
    monkeypatch.setattr(stripe, "default_http_client", None)
    monkeypatch.setattr(stripe, "max_network_retries", 2)
    return payment_stripe._get_stripe()


def _pior_caso(client) -> float:
    http = client.default_http_client
    assert http is not None, "o adapter não instala cliente HTTP: vale o default do SDK (80 s por leitura)"
    timeout = http._timeout
    connect, read = timeout if isinstance(timeout, tuple) else (timeout, timeout)
    retries = client.max_network_retries
    return (retries + 1) * (connect + read) + retries * stripe.HTTPClient.MAX_DELAY


def test_o_pior_caso_do_cliente_instalado_e_o_da_constante(monkeypatch):
    client = _cliente_do_adapter(monkeypatch)

    assert _pior_caso(client) == getattr(payment_stripe, "STRIPE_FLIGHT_SECONDS", None)


def test_o_pior_caso_cabe_na_janela_de_voo_da_recuperacao(monkeypatch):
    client = _cliente_do_adapter(monkeypatch)

    assert _pior_caso(client) <= PIX_FLIGHT_SECONDS


def test_a_espera_entre_tentativas_e_a_do_sdk():
    assert getattr(payment_stripe, "STRIPE_RETRY_DELAY_MAX_SECONDS", None) == stripe.HTTPClient.MAX_DELAY
