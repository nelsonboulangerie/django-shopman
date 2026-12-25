"""A lista do dia D aceita o cartão online desligado de propósito (DEV-2026-1671)."""

from __future__ import annotations

import copy

import pytest

from scripts import golive_ensaio as ensaio
from scripts import golive_spec_delta as delta
from shopman.shop.tests.test_golive_spec_delta import _today

STRIPE = "shopman.shop.adapters.payment_stripe"
KEYS = ("STRIPE_PUBLISHABLE_KEY", "STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET")


def _spec(card: str, link: str | None = None) -> dict:
    spec = copy.deepcopy(_today())  # as envs de base são compartilhadas entre os testes
    ensaio._set_everywhere(spec, "SHOPMAN_CARD_ADAPTER", card)
    if link is not None:
        ensaio._set_everywhere(spec, "SHOPMAN_LINK_ADAPTER", link)
    return spec


def _status(spec: dict) -> dict[str, str]:
    return {f.row.key: f.status for f in delta.evaluate(spec)}


def test_o_desligado_passa_e_as_chaves_do_stripe_deixam_de_ser_exigidas():
    found = _status(_spec("disabled"))
    assert {key: found[key] for key in ("SHOPMAN_CARD_ADAPTER", "SHOPMAN_LINK_ADAPTER", *KEYS)} == dict.fromkeys(
        ("SHOPMAN_CARD_ADAPTER", "SHOPMAN_LINK_ADAPTER", *KEYS), "ok"
    )


@pytest.mark.parametrize("card", ["", "off", "shopman.shop.adapters.payment_mock"])
def test_valor_que_nao_e_o_desligado_escrito_continua_pendente(card):
    assert _status(_spec(card))["SHOPMAN_CARD_ADAPTER"] == "virar"


@pytest.mark.parametrize(("card", "link"), [(STRIPE, None), (STRIPE, "disabled"), ("disabled", STRIPE)])
def test_com_uma_das_formas_no_stripe_a_chave_de_teste_continua_pendente(card, link):
    assert _status(_spec(card, link))["STRIPE_PUBLISHABLE_KEY"] == "virar"


def test_o_ensaio_nao_inventa_chave_do_stripe_quando_ele_esta_desligado():
    antes = _spec("disabled")
    depois, changes = ensaio.apply_delta(antes)
    assert [c for c in changes if c.startswith(("STRIPE_", "SHOPMAN_CARD_ADAPTER", "SHOPMAN_LINK_ADAPTER"))] == []
    _, code = delta.render(delta.evaluate(depois, baseline_spec=antes), etapa="dia-d", has_baseline=True)
    assert code == 0
